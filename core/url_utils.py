"""URL utility functions extracted from app.py."""
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import re
import urllib.parse
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

import requests


def unwrap_text_urls(text: str) -> str:
    """Fix URLs broken across line breaks in PDF column layouts."""
    if not text:
        return ""
    # Pattern 1: URL ending with hyphen broken across lines (e.g., https://.../foo-\nbar)
    text = re.sub(r'((?:https?://|www\.|[a-zA-Z0-9_\-\.]+\.(?:com|in|io|dev|me|app)/)[^\s\n]*)-\s*\n\s*([a-zA-Z0-9_\-\./]+)', r'\1\2', text)
    # Pattern 2: URL ending with slash broken across line (e.g., https://linkedin.com/in/\nusername or github.com/\nuser)
    text = re.sub(r'((?:https?://|www\.|(?:linkedin\.com/in|github\.com)/)[^\s\n]*?/\s*)\n\s*([a-zA-Z0-9_\-]+)', r'\1\2', text)
    # Pattern 3: Domain broken across dot (e.g., https://github.\ncom/user)
    text = re.sub(r'((?:https?://|www\.)[a-zA-Z0-9_\-]+\.\s*)\n\s*([a-zA-Z0-9_\-\./]+)', r'\1\2', text)
    return text


def sanitize_url(raw_url: str) -> str | None:
    """Sanitize and validate extracted URL. Rejects dangerous schemes and malformed strings."""
    if not raw_url or not isinstance(raw_url, str):
        return None
    url = raw_url.strip()
    # Strip quotes, brackets, angle brackets, commas, trailing punctuation
    url = re.sub(r'^[\s"\'\(<\[]+|[\s"\'\)>\]\,\.]+$', '', url)

    # Reject dangerous schemes, whitespace inside URLs, and control chars
    if not url or any(ctrl in url for ctrl in ['\r', '\n', '\t', '\0', '`', '<', '>']) or any(ch.isspace() for ch in url):
        return None
    low = url.lower()
    if any(low.startswith(bad) for bad in ['javascript:', 'data:', 'file:', 'vbscript:', 'blob:', 'mailto:']):
        return None
    if len(url) > 250:
        return None

    # Auto-prepend https:// if missing
    if not (low.startswith("http://") or low.startswith("https://")):
        if "://" in url:
            return None
        if re.match(r'^(?:[a-zA-Z0-9_\-]+\.)+[a-zA-Z]{2,}(?:/.*)?$', url):
            url = f"https://{url}"
        else:
            return None

    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            return None
        netloc = parsed.netloc
        netloc_low = netloc.lower()
        host = (parsed.hostname or "").lower()
        if (
            not netloc_low
            or not host
            or "." not in host
            or host.startswith(".")
            or host.endswith(".")
            or ".." in host
            or "localhost" in host
            or host.startswith("127.")
            or not re.match(r'^[a-zA-Z0-9.-]+$', host)
        ):
            return None
        tld = host.rsplit(".", 1)[-1]
        if len(tld) < 2 or not tld.isalpha():
            return None
        # Validate explicit port if specified in netloc
        if ":" in netloc:
            try:
                port_num = parsed.port
                if port_num is not None and not (1 <= port_num <= 65535):
                    return None
            except ValueError:
                return None

        # Clean tracking query parameters while keeping relevant non-tracking params intact
        cleaned_query = []
        if parsed.query:
            qs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
            for k, v in qs:
                k_low = k.lower()
                if not any(k_low.startswith(prefix) for prefix in ['utm_', 'trk', 'ref', 'source', 'locale', 'fbclid', 'gclid']):
                    cleaned_query.append((k, v))
        new_query = urllib.parse.urlencode(cleaned_query)
        path = parsed.path.rstrip('/')

        clean_url = urllib.parse.urlunparse((
            parsed.scheme,
            parsed.netloc,
            path,
            parsed.params,
            new_query,
            ''
        ))
        return clean_url
    except Exception:
        return None


def format_plain_text_url(clean_url: str) -> str:
    """Format a URL cleanly in plain text without scheme or www prefix while preserving full path."""
    if not clean_url or not isinstance(clean_url, str):
        return ""
    stripped = re.sub(r"^https?://", "", clean_url.strip(), flags=re.I)
    if stripped.lower().startswith("www."):
        stripped = stripped[4:]
    return stripped.rstrip("/")


def format_contact_link_label(
    slot: str,
    clean_url: str,
    *,
    max_len: Optional[int] = None,
    include_prefix: bool = True,
) -> str:
    """Build an ATS-safe plain-text link label retaining the full URL (e.g. 'GitHub: github.com/user')."""
    fallback_lbl = {"github": "GitHub", "linkedin": "LinkedIn", "portfolio": "Portfolio"}.get((slot or "").lower(), "Link")
    plain = format_plain_text_url(clean_url)
    if not plain:
        return ""
    return f"{fallback_lbl}: {plain}" if include_prefix else plain


def format_project_links_line(
    repo_url: str = "",
    live_url: str = "",
    *,
    include_live: bool = True,
) -> str:
    """Format project links as 'GitHub: github.com/... | Live: domain.com' for plain-text ATS parsing."""
    parts: List[str] = []
    if repo_url:
        rp = format_plain_text_url(repo_url)
        if rp:
            parts.append(f"GitHub: {rp}")
    if include_live and live_url:
        lp = format_plain_text_url(live_url)
        if lp:
            parts.append(f"Live: {lp}")
    return " | ".join(parts)


def normalize_contact_info(profile: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Extract and validate canonical contact fields from a candidate profile.

    Never falls back to hardcoded candidate PII, never reads repository URLs into
    ``github``, and never derives missing profile URLs from project links.
    """
    p = profile if isinstance(profile, dict) else {}

    loc_raw = p.get("location")
    if not loc_raw and (p.get("city") or p.get("state")):
        loc_raw = {"city": p.get("city", ""), "state": p.get("state", "")}
    location = format_location(loc_raw)

    phone = str(p.get("phone") or "").strip()
    if phone.lower() in ("not detected", "none", "n/a", "null"):
        phone = ""

    raw_email = str(p.get("email") or "").strip()
    if re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]{2,}$', raw_email):
        email = raw_email
    else:
        email = ""

    def _clean_slot(slot_name: str, raw_val: Any) -> str:
        s_val = str(raw_val or "").strip()
        if not s_val:
            return ""
        clean = sanitize_url(s_val)
        if not clean or not is_valid_slot_shape(slot_name, clean):
            return ""
        return clean

    github = _clean_slot("github", p.get("github"))
    linkedin = _clean_slot("linkedin", p.get("linkedin"))
    portfolio = _clean_slot("portfolio", p.get("portfolio"))

    seen_norms = {normalize_url(u) for u in (github, linkedin) if u}
    if portfolio and normalize_url(portfolio) in seen_norms:
        portfolio = ""

    return {
        "location": location,
        "phone": phone,
        "email": email,
        "github": github,
        "linkedin": linkedin,
        "portfolio": portfolio,
    }


def sanitize_project_links(
    proj: Optional[Dict[str, Any]],
    *,
    contact_links: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Validate and normalize a project's independent URLs without cross-linking profile slots."""
    pr = proj if isinstance(proj, dict) else {}
    contact = contact_links if isinstance(contact_links, dict) else {}

    profile_norms = set()
    for slot in ("github", "linkedin"):
        c_u = contact.get(slot)
        if c_u:
            nu = normalize_url(c_u)
            if nu:
                profile_norms.add(nu)

    raw_repo = str(pr.get("repo_url") or "").strip()
    repo_url = ""
    if raw_repo:
        clean_repo = sanitize_url(raw_repo)
        if (
            clean_repo
            and is_valid_project_repo_url(clean_repo)
            and normalize_url(clean_repo) not in profile_norms
        ):
            repo_url = clean_repo

    raw_live = str(pr.get("live_url") or pr.get("demo_url") or "").strip()
    live_url = ""
    if raw_live:
        clean_live = sanitize_url(raw_live)
        if (
            clean_live
            and not is_github_profile_url(clean_live)
            and "linkedin.com/" not in clean_live.lower()
            and normalize_url(clean_live) not in profile_norms
            and (not repo_url or normalize_url(clean_live) != normalize_url(repo_url))
        ):
            live_url = clean_live

    demo_url = live_url

    seen_extra = {u for u in (normalize_url(repo_url), normalize_url(live_url)) if u}
    extra_live: List[str] = []
    for raw_ex in (pr.get("extra_live_urls") or []):
        s_ex = str(raw_ex or "").strip()
        if not s_ex:
            continue
        clean_ex = sanitize_url(s_ex)
        if not clean_ex or is_github_profile_url(clean_ex) or "linkedin.com/" in clean_ex.lower():
            continue
        nu = normalize_url(clean_ex)
        if not nu or nu in profile_norms or nu in seen_extra:
            continue
        seen_extra.add(nu)
        extra_live.append(clean_ex)

    return {
        "repo_url": repo_url,
        "live_url": live_url,
        "demo_url": demo_url,
        "extra_live_urls": extra_live,
    }


def is_github_profile_url(url: str) -> bool:
    """Return True only for candidate/owner GitHub profile URLs (github.com/<owner>)."""
    clean = sanitize_url(url)
    return bool(clean) and is_valid_slot_shape("github", clean)


def is_valid_slot_shape(slot: str, url: str) -> bool:
    """Validate per-slot URL shape using existing classification regexes."""
    if not url or not isinstance(url, str):
        return False
    s_slot = (slot or "").strip().lower()
    if s_slot == "linkedin":
        m = re.search(r"linkedin\.com/in/([a-zA-Z0-9_\-\.]+)", url, re.I)
        if not m:
            return False
        handle = m.group(1).strip("/")
        return bool(handle)
    elif s_slot == "github":
        if "github.io" in url.lower():
            return False
        m = re.search(r"github\.com/([a-zA-Z0-9_\-]+)(?:/([a-zA-Z0-9_\-\.]+))?/?(?:[?#].*)?$", url, re.I)
        if not m:
            return False
        owner, repo = m.group(1), m.group(2)
        if owner.lower() in _GH_RESERVED:
            return False
        if repo:
            return False
        return bool(owner)
    elif s_slot == "portfolio":
        try:
            u = url if "://" in url else "https://" + url
            parsed = urllib.parse.urlparse(u)
            domain = (parsed.netloc or "").lower()
            if domain.startswith("www."):
                domain = domain[4:]
            if any(domain == exc or domain.endswith("." + exc) for exc in EXCLUDED_PORTFOLIO_DOMAINS):
                if not (domain.endswith(".github.io") and domain != "github.io"):
                    return False
            if any(ext in domain for ext in [".edu", ".ac.in", ".gov.", ".gov"]):
                return False
            return True
        except Exception:
            return False
    return False


def is_valid_project_repo_url(url: str) -> bool:
    """Validate project repository URLs while rejecting profile-only URLs."""
    clean = sanitize_url(url)
    if not clean:
        return False
    try:
        parsed = urllib.parse.urlparse(clean)
        domain = (parsed.hostname or "").lower()
        path = (parsed.path or "").strip("/")

        # Profile links (LinkedIn or bare GitHub user profile) must never sit in repo_url.
        if domain == "linkedin.com" or domain.endswith(".linkedin.com"):
            return False
        if domain == "github.com":
            m = re.match(r'^([a-zA-Z0-9_\-]+)/([a-zA-Z0-9_\-\.]+)(?:/.*)?$', path)
            if not m:
                return False
            owner, repo = m.group(1).lower(), m.group(2).lower()
            if owner in _GH_RESERVED or repo in _GH_RESERVED:
                return False
            return True
        if domain in ("gitlab.com", "bitbucket.org", "codeberg.org", "sr.ht"):
            segs = [s for s in path.split("/") if s]
            return len(segs) >= 2
        return bool(path)
    except Exception:
        return False


def normalize_url(raw_url: str) -> str:
    """Normalize URL for grounding comparison: lowercase host, strip 'www.', strip trailing slash, ignore scheme."""
    if not raw_url or not isinstance(raw_url, str):
        return ""
    clean = sanitize_url(raw_url)
    u = (clean or raw_url).strip()
    u = re.sub(r'^[\s"\'\(<\[]+|[\s"\'\)>\]\,\.]+$', '', u)
    if not u:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+\-.]*://", u):
        u = "https://" + u
    try:
        parsed = urllib.parse.urlparse(u)
        host = (parsed.netloc or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").rstrip("/").lower()
        query = (parsed.query or "").lower()
        if query:
            return f"{host}{path}?{query}"
        return f"{host}{path}"
    except Exception:
        return ""




# Common path words that should NOT be treated as project name slugs
_COMMON_PATH_WORDS = {
    "docs", "api", "blog", "about", "contact", "help", "support",
    "terms", "privacy", "careers", "jobs", "home", "profile",
    "settings", "account", "dashboard", "upload", "download",
    "faq", "guide", "tutorial", "wiki", "status", "press",
    "media", "candidate", "student", "blogpost", "tutorials",
}


# Domains where invented path segments (project-name slugs) should be stripped
_DEployment_DOMAINS = {
    "streamlit.app", "streamlit.io", "vercel.app", "netlify.app", "pages.dev",
    "firebaseapp.com",
}


def _is_project_name_slug(path_segment: str) -> bool:
    """Check if a path segment looks like a project/team name slug rather than a meaningful path.

    A project name slug typically:
    - Contains only alphanumerics, hyphens, and underscores
    - Is 2-64 characters long
    - Does not look like a file extension, version, or technical path
    - Is NOT a common path word (docs, api, blog, about, etc.)
    """
    if not path_segment or not isinstance(path_segment, str):
        return False
    s = path_segment.strip()
    if len(s) < 2 or len(s) > 64:
        return False
    # Must be alphanumerics, hyphens, or underscores (at least some of them)
    if not re.match(r'^[a-zA-Z0-9._-]+$', s):
        return False
    # Exclude common file extensions and version patterns
    if re.search(r'\.(exe|dll|bin|cmd|sh|py|js|ts|css|html?|md|txt|yaml|yml|json|git|dockerfile)$', s, re.I):
        return False
    # Exclude common path patterns (dates, versions, API endpoints)
    if re.match(r'^(v\d+|(\d+\.)+\d+|api|v\d|report|download|upload|static|assets)/', s, re.I):
        return False
    # Exclude common path words that are not project names
    if s.lower() in _COMMON_PATH_WORDS:
        return False
    # Exclude pure lowercase words that are typical path terms (2-8 chars)
    if s == s.lower() and len(s) <= 8:
        common_words = {
            "docs", "api", "blog", "about", "contact", "help", "support",
            "terms", "privacy", "careers", "jobs", "home", "profile",
            "settings", "account", "dashboard", "upload", "download",
            "faq", "guide", "tutorial", "wiki", "status", "press",
            "media", "candidate", "student", "blogpost", "tutorials",
        }
        if s.lower() in common_words:
            return False
    return True


def _strip_invented_path(url: str) -> str:
    """Strip path segments that look like project name slugs without evidence.

    For deployment URLs (streamlit.app, vercel.app, etc.), if the path consists
    of a single segment that looks like a project name, remove it to preserve just
    the base deployment URL. This prevents automatic generation of URLs like
    https://domain.com/project-name when only https://domain.com is supported.

    Preserves meaningful paths like /docs, /api/v1, /settings, etc.
    """
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.netloc or "").lower()

        # Check if the host is a known deployment platform
        domain_match = any(host == d or host.endswith("." + d) for d in _DEployment_DOMAINS)

        if not domain_match:
            return url

        # Strip trailing slashes first
        path = parsed.path.rstrip("/")

        # If path is empty after stripping, return base URL
        if not path:
            return urllib.parse.urlunparse((
                parsed.scheme, parsed.netloc, "", parsed.params,
                parsed.query, parsed.fragment
            ))

        # Split path into segments
        segments = [s for s in path.split("/") if s]

        # If there's only one meaningful path segment and it looks like a project name slug
        if len(segments) == 1 and _is_project_name_slug(segments[0]):
            # Strip the project-name slug, keep just the base URL
            return urllib.parse.urlunparse((
                parsed.scheme, parsed.netloc, "", parsed.params,
                parsed.query, parsed.fragment
            ))

        # If there are multiple segments, check if the first one looks like a project name slug
        # and the rest are meaningful paths - in that case, strip just the project-name segment
        if len(segments) > 1 and _is_project_name_slug(segments[0]):
            # Strip the first segment if it looks like a project name
            remaining = "/" + "/".join(segments[1:]) if segments[1:] else ""
            new_path = remaining.rstrip("/")
            return urllib.parse.urlunparse((
                parsed.scheme, parsed.netloc, new_path, parsed.params,
                parsed.query, parsed.fragment
            ))

        return url
    except Exception:
        return url


# Global sets used by slot-shape validators
_GH_RESERVED = {
    "features", "pricing", "pulls", "issues", "explore", "settings",
    "topics", "marketplace", "orgs", "sponsors", "collections", "events",
    "discussions", "enterprise", "mobile", "search", "about", "security",
    "contact", "site", "blog", "developers"
}

EXCLUDED_PORTFOLIO_DOMAINS = {
    "github.com", "linkedin.com", "indeed.com", "naukri.com", "glassdoor.com",
    "wellfound.com", "angel.co", "hiring.cafe", "google.com", "facebook.com",
    "twitter.com", "x.com", "instagram.com", "youtube.com", "medium.com",
    "dev.to", "hashnode.dev", "hashnode.com", "substack.com", "notion.site",
    "notion.so", "drive.google.com", "docs.google.com", "dropbox.com",
    "leetcode.com", "hackerrank.com", "codechef.com", "codeforces.com",
    "geeksforgeeks.org", "coursera.org", "udemy.com", "edx.org",
    "w3schools.com", "stackoverflow.com", "gitlab.com", "bitbucket.org",
    "npm.js", "npmjs.com", "pypi.org", "packagist.org", "docker.com",
    "react.dev", "vuejs.org", "angular.io", "nextjs.org", "nodejs.org",
    "python.org", "php.net", "laravel.com", "tailwindcss.com",
    "streamlit.app", "streamlit.io", "whatsapp.com", "t.me", "telegram.org"
}


def is_url_grounded(
    raw_val: Any,
    verified_links: Any = None,
    text: str = "",
    *,
    slot: Optional[str] = None,
) -> bool:
    """Check if a raw URL value is grounded in verified links or resume text.

    Supports ``verified_links`` as either a sequence/set of URLs or a mapping
    whose values are URLs.
    """
    if not raw_val or not isinstance(raw_val, str):
        return False
    clean = sanitize_url(raw_val)
    if not clean:
        return False

    if slot:
        if not is_valid_slot_shape(slot, clean):
            return False
        if slot.strip().lower() != "github" and is_github_profile_url(clean):
            return False

    norm_target = normalize_url(clean)
    if not norm_target:
        return False

    pool: List[str] = []
    if isinstance(verified_links, dict):
        pool = [str(v) for v in verified_links.values() if v]
    elif isinstance(verified_links, (list, tuple, set)):
        pool = [str(v) for v in verified_links if v]

    if pool:
        pool_norms = {normalize_url(v) for v in pool if normalize_url(v)}
        if norm_target in pool_norms:
            return True

    if text:
        low_text = text.lower()
        host_path = norm_target.split("?", 1)[0]
        if norm_target in low_text or (host_path and host_path in low_text):
            return True

    return not pool and not text


CANONICAL_LINK_TYPES: Tuple[str, ...] = (
    "SOCIAL",
    "LIVE",
    "REPO",
    "PORTFOLIO",
    "OTHER",
    "UNASSIGNED",
)

CLASSIFICATION_SOURCE_LABELS: Dict[str, str] = {
    "pdf_section_classification": "PDF section",
    "url_classification": "URL pattern",
    "repository_metadata": "Repository metadata",
    "project_association": "Project association",
    "user_confirmed": "User confirmed",
    "manual_assignment": "Manual assignment",
}

_LEGACY_TYPE_MAP: Dict[str, str] = {
    "social": "SOCIAL",
    "linkedin": "SOCIAL",
    "github": "SOCIAL",
    "profile": "SOCIAL",
    "repo": "REPO",
    "repository": "REPO",
    "portfolio": "PORTFOLIO",
    "live": "LIVE",
    "demo": "LIVE",
    "deployed": "LIVE",
    "other": "OTHER",
    "website": "OTHER",
    "unassigned": "UNASSIGNED",
}

_SOCIAL_PROFILE_DOMAINS = {
    "linkedin.com", "x.com", "twitter.com", "instagram.com", "facebook.com",
    "threads.net", "mastodon.social", "bsky.app", "kaggle.com", "leetcode.com",
    "hackerrank.com", "codechef.com", "codeforces.com", "geeksforgeeks.org",
    "dev.to", "hashnode.com", "medium.com", "youtube.com", "behance.net", "dribbble.com",
}

_LIVE_HOSTING_DOMAINS = {
    "streamlit.app", "streamlit.io", "vercel.app", "netlify.app",
    "pages.dev", "web.app", "firebaseapp.com", "herokuapp.com",
    "onrender.com", "railway.app", "fly.dev", "pythonanywhere.com",
    "replit.app", "glitch.me", "hf.space", "huggingface.co",
}

_PORTFOLIO_TLDS = (".dev", ".me", ".tech", ".site", ".bio", ".space", ".portfolio")

_REPO_HOST_DOMAINS = {"github.com", "gitlab.com", "bitbucket.org", "codeberg.org", "sr.ht"}
_NON_USER_REPO_PATHS = {
    "explore", "topics", "search", "help", "about", "pricing", "features",
    "orgs", "groups", "users", "projects", "snippets", "dashboard", "login",
}


def _is_explicit_repo_url(clean_url: str) -> bool:
    """Return True only when URL structure clearly identifies a source repository."""
    if not clean_url or not is_valid_project_repo_url(clean_url):
        return False
    try:
        parsed = urllib.parse.urlparse(clean_url)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").strip("/")
    except Exception:
        return False
    if host in _REPO_HOST_DOMAINS:
        return True
    segs = [s for s in path.split("/") if s]
    if (host.startswith(("git.", "gitea.", "gitlab.")) or path.lower().endswith(".git")) and len(segs) >= 2:
        return True
    return False


def _is_code_host_profile_url(clean_url: str) -> bool:
    """Return True for bare user profiles on GitHub, GitLab, Bitbucket, or Codeberg."""
    if is_github_profile_url(clean_url):
        return True
    try:
        parsed = urllib.parse.urlparse(clean_url)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").strip("/")
    except Exception:
        return False
    if host in ("gitlab.com", "bitbucket.org", "codeberg.org"):
        segs = [s for s in path.split("/") if s]
        return len(segs) == 1 and segs[0].lower() not in _NON_USER_REPO_PATHS
    return False


def normalize_link_type(raw_type: Any) -> str:
    """Map legacy or lowercase link types to canonical uppercase categories."""
    s = str(raw_type or "").strip()
    if not s:
        return "UNASSIGNED"
    upper = s.upper()
    if upper in CANONICAL_LINK_TYPES:
        return upper
    return _LEGACY_TYPE_MAP.get(s.lower(), "UNASSIGNED")


def make_link_id(url: str, *, existing_id: str = "") -> str:
    """Return a stable deterministic link ID from normalized URL."""
    if existing_id and isinstance(existing_id, str) and existing_id.strip():
        return existing_id.strip()
    norm = normalize_url(url or "")
    seed = norm or str(url or "").strip().lower()
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _host_labels(host: str) -> List[str]:
    h = (host or "").lower().strip()
    if h.startswith("www."):
        h = h[4:]
    return [lbl for lbl in h.split(".") if lbl]


def _is_subdomain_host(host: str) -> bool:
    labels = _host_labels(host)
    return len(labels) >= 3


def classify_url_category(
    url: str,
    *,
    context_text: str = "",
    section_hint: str = "",
    project_name: str = "",
    existing_slot: str = "",
) -> Tuple[str, str, float]:
    """Classify a URL into canonical link categories with provenance and confidence.

    Returns ``(link_type, classification_source, confidence)``.
    """
    clean = sanitize_url(url or "")
    if not clean:
        return ("UNASSIGNED", "url_classification", 0.0)

    try:
        parsed = urllib.parse.urlparse(clean)
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        path = (parsed.path or "").strip("/")
    except Exception:
        return ("UNASSIGNED", "url_classification", 0.0)

    slot_norm = str(existing_slot or "").strip().lower()
    proj_clean = str(project_name or "").strip()
    has_project = bool(proj_clean and proj_clean.lower() != "profile")
    ctx_low = (context_text or "").lower()
    sec_low = (section_hint or "").lower()

    # 1. Unambiguous structural identities first (LinkedIn profile, GitHub/GitLab profile, git repos)
    if is_valid_slot_shape("linkedin", clean):
        src = "pdf_section_classification" if sec_low else "url_classification"
        return ("SOCIAL", src, 0.99)

    if _is_code_host_profile_url(clean):
        src = "pdf_section_classification" if sec_low else "url_classification"
        return ("SOCIAL", src, 0.98)

    if _is_explicit_repo_url(clean) or (slot_norm == "repo" and is_valid_project_repo_url(clean)):
        if has_project:
            return ("REPO", "project_association", 0.97)
        return ("REPO", "repository_metadata", 0.96)

    # 2. Other known social/developer profile platforms (non-root handle paths)
    if any(host == d or host.endswith("." + d) for d in _SOCIAL_PROFILE_DOMAINS):
        if path and not path.lower().startswith(("watch", "search", "explore", "jobs", "company")):
            src = "pdf_section_classification" if sec_low else "url_classification"
            return ("SOCIAL", src, 0.88)

    # 3. Project association for non-repo URLs attached to a project
    if has_project:
        return ("LIVE", "project_association", 0.92)

    # 4. Existing slot hints (respect Step 2/4 classification when compatible)
    if slot_norm == "portfolio" and is_valid_slot_shape("portfolio", clean):
        src = "pdf_section_classification" if sec_low else "url_classification"
        return ("PORTFOLIO", src, 0.90)
    if slot_norm == "live":
        return ("LIVE", "url_classification", 0.88)
    if slot_norm == "social":
        return ("SOCIAL", "url_classification", 0.88)

    # 5. Hosting & personal portfolio heuristics
    if host.endswith(".github.io") and host != "github.io":
        if "live" in sec_low or "demo" in sec_low:
            return ("LIVE", "pdf_section_classification", 0.82)
        return ("PORTFOLIO", "url_classification", 0.85)

    if any(host == d or host.endswith("." + d) for d in _LIVE_HOSTING_DOMAINS):
        if "portfolio" in sec_low:
            return ("PORTFOLIO", "pdf_section_classification", 0.80)
        return ("LIVE", "url_classification", 0.85)

    # Subdomain deployment heuristic (e.g. app.persondomain.com) vs root personal domain
    if ctx_low:
        host_pat = rf"(?<![a-z0-9.\-]){re.escape(host)}(?![a-z0-9.\-])"
        near_port = bool(re.search(
            rf"(?:portfolio|personal\s*site|personal\s*website|professional\s*profiles?)[\s\S]{{0,120}}{host_pat}",
            ctx_low,
            re.I,
        ))
        if near_port and not _is_subdomain_host(host):
            return ("PORTFOLIO", "pdf_section_classification", 0.86)
        near_live = bool(re.search(
            rf"(?:live\s*demo|live\s*app|deployed|deployment|live\s*url|live[\s\n]+demo)[\s\S]{{0,90}}{host_pat}",
            ctx_low,
            re.I,
        ))
        if near_live:
            return ("LIVE", "pdf_section_classification", 0.86)

    if "portfolio" in sec_low and not _is_subdomain_host(host):
        return ("PORTFOLIO", "pdf_section_classification", 0.85)

    if not _is_subdomain_host(host) and any(host.endswith(tld) for tld in _PORTFOLIO_TLDS):
        if is_valid_slot_shape("portfolio", clean):
            return ("PORTFOLIO", "url_classification", 0.78)

    if slot_norm == "other":
        return ("OTHER", "url_classification", 0.65)

    return ("UNASSIGNED", "url_classification", 0.0)


def make_link_record(
    url: str,
    *,
    link_id: str = "",
    link_type: str = "",
    project_association: str = "Profile",
    display_text: str = "",
    detection_source: str = "",
    classification_source: str = "",
    classification_confidence: float = 0.0,
    review_status: str = "needs_review",
    verification_status: str = "none",
    verification_detail: str = "",
    verification_error: str = "",
    conflict_note: str = "",
    user_confirmed: bool = False,
    keep: bool = True,
) -> Dict[str, Any]:
    """Construct a canonical link record dict shared across workflow steps."""
    orig = str(url or "").strip()
    clean = sanitize_url(orig) or orig
    norm = normalize_url(clean)
    canon_type = normalize_link_type(link_type)
    proj = str(project_association or "Profile").strip() or "Profile"
    lid = make_link_id(clean, existing_id=link_id)
    disp = str(display_text or "").strip() or format_contact_link_label(canon_type, clean) or clean
    return {
        "id": lid,
        "original_url": orig,
        "normalized_url": norm,
        "display_text": disp,
        "link_type": canon_type,
        "project_association": proj,
        "detection_source": str(detection_source or "profile_slot").strip(),
        "classification_source": str(classification_source or "url_classification").strip(),
        "classification_confidence": float(classification_confidence or 0.0),
        "review_status": str(review_status or "needs_review").strip(),
        "verification_status": str(verification_status or "none").strip(),
        "verification_detail": str(verification_detail or ""),
        "verification_error": str(verification_error or ""),
        "conflict_note": str(conflict_note or ""),
        "user_confirmed": bool(user_confirmed),
        "keep": bool(keep),
    }


def _merge_record_pair(base: Dict[str, Any], incoming: Dict[str, Any]) -> Dict[str, Any]:
    """Reconcile an existing canonical record with a newly observed record."""
    merged = copy.deepcopy(base)
    base_type = normalize_link_type(merged.get("link_type"))
    inc_type = normalize_link_type(incoming.get("link_type"))
    base_proj = str(merged.get("project_association") or "Profile").strip() or "Profile"
    inc_proj = str(incoming.get("project_association") or "Profile").strip() or "Profile"

    # Merge detection source provenance without duplicating tokens
    b_det = str(merged.get("detection_source") or "").strip()
    i_det = str(incoming.get("detection_source") or "").strip()
    if i_det and i_det not in b_det.split(", "):
        merged["detection_source"] = f"{b_det}, {i_det}" if b_det else i_det

    # Explicit incoming user confirmation supersedes prior state; otherwise
    # existing user-confirmed edits are authoritative against automated runs.
    if incoming.get("user_confirmed"):
        for k in (
            "original_url", "normalized_url", "display_text", "link_type",
            "project_association", "classification_source", "classification_confidence",
            "review_status", "user_confirmed", "keep",
        ):
            merged[k] = copy.deepcopy(incoming[k])
        merged["conflict_note"] = ""
        return merged

    if merged.get("user_confirmed"):
        return merged

    # Preserve existing valid classifications — never reset to UNASSIGNED
    if base_type == "UNASSIGNED" and inc_type != "UNASSIGNED":
        merged["link_type"] = inc_type
        merged["classification_source"] = incoming.get("classification_source") or merged.get("classification_source")
        merged["classification_confidence"] = float(incoming.get("classification_confidence") or 0.0)
        merged["conflict_note"] = ""
    elif base_type != "UNASSIGNED" and inc_type != "UNASSIGNED" and base_type != inc_type:
        b_conf = float(merged.get("classification_confidence") or 0.0)
        i_conf = float(incoming.get("classification_confidence") or 0.0)
        if i_conf > b_conf:
            kept, kept_src = inc_type, incoming.get("classification_source", "")
            other, other_src = base_type, merged.get("classification_source", "")
            merged["link_type"] = inc_type
            merged["classification_source"] = kept_src
            merged["classification_confidence"] = i_conf
        else:
            kept, kept_src = base_type, merged.get("classification_source", "")
            other, other_src = inc_type, incoming.get("classification_source", "")
        merged["conflict_note"] = (
            f"Classification conflict: kept {kept} ({kept_src}); "
            f"new evidence suggested {other} ({other_src})."
        )

    # Upgrade generic Profile project association when concrete project evidence arrives
    if base_proj == "Profile" and inc_proj != "Profile":
        merged["project_association"] = inc_proj
        if merged.get("link_type") in ("OTHER", "UNASSIGNED"):
            merged["link_type"] = "REPO" if is_valid_project_repo_url(merged.get("original_url", "")) else "LIVE"
            merged["classification_source"] = "project_association"

    if not merged.get("display_text") and incoming.get("display_text"):
        merged["display_text"] = incoming["display_text"]

    # Preserve non-default review/verification state
    if merged.get("review_status") == "needs_review" and incoming.get("review_status") in ("reviewed", "confirmed", "discarded"):
        merged["review_status"] = incoming["review_status"]
    if merged.get("verification_status") in ("", "none") and incoming.get("verification_status") not in ("", "none"):
        merged["verification_status"] = incoming["verification_status"]
        merged["verification_detail"] = incoming.get("verification_detail", "")
        merged["verification_error"] = incoming.get("verification_error", "")

    return merged


def reconcile_link_records(
    existing_records: Optional[List[Dict[str, Any]]],
    incoming_records: Optional[List[Dict[str, Any]]],
    *,
    preserve_unmatched_existing: bool = True,
) -> List[Dict[str, Any]]:
    """Reconcile existing and incoming link records by stable ID, then normalized URL."""
    result: List[Dict[str, Any]] = []
    id_idx: Dict[str, int] = {}
    norm_idx: Dict[str, int] = {}

    def _upsert(rec: Dict[str, Any]) -> None:
        if not isinstance(rec, dict) or not str(rec.get("original_url") or "").strip():
            return
        canon = make_link_record(
            rec.get("original_url", ""),
            link_id=rec.get("id", ""),
            link_type=rec.get("link_type", ""),
            project_association=rec.get("project_association", "Profile"),
            display_text=rec.get("display_text", ""),
            detection_source=rec.get("detection_source", ""),
            classification_source=rec.get("classification_source", ""),
            classification_confidence=rec.get("classification_confidence", 0.0),
            review_status=rec.get("review_status", "needs_review"),
            verification_status=rec.get("verification_status", "none"),
            verification_detail=rec.get("verification_detail", ""),
            verification_error=rec.get("verification_error", ""),
            conflict_note=rec.get("conflict_note", ""),
            user_confirmed=bool(rec.get("user_confirmed", False)),
            keep=bool(rec.get("keep", True)),
        )
        lid = canon["id"]
        norm = canon["normalized_url"]
        pos = id_idx.get(lid)
        if pos is None and norm:
            pos = norm_idx.get(norm)
        if pos is None:
            pos = len(result)
            result.append(canon)
            id_idx[lid] = pos
            if norm:
                norm_idx[norm] = pos
        else:
            merged = _merge_record_pair(result[pos], canon)
            result[pos] = merged
            id_idx[merged["id"]] = pos
            if merged.get("normalized_url"):
                norm_idx[merged["normalized_url"]] = pos

    for rec in (existing_records or []):
        _upsert(rec)
    existing_ids = set(id_idx.keys())
    existing_norms = set(norm_idx.keys())

    if preserve_unmatched_existing:
        for rec in (incoming_records or []):
            _upsert(rec)
        return result

    # Even when not preserving arbitrary unmatched existing records, always retain
    # user-confirmed or reviewed/confirmed records.
    for rec in (incoming_records or []):
        _upsert(rec)
    incoming_ids = {make_link_id(r.get("original_url", ""), existing_id=r.get("id", "")) for r in (incoming_records or []) if isinstance(r, dict)}
    incoming_norms = {normalize_url(r.get("original_url", "")) for r in (incoming_records or []) if isinstance(r, dict) and r.get("original_url")}
    filtered = []
    for rec in result:
        if (
            rec["id"] in incoming_ids
            or (rec["normalized_url"] and rec["normalized_url"] in incoming_norms)
            or rec.get("user_confirmed")
            or rec.get("review_status") in ("reviewed", "confirmed", "discarded")
            or (rec["id"] in existing_ids and rec.get("link_type") != "UNASSIGNED")
            or (rec["normalized_url"] in existing_norms and rec.get("link_type") != "UNASSIGNED")
        ):
            filtered.append(rec)
    return filtered


def build_link_records_from_profile(
    profile: Optional[Dict[str, Any]],
    *,
    text: str = "",
    classified_links: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Build and reconcile canonical link records from all slots and collections in profile."""
    p = profile if isinstance(profile, dict) else {}
    existing_records = [r for r in (p.get("link_records") or []) if isinstance(r, dict)]
    incoming: List[Dict[str, Any]] = []
    resume_text = text or str(p.get("resume_text") or "")

    # 1. Profile slots (linkedin, github, portfolio)
    for slot in ("linkedin", "github", "portfolio"):
        val = str(p.get(slot) or "").strip()
        if not val:
            continue
        l_type, c_src, conf = classify_url_category(
            val,
            context_text=resume_text,
            section_hint=slot,
            existing_slot=slot,
        )
        incoming.append(make_link_record(
            val,
            link_type=l_type,
            project_association="Profile",
            display_text=slot.capitalize(),
            detection_source="profile_slot",
            classification_source=c_src,
            classification_confidence=conf,
        ))

    # 2. Project links (repo_url, live_url, extra_live_urls)
    for prj in (p.get("projects") or []):
        if not isinstance(prj, dict):
            continue
        p_name = str(prj.get("name") or "Project").strip() or "Project"
        repo = str(prj.get("repo_url") or "").strip()
        if repo:
            l_type, c_src, conf = classify_url_category(
                repo, context_text=resume_text, project_name=p_name, existing_slot="repo"
            )
            incoming.append(make_link_record(
                repo,
                link_type=l_type,
                project_association=p_name,
                display_text=f"Repository for {p_name}",
                detection_source="project_entry",
                classification_source=c_src,
                classification_confidence=conf,
            ))
        live = str(prj.get("live_url") or "").strip()
        if live:
            l_type, c_src, conf = classify_url_category(
                live, context_text=resume_text, project_name=p_name, existing_slot="live"
            )
            incoming.append(make_link_record(
                live,
                link_type=l_type,
                project_association=p_name,
                display_text=f"Live URL for {p_name}",
                detection_source="project_entry",
                classification_source=c_src,
                classification_confidence=conf,
            ))
        for extra in (prj.get("extra_live_urls") or []):
            ex_s = str(extra or "").strip()
            if ex_s:
                l_type, c_src, conf = classify_url_category(
                    ex_s, context_text=resume_text, project_name=p_name, existing_slot="live"
                )
                incoming.append(make_link_record(
                    ex_s,
                    link_type=l_type,
                    project_association=p_name,
                    display_text=f"Extra live URL for {p_name}",
                    detection_source="project_entry",
                    classification_source=c_src,
                    classification_confidence=conf,
                ))

    # 3. Unattached repos from classified_links (if provided)
    if isinstance(classified_links, dict):
        for r_url in (classified_links.get("repos") or []):
            r_s = str(r_url or "").strip()
            if r_s:
                l_type, c_src, conf = classify_url_category(
                    r_s, context_text=resume_text, existing_slot="repo"
                )
                incoming.append(make_link_record(
                    r_s,
                    link_type=l_type,
                    project_association="Profile",
                    display_text="Repository",
                    detection_source="classified_links",
                    classification_source=c_src,
                    classification_confidence=conf,
                ))

    # 4. Other links (re-evaluate URL pattern so social/repo/portfolio aren't downgraded)
    for o_url in (p.get("other_links") or []):
        o_s = str(o_url or "").strip()
        if not o_s:
            continue
        l_type, c_src, conf = classify_url_category(
            o_s, context_text=resume_text, existing_slot="other"
        )
        incoming.append(make_link_record(
            o_s,
            link_type=l_type,
            project_association="Profile",
            display_text="Other link",
            detection_source="other_links",
            classification_source=c_src,
            classification_confidence=conf,
        ))

    # 5. Unreviewed links (preserve existing reason/type if present, else inspect URL)
    for unrev in (p.get("unreviewed_links") or []):
        if isinstance(unrev, dict):
            u = str(unrev.get("url") or "").strip()
            reason = str(unrev.get("reason") or "unassigned").strip()
            hint_type = normalize_link_type(unrev.get("link_type") or unrev.get("type"))
            hint_proj = str(unrev.get("project_association") or "Profile").strip() or "Profile"
        else:
            u = str(unrev or "").strip()
            reason = "unassigned"
            hint_type = "UNASSIGNED"
            hint_proj = "Profile"
        if not u:
            continue
        if hint_type != "UNASSIGNED":
            l_type, c_src, conf = hint_type, "pdf_section_classification", 0.85
        else:
            l_type, c_src, conf = classify_url_category(u, context_text=resume_text, project_name=hint_proj if hint_proj != "Profile" else "")
        incoming.append(make_link_record(
            u,
            link_type=l_type,
            project_association=hint_proj,
            display_text=reason,
            detection_source="unreviewed_queue",
            classification_source=c_src,
            classification_confidence=conf,
        ))

    return reconcile_link_records(existing_records, incoming)


def sync_profile_from_link_records(
    profile: Optional[Dict[str, Any]],
    records: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Write canonical link records back to profile slots and projects losslessly."""
    updated = copy.deepcopy(profile if isinstance(profile, dict) else {})
    norm_records = reconcile_link_records([], records)

    # Clear derived link fields before rebuilding from active records
    updated["linkedin"] = ""
    updated["github"] = ""
    updated["portfolio"] = ""
    for prj in (updated.get("projects") or []):
        if isinstance(prj, dict):
            prj["repo_url"] = ""
            prj["live_url"] = ""
            prj["extra_live_urls"] = []

    other_links: List[str] = []
    unreviewed_links: List[Dict[str, Any]] = []
    seen_other = set()
    seen_unrev = set()
    project_map = {
        str(p.get("name") or "").strip(): p
        for p in (updated.get("projects") or [])
        if isinstance(p, dict) and str(p.get("name") or "").strip()
    }

    for rec in norm_records:
        if rec.get("review_status") == "discarded" or not rec.get("keep", True):
            continue
        raw_url = str(rec.get("original_url") or "").strip()
        if not raw_url:
            continue
        clean = sanitize_url(raw_url) or raw_url
        l_type = normalize_link_type(rec.get("link_type"))
        proj = str(rec.get("project_association") or "Profile").strip() or "Profile"
        nu = normalize_url(clean)

        if l_type == "SOCIAL":
            if is_valid_slot_shape("linkedin", clean) and not updated["linkedin"]:
                updated["linkedin"] = clean
            elif is_valid_slot_shape("github", clean) and not updated["github"]:
                updated["github"] = clean
            else:
                if nu not in seen_other:
                    seen_other.add(nu)
                    other_links.append(clean)
        elif l_type == "PORTFOLIO":
            if is_valid_slot_shape("portfolio", clean) and not updated["portfolio"]:
                updated["portfolio"] = clean
            elif nu not in seen_other:
                seen_other.add(nu)
                other_links.append(clean)
        elif l_type in ("REPO", "LIVE"):
            target_p = project_map.get(proj)
            if target_p is not None and not is_github_profile_url(clean) and "linkedin.com/" not in clean.lower():
                if l_type == "REPO" and is_valid_project_repo_url(clean):
                    if not target_p.get("repo_url"):
                        target_p["repo_url"] = clean
                    elif nu not in seen_other and normalize_url(target_p["repo_url"]) != nu:
                        seen_other.add(nu)
                        other_links.append(clean)
                else:
                    if not target_p.get("live_url"):
                        target_p["live_url"] = clean
                    elif normalize_url(target_p["live_url"]) != nu:
                        extras = target_p.setdefault("extra_live_urls", [])
                        if all(normalize_url(e) != nu for e in extras):
                            extras.append(clean)
            elif rec.get("review_status") in ("reviewed", "confirmed") and l_type == "LIVE":
                if nu not in seen_other:
                    seen_other.add(nu)
                    other_links.append(clean)
            elif nu not in seen_unrev:
                seen_unrev.add(nu)
                unreviewed_links.append({
                    "url": clean,
                    "reason": rec.get("display_text") or ("Needs project assignment" if l_type == "REPO" else "unassigned"),
                    "link_type": l_type,
                    "project_association": proj,
                })
        elif l_type == "OTHER":
            if nu not in seen_other:
                seen_other.add(nu)
                other_links.append(clean)
        else:
            # UNASSIGNED — check if user explicitly assigned to a project
            target_p = project_map.get(proj)
            if target_p is not None and not is_github_profile_url(clean) and "linkedin.com/" not in clean.lower():
                if is_valid_project_repo_url(clean) and not target_p.get("repo_url"):
                    target_p["repo_url"] = clean
                elif not target_p.get("live_url"):
                    target_p["live_url"] = clean
                elif normalize_url(target_p["live_url"]) != nu:
                    extras = target_p.setdefault("extra_live_urls", [])
                    if all(normalize_url(e) != nu for e in extras):
                        extras.append(clean)
            elif nu not in seen_unrev:
                seen_unrev.add(nu)
                unreviewed_links.append({
                    "url": clean,
                    "reason": rec.get("display_text") or "unassigned",
                    "link_type": "UNASSIGNED",
                })

    updated["other_links"] = other_links
    updated["unreviewed_links"] = unreviewed_links
    updated["link_records"] = norm_records
    return updated


def format_location(location_val: Any) -> str:
    """Format a candidate location string or dict cleanly without hardcoded defaults."""
    if isinstance(location_val, dict):
        city = str(location_val.get("city") or "").strip()
        state = str(location_val.get("state") or "").strip()
        country = str(location_val.get("country") or "").strip()
        parts: List[str] = []
        if city:
            parts.append(city)
        if state and state.lower() != city.lower():
            parts.append(state)
        elif not state and country and country.lower() != city.lower():
            parts.append(country)
        return ", ".join(parts)
    if location_val is None:
        return ""
    loc_s = str(location_val).strip()
    if loc_s.lower() in ("not detected", "none", "n/a", "null"):
        return ""
    return loc_s


def check_contact_phone_warning(profile: Optional[Dict[str, Any]]) -> str:
    """Return UI warning message when the profile phone number is missing before PDF export."""
    contact = normalize_contact_info(profile)
    if not contact.get("phone"):
        return "Add a phone number to your profile before exporting your resume PDF."
    return ""


def sync_profile_links_from_records(
    profile: Optional[Dict[str, Any]],
    *,
    master_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Use active link_records (Links Review source of truth) to populate contact & project URLs.

    Preserves synthetic profiles that have neither `link_records` nor explicit `master_data`.
    """
    p = copy.deepcopy(profile if isinstance(profile, dict) else {})
    recs = p.get("link_records")
    if isinstance(recs, list) and recs:
        p = sync_profile_from_link_records(p, recs)

    if isinstance(master_data, dict):
        m_contact = master_data.get("contact") if isinstance(master_data.get("contact"), dict) else {}
        for slot in ("phone", "email", "linkedin", "github", "portfolio"):
            if not p.get(slot) and m_contact.get(slot):
                p[slot] = m_contact[slot]
        if not recs and isinstance(master_data.get("link_records"), list) and master_data["link_records"]:
            p["link_records"] = copy.deepcopy(master_data["link_records"])
            p = sync_profile_from_link_records(p, p["link_records"])
    return p


def _normalize_http_status_result(
    url: str,
    status_code: Optional[int],
    method: str,
    final_url: str = "",
    error: Optional[str] = None,
) -> Dict[str, Any]:
    alive = status_code is not None and (200 <= int(status_code) < 400)
    return {
        "url": url,
        "final_url": final_url or url,
        "status_code": status_code,
        "method": method,
        "alive": alive,
        "status": "accessible" if alive else "dead",
        "error": None if alive else (error or (f"HTTP {status_code}" if status_code is not None else "Unreachable")),
    }


def check_url_reachability_http(
    url: str,
    *,
    timeout: float = 5.0,
) -> Dict[str, Any]:
    """Verify a URL via HTTP HEAD (with GET fallback when HEAD is unsupported), 5s timeout."""
    clean = sanitize_url(url)
    if not clean:
        return _normalize_http_status_result(str(url or ""), None, "NONE", error="Invalid or empty URL")

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    try:
        resp = requests.head(clean, timeout=timeout, allow_redirects=True, headers=headers)
        code = int(getattr(resp, "status_code", 0) or 0) or None
        final_u = str(getattr(resp, "url", "") or clean)
        if code in (403, 405, 501):
            resp_get = requests.get(clean, timeout=timeout, allow_redirects=True, stream=True, headers=headers)
            try:
                g_code = int(getattr(resp_get, "status_code", 0) or 0) or None
                g_final = str(getattr(resp_get, "url", "") or clean)
                return _normalize_http_status_result(clean, g_code, "GET", final_url=g_final)
            finally:
                close_fn = getattr(resp_get, "close", None)
                if callable(close_fn):
                    close_fn()
        return _normalize_http_status_result(clean, code, "HEAD", final_url=final_u)
    except requests.exceptions.Timeout:
        return _normalize_http_status_result(clean, None, "HEAD", error="Request timed out")
    except requests.exceptions.ConnectionError:
        return _normalize_http_status_result(clean, None, "HEAD", error="Connection failed")
    except requests.exceptions.RequestException as exc:
        return _normalize_http_status_result(clean, None, "HEAD", error=str(exc) or "Request failed")
    except Exception as exc:
        return _normalize_http_status_result(clean, None, "HEAD", error=str(exc) or "Request failed")


def verify_project_links_http(
    projects: Sequence[Dict[str, Any]],
    *,
    timeout: float = 5.0,
    checker: Optional[Callable[..., Dict[str, Any]]] = None,
    contact_links: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Check every unique project repo/live URL via HTTP HEAD/GET (timeout=5s by default)."""
    check_fn = checker or (lambda u: check_url_reachability_http(u, timeout=timeout))
    refs: List[Tuple[str, str, str]] = []  # (project_name, kind, clean_url)
    unique_urls: List[str] = []
    seen_urls: Set[str] = set()

    for prj in (projects or []):
        if not isinstance(prj, dict):
            continue
        pname = str(prj.get("name") or "Project").strip()
        plinks = sanitize_project_links(prj, contact_links=contact_links)
        for kind, key in (("repo", "repo_url"), ("live", "live_url")):
            u = plinks.get(key) or ""
            if u:
                refs.append((pname, kind, u))
                if u not in seen_urls:
                    seen_urls.add(u)
                    unique_urls.append(u)

    if not unique_urls:
        return {
            "results_by_url": {},
            "dead_links": [],
            "alive_urls": set(),
            "dead_urls": set(),
        }

    results_by_url: Dict[str, Dict[str, Any]] = {}
    if len(unique_urls) == 1 or checker is not None:
        for u in unique_urls:
            try:
                res = check_fn(u)
            except Exception as exc:
                res = _normalize_http_status_result(u, None, "HEAD", error=str(exc))
            results_by_url[u] = res
    else:
        with ThreadPoolExecutor(max_workers=min(6, len(unique_urls))) as pool:
            fmap = {pool.submit(check_fn, u): u for u in unique_urls}
            for fut, u in fmap.items():
                try:
                    results_by_url[u] = fut.result()
                except Exception as exc:
                    results_by_url[u] = _normalize_http_status_result(u, None, "HEAD", error=str(exc))

    alive_urls: Set[str] = {u for u, r in results_by_url.items() if r.get("alive")}
    dead_urls: Set[str] = {u for u, r in results_by_url.items() if not r.get("alive")}
    dead_links: List[Dict[str, Any]] = []
    for pname, kind, u in refs:
        res = results_by_url.get(u, {})
        if not res.get("alive"):
            dead_links.append(
                {
                    "project": pname,
                    "kind": kind,
                    "url": u,
                    "status_code": res.get("status_code"),
                    "error": res.get("error") or "Unreachable",
                }
            )

    return {
        "results_by_url": results_by_url,
        "dead_links": dead_links,
        "alive_urls": alive_urls,
        "dead_urls": dead_urls,
    }


def detect_project_deployment_mismatches(profile: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Detect conflicts between profile resume_text deployment status and Links-page live URLs."""
    if not isinstance(profile, dict):
        return []
    rt = str(profile.get("resume_text") or "")
    projects = [p for p in (profile.get("projects") or []) if isinstance(p, dict) and str(p.get("name") or "").strip()]
    if not projects:
        return []

    records = [r for r in (profile.get("link_records") or []) if isinstance(r, dict)]
    live_recs_by_proj: Dict[str, List[str]] = {}
    for rec in records:
        if rec.get("review_status") == "discarded" or not rec.get("keep", True):
            continue
        if normalize_link_type(rec.get("link_type")) != "LIVE":
            continue
        proj_nm = str(rec.get("project_association") or "").strip().lower()
        clean_u = sanitize_url(str(rec.get("original_url") or ""))
        if proj_nm and clean_u:
            live_recs_by_proj.setdefault(proj_nm, [])
            if clean_u not in live_recs_by_proj[proj_nm]:
                live_recs_by_proj[proj_nm].append(clean_u)

    # Extract per-project raw blocks from resume_text
    rt_lines = rt.splitlines()
    blocks_by_name: Dict[str, str] = {}
    for idx_l, raw_ln in enumerate(rt_lines):
        ln_low = raw_ln.strip().lower()
        for prj in projects:
            pname = str(prj.get("name") or "").strip()
            stem = re.split(r"\s*[—–\-:]\s*", pname, maxsplit=1)[0].strip().lower()
            if len(stem) >= 4 and re.search(rf"(?:personal\s+project|project)\s*[-–—:]\s*{re.escape(stem)}\b", ln_low):
                seg = "\n".join(rt_lines[idx_l: min(len(rt_lines), idx_l + 14)])
                blocks_by_name.setdefault(pname.lower(), "")
                blocks_by_name[pname.lower()] += "\n" + seg

    mismatches: List[Dict[str, Any]] = []
    seen_projs: Set[str] = set()
    for prj in projects:
        pname = str(prj.get("name") or "").strip()
        p_low = pname.lower()
        if p_low in seen_projs:
            continue
        seen_projs.add(p_low)

        links_live = list(live_recs_by_proj.get(p_low, []))
        if not links_live and prj.get("live_url"):
            cu = sanitize_url(str(prj.get("live_url") or ""))
            if cu:
                links_live.append(cu)

        rt_seg = blocks_by_name.get(p_low, "")
        meta_blob = " ".join(
            [
                rt_seg,
                str(prj.get("stack") or ""),
                " ".join(str(t) for t in (prj.get("technologies") or [])),
                str(prj.get("status") or ""),
            ]
        )

        m_not_dep = re.search(r"\bnot\s+deployed\b", meta_blob, re.I)
        m_prev_dep = re.search(r"\bpreviously\s+deployed\b", meta_blob, re.I)
        m_claimed_live = re.search(
            r"\b(?:currently\s+deployed|live\s+demo|live\s+platform|deployed\s+project)\b",
            meta_blob,
            re.I,
        ) and not m_prev_dep and not m_not_dep

        claim_text = ""
        msg = ""
        if m_not_dep and links_live:
            claim_text = m_not_dep.group(0)
            msg = (
                f"Profile vs Links mismatch for {pname}: profile text states '{claim_text}', "
                f"while Links page lists live URL {', '.join(links_live)}."
            )
        elif m_prev_dep and links_live:
            claim_text = m_prev_dep.group(0)
            msg = (
                f"Profile vs Links mismatch for {pname}: profile text states '{claim_text}', "
                f"while Links page lists live URL {', '.join(links_live)}."
            )
        elif m_claimed_live and not links_live:
            claim_text = m_claimed_live.group(0)
            msg = (
                f"Profile vs Links mismatch for {pname}: profile text suggests '{claim_text}', "
                f"but no active live URL is confirmed on the Links page."
            )

        if msg:
            mismatches.append(
                {
                    "project": pname,
                    "resume_text_claim": claim_text,
                    "links_page_urls": links_live,
                    "message": msg,
                }
            )
    return mismatches

"""URL utility functions extracted from app.py."""
import re
import urllib.parse
from typing import Any, Dict, List, Optional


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
    return True


def is_url_grounded(url: str, verified_links: list | None = None, resume_text: str = "", slot: str | None = None) -> bool:
    """Check if an LLM-returned URL is grounded in verified links or resume text."""
    if not url or not isinstance(url, str):
        return False
    clean = sanitize_url(url)
    if not clean:
        return False
    if slot and not is_valid_slot_shape(slot, clean):
        return False
    norm_target = normalize_url(clean)
    if not norm_target:
        return False

    # Check (a): verified_links pool
    if verified_links:
        for vl in verified_links:
            if vl and normalize_url(vl) == norm_target:
                return True

    # Check (b): resume text
    if resume_text and isinstance(resume_text, str):
        unwrapped = unwrap_text_urls(resume_text)
        url_patterns = [
            r"(?:https?:\/\/)?(?:www\.)?linkedin\.com\/in\/[a-zA-Z0-9_\-\.\/]+",
            r"(?:https?:\/\/)?(?:www\.)?github\.com\/[a-zA-Z0-9_\-]+(?:\/[a-zA-Z0-9_\-\.]+)?",
            r"(?:https?:\/\/)?(?:www\.)?[a-zA-Z0-9_\-]+\.(?:github\.io|vercel\.app|netlify\.app|pages\.dev|web\.app|firebaseapp\.com|dev|me|tech|site|bio)(?:\/[^\s\)\],<]*)?",
            r"https?:\/\/[a-zA-Z0-9_\-\.]+\.[a-zA-Z]{2,}(?:\/[^\s\)\],<]*)?",
        ]
        for pat in url_patterns:
            for match in re.findall(pat, unwrapped, re.I):
                if normalize_url(match) == norm_target:
                    return True

        pattern = rf"(?i)(?<![a-zA-Z0-9_\-])(?:https?://)?(?:www\.)?{re.escape(norm_target)}(?:/(?![a-zA-Z0-9_\-\.])|(?![a-zA-Z0-9_\-\.]))"
        if re.search(pattern, unwrapped):
            return True

    return False


_CONTACT_LINK_DISPLAY_LABELS = {
    "github": "GitHub",
    "linkedin": "LinkedIn",
    "portfolio": "Portfolio",
}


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


def is_valid_http_url(url: str) -> bool:
    """Return True when url normalizes to a valid HTTP/HTTPS URL."""
    return sanitize_url(url) is not None


def is_github_profile_url(url: str) -> bool:
    """Return True only for candidate/owner GitHub profile URLs (github.com/<owner>)."""
    clean = sanitize_url(url)
    return bool(clean) and is_valid_slot_shape("github", clean)


def is_valid_project_repo_url(url: str) -> bool:
    """Validate project repository URLs while rejecting profile-only URLs."""
    clean = sanitize_url(url)
    if not clean:
        return False
    try:
        parsed = urllib.parse.urlparse(clean)
        domain = (parsed.hostname or "").lower()
        if domain.startswith("www."):
            domain = domain[4:]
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


def format_contact_link_label(slot: str, clean_url: str, *, max_len: int = 48) -> str:
    """Build an ATS-readable, compact label for a validated header link without overflowing."""
    fallback_lbl = _CONTACT_LINK_DISPLAY_LABELS.get((slot or "").lower(), "Link")
    if not clean_url:
        return ""
    stripped = re.sub(r'^https?://', '', clean_url, flags=re.I)
    if stripped.lower().startswith("www."):
        stripped = stripped[4:]
    stripped = stripped.rstrip("/")
    if not stripped or len(stripped) > max_len or "?" in stripped:
        return fallback_lbl
    return stripped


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



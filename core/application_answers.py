"""Application Answers Assistant: profile completeness, truthful Q&A drafting,
consistency checking against tailored resumes, optional Firecrawl form scraping,
and SQLite persistence linked to job & resume version.
"""

from __future__ import annotations

import copy
import hashlib
import html as html_lib
import json
import os
import re
import sqlite3
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import requests

from core.claims_validator import (
    DEFAULT_MASTER_PROFILE_PATH,
    build_skill_allowlist,
    extract_terms_from_section,
)
from core.experience_generator import (
    compute_experience_duration,
    load_master_profile_experience,
)

APPLICATION_PROFILE_FIELDS: List[Dict[str, str]] = [
    {
        "key": "notice_period",
        "label": "Notice Period",
        "placeholder": "e.g. Immediate / 15 days / 30 days",
        "help": "Your current contractual notice period (or 'Immediate').",
    },
    {
        "key": "earliest_joining_date",
        "label": "Earliest Joining Date",
        "placeholder": "e.g. Immediate or 2026-12-15",
        "help": "Earliest date you can join if selected.",
    },
    {
        "key": "current_salary",
        "label": "Current Salary (CTC)",
        "placeholder": "e.g. 3.0 LPA or ₹25,000/month",
        "help": "Your current compensation package (never guessed when empty).",
    },
    {
        "key": "expected_salary",
        "label": "Expected Salary (CTC)",
        "placeholder": "e.g. 4.5 LPA or Negotiable",
        "help": "Your expected compensation package.",
    },
    {
        "key": "preferred_work_mode",
        "label": "Preferred Work Mode",
        "placeholder": "e.g. Remote, Hybrid, Onsite, or Remote / Hybrid",
        "help": "Your preferred working mode.",
    },
    {
        "key": "preferred_work_mode_reason",
        "label": "Reason for Preferred Work Mode",
        "placeholder": "e.g. Productive in a small remote team and available for hybrid/onsite in Mumbai.",
        "help": "Brief truthful reason used when forms ask why you prefer that work mode.",
    },
]

APPLICATION_FIELD_KEYS: Tuple[str, ...] = tuple(f["key"] for f in APPLICATION_PROFILE_FIELDS)

STARTER_APPLICATION_QUESTIONS: List[str] = [
    "How many years of professional experience do you have?",
    "What is your notice period and earliest joining date?",
    "What is your current CTC / salary?",
    "What is your expected CTC / salary?",
    "What is your preferred work mode and why?",
    "Why are you a good fit for this role based on your PHP, MySQL, and full-stack experience?",
]

# Domain integrations and capabilities checked explicitly in addition to claims_validator tech patterns
_DOMAIN_INTEGRATION_PATTERNS: List[Tuple[str, str, re.Pattern[str]]] = [
    (
        "payment_gateway",
        "payment gateway",
        re.compile(
            r"\b(?:payment\s+gateways?|razorpay|stripe|paypal|payu|cashfree|instamojo|"
            r"ccavenue|phonepe\s+(?:gateway|pg)|braintree|checkout\s+payment|upi\s+gateway|"
            r"payment\s+integrations?)\b",
            re.I,
        ),
    ),
    (
        "phpunit_unit_test",
        "automated testing (PHPUnit / Jest / Cypress)",
        re.compile(r"\b(?:phpunit|jest|vitest|cypress|selenium|mocha|pytest|unit\s+tests?)\b", re.I),
    ),
    (
        "oauth_sso",
        "OAuth / SAML / SSO",
        re.compile(r"\b(?:oauth2?|saml|single\s+sign[- ]on|sso|keycloak|auth0)\b", re.I),
    ),
    (
        "websockets_realtime",
        "WebSockets / real-time messaging",
        re.compile(r"\b(?:websockets?|socket\.io|server[- ]sent\s+events|pusher|rabbitmq|kafka)\b", re.I),
    ),
    (
        "microservices_arch",
        "microservices / message queues",
        re.compile(r"\b(?:microservices?|grpc|message\s+queues?|celery|bullmq)\b", re.I),
    ),
    (
        "cloud_hosting_infra",
        "AWS / cloud infrastructure (AWS / Azure / GCP / Docker / Kubernetes)",
        re.compile(r"\b(?:aws|amazon\s+web\s+services|ec2|s3|lambda|azure|gcp|google\s+cloud|docker|kubernetes|k8s|terraform|jenkins)\b", re.I),
    ),
    (
        "erp_crm_platform",
        "ERP / CRM platforms (SAP / Salesforce / Odoo)",
        re.compile(r"\b(?:salesforce|sap\s+erp|odoo|hubspot\s+crm|zoho\s+crm)\b", re.I),
    ),
]

# Extra technologies detectable in questions/answers even when outside master allowlist
_EXTRA_QUESTION_TECH_SPECS: List[Tuple[str, str, re.Pattern[str]]] = [
    ("payment_gateway", "payment gateway (e.g. Razorpay / Stripe)", _DOMAIN_INTEGRATION_PATTERNS[0][2]),
    ("codeigniter", "CodeIgniter", re.compile(r"\b(?:codeigniter|code\s+igniter|ci3|ci4)\b", re.I)),
    ("laravel", "Laravel", re.compile(r"\blaravel\b", re.I)),
    ("symfony", "Symfony", re.compile(r"\bsymfony\b", re.I)),
    ("cakephp", "CakePHP", re.compile(r"\bcakephp\b", re.I)),
    ("yii", "Yii", re.compile(r"\byii2?\b", re.I)),
    ("wordpress", "WordPress", re.compile(r"\bwordpress\b", re.I)),
    ("shopify", "Shopify", re.compile(r"\bshopify\b", re.I)),
    ("magento", "Magento", re.compile(r"\bmagento\b", re.I)),
    ("ajax", "AJAX", re.compile(r"\bajax\b", re.I)),
    ("jquery", "jQuery", re.compile(r"\bjquery\b", re.I)),
    ("nextjs", "Next.js", re.compile(r"\bnext\.?js\b", re.I)),
    ("vuejs", "Vue.js", re.compile(r"\bvue\.?js\b|\bnuxt\b", re.I)),
    ("angular", "Angular", re.compile(r"\bangular(?:js)?\b", re.I)),
    ("typescript", "TypeScript", re.compile(r"\btypescript\b", re.I)),
    ("postgresql", "PostgreSQL", re.compile(r"\b(?:postgres(?:ql)?|psql)\b", re.I)),
    ("redis", "Redis", re.compile(r"\bredis\b", re.I)),
    ("graphql", "GraphQL", re.compile(r"\bgraphql\b", re.I)),
    ("docker", "Docker", re.compile(r"\bdocker\b", re.I)),
    ("kubernetes", "Kubernetes", re.compile(r"\b(?:kubernetes|k8s)\b", re.I)),
    ("aws", "AWS", re.compile(r"\b(?:aws|amazon\s+web\s+services)\b", re.I)),
    ("azure", "Azure", re.compile(r"\bazure\b", re.I)),
    ("gcp", "GCP", re.compile(r"\b(?:gcp|google\s+cloud)\b", re.I)),
    ("django", "Django", re.compile(r"\bdjango\b", re.I)),
    ("flask", "Flask", re.compile(r"\bflask\b", re.I)),
    ("fastapi", "FastAPI", re.compile(r"\bfastapi\b", re.I)),
    ("java", "Java / Spring Boot", re.compile(r"\b(?:java|spring\s+boot)\b", re.I)),
    ("dotnet", ".NET / C#", re.compile(r"(?:\basp\.net\b|\bdotnet\b|(?<!\w)\.net\b|\bc#)", re.I)),
]

_NEGATION_GUARD_RE = re.compile(
    r"\b(?:no|not\s+yet|none|zero|0\s+years?|do\s+not\s+have|don't\s+have|"
    r"have\s+not|haven't|never\s+(?:built|worked|integrated|used)|lack|"
    r"without\s+production|no\s+production|currently\s+learning)\b",
    re.I,
)

_NUM_YEARS_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", re.I)


def _today_iso() -> str:
    return datetime.utcnow().isoformat()


def _load_master_json(master_path: Optional[str] = None) -> Dict[str, Any]:
    target = master_path or DEFAULT_MASTER_PROFILE_PATH
    if not target or not os.path.exists(target):
        return {}
    try:
        with open(target, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def normalize_application_profile(profile: Optional[Dict[str, Any]]) -> Dict[str, str]:
    """Extract a clean normalized dict of application profile fields without guessing blanks."""
    p = profile if isinstance(profile, dict) else {}
    details = p.get("application_details") if isinstance(p.get("application_details"), dict) else {}
    out: Dict[str, str] = {}
    for key in APPLICATION_FIELD_KEYS:
        val = details.get(key)
        if val is None or str(val).strip() == "":
            val = p.get(key, "")
        out[key] = re.sub(r"\s+", " ", str(val or "").strip())
    return out


def apply_application_profile_updates(
    profile: Optional[Dict[str, Any]],
    updates: Dict[str, Any],
) -> Dict[str, Any]:
    """Return a copy of `profile` with normalized `application_details` updates applied."""
    out = copy.deepcopy(profile) if isinstance(profile, dict) else {}
    cur = normalize_application_profile(out)
    for key in APPLICATION_FIELD_KEYS:
        if key in updates:
            cur[key] = re.sub(r"\s+", " ", str(updates.get(key) or "").strip())
    out["application_details"] = cur
    for key, val in cur.items():
        out[key] = val
    return out


def merge_application_profile_defaults(
    profile: Optional[Dict[str, Any]],
    master_data: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Ensure `application_details` structure exists without overwriting user-cleared values."""
    out = copy.deepcopy(profile) if isinstance(profile, dict) else {}
    master = master_data if isinstance(master_data, dict) else _load_master_json()
    m_app = master.get("application_details") if isinstance(master.get("application_details"), dict) else {}
    cur = out.get("application_details") if isinstance(out.get("application_details"), dict) else {}
    merged_app: Dict[str, str] = {}
    for key in APPLICATION_FIELD_KEYS:
        if key in cur:
            merged_app[key] = re.sub(r"\s+", " ", str(cur.get(key) or "").strip())
        elif key in out:
            merged_app[key] = re.sub(r"\s+", " ", str(out.get(key) or "").strip())
        else:
            merged_app[key] = re.sub(r"\s+", " ", str(m_app.get(key) or "").strip())
    out["application_details"] = merged_app
    for key, val in merged_app.items():
        if key not in out:
            out[key] = val
    return out


def find_missing_application_fields(profile: Optional[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Return specs for every empty application profile field so the UI prompts completion."""
    norm = normalize_application_profile(profile)
    return [copy.deepcopy(spec) for spec in APPLICATION_PROFILE_FIELDS if not norm.get(spec["key"])]


def _format_approx_experience_label(total_months: int) -> str:
    if total_months <= 0:
        return "0 years"
    if total_months < 12:
        return f"about {total_months} months"
    if 12 <= total_months <= 16:
        return "about 1 year"
    yrs = round(total_months / 12.0, 1)
    return f"about {int(yrs) if yrs.is_integer() else yrs} years"


def build_grounded_applicant_context(
    profile: Optional[Dict[str, Any]],
    *,
    tailored_canonical: Optional[Dict[str, Any]] = None,
    master_path: Optional[str] = None,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Assemble strictly verified applicant facts from master profile, application fields, and linked resume."""
    p = profile if isinstance(profile, dict) else {}
    master = _load_master_json(master_path)
    app_fields = normalize_application_profile(p)

    # Skills grounded through claims_validator allowlist (master + rated profile skills)
    allowlist = build_skill_allowlist(p, master_path=master_path)
    levels_map = allowlist.get("key_to_level") or allowlist.get("levels") or {}
    disp_map = allowlist.get("key_to_display") or {}
    pro_skills = [
        disp_map[k]
        for k, lvl in levels_map.items()
        if lvl in ("professional", "advanced", "intermediate") and k in disp_map
    ]
    learning_skills = [
        disp_map[k]
        for k, lvl in levels_map.items()
        if lvl == "learning" and k in disp_map
    ]
    unrated_skills = [
        disp_map[k]
        for k, lvl in levels_map.items()
        if lvl == "unrated" and k in disp_map
    ]

    # Confidential client blocklist
    conf_clients: Set[str] = set()
    for src in (master.get("confidential_clients") or [], p.get("confidential_clients") or []):
        for c in src:
            cs = str(c or "").strip()
            if cs:
                conf_clients.add(cs)

    # Experience + exact duration consistent with resume
    master_exp_data = load_master_profile_experience(master_path)
    exps = (
        master_exp_data.get("experience")
        or (tailored_canonical.get("experience") if isinstance(tailored_canonical, dict) else None)
        or (p.get("experience") if isinstance(p.get("experience"), list) else [])
    )
    primary_exp = copy.deepcopy(exps[0]) if exps and isinstance(exps[0], dict) else {}
    dur_info = compute_experience_duration(primary_exp, reference_date=reference_date)
    total_months = int(dur_info.get("total_months") or 0)
    if total_months <= 0 and p.get("experience_years"):
        try:
            total_months = max(0, int(round(float(p["experience_years"]) * 12)))
        except (TypeError, ValueError):
            total_months = 0

    approx_years = _format_approx_experience_label(total_months)
    resps = primary_exp.get("responsibilities") if isinstance(primary_exp.get("responsibilities"), list) else []
    verified_bullets: List[str] = []
    for r in resps:
        txt = str(r.get("bullet") or r.get("text") or "").strip() if isinstance(r, dict) else str(r or "").strip()
        if txt and not any(c.lower() in txt.lower() for c in conf_clients):
            verified_bullets.append(txt)
    if not verified_bullets:
        for b in (primary_exp.get("bullets") or []):
            bs = str(b or "").strip()
            if bs and not any(c.lower() in bs.lower() for c in conf_clients):
                verified_bullets.append(bs)

    # Non-confidential verified projects
    raw_projects = (
        (tailored_canonical.get("projects") if isinstance(tailored_canonical, dict) else None)
        or (p.get("projects") if isinstance(p.get("projects"), list) else [])
    )
    verified_projects: List[Dict[str, Any]] = []
    for prj in raw_projects:
        if not isinstance(prj, dict):
            continue
        pname = str(prj.get("name") or "").strip()
        pblob = f"{pname} {prj.get('stack', '')} {' '.join(str(x) for x in (prj.get('bullets') or []))}".lower()
        if any(c.lower() in pblob for c in conf_clients):
            continue
        verified_projects.append({
            "name": pname,
            "stack": str(prj.get("stack") or "").strip(),
            "repo_url": str(prj.get("repo_url") or "").strip(),
            "live_url": str(prj.get("live_url") or "").strip(),
            "bullets": [str(x).strip() for x in (prj.get("bullets") or []) if str(x).strip()],
        })

    # Combine verified corpus to check domain integration existence (e.g. payment gateway)
    evidence_corpus_parts: List[str] = []
    evidence_corpus_parts.extend(pro_skills + learning_skills + unrated_skills)
    evidence_corpus_parts.extend(verified_bullets)
    for vp in verified_projects:
        evidence_corpus_parts.append(vp["name"])
        evidence_corpus_parts.append(vp["stack"])
        evidence_corpus_parts.extend(vp["bullets"])
    evidence_corpus = "\n".join(evidence_corpus_parts)

    verified_domains: Dict[str, bool] = {}
    for dom_key, _dom_label, dom_rx in _DOMAIN_INTEGRATION_PATTERNS:
        verified_domains[dom_key] = bool(dom_rx.search(evidence_corpus))

    loc = p.get("location") if isinstance(p.get("location"), dict) else (master.get("contact", {}).get("location") if isinstance(master.get("contact"), dict) else {})
    if not isinstance(loc, dict):
        loc = {}

    return {
        "name": str(p.get("name") or master.get("contact", {}).get("name") or "Prathamesh Jadhav").strip(),
        "email": str(p.get("email") or master.get("contact", {}).get("email") or "").strip(),
        "phone": str(p.get("phone") or master.get("contact", {}).get("phone") or "").strip(),
        "location": {
            "city": str(loc.get("city") or "").strip(),
            "state": str(loc.get("state") or "").strip(),
            "country": str(loc.get("country") or "").strip(),
            "preferred_regions": str(loc.get("preferred_regions") or "").strip(),
        },
        "application_details": app_fields,
        "allowlist": allowlist,
        "pro_skills": pro_skills,
        "learning_skills": learning_skills,
        "unrated_skills": unrated_skills,
        "experience": {
            "company": str(primary_exp.get("company") or "Traction Shastra").strip(),
            "role": str(primary_exp.get("role") or "Web Developer").strip(),
            "span_text": dur_info.get("span_text") or "Nov 2025 - Present",
            "phase_text": dur_info.get("phase_text") or "Internship Nov 2025 - Jan 2026, Full-time Feb 2026 - Present",
            "duration_text": dur_info.get("duration_text") or "",
            "total_months": total_months,
            "approx_years": approx_years,
            "work_mode": str(primary_exp.get("work_mode") or "").strip(),
            "responsibilities": verified_bullets,
        },
        "projects": verified_projects,
        "confidential_clients": sorted(conf_clients),
        "verified_domains": verified_domains,
        "resume_summary": str((tailored_canonical or {}).get("summary") or "").strip(),
        "resume_role_title": str((tailored_canonical or {}).get("role_title") or p.get("base_role") or "").strip(),
    }


def _strip_question_prefix(line: str) -> str:
    s = re.sub(r"^\s*(?:Q?\d+[\.\):\-]\s+|[-*•]\s+)", "", line).strip()
    return re.sub(r"\s+", " ", s).strip()


def parse_pasted_questions(raw_text: str) -> List[str]:
    """Parse pasted application form questions into a deduplicated ordered list."""
    text = str(raw_text or "").replace("\r\n", "\n").strip()
    if not text:
        return []

    questions: List[str] = []
    seen: Set[str] = set()

    def _add(item: str) -> None:
        cleaned = _strip_question_prefix(item)
        if not cleaned or len(cleaned) < 4:
            return
        # Drop pure decorative separators
        if re.fullmatch(r"[-_=*~.]+", cleaned):
            return
        key = cleaned.lower()
        if key not in seen:
            seen.add(key)
            questions.append(cleaned)

    for raw_line in text.split("\n"):
        ln = raw_line.strip()
        if not ln:
            continue
        # Split multiple inline questions ending with '?' on the same line if clearly separated
        if ln.count("?") >= 2 and not re.search(r"https?://", ln):
            parts = [p.strip() for p in re.split(r"(?<=\?)\s+", ln) if p.strip()]
            for pt in parts:
                _add(pt)
        else:
            _add(ln)
    return questions


class _FormPromptHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser extracting form labels, legends, and placeholders."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.prompts: List[str] = []
        self._capture_tag: Optional[str] = None
        self._buf: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "").strip() for k, v in attrs}
        if t in ("label", "legend"):
            self._capture_tag = t
            self._buf = []
        elif t in ("input", "textarea", "select"):
            itype = attr_map.get("type", "").lower()
            if itype in ("hidden", "submit", "button", "reset", "checkbox", "radio", "file"):
                return
            for cand_key in ("aria-label", "placeholder", "title"):
                val = attr_map.get(cand_key, "").strip()
                if val and len(val) >= 5:
                    self.prompts.append(val)
                    break

    def handle_endtag(self, tag: str) -> None:
        if self._capture_tag and tag.lower() == self._capture_tag:
            text = re.sub(r"\s+", " ", "".join(self._buf)).strip(" *:\n\t")
            if text and len(text) >= 5:
                self.prompts.append(text)
            self._capture_tag = None
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._capture_tag:
            self._buf.append(data)


_BOILERPLATE_FORM_LABELS = frozenset({
    "full name", "name", "email", "email address", "phone", "phone number",
    "submit", "apply", "apply now", "resume", "upload resume", "cv",
    "first name", "last name", "password", "search", "sign in", "log in",
})

_FORM_PROMPT_HINT_RE = re.compile(
    r"\b(?:notice\s+period|joining\s+date|earliest\s+(?:join|start)|"
    r"current\s+(?:salary|ctc|compensation)|expected\s+(?:salary|ctc|compensation)|"
    r"salary\s+expectation|work\s+mode|remote|hybrid|onsite|"
    r"years?\s+of\s+experience|experience\s+(?:in|with)|relocat\w+|"
    r"payment\s+gateway|describe|explain|why\s+(?:are|do|should)|"
    r"tell\s+us|have\s+you|are\s+you|what\s+is\s+your)\b",
    re.I,
)


def extract_questions_from_scraped_text(markdown_text: str = "", html_text: str = "") -> List[str]:
    """Extract likely application form questions from Firecrawl Markdown and HTML."""
    candidates: List[str] = []

    if html_text:
        parser = _FormPromptHTMLParser()
        try:
            parser.feed(html_text)
            parser.close()
        except Exception:
            pass
        for pr in parser.prompts:
            low = pr.lower().strip(" *:")
            if low in _BOILERPLATE_FORM_LABELS:
                continue
            if pr.endswith("?") or _FORM_PROMPT_HINT_RE.search(pr) or len(pr.split()) >= 3:
                candidates.append(pr)

    if markdown_text:
        for raw_ln in str(markdown_text).replace("\r\n", "\n").split("\n"):
            ln = _strip_question_prefix(re.sub(r"[#*_`>\[\]]+", " ", raw_ln).strip())
            if not ln or len(ln) < 6 or len(ln) > 260:
                continue
            low = ln.lower().strip(" *:")
            if low in _BOILERPLATE_FORM_LABELS:
                continue
            if ln.endswith("?") or _FORM_PROMPT_HINT_RE.search(ln):
                candidates.append(ln)

    dedup: List[str] = []
    seen: Set[str] = set()
    for item in candidates:
        norm = re.sub(r"\s+", " ", item).strip()
        key = norm.lower().rstrip("?:* ")
        if key and key not in seen:
            seen.add(key)
            dedup.append(norm)
    return dedup


def fetch_url_with_firecrawl(
    url: str,
    api_key: str,
    *,
    timeout: float = 15.0,
) -> Dict[str, Any]:
    """Optionally scrape a JD and application form from `url` via Firecrawl v1 API."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return {"ok": False, "error": "URL is required.", "jd_text": "", "questions": [], "title": ""}
    if not str(api_key or "").strip():
        return {"ok": False, "error": "FIRECRAWL_API_KEY is not configured.", "jd_text": "", "questions": [], "title": ""}

    # Reuse JobScout's SSRF protection before passing URL externally
    from fetch import _assert_safe_public_url
    safe_url = _assert_safe_public_url(clean_url)

    try:
        resp = requests.post(
            "https://api.firecrawl.dev/v1/scrape",
            headers={
                "Authorization": f"Bearer {str(api_key).strip()}",
                "Content-Type": "application/json",
            },
            json={
                "url": safe_url,
                "formats": ["markdown", "html"],
                "onlyMainContent": False,
            },
            timeout=timeout,
        )
        if getattr(resp, "status_code", 500) >= 400:
            return {
                "ok": False,
                "error": f"Firecrawl request failed (HTTP {resp.status_code}).",
                "jd_text": "",
                "questions": [],
                "title": "",
            }
        payload = resp.json() if hasattr(resp, "json") else {}
    except requests.RequestException as exc:
        return {
            "ok": False,
            "error": f"Firecrawl network error: {exc}",
            "jd_text": "",
            "questions": [],
            "title": "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": f"Firecrawl error: {exc}",
            "jd_text": "",
            "questions": [],
            "title": "",
        }

    data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else (payload if isinstance(payload, dict) else {})
    markdown_text = str(data.get("markdown") or "").strip()
    html_text = str(data.get("html") or data.get("rawHtml") or "").strip()
    meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    title = str(meta.get("title") or meta.get("ogTitle") or "").strip()

    questions = extract_questions_from_scraped_text(markdown_text, html_text)
    jd_clean = re.sub(r"!\[[^\]]*\]\([^\)]*\)", "", markdown_text)
    jd_clean = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", jd_clean)
    jd_clean = re.sub(r"\n{3,}", "\n\n", jd_clean).strip()[:8000]

    return {
        "ok": bool(jd_clean or questions),
        "error": "" if (jd_clean or questions) else "Firecrawl returned empty content for this URL.",
        "title": title[:300],
        "jd_text": jd_clean,
        "form_text": "\n".join(questions),
        "questions": questions,
        "raw_markdown": markdown_text,
        "source_url": safe_url,
    }


def _find_question_tech_analysis(
    question: str,
    context: Dict[str, Any],
) -> Dict[str, List[Tuple[str, str]]]:
    """Identify technologies/integrations mentioned in a question as verified, learning, or absent."""
    q = str(question or "")
    allowlist = context.get("allowlist") or {}
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    levels_map: Dict[str, str] = dict(allowlist.get("key_to_level") or allowlist.get("levels") or {})
    disp_map: Dict[str, str] = dict(allowlist.get("key_to_display") or {})
    verified_domains: Dict[str, bool] = context.get("verified_domains") or {}

    verified_hits: List[Tuple[str, str]] = []
    learning_hits: List[Tuple[str, str]] = []
    absent_hits: List[Tuple[str, str]] = []
    seen_keys: Set[str] = set()

    # 1. Domain / integration checks first (e.g. payment_gateway, phpunit_unit_test)
    for key, label, rx in _DOMAIN_INTEGRATION_PATTERNS:
        if rx.search(q):
            seen_keys.add(key)
            if verified_domains.get(key):
                verified_hits.append((key, label))
            else:
                absent_hits.append((key, label))

    # 2. Specific technologies from question
    for key, label, rx in _EXTRA_QUESTION_TECH_SPECS:
        if key in seen_keys or not rx.search(q):
            continue
        seen_keys.add(key)
        if key in allowed_keys:
            lvl = levels_map.get(key, "unrated")
            disp = disp_map.get(key, label)
            if lvl == "learning":
                learning_hits.append((key, disp))
            else:
                verified_hits.append((key, disp))
        else:
            absent_hits.append((key, label))

    # 3. Also inspect claims_validator extract_terms_from_section for any allowlisted/unallowlisted skills
    for term_hit in extract_terms_from_section(q, allowlist):
        norm_k = str(term_hit.get("key") or "").strip() if isinstance(term_hit, dict) else str(term_hit or "").strip()
        if not norm_k or norm_k in seen_keys:
            continue
        seen_keys.add(norm_k)
        lvl = levels_map.get(norm_k, "unrated")
        disp = (
            disp_map.get(norm_k)
            or (str(term_hit.get("canonical") or "") if isinstance(term_hit, dict) else "")
            or norm_k
        )
        if norm_k in allowed_keys:
            if lvl == "learning":
                learning_hits.append((norm_k, disp))
            else:
                verified_hits.append((norm_k, disp))
        else:
            absent_hits.append((norm_k, disp))

    return {
        "verified": verified_hits,
        "learning": learning_hits,
        "absent": absent_hits,
    }


def _nearest_verified_bridge(absent_keys: Sequence[str], context: Dict[str, Any]) -> str:
    """Return a concise, strictly verified bridge statement matching what the profile supports."""
    pro = context.get("pro_skills") or []
    learn = context.get("learning_skills") or []
    exp = context.get("experience") or {}
    span = exp.get("span_text") or "Nov 2025 - Present"
    approx = exp.get("approx_years") or "about 1 year"

    ak = set(absent_keys)
    has_php = any(s.lower() == "php" for s in pro)
    has_mysql = any(s.lower() == "mysql" for s in pro)
    has_laravel = any(s.lower() == "laravel" for s in learn)
    has_react = any(s.lower() == "react" for s in pro)

    if "payment_gateway" in ak:
        return (
            f"In my current Web Developer role ({span}), I have implemented PHP backend logic, "
            "third-party REST API integrations, and MySQL database workflows, and I can follow "
            "payment gateway documentation and validation flows carefully with senior review."
        )
    if ak & {"codeigniter", "symfony", "cakephp", "yii"}:
        parts = []
        if has_php and has_mysql:
            parts.append(f"strong core PHP and MySQL experience ({approx}, {span})")
        elif has_php:
            parts.append(f"core PHP experience ({approx}, {span})")
        if has_laravel:
            parts.append("currently learning MVC frameworks (Laravel)")
        if parts:
            joined = "; ".join(parts)
            return joined[0].upper() + joined[1:] + "."
        return f"Strong PHP/MySQL fundamentals ({span})."
    if ak & {"nextjs", "vuejs", "angular", "typescript"} and has_react:
        return "Strong JavaScript, React, HTML, and CSS fundamentals with responsive UI delivery."
    if "phpunit_unit_test" in ak:
        return (
            f"In my current role ({span}), I perform manual testing, cross-browser/device testing, "
            "debugging, and production issue resolution."
        )
    if has_php and has_mysql:
        return (
            f"I have {approx} of web development experience ({span}) building end-to-end features "
            "with PHP, MySQL, JavaScript, HTML, and CSS."
        )
    top = ", ".join(pro[:5]) or "web development fundamentals"
    return f"I have {approx} of experience ({span}) focused on {top}."


def _build_deterministic_answer(
    question: str,
    context: Dict[str, Any],
    *,
    job: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Draft a strictly grounded, deterministic answer or `NEEDS INPUT:` placeholder."""
    q = str(question or "").strip()
    ql = q.lower()
    app_f = context.get("application_details") or {}
    exp = context.get("experience") or {}
    loc = context.get("location") or {}
    projects = context.get("projects") or []
    pro_skills = context.get("pro_skills") or []
    learn_skills = context.get("learning_skills") or []

    # 1. Explicit structured compensation / availability / work-mode slots
    asks_cur_sal = bool(re.search(r"\bcurrent\b.*\b(?:salary|ctc|pay|package|compensation|stipend|in[- ]hand)\b|\b(?:salary|ctc)\b.*\bcurrent\b", ql))
    asks_exp_sal = bool(re.search(r"\bexpected?\b.*\b(?:salary|ctc|pay|package|compensation)\b|\bsalary\s+expectations?\b", ql))
    asks_generic_sal = bool(re.search(r"\b(?:salary|ctc|compensation|package)\b", ql)) and not asks_cur_sal and not asks_exp_sal

    asks_notice = bool(re.search(r"\bnotice\s+period\b|\bserving\s+notice\b", ql))
    asks_joining = bool(re.search(r"\b(?:earliest|available|when\s+can\s+you)\s+(?:to\s+)?(?:join|start)\b|\bjoining\s+date\b|\bavailability\b", ql))
    asks_work_mode = bool(re.search(r"\b(?:work\s+mode|remote|hybrid|on[- ]?site|work\s+arrangement)\b", ql))
    asks_reason = bool(re.search(r"\b(?:why|reason|explain)\b", ql))

    if asks_cur_sal or (asks_exp_sal and "current" in ql):
        missing = []
        parts = []
        if not app_f.get("current_salary"):
            missing.append("current_salary")
        else:
            parts.append(f"Current CTC / salary: {app_f['current_salary']}.")
        if asks_exp_sal:
            if not app_f.get("expected_salary"):
                missing.append("expected_salary")
            else:
                parts.append(f"Expected CTC / salary: {app_f['expected_salary']}.")
        if missing:
            label_txt = " and ".join("Current salary (CTC)" if m == "current_salary" else "Expected salary (CTC)" for m in missing)
            prefix = (" ".join(parts) + " ") if parts else ""
            return {
                "answer": f"{prefix}NEEDS INPUT: {label_txt} is missing in your profile.",
                "status": "needs_input",
                "missing_fields": missing,
                "honest_gap": False,
                "source_facts": ["application_details"],
            }
        return {
            "answer": " ".join(parts),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["application_details"],
        }

    if asks_exp_sal or asks_generic_sal:
        if not app_f.get("expected_salary"):
            return {
                "answer": "NEEDS INPUT: Expected salary (CTC) is missing in your profile.",
                "status": "needs_input",
                "missing_fields": ["expected_salary"],
                "honest_gap": False,
                "source_facts": [],
            }
        return {
            "answer": f"Expected salary (CTC): {app_f['expected_salary']}.",
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["application_details.expected_salary"],
        }

    if asks_notice or asks_joining:
        missing = []
        parts = []
        if asks_notice:
            if app_f.get("notice_period"):
                parts.append(f"Notice period: {app_f['notice_period']}.")
            else:
                missing.append("notice_period")
        if asks_joining:
            if app_f.get("earliest_joining_date"):
                parts.append(f"Earliest joining date: {app_f['earliest_joining_date']}.")
            elif not asks_notice and app_f.get("notice_period", "").lower().startswith("immediate"):
                parts.append(f"Earliest joining / availability: {app_f['notice_period']}.")
            else:
                missing.append("earliest_joining_date")
        if missing:
            lbls = " and ".join(
                "Notice period" if m == "notice_period" else "Earliest joining date"
                for m in missing
            )
            prefix = (" ".join(parts) + " ") if parts else ""
            return {
                "answer": f"{prefix}NEEDS INPUT: {lbls} is missing in your profile.",
                "status": "needs_input",
                "missing_fields": missing,
                "honest_gap": False,
                "source_facts": ["application_details"] if parts else [],
            }
        return {
            "answer": " ".join(parts),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["application_details.notice_period", "application_details.earliest_joining_date"],
        }

    if asks_work_mode and re.search(r"\b(?:prefer|preferred|preference|comfortable|work\s+mode|arrangement|why)\b", ql):
        missing = []
        parts = []
        if app_f.get("preferred_work_mode"):
            parts.append(f"Preferred work mode: {app_f['preferred_work_mode']}.")
        else:
            missing.append("preferred_work_mode")
        if asks_reason or not missing:
            if asks_reason and not app_f.get("preferred_work_mode_reason"):
                missing.append("preferred_work_mode_reason")
            elif app_f.get("preferred_work_mode_reason"):
                parts.append(app_f["preferred_work_mode_reason"].rstrip(".") + ".")
        if missing:
            lbls = " and ".join(
                "Preferred work mode" if m == "preferred_work_mode" else "Reason for preferred work mode"
                for m in missing
            )
            prefix = (" ".join(parts) + " ") if parts else ""
            return {
                "answer": f"{prefix}NEEDS INPUT: {lbls} is missing in your profile.",
                "status": "needs_input",
                "missing_fields": missing,
                "honest_gap": False,
                "source_facts": ["application_details"] if parts else [],
            }
        return {
            "answer": " ".join(parts),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["application_details.preferred_work_mode", "application_details.preferred_work_mode_reason"],
        }

    # 2. Unanswerable logistics without profile data (never guess)
    if re.search(r"\b(?:visa|sponsorship|passport|work\s+authorization|citizenship|bond|service\s+agreement|night\s+shift|rotational\s+shift|reference)\b", ql):
        return {
            "answer": "NEEDS INPUT: Work authorization / shift / bond details for this question are not stored in your profile.",
            "status": "needs_input",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": [],
        }

    if re.search(r"\brelocat\w*\b", ql):
        base_city = loc.get("city") or ""
        pref_reg = loc.get("preferred_regions") or base_city
        # Only confirm if asking about Mumbai/remote already inside preferred_regions
        if base_city and base_city.lower() in ql:
            return {
                "answer": f"Yes, I am currently based in {base_city}, {loc.get('state', 'Maharashtra')} ({pref_reg}).",
                "status": "draft",
                "missing_fields": [],
                "honest_gap": False,
                "source_facts": ["location"],
            }
        return {
            "answer": f"NEEDS INPUT: Willingness to relocate is not confirmed in your profile (current location: {base_city or 'not set'}; preferred regions: {pref_reg or 'not set'}).",
            "status": "needs_input",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["location"],
        }

    # 3. Technology / Integration verification check BEFORE generating experience or capability claims
    tech_analysis = _find_question_tech_analysis(q, context)
    absent_techs = tech_analysis["absent"]
    learning_techs = tech_analysis["learning"]
    verified_techs = tech_analysis["verified"]

    asks_years = bool(re.search(r"\b(?:how\s+many\s+years?|years?\s+of|total\s+experience|tenure|duration)\b", ql))

    if absent_techs:
        absent_keys = [k for k, _ in absent_techs]
        absent_labels = ", ".join(dict.fromkeys(lbl for _, lbl in absent_techs))
        bridge = _nearest_verified_bridge(absent_keys, context)
        if "payment_gateway" in absent_keys:
            ans = f"No, I have not integrated a {absent_labels} yet. {bridge}"
        elif asks_years:
            ans = (
                f"0 years (no production {absent_labels} experience yet). "
                f"Overall I have {exp.get('approx_years', 'about 1 year')} of web development experience "
                f"({exp.get('span_text', 'Nov 2025 - Present')}); {bridge[0].lower() + bridge[1:] if bridge else ''}"
            ).strip()
        else:
            ans = f"No production {absent_labels} experience yet; {bridge[0].lower() + bridge[1:] if bridge else ''}".strip()
        return {
            "answer": ans,
            "status": "draft",
            "missing_fields": [],
            "honest_gap": True,
            "absent_terms": [lbl for _, lbl in absent_techs],
            "source_facts": ["allowlist", "experience.responsibilities"],
        }

    # 4. Years of experience question (aligned identically with resume tenure)
    if asks_years:
        span = exp.get("span_text") or "Nov 2025 - Present"
        phases = exp.get("phase_text") or "Internship Nov 2025 - Jan 2026, Full-time Feb 2026 - Present"
        dur_txt = exp.get("duration_text") or "1 yr 1 mo"
        approx = exp.get("approx_years") or "about 1 year"
        if learning_techs and not verified_techs:
            l_names = ", ".join(lbl for _, lbl in learning_techs)
            return {
                "answer": (
                    f"No full production {l_names} experience yet (currently learning {l_names}). "
                    f"I have {approx} of overall professional experience at {exp.get('company', 'Traction Shastra')} "
                    f"({span}: {phases}, ~{dur_txt}) working primarily with PHP, MySQL, JavaScript, HTML, and CSS."
                ),
                "status": "draft",
                "missing_fields": [],
                "honest_gap": True,
                "source_facts": ["experience.dates", "skill_levels"],
            }
        return {
            "answer": (
                f"I have {approx} of professional web development experience at "
                f"{exp.get('company', 'Traction Shastra')} ({span}; {phases}, ~{dur_txt} total), "
                "building production PHP, MySQL, JavaScript, HTML, and CSS web features."
            ),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["experience.dates", "experience.responsibilities"],
        }

    # 5. Learning-only skill question
    if learning_techs and not verified_techs:
        l_names = ", ".join(lbl for _, lbl in learning_techs)
        return {
            "answer": (
                f"I am currently learning {l_names} (no production {l_names} project claimed yet), "
                f"building on {exp.get('approx_years', 'about 1 year')} of production experience "
                f"with PHP, MySQL, JavaScript, HTML, and CSS ({exp.get('span_text', 'Nov 2025 - Present')})."
            ),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": True,
            "source_facts": ["skill_levels", "experience.responsibilities"],
        }

    # 6. General / role fit / project / verified-tech questions using verified profile + projects
    span = exp.get("span_text") or "Nov 2025 - Present"
    approx = exp.get("approx_years") or "about 1 year"
    comp = (job or {}).get("company") or "your team"
    title = (job or {}).get("title") or "this role"
    if re.search(r"\b(?:why|fit|hire|interested|company|role|contribute)\b", ql):
        top_proj_names = [p_item["name"] for p_item in projects[:2] if p_item.get("name")]
        proj_clause = f" as well as personal full-stack builds such as {' and '.join(top_proj_names)}" if top_proj_names else ""
        matched_verified = ", ".join(lbl for _, lbl in verified_techs[:4]) or ", ".join(pro_skills[:5]) or "PHP, MySQL, JavaScript, HTML, and CSS"
        return {
            "answer": (
                f"I bring {approx} of hands-on Web Developer experience at {exp.get('company', 'Traction Shastra')} "
                f"({span}) working across end-to-end features, {matched_verified}, third-party API integrations, "
                f"responsive UIs, and senior-reviewed Git workflows{proj_clause}, which aligns directly with {title} at {comp}."
            ),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["experience.responsibilities", "projects"],
        }

    if re.search(r"\b(?:project|portfolio|built|architecture|challenge)\b", ql) and projects:
        chosen = projects[0]
        b_snippet = "; ".join((chosen.get("bullets") or [])[:2]).rstrip(".")
        return {
            "answer": (
                f"One of my core projects is {chosen['name']} ({chosen.get('stack') or 'full-stack web application'}). "
                f"{b_snippet}." if b_snippet else f"I built {chosen['name']} using {chosen.get('stack') or 'verified web technologies'}."
            ).strip(),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["projects"],
        }

    # Default grounded answer for general verified skill/experience questions
    if verified_techs:
        v_list = ", ".join(lbl for _, lbl in verified_techs[:5])
        learn_note = f" (and currently learning {', '.join(learn_skills)})" if learn_skills else ""
        return {
            "answer": (
                f"I have hands-on experience with {v_list} from my Web Developer role at "
                f"{exp.get('company', 'Traction Shastra')} ({span}, {approx}), including PHP/MySQL CRUD workflows, "
                f"third-party REST API integrations, responsive UIs, and manual debugging{learn_note}."
            ),
            "status": "draft",
            "missing_fields": [],
            "honest_gap": False,
            "source_facts": ["allowlist", "experience.responsibilities"],
        }

    # Unknown open-ended question without any grounded signal -> do NOT guess!
    return {
        "answer": f"NEEDS INPUT: Specific profile detail needed to answer '{q[:90]}' accurately.",
        "status": "needs_input",
        "missing_fields": [],
        "honest_gap": False,
        "source_facts": [],
    }


def _clause_around_match(text: str, start: int, end: int) -> str:
    """Return the enclosing sentence/clause around [start:end] for negation context inspection."""
    left = max(text.rfind(".", 0, start), text.rfind(";", 0, start), text.rfind("\n", 0, start))
    right_candidates = [idx for idx in (text.find(".", end), text.find(";", end), text.find("\n", end)) if idx != -1]
    right = min(right_candidates) if right_candidates else len(text)
    return text[(left + 1 if left != -1 else 0):right]


def validate_drafted_answer(
    answer: str,
    question: str,
    context: Dict[str, Any],
) -> Tuple[bool, List[str]]:
    """Reject any drafted answer that fabricates integrations, unallowlisted claims, clients, or wrong years."""
    ans = str(answer or "").strip()
    if not ans:
        return False, ["Answer is empty."]

    reasons: List[str] = []
    allowlist = context.get("allowlist") or {}
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    conf_clients: Sequence[str] = context.get("confidential_clients") or []
    verified_domains: Dict[str, bool] = context.get("verified_domains") or {}
    exp = context.get("experience") or {}
    total_months = int(exp.get("total_months") or 0)
    app_f = context.get("application_details") or {}

    # 1. Confidential client leak check
    for client in conf_clients:
        if client and client.lower() in ans.lower():
            reasons.append(f"Confidential client '{client}' must never appear in application answers.")

    # 2. Missing salary / notice / work mode guessing check
    if "needs input:" not in ans.lower():
        ql = str(question or "").lower()
        if re.search(r"\bcurrent\b.*\b(?:salary|ctc)\b", ql) and not app_f.get("current_salary"):
            reasons.append("Guessed current salary when current_salary profile field is empty.")
        if re.search(r"\bexpected?\b.*\b(?:salary|ctc)\b", ql) and not app_f.get("expected_salary"):
            reasons.append("Guessed expected salary when expected_salary profile field is empty.")
        if re.search(r"\bnotice\s+period\b", ql) and not app_f.get("notice_period"):
            reasons.append("Guessed notice period when notice_period profile field is empty.")

    # 3. Domain integration claims (e.g. Stripe/Razorpay/payment gateway) unless explicitly negated
    for dom_key, dom_label, dom_rx in _DOMAIN_INTEGRATION_PATTERNS:
        if verified_domains.get(dom_key):
            continue
        for m in dom_rx.finditer(ans):
            clause = _clause_around_match(ans, m.start(), m.end())
            if not _NEGATION_GUARD_RE.search(clause):
                reasons.append(f"Unverified integration/capability claimed positively: {dom_label}.")
                break

    # 4. Unallowlisted tech claims unless explicitly framed negatively
    for key, label, rx in _EXTRA_QUESTION_TECH_SPECS:
        if key in allowed_keys:
            continue
        for m in rx.finditer(ans):
            clause = _clause_around_match(ans, m.start(), m.end())
            if not _NEGATION_GUARD_RE.search(clause):
                reasons.append(f"Unallowlisted technology claimed without honest negative framing: {label}.")
                break

    disp_map = allowlist.get("key_to_display") or {}
    flagged_keys: Set[str] = set()
    for term_hit in extract_terms_from_section(ans, allowlist):
        norm_k = str(term_hit.get("key") or "").strip() if isinstance(term_hit, dict) else str(term_hit or "").strip()
        if not norm_k or norm_k in allowed_keys or norm_k in flagged_keys:
            continue
        disp = (
            disp_map.get(norm_k)
            or (str(term_hit.get("canonical") or "") if isinstance(term_hit, dict) else "")
            or norm_k
        )
        if isinstance(term_hit, dict) and "start" in term_hit and "end" in term_hit:
            clause = _clause_around_match(ans, int(term_hit["start"]), int(term_hit["end"]))
            matched_positive = not _NEGATION_GUARD_RE.search(clause)
        else:
            matched_positive = any(
                disp.lower() in seg.lower() and not _NEGATION_GUARD_RE.search(seg)
                for seg in re.split(r"[.;\n]+", ans)
            )
        if matched_positive:
            flagged_keys.add(norm_k)
            reasons.append(f"Technology '{disp}' outside allowlist must not be claimed.")

    # 5. Years-of-experience consistency vs resume tenure
    if total_months <= 16:
        for ym in _NUM_YEARS_RE.finditer(ans):
            try:
                claimed_yrs = float(ym.group(1))
            except ValueError:
                continue
            if claimed_yrs >= 2.0:
                clause = _clause_around_match(ans, ym.start(), ym.end())
                if not _NEGATION_GUARD_RE.search(clause):
                    reasons.append(
                        f"Claimed {claimed_yrs:g} years conflicts with resume experience (~1 year since Nov 2025)."
                    )

    return (len(reasons) == 0), reasons


def draft_application_answer(
    question: str,
    profile: Optional[Dict[str, Any]],
    *,
    job: Optional[Dict[str, Any]] = None,
    tailored_canonical: Optional[Dict[str, Any]] = None,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
    master_path: Optional[str] = None,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Draft one truthful application answer strictly grounded in master profile & profile fields."""
    q = str(question or "").strip()
    if not q:
        return {
            "question": "",
            "answer": "NEEDS INPUT: Question text is empty.",
            "status": "needs_input",
            "missing_fields": [],
            "honest_gap": False,
            "validation_warnings": [],
        }

    context = build_grounded_applicant_context(
        profile,
        tailored_canonical=tailored_canonical,
        master_path=master_path,
        reference_date=reference_date,
    )
    det = _build_deterministic_answer(q, context, job=job)

    # Never invoke LLM to guess missing logistics or fabricate absent integrations/frameworks
    if det["status"] == "needs_input" or det.get("honest_gap") or ai_caller is None:
        return {
            "question": q,
            "answer": det["answer"],
            "status": det["status"],
            "missing_fields": list(det.get("missing_fields") or []),
            "honest_gap": bool(det.get("honest_gap")),
            "source_facts": list(det.get("source_facts") or []),
            "validation_warnings": [],
        }

    # Optional Gemini polish with strict post-generation verification & fallback
    facts_payload = {
        "experience": context["experience"],
        "professional_skills": context["pro_skills"],
        "learning_skills": context["learning_skills"],
        "projects": [
            {"name": pr["name"], "stack": pr["stack"], "bullets": pr["bullets"][:3]}
            for pr in context["projects"]
        ],
        "application_details": context["application_details"],
        "location": context["location"],
        "target_job": {
            "title": str((job or {}).get("title") or ""),
            "company": str((job or {}).get("company") or ""),
        },
    }
    prompt = (
        "Draft a concise, truthful job application answer (2-4 sentences) ONLY from the verified profile JSON below.\n"
        "RULES:\n"
        "1. NEVER claim any skill, framework, payment gateway, cloud service, or metric absent from verified JSON.\n"
        "2. If anything required by the question is missing, reply starting with 'NEEDS INPUT: <what is missing>'.\n"
        "3. Keep total professional experience strictly consistent with `experience.span_text` and `experience.approx_years` (~1 year since Nov 2025).\n"
        "4. Never mention any confidential client names.\n"
        "5. Output ONLY valid JSON: {\"answer\": \"...\"}.\n\n"
        f"VERIFIED_PROFILE_JSON:\n{json.dumps(facts_payload, ensure_ascii=False)}\n\n"
        f"QUESTION:\n{q}\n"
    )
    try:
        raw_resp = ai_caller(prompt)
        parsed = json.loads(raw_resp) if raw_resp else {}
        ai_ans = str(parsed.get("answer") or "").strip() if isinstance(parsed, dict) else ""
    except Exception:
        ai_ans = ""

    if ai_ans:
        ok, warn_reasons = validate_drafted_answer(ai_ans, q, context)
        if ok:
            status = "needs_input" if ai_ans.upper().startswith("NEEDS INPUT:") else "draft"
            return {
                "question": q,
                "answer": ai_ans,
                "status": status,
                "missing_fields": list(det.get("missing_fields") or []),
                "honest_gap": False,
                "source_facts": ["gemini_verified"],
                "validation_warnings": [],
            }
        # Rejected AI hallucination -> fall back cleanly to deterministic grounded answer
        return {
            "question": q,
            "answer": det["answer"],
            "status": det["status"],
            "missing_fields": list(det.get("missing_fields") or []),
            "honest_gap": bool(det.get("honest_gap")),
            "source_facts": list(det.get("source_facts") or []),
            "validation_warnings": warn_reasons,
        }

    return {
        "question": q,
        "answer": det["answer"],
        "status": det["status"],
        "missing_fields": list(det.get("missing_fields") or []),
        "honest_gap": bool(det.get("honest_gap")),
        "source_facts": list(det.get("source_facts") or []),
        "validation_warnings": [],
    }


def draft_all_application_answers(
    questions: Sequence[str],
    profile: Optional[Dict[str, Any]],
    *,
    job: Optional[Dict[str, Any]] = None,
    tailored_canonical: Optional[Dict[str, Any]] = None,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
    master_path: Optional[str] = None,
    reference_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Draft grounded answers for a sequence of application form questions."""
    out: List[Dict[str, Any]] = []
    for idx, q in enumerate(questions or []):
        q_str = str(q or "").strip()
        if not q_str:
            continue
        drafted = draft_application_answer(
            q_str,
            profile,
            job=job,
            tailored_canonical=tailored_canonical,
            ai_caller=ai_caller,
            master_path=master_path,
            reference_date=reference_date,
        )
        drafted["question_index"] = len(out)
        out.append(drafted)
    return out


def compute_job_answer_hash(job: Optional[Dict[str, Any]]) -> str:
    """Compute a stable job_url_hash matching fetch.py URL hashing when URL exists."""
    j = job if isinstance(job, dict) else {}
    existing_h = str(j.get("url_hash") or "").strip()
    if existing_h:
        return existing_h
    url = str(j.get("url") or "").strip()
    if url:
        return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]
    company = str(j.get("company") or "Unknown").strip().lower()
    title = str(j.get("title") or "Role").strip().lower()
    raw = f"{company}|{title}|application_answers"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def compute_resume_version_label(
    tailored_canonical: Optional[Dict[str, Any]] = None,
    *,
    resume_id: Optional[int] = None,
    resume_filename: str = "",
) -> str:
    """Return a concise deterministic version stamp linking answers to a resume snapshot."""
    canon = tailored_canonical if isinstance(tailored_canonical, dict) else {}
    sig_obj = {
        "role_title": canon.get("role_title") or "",
        "summary": canon.get("summary") or "",
        "categorized_skills": canon.get("categorized_skills") or {},
        "experience": [
            {"company": e.get("company"), "period": e.get("period"), "bullets": e.get("bullets")}
            for e in (canon.get("experience") or [])
            if isinstance(e, dict)
        ],
        "projects": [
            {"name": pr.get("name"), "stack": pr.get("stack"), "bullets": pr.get("bullets")}
            for pr in (canon.get("projects") or [])
            if isinstance(pr, dict)
        ],
    }
    short_hash = hashlib.sha256(json.dumps(sig_obj, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:8]
    if resume_id and resume_filename:
        return f"#{resume_id} · {resume_filename} · v-{short_hash}"
    if resume_id:
        return f"#{resume_id} · v-{short_hash}"
    return f"draft-v-{short_hash}"


def check_answer_resume_consistency(
    answer_rows: Sequence[Dict[str, Any]],
    profile: Optional[Dict[str, Any]],
    *,
    tailored_canonical: Optional[Dict[str, Any]] = None,
    current_resume_id: Optional[int] = None,
    current_resume_version: str = "",
    master_path: Optional[str] = None,
    reference_date: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Detect contradictions between saved/edited application answers and the linked resume."""
    context = build_grounded_applicant_context(
        profile,
        tailored_canonical=tailored_canonical,
        master_path=master_path,
        reference_date=reference_date,
    )
    warnings: List[Dict[str, Any]] = []
    cur_ver = str(current_resume_version or "").strip()

    for idx, row in enumerate(answer_rows or []):
        if not isinstance(row, dict):
            continue
        q_txt = str(row.get("question") or f"Question {idx + 1}").strip()
        ans_txt = str(row.get("edited_answer") if row.get("edited_answer") not in (None, "") else row.get("draft_answer") or "").strip()
        row_reasons: List[str] = []

        saved_rid = row.get("resume_id")
        saved_ver = str(row.get("resume_version") or "").strip()
        if current_resume_id and saved_rid and int(saved_rid) != int(current_resume_id):
            row_reasons.append(f"Saved against resume #{saved_rid}, but active resume is #{current_resume_id}.")
        elif cur_ver and saved_ver and saved_ver != cur_ver:
            row_reasons.append("Tailored resume content changed after these answers were drafted.")

        if ans_txt:
            ok, val_reasons = validate_drafted_answer(ans_txt, q_txt, context)
            if not ok:
                row_reasons.extend(val_reasons)

        if row_reasons:
            warnings.append({
                "question_index": int(row.get("question_index", idx)),
                "question": q_txt,
                "warnings": row_reasons,
            })

    return warnings


# ---------------------------------------------------------------------------
# SQLite Schema & Persistence (`application_answers` table in jobs.db)
# ---------------------------------------------------------------------------

def init_application_answers_table(con: sqlite3.Connection) -> None:
    """Create the `application_answers` table and index idempotently."""
    con.execute(
        """CREATE TABLE IF NOT EXISTS application_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_url_hash TEXT NOT NULL,
            resume_id INTEGER DEFAULT NULL,
            resume_version TEXT DEFAULT '',
            question_index INTEGER NOT NULL DEFAULT 0,
            question TEXT NOT NULL,
            draft_answer TEXT DEFAULT '',
            edited_answer TEXT DEFAULT '',
            status TEXT DEFAULT 'draft',
            missing_fields TEXT DEFAULT '[]',
            consistency_warnings TEXT DEFAULT '[]',
            apply_url TEXT DEFAULT '',
            source TEXT DEFAULT 'manual',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(job_url_hash, question_index)
        )"""
    )
    con.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_answers_job ON application_answers(job_url_hash)"
    )
    con.commit()


def save_application_answers(
    job_url_hash: str,
    rows: Sequence[Dict[str, Any]],
    *,
    db_path: str,
    resume_id: Optional[int] = None,
    resume_version: str = "",
    apply_url: str = "",
    source: str = "manual",
) -> int:
    """Replace and persist all editable Q&A rows for `job_url_hash` linked to resume version."""
    jh = str(job_url_hash or "").strip()
    if not jh:
        raise ValueError("job_url_hash is required to save application answers.")

    now = _today_iso()
    con = sqlite3.connect(db_path, timeout=30.0)
    try:
        init_application_answers_table(con)
        existing_created: Dict[int, str] = {}
        for prev in con.execute(
            "SELECT question_index, created_at FROM application_answers WHERE job_url_hash=?",
            (jh,),
        ):
            existing_created[int(prev[0])] = str(prev[1] or now)

        con.execute("DELETE FROM application_answers WHERE job_url_hash=?", (jh,))
        saved = 0
        for idx, item in enumerate(rows or []):
            if not isinstance(item, dict):
                continue
            q = str(item.get("question") or "").strip()
            if not q:
                continue
            draft_a = str(item.get("draft_answer") or item.get("answer") or "").strip()
            edited_a = str(item.get("edited_answer") if item.get("edited_answer") is not None else draft_a).strip()
            status = str(item.get("status") or ("needs_input" if edited_a.upper().startswith("NEEDS INPUT:") else "saved")).strip()
            missing_json = json.dumps(list(item.get("missing_fields") or []), ensure_ascii=False)
            warn_json = json.dumps(list(item.get("consistency_warnings") or []), ensure_ascii=False)
            con.execute(
                """INSERT INTO application_answers (
                    job_url_hash, resume_id, resume_version, question_index, question,
                    draft_answer, edited_answer, status, missing_fields, consistency_warnings,
                    apply_url, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    jh,
                    int(resume_id) if resume_id is not None else None,
                    str(resume_version or ""),
                    idx,
                    q,
                    draft_a,
                    edited_a,
                    status,
                    missing_json,
                    warn_json,
                    str(apply_url or ""),
                    str(item.get("source") or source or "manual"),
                    existing_created.get(idx, now),
                    now,
                ),
            )
            saved += 1
        con.commit()
        return saved
    finally:
        con.close()


def load_application_answers(
    job_url_hash: str,
    *,
    db_path: str,
) -> List[Dict[str, Any]]:
    """Load saved application questions and edited answers for `job_url_hash`."""
    jh = str(job_url_hash or "").strip()
    if not jh:
        return []
    con = sqlite3.connect(db_path, timeout=30.0)
    con.row_factory = sqlite3.Row
    try:
        init_application_answers_table(con)
        rows = con.execute(
            "SELECT * FROM application_answers WHERE job_url_hash=? ORDER BY question_index ASC",
            (jh,),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            for jkey in ("missing_fields", "consistency_warnings"):
                try:
                    d[jkey] = json.loads(d.get(jkey) or "[]")
                except Exception:
                    d[jkey] = []
            out.append(d)
        return out
    finally:
        con.close()


def list_application_answer_counts(*, db_path: str) -> Dict[str, int]:
    """Return {job_url_hash: count} for quick badge display in Applications tracker."""
    con = sqlite3.connect(db_path, timeout=30.0)
    try:
        init_application_answers_table(con)
        rows = con.execute(
            "SELECT job_url_hash, COUNT(*) FROM application_answers GROUP BY job_url_hash"
        ).fetchall()
        return {str(r[0]): int(r[1]) for r in rows}
    except Exception:
        return {}
    finally:
        con.close()


def relink_application_answers_job_and_resume(
    old_job_url_hash: str,
    *,
    new_job_url_hash: Optional[str] = None,
    resume_id: Optional[int] = None,
    resume_version: Optional[str] = None,
    apply_url: Optional[str] = None,
    db_path: str,
) -> int:
    """Re-point saved answers when a job gets a canonical url_hash or a resume is saved to library."""
    old_h = str(old_job_url_hash or "").strip()
    if not old_h:
        return 0
    target_h = str(new_job_url_hash or old_h).strip()
    con = sqlite3.connect(db_path, timeout=30.0)
    try:
        init_application_answers_table(con)
        updates = ["updated_at=?"]
        params: List[Any] = [_today_iso()]
        if target_h != old_h:
            # Avoid UNIQUE conflict if target_h already has saved rows; preserve newer target_h rows
            has_target = con.execute(
                "SELECT 1 FROM application_answers WHERE job_url_hash=? LIMIT 1",
                (target_h,),
            ).fetchone()
            if has_target:
                old_h = target_h
            else:
                updates.append("job_url_hash=?")
                params.append(target_h)
        if resume_id is not None:
            updates.append("resume_id=?")
            params.append(int(resume_id))
        if resume_version is not None:
            updates.append("resume_version=?")
            params.append(str(resume_version))
        if apply_url is not None and apply_url != "":
            updates.append("apply_url=?")
            params.append(str(apply_url))
        params.append(old_h)
        con.execute(
            f"UPDATE application_answers SET {', '.join(updates)} WHERE job_url_hash=?",
            tuple(params),
        )
        con.commit()
        return con.total_changes
    finally:
        con.close()

"""Structured, verified Experience section generator and validator.

Stores and consumes verified role responsibilities (`text`, `tags`, `relevance_keywords`)
from master profile data, selects the 5-7 most JD-relevant items, rewrites each as
one concise factual bullet, enforces strict phrasing/skill/number/client boundaries,
and formats employment dates alongside computed calendar durations.
"""

from __future__ import annotations

import copy
import json
import os
import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core.claims_validator import (
    DEFAULT_MASTER_PROFILE_PATH,
    build_skill_allowlist,
    extract_terms_from_section,
)

GIT_SENIOR_REVIEW_BULLET = "Worked within a senior code-review process using Git."
DEPLOY_WORKFLOW_BULLET = "Supported application deployments alongside senior team workflows"

_SHORT_MONTH_ABBR = {
    1: "Jan",
    2: "Feb",
    3: "Mar",
    4: "Apr",
    5: "May",
    6: "Jun",
    7: "Jul",
    8: "Aug",
    9: "Sep",
    10: "Oct",
    11: "Nov",
    12: "Dec",
}

_MONTH_NAMES = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_CURRENT_TOKENS = {"present", "current", "now", "ongoing", "till date", "to date"}

_DATE_RANGE_RE = re.compile(
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:19|20)\d{2}|(?:19|20)\d{2})"
    r"\s*(?:–|—|-|‐|/|to)+\s*"
    r"(present|current|now|ongoing|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:19|20)\d{2}|(?:19|20)\d{2})",
    re.I,
)

FORBIDDEN_EXPERIENCE_PHRASE_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("branch workflows", re.compile(r"\bbranch(?:ing)?(?:\s+and\s+\w+)?\s+workflows?\b", re.I)),
    ("led", re.compile(r"\b(?:led|leading)\b", re.I)),
    ("architected", re.compile(r"\b(?:architected|architecting|architects?)\b", re.I)),
    ("spearheaded", re.compile(r"\b(?:spearheaded|championed|directed|oversaw|mentored)\b", re.I)),
)


def _ro():
    import core.resume_optimizer as ro

    return ro


def load_master_profile_experience(path: Optional[str] = None) -> Dict[str, Any]:
    """Load structured current role responsibilities and confidential exclusions from master JSON."""
    target = path or DEFAULT_MASTER_PROFILE_PATH
    if not target or not os.path.exists(target):
        return {"experience": [], "confidential_clients": []}
    try:
        with open(target, encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception:
        return {"experience": [], "confidential_clients": []}

    if not isinstance(raw, dict):
        return {"experience": [], "confidential_clients": []}

    raw_exps = raw.get("experience") if isinstance(raw.get("experience"), list) else []
    cleaned_exps: List[Dict[str, Any]] = []
    for entry in raw_exps:
        if not isinstance(entry, dict):
            continue
        cp = copy.deepcopy(entry)
        raw_resps = cp.get("responsibilities")
        if isinstance(raw_resps, list):
            norm_resps: List[Dict[str, Any]] = []
            for idx, item in enumerate(raw_resps):
                if isinstance(item, dict):
                    text = re.sub(r"\s+", " ", str(item.get("text") or "").strip())
                    bullet = re.sub(r"\s+", " ", str(item.get("bullet") or "").strip())
                    if not (text or bullet):
                        continue
                    tags = [
                        str(t).strip().lower()
                        for t in (item.get("tags") or [])
                        if str(t or "").strip()
                    ]
                    rel_kw = [
                        str(k).strip().lower()
                        for k in (item.get("relevance_keywords") or [])
                        if str(k or "").strip()
                    ]
                    norm_resps.append(
                        {
                            "id": str(item.get("id") or f"resp_{idx + 1}").strip(),
                            "text": text or bullet,
                            "bullet": bullet or text,
                            "tags": tags,
                            "relevance_keywords": rel_kw,
                        }
                    )
                elif isinstance(item, str) and item.strip():
                    s = re.sub(r"\s+", " ", item.strip())
                    norm_resps.append(
                        {
                            "id": f"resp_{idx + 1}",
                            "text": s,
                            "bullet": s,
                            "tags": [],
                            "relevance_keywords": [],
                        }
                    )
            cp["responsibilities"] = norm_resps
        cleaned_exps.append(cp)

    conf_clients = [
        str(c).strip()
        for c in (raw.get("confidential_clients") or [])
        if str(c or "").strip()
    ]
    return {
        "experience": cleaned_exps,
        "confidential_clients": conf_clients,
    }


def _parse_date_point_ext(text: str, is_end: bool = False) -> Tuple[Optional[Tuple[int, int]], bool]:
    """Return ((year, month), has_explicit_month) for date strings or (9999, 12) for Present."""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if not s:
        return None, False
    low = s.lower()
    if low in _CURRENT_TOKENS:
        return (9999, 12), True

    m = re.search(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*,?\s*((?:19|20)\d{2})\b",
        low,
    )
    if m:
        mon_tok = "sept" if m.group(1).startswith("sept") else m.group(1)[:3]
        return (int(m.group(2)), _MONTH_NAMES.get(mon_tok, 12 if is_end else 1)), True

    m_num = re.search(r"\b(\d{1,2})/((?:19|20)\d{2})\b", low)
    if m_num and 1 <= int(m_num.group(1)) <= 12:
        return (int(m_num.group(2)), int(m_num.group(1))), True

    m_yr = re.search(r"\b((?:19|20)\d{2})\b", low)
    if m_yr:
        return (int(m_yr.group(1)), 12 if is_end else 1), False

    return None, False


def _format_short_point(pt: Optional[Tuple[int, int]], has_month: bool = True, raw_fallback: str = "") -> str:
    if pt is None:
        return str(raw_fallback or "").strip()
    if pt[0] >= 9999:
        return "Present"
    if not has_month:
        return str(pt[0])
    abbr = _SHORT_MONTH_ABBR.get(pt[1], "")
    return f"{abbr} {pt[0]}".strip()


def _normalize_phase_label(raw_label: str) -> str:
    s = re.sub(r"\s+", " ", str(raw_label or "")).strip(" :-|")
    if not s:
        return ""
    low = s.lower()
    if low in ("internship", "intern"):
        return "Internship"
    if low in ("full-time", "full time", "fulltime"):
        return "Full-time"
    if low in ("part-time", "part time", "parttime"):
        return "Part-time"
    return s


def format_duration_text(total_months: int) -> str:
    """Format an integer month count as '1 yr 1 mo', '10 mos', '2 yrs', etc."""
    if total_months <= 0:
        return ""
    if total_months < 12:
        return "1 mo" if total_months == 1 else f"{total_months} mos"
    yrs, rem = divmod(total_months, 12)
    yr_str = f"{yrs} yr" if yrs == 1 else f"{yrs} yrs"
    if rem == 0:
        return yr_str
    mo_str = "1 mo" if rem == 1 else f"{rem} mos"
    return f"{yr_str} {mo_str}"


def _extract_segments_for_duration(
    exp: Dict[str, Any],
    ref_date: date,
) -> Tuple[List[Dict[str, Any]], Tuple[Optional[Tuple[int, int]], bool], Tuple[Optional[Tuple[int, int]], bool]]:
    """Extract ordered phase segments and overall (start, end) points."""
    phases: List[Dict[str, Any]] = []
    raw_transitions = exp.get("transitions")
    if isinstance(raw_transitions, list):
        for tr in raw_transitions:
            if not isinstance(tr, dict):
                continue
            label = _normalize_phase_label(
                str(tr.get("employment_type") or tr.get("type") or tr.get("role") or "")
            )
            sp, sp_m = _parse_date_point_ext(str(tr.get("start_date") or ""), is_end=False)
            ep, ep_m = _parse_date_point_ext(str(tr.get("end_date") or ""), is_end=True)
            if sp or ep:
                phases.append(
                    {
                        "label": label,
                        "start_raw": sp,
                        "start_has_m": sp_m,
                        "end_raw": ep,
                        "end_has_m": ep_m,
                    }
                )

    period = str(exp.get("period") or "").strip()
    if not phases and period:
        segs = [s.strip() for s in re.split(r"\s*[|·]\s*", period) if s.strip()]
        labeled_phases: List[Dict[str, Any]] = []
        for sg in segs:
            m_lbl = re.match(r"^([A-Za-z][A-Za-z\s\-/]{1,24}):\s*(.+)$", sg)
            m_rng = _DATE_RANGE_RE.search(m_lbl.group(2) if m_lbl else sg)
            if m_lbl and m_rng:
                sp, sp_m = _parse_date_point_ext(m_rng.group(1), is_end=False)
                ep, ep_m = _parse_date_point_ext(m_rng.group(2), is_end=True)
                labeled_phases.append(
                    {
                        "label": _normalize_phase_label(m_lbl.group(1)),
                        "start_raw": sp,
                        "start_has_m": sp_m,
                        "end_raw": ep,
                        "end_has_m": ep_m,
                    }
                )
        if len(labeled_phases) >= 1:
            phases = labeled_phases

    sp_main, sp_main_m = _parse_date_point_ext(str(exp.get("start_date") or ""), is_end=False)
    ep_main, ep_main_m = _parse_date_point_ext(str(exp.get("end_date") or ""), is_end=True)

    if (sp_main is None or ep_main is None) and period:
        matches = list(_DATE_RANGE_RE.finditer(period))
        if matches:
            if sp_main is None:
                sp_main, sp_main_m = _parse_date_point_ext(matches[0].group(1), is_end=False)
            if ep_main is None:
                has_curr = any(m.group(2).strip().lower() in _CURRENT_TOKENS for m in matches)
                if has_curr:
                    ep_main, ep_main_m = (9999, 12), True
                else:
                    ep_main, ep_main_m = _parse_date_point_ext(matches[-1].group(2), is_end=True)

    if phases:
        starts = [(p["start_raw"], p["start_has_m"]) for p in phases if p["start_raw"] is not None]
        ends = [(p["end_raw"], p["end_has_m"]) for p in phases if p["end_raw"] is not None]
        if starts and sp_main is None:
            sp_main, sp_main_m = min(starts, key=lambda x: x[0])
        elif starts:
            earliest = min(starts, key=lambda x: x[0])
            if earliest[0] < sp_main:
                sp_main, sp_main_m = earliest
        if ends:
            latest = max(ends, key=lambda x: x[0])
            if ep_main is None or latest[0] > ep_main:
                ep_main, ep_main_m = latest

    return phases, (sp_main, sp_main_m), (ep_main, ep_main_m)


def _month_indices_for_range(sp: Optional[Tuple[int, int]], ep: Optional[Tuple[int, int]], ref_date: date) -> Set[int]:
    if sp is None or ep is None:
        return set()
    s_resolved = (ref_date.year, ref_date.month) if sp[0] >= 9999 else sp
    e_resolved = (ref_date.year, ref_date.month) if ep[0] >= 9999 else ep
    s_idx = s_resolved[0] * 12 + (s_resolved[1] - 1)
    e_idx = max(s_idx, e_resolved[0] * 12 + (e_resolved[1] - 1))
    return set(range(s_idx, e_idx + 1))


def compute_experience_duration(
    exp: Dict[str, Any],
    *,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Compute inclusive total duration, overall span, and formatted phase breakdown."""
    if not isinstance(exp, dict):
        return {
            "total_months": 0,
            "duration_text": "",
            "span_text": "",
            "phase_text": "",
            "phases": [],
        }
    ref_date = reference_date or date.today()
    phases_raw, (sp_main, sp_m), (ep_main, ep_m) = _extract_segments_for_duration(exp, ref_date)

    all_months: Set[int] = set()
    phases_out: List[Dict[str, Any]] = []
    for ph in phases_raw:
        m_set = _month_indices_for_range(ph["start_raw"], ph["end_raw"], ref_date)
        all_months.update(m_set)
        p_start_str = _format_short_point(ph["start_raw"], ph["start_has_m"])
        p_end_str = _format_short_point(ph["end_raw"], ph["end_has_m"])
        span_str = f"{p_start_str} - {p_end_str}".strip(" -")
        phases_out.append(
            {
                "label": ph["label"],
                "span": span_str,
                "months": len(m_set),
                "duration_text": format_duration_text(len(m_set)),
            }
        )

    if sp_main is not None and ep_main is not None:
        all_months.update(_month_indices_for_range(sp_main, ep_main, ref_date))

    total_months = len(all_months)
    duration_text = format_duration_text(total_months)

    overall_start = _format_short_point(sp_main, sp_m, str(exp.get("start_date") or ""))
    overall_end = _format_short_point(ep_main, ep_m, str(exp.get("end_date") or ""))
    span_text = f"{overall_start} - {overall_end}" if (overall_start and overall_end) else (overall_start or overall_end)

    phase_parts: List[str] = []
    for ph_item in phases_out:
        if ph_item["label"] and ph_item["span"]:
            phase_parts.append(f"{ph_item['label']} {ph_item['span']}")
        elif ph_item["span"] or ph_item["label"]:
            phase_parts.append(ph_item["span"] or ph_item["label"])
    phase_text = ", ".join(phase_parts)

    return {
        "total_months": total_months,
        "duration_text": duration_text,
        "span_text": span_text,
        "phase_text": phase_text,
        "phases": phases_out,
    }


def format_experience_dates_and_duration(
    exp: Dict[str, Any],
    *,
    reference_date: Optional[date] = None,
) -> str:
    """Format dates as 'Nov 2025 - Present (Internship Nov 2025 - Jan 2026, Full-time Feb 2026 - Present) | <duration>'."""
    dur = compute_experience_duration(exp, reference_date=reference_date)
    span_text = dur["span_text"]
    phase_text = dur["phase_text"]
    dur_text = dur["duration_text"]

    parts: List[str] = []
    if span_text and phase_text:
        parts.append(f"{span_text} ({phase_text})")
    elif span_text:
        parts.append(span_text)
    elif phase_text:
        parts.append(phase_text)

    if dur_text:
        parts.append(dur_text)

    return " | ".join(parts)


def is_jd_deployment_relevant(
    jd_analysis: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True when the target JD emphasizes CI/CD, releases, or application deployments."""
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    j = job if isinstance(job, dict) else {}
    blob = " ".join(
        str(x or "")
        for x in (
            j.get("title"),
            j.get("description"),
            jd.get("title"),
            jd.get("raw_text"),
            " ".join(str(s) for s in (jd.get("all_skills") or [])),
        )
        if x
    )
    return bool(
        re.search(
            r"(?<!\w)(?:ci\s*[/\-]?\s*cd|cicd|continuous\s+(?:integration|deployment|delivery)|"
            r"deploy(?:ment|ments|ing)?|devops|release\s+pipeline|build\s+pipeline)(?!\w)",
            blob,
            re.I,
        )
    )


def rewrite_responsibility_to_bullet(item: Any) -> str:
    """Rewrite one verified responsibility item into ONE concise, factual bullet."""
    if isinstance(item, dict):
        item_id = str(item.get("id") or "").strip().lower()
        tags = {str(t).strip().lower() for t in (item.get("tags") or []) if str(t or "").strip()}
        raw_text = re.sub(r"\s+", " ", str(item.get("bullet") or item.get("text") or "").strip("•-*‣▪ \t")).strip()
        fact_text = re.sub(r"\s+", " ", str(item.get("text") or "").strip()).lower()
    else:
        item_id = ""
        tags = set()
        raw_text = re.sub(r"\s+", " ", str(item or "").strip("•-*‣▪ \t")).strip()
        fact_text = raw_text.lower()

    if not raw_text:
        return ""

    low = raw_text.lower()
    if (
        item_id == "git_senior_review"
        or "git" in tags
        or (re.search(r"\bgit\b", low) and re.search(r"\b(?:review|workflow|repository|commit)\b", f"{low} {fact_text}"))
    ):
        return GIT_SENIOR_REVIEW_BULLET

    if (
        item_id == "deployment_support"
        or "deployment" in tags
        or (
            re.search(r"\bdeploy(?:ment|ments|ing)?\b", f"{low} {fact_text}")
            and re.search(r"\bsenior\b", f"{low} {fact_text}")
        )
    ):
        return DEPLOY_WORKFLOW_BULLET

    # Remove forbidden exaggerations if any slipped into a raw responsibility string
    cleaned = raw_text
    cleaned = re.sub(r"\bci\s*[/\-]?\s*cd\b", "release", cleaned, flags=re.I)
    cleaned = re.sub(r"\bbranch(?:ing)?(?:\s+and\s+\w+)?\s+workflows?\b", "repository workflows", cleaned, flags=re.I)

    # Keep strictly ONE concise sentence
    first_sent = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0].strip()
    first_sent = re.sub(r"\s+", " ", first_sent).strip(" ;,")
    if first_sent:
        first_sent = first_sent[0].upper() + first_sent[1:]
        if not first_sent.endswith((".", "!", "?")):
            first_sent += "."
    return first_sent


def _jd_signal_context(
    jd_analysis: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    j = job if isinstance(job, dict) else {}
    mand = {str(s).strip().lower() for s in (jd.get("mandatory_skills") or []) if str(s or "").strip()}
    pref = {str(s).strip().lower() for s in (jd.get("preferred_skills") or []) if str(s or "").strip()}
    all_sk = {str(s).strip().lower() for s in (jd.get("all_skills") or []) if str(s or "").strip()}
    raw_job_skills = j.get("skills") or j.get("extracted_skills") or []
    if isinstance(raw_job_skills, str):
        all_sk.update(x.strip().lower() for x in raw_job_skills.split(",") if x.strip())
    elif isinstance(raw_job_skills, list):
        all_sk.update(str(x).strip().lower() for x in raw_job_skills if str(x or "").strip())

    blob = " ".join(
        str(x or "")
        for x in (j.get("title"), j.get("description"), jd.get("title"), jd.get("raw_text"))
        if x
    ).lower()
    role_cat = str(jd.get("role_category") or "").lower()
    deploy_relevant = is_jd_deployment_relevant(jd, j)
    return {
        "mand": mand,
        "pref": pref,
        "all_sk": all_sk,
        "blob": blob,
        "role_cat": role_cat,
        "deploy_relevant": deploy_relevant,
    }


def _keyword_in_blob(kw: str, blob: str) -> bool:
    if not kw or not blob:
        return False
    esc = re.escape(kw.lower())
    return bool(re.search(rf"(?<!\w){esc}(?!\w)", blob, re.I))


def select_relevant_responsibilities(
    responsibilities: Sequence[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
    *,
    min_bullets: int = 5,
    max_bullets: int = 7,
) -> List[Dict[str, Any]]:
    """Select the 5-7 most JD-relevant structured responsibilities without fabricating facts."""
    items = [copy.deepcopy(it) for it in (responsibilities or []) if isinstance(it, dict) and (it.get("text") or it.get("bullet"))]
    if not items:
        return []

    eff_max = max(1, min(int(max_bullets or 7), 7, len(items)))
    eff_min = min(eff_max, max(1, int(min_bullets or 5)))

    sig = _jd_signal_context(jd_analysis, job)
    mand = sig["mand"]
    pref = sig["pref"]
    all_sk = sig["all_sk"]
    blob = sig["blob"]
    role_cat = sig["role_cat"]
    deploy_rel = sig["deploy_relevant"]

    scored: List[Tuple[float, int, Dict[str, Any], float]] = []
    for idx, item in enumerate(items):
        tags = {str(t).strip().lower() for t in (item.get("tags") or []) if str(t or "").strip()}
        kws = [str(k).strip().lower() for k in (item.get("relevance_keywords") or []) if str(k or "").strip()]
        item_id = str(item.get("id") or "").strip().lower()

        jd_match_score = 0.0
        for kw in kws:
            if kw in mand:
                jd_match_score += 3.5
            elif kw in pref or kw in all_sk:
                jd_match_score += 2.2
            elif _keyword_in_blob(kw, blob):
                jd_match_score += 1.0

        # Domain / role-category boosts
        if "frontend" in role_cat and "frontend" in tags:
            jd_match_score += 3.0
        elif "backend" in role_cat and (tags & {"backend", "php", "database", "api", "mysql"}):
            jd_match_score += 3.0
        elif "full" in role_cat and (tags & {"full_stack", "backend", "frontend", "database", "api"}):
            jd_match_score += 2.2
        elif "qa" in role_cat and "testing" in tags:
            jd_match_score += 3.2

        # Deployment item should surge when JD asks about deployments / CI/CD, and trail otherwise
        is_deploy = item_id == "deployment_support" or "deployment" in tags
        is_team = item_id == "remote_team_collaboration" or "team" in tags

        base_priority = max(0.0, 1.5 - (idx * 0.12))
        if is_deploy:
            if deploy_rel:
                jd_match_score += 8.0
            else:
                base_priority -= 2.0
        if is_team and jd_match_score == 0.0:
            base_priority -= 1.0

        total = jd_match_score + base_priority
        scored.append((total, -idx, item, jd_match_score))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)

    # Determine count in [eff_min, eff_max]: take all positive JD matches up to eff_max, default at least 6 if >=6 available
    positive_jd_count = sum(1 for _, _, _, jd_sc in scored if jd_sc > 0.0)
    default_target = min(eff_max, max(eff_min, 6)) if len(items) >= 6 else eff_min
    target_count = min(eff_max, max(default_target, positive_jd_count))

    chosen = [row[2] for row in scored[:target_count]]
    return chosen


def get_structured_responsibilities(
    exp_entry: Optional[Dict[str, Any]],
    profile: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Return structured responsibility dicts attached directly to `exp_entry` or matching `profile` master data."""
    exp = exp_entry if isinstance(exp_entry, dict) else {}
    raw_resps = exp.get("responsibilities")
    if isinstance(raw_resps, list) and any(isinstance(r, dict) and (r.get("text") or r.get("bullet")) for r in raw_resps):
        return [r for r in raw_resps if isinstance(r, dict) and (r.get("text") or r.get("bullet"))]

    p = profile if isinstance(profile, dict) else {}
    struct_exp = p.get("structured_experience")
    if isinstance(struct_exp, list):
        exp_comp = str(exp.get("company") or "").strip().lower()
        for candidate in struct_exp:
            if not isinstance(candidate, dict):
                continue
            cand_comp = str(candidate.get("company") or "").strip().lower()
            if (not exp_comp or not cand_comp or exp_comp == cand_comp) and isinstance(candidate.get("responsibilities"), list):
                items = [r for r in candidate["responsibilities"] if isinstance(r, dict) and (r.get("text") or r.get("bullet"))]
                if items:
                    return items
    return []


def extract_experience_allowed_numbers(
    exp_entry: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    resume_text: str = "",
) -> Set[str]:
    """Extract numeric tokens explicitly verified in employment data or structured responsibilities."""
    exp = exp_entry if isinstance(exp_entry, dict) else {}
    parts: List[str] = []
    for k in ("company", "role", "period", "start_date", "end_date"):
        val = exp.get(k)
        if val:
            parts.append(str(val))
    for tr in (exp.get("transitions") or []):
        if isinstance(tr, dict):
            parts.append(f"{tr.get('start_date', '')} {tr.get('end_date', '')}")
    for b in (exp.get("bullets") or []):
        if b:
            parts.append(str(b))

    struct_resps = get_structured_responsibilities(exp, profile)
    for it in struct_resps:
        if it.get("text"):
            parts.append(str(it["text"]))
        if it.get("bullet"):
            parts.append(str(it["bullet"]))

    blob = " ".join(parts).strip()
    if not blob and resume_text:
        blob = str(resume_text)

    nums: Set[str] = set()
    for m in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", blob):
        nums.add(m.group(0).replace(",", ""))
    return nums


def _strip_allowed_tech_spans(
    text: str,
    allowlist: Dict[str, Any],
) -> str:
    """Blank out allowlisted tech surface spans (e.g. 'HTML5', 'CSS3', 'PHP 8') before number checking."""
    allowed_keys = set(allowlist.get("allowed_keys") or set())
    if not text or not allowed_keys:
        return text
    hits = [
        h
        for h in extract_terms_from_section(text, allowlist=allowlist)
        if h["key"] in allowed_keys
    ]
    if not hits:
        return text
    chars = list(text)
    for h in hits:
        for idx in range(h["start"], min(h["end"], len(chars))):
            chars[idx] = " "
    return "".join(chars)


def _find_forbidden_experience_phrase(
    bullet: str,
    source_blob: str = "",
) -> Optional[str]:
    """Return forbidden phrase label when bullet uses ungrounded escalation phrasing."""
    src_low = (source_blob or "").lower()
    for label, rx in FORBIDDEN_EXPERIENCE_PHRASE_PATTERNS:
        m = rx.search(bullet)
        if m and not re.search(rf"(?<!\w){re.escape(m.group(0).lower())}(?!\w)", src_low):
            return label
    return None


def validate_experience_bullets(
    bullets: Sequence[str],
    *,
    exp_entry: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    resume_text: str = "",
    jd_skills: Optional[Sequence[str]] = None,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Validate that every experience bullet contains only allowlisted skills,
    zero client names, zero unverified numbers, and zero forbidden escalation phrasing.
    """
    ro = _ro()
    p = profile if isinstance(profile, dict) else {}
    exp = exp_entry if isinstance(exp_entry, dict) else {}
    al = allowlist or build_skill_allowlist(p)
    allowed_keys = set(al.get("allowed_keys") or set())

    struct_resps = get_structured_responsibilities(exp, p)
    resp_source = " ".join(f"{r.get('text', '')} {r.get('bullet', '')}" for r in struct_resps)
    exp_source_blob = " ".join(
        [
            str(exp.get("company") or ""),
            str(exp.get("role") or ""),
            str(exp.get("period") or ""),
            " ".join(str(b) for b in (exp.get("bullets") or [])),
            resp_source,
        ]
    ).strip()

    allowed_nums = extract_experience_allowed_numbers(exp, p, resume_text=resume_text)
    conf_terms = ro.extract_confidential_terms(p) if p else set()
    for c_extra in (p.get("confidential_clients") or []):
        cs = str(c_extra or "").strip().lower()
        if cs:
            conf_terms.add(cs)

    # Personal / academic project names must never leak into work experience
    exp_low = exp_source_blob.lower()
    forbidden_projects: List[str] = []
    for prj in (p.get("projects") or []):
        if not isinstance(prj, dict):
            continue
        p_name = str(prj.get("name") or "").strip()
        if not p_name:
            continue
        stem = re.split(r"\s*[—–\-:]\s*", p_name, maxsplit=1)[0].strip()
        for cand in dict.fromkeys([p_name, stem]):
            if len(cand) >= 4 and cand.lower() not in exp_low:
                forbidden_projects.append(cand)

    skill_inv = ro.build_skill_evidence_inventory(p) if p else {}
    valid: List[str] = []
    violations: List[Dict[str, str]] = []

    for raw_b in (bullets or []):
        b = re.sub(r"\s+", " ", str(raw_b or "").strip("•-*‣▪ \t")).strip()
        if not b or len(b) < 10:
            continue

        # 1. Confidential / client names check
        if ro.check_confidential_mentions(b, p) or any(
            re.search(rf"(?<!\w){re.escape(ct)}(?!\w)", b, re.I) for ct in conf_terms
        ):
            violations.append({"bullet": b, "reason": "confidential client/project reference"})
            continue

        # 2. Personal/academic project crossover check
        proj_hit = next(
            (pn for pn in forbidden_projects if re.search(rf"(?<!\w){re.escape(pn)}(?!\w)", b, re.I)),
            None,
        )
        if proj_hit:
            violations.append({"bullet": b, "reason": f"personal/academic project crossover ({proj_hit})"})
            continue

        # 3. Forbidden phrasing check ('branch workflows', 'led', 'architected', etc.)
        bad_phrase = _find_forbidden_experience_phrase(b, source_blob=exp_source_blob)
        if bad_phrase:
            violations.append({"bullet": b, "reason": f"disallowed ungrounded phrasing ({bad_phrase})"})
            continue

        # 4. Skills outside allowlist check
        if allowed_keys:
            hits = extract_terms_from_section(b, allowlist=al, extra_terms=jd_skills)
            bad_sk = [h for h in hits if h["key"] not in allowed_keys]
            if bad_sk:
                violations.append(
                    {
                        "bullet": b,
                        "reason": f"skill outside allowlist ({bad_sk[0]['canonical']})",
                    }
                )
                continue

        # 5. Skill-level inflation & ungrounded certification check
        if skill_inv:
            lvl_infl = ro.check_skill_level_inflation(b, skill_inv)
            if lvl_infl:
                violations.append({"bullet": b, "reason": lvl_infl[0]["reason"]})
                continue
        if p:
            ungrounded_certs = ro.check_certifications_grounded(b, p)
            if ungrounded_certs:
                violations.append({"bullet": b, "reason": f"unverified certification claim ({ungrounded_certs[0]})"})
                continue

        # 6. Numbers strictly grounded in profile employment data
        masked_b = _strip_allowed_tech_spans(b, al)
        bad_nums = []
        for m_num in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", masked_b):
            tok = m_num.group(0).replace(",", "")
            if tok and tok not in allowed_nums:
                bad_nums.append(m_num.group(0))
        if bad_nums:
            violations.append(
                {
                    "bullet": b,
                    "reason": f"number not present in profile ({bad_nums[0]})",
                }
            )
            continue

        valid.append(b)

    return valid, violations


def generate_experience_section(
    exp_entry: Optional[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]] = None,
    *,
    profile: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    min_bullets: int = 5,
    max_bullets: int = 7,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Generate JD-tailored concise bullets and formatted date/duration metadata for one role."""
    exp = copy.deepcopy(exp_entry) if isinstance(exp_entry, dict) else {}
    p = profile if isinstance(profile, dict) else {}
    al = allowlist or build_skill_allowlist(p)

    dur = compute_experience_duration(exp, reference_date=reference_date)
    date_meta = format_experience_dates_and_duration(exp, reference_date=reference_date)

    struct_resps = get_structured_responsibilities(exp, p)
    if struct_resps:
        selected = select_relevant_responsibilities(
            struct_resps,
            jd_analysis=jd_analysis,
            job=job,
            min_bullets=min_bullets,
            max_bullets=max_bullets,
        )
        rewritten = [rewrite_responsibility_to_bullet(it) for it in selected]
        rewritten = [b for b in rewritten if b]
        valid_bullets, violations = validate_experience_bullets(
            rewritten,
            exp_entry=exp,
            profile=p,
            allowlist=al,
        )
        return {
            "company": str(exp.get("company") or "").strip(),
            "role": str(exp.get("role") or "").strip(),
            "metadata": date_meta,
            "duration": dur,
            "selected_items": selected,
            "bullets": valid_bullets,
            "violations": violations,
        }

    # Sparse / unstructured fallback: preserve existing optimizer path cleanly
    ro = _ro()
    fallback_bullets = ro.optimize_experience_bullets(
        exp,
        jd_analysis=jd_analysis,
        max_bullets=min(max_bullets, len(exp.get("bullets") or []) or max_bullets),
        allow_deployment_bullet=True,
    )
    valid_fb, fb_viols = validate_experience_bullets(
        fallback_bullets,
        exp_entry=exp,
        profile=p,
        allowlist=al,
    )
    return {
        "company": str(exp.get("company") or "").strip(),
        "role": str(exp.get("role") or "").strip(),
        "metadata": date_meta,
        "duration": dur,
        "selected_items": [],
        "bullets": valid_fb or fallback_bullets,
        "violations": fb_viols,
    }

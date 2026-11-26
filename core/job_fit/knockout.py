"""Structured must-have vs. nice-to-have requirement analysis, knockout flagging, and experience-gap formatting."""

from __future__ import annotations

import html
import json
import os
import re
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

from core.job_fit.skill_relations import extract_skills_from_text_v2, normalize_skill_v2

DEFAULT_KNOCKOUT_SCORE_CAP = 60
LOW_ODDS_HONEST_NOTE = "Low odds. Apply only if you can speak to this honestly."
VALID_REQUIREMENT_TYPES = frozenset({"must_have", "nice_to_have"})
VALID_EVIDENCE_LEVELS = frozenset({"yes", "partial", "no"})

_YEARS_REQ_RE = re.compile(
    r"^(?:(?:minimum(?:\s+of)?|at\s+least|min\.?|approx\.?|approximately|around|about|roughly|~)\s*)?"
    r"\d+(?:\.\d+)?(?:\s*(?:-|–|—|to)\s*\d+(?:\.\d+)?)?\s*\+?\s*(?:years?|yrs?)"
    r"(?:\s+(?:of\s+)?(?:[a-z]+\s+){0,4}experience)?$",
    re.I,
)


def resolve_knockout_score_cap(
    profile: Optional[Dict[str, Any]] = None,
    explicit_cap: Optional[int] = None,
) -> int:
    """Resolve configurable match score cap when any knockout exists (default 60)."""
    candidates: List[Any] = [explicit_cap]
    if isinstance(profile, dict):
        candidates.append(profile.get("knockout_score_cap"))
    candidates.append(os.environ.get("JOBSCOUT_KNOCKOUT_SCORE_CAP"))

    for val in candidates:
        if val is None or val == "":
            continue
        try:
            num = int(float(val))
            return max(0, min(100, num))
        except (TypeError, ValueError):
            continue
    return DEFAULT_KNOCKOUT_SCORE_CAP


def _is_years_requirement_text(text: str) -> bool:
    s = re.sub(r"\s+", " ", str(text or "").strip(" \t•-*‣▪:,;"))
    if not s:
        return False
    if _YEARS_REQ_RE.match(s):
        return True
    # Pure experience-duration clause with no specific named technology/framework
    has_years = bool(re.search(r"\b\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?)\b", s, re.I))
    if not has_years:
        return False
    return len(extract_skills_from_text_v2(s)) == 0


def validate_requirements_json_schema(
    raw: Any,
) -> Tuple[Optional[List[Dict[str, str]]], Optional[str]]:
    """Validate structured AI JSON output for requirements.

    Expected items:
        {
            "requirement": non-empty str,
            "type": "must_have" | "nice_to_have",
            "evidence_in_profile": "yes" | "partial" | "no",
        }
    Returns `(normalized_list, None)` on success, or `(None, reason)` on schema violation.
    """
    parsed = raw
    if isinstance(raw, str):
        txt = re.sub(r"```json|```", "", raw, flags=re.I).strip()
        if not txt:
            return None, "empty AI response"
        # Accept either a top-level JSON array or an object containing a "requirements" array
        obj = None
        try:
            obj = json.loads(txt)
        except Exception:
            m_arr = re.search(r"\[.*\]", txt, re.DOTALL)
            m_obj = re.search(r"\{.*\}", txt, re.DOTALL)
            candidate_txt = (
                m_arr.group(0)
                if (m_arr and (not m_obj or m_arr.start() <= m_obj.start()))
                else (m_obj.group(0) if m_obj else "")
            )
            if not candidate_txt:
                return None, "response did not contain valid JSON"
            try:
                obj = json.loads(candidate_txt)
            except Exception as exc:
                return None, f"JSON parse error: {exc}"
        parsed = obj

    if isinstance(parsed, dict):
        if "requirements" not in parsed:
            return None, "JSON object missing 'requirements' key"
        parsed = parsed["requirements"]

    if not isinstance(parsed, list) or not parsed:
        return None, "requirements must be a non-empty list"

    normalized: List[Dict[str, str]] = []
    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            return None, f"item[{idx}] is not a JSON object"
        req_name = str(item.get("requirement") or "").strip()
        req_type = str(item.get("type") or "").strip().lower()
        ev_val = str(item.get("evidence_in_profile") or "").strip().lower()
        if not req_name:
            return None, f"item[{idx}] missing non-empty 'requirement'"
        if req_type not in VALID_REQUIREMENT_TYPES:
            return None, f"item[{idx}] invalid type={req_type!r} (expected must_have | nice_to_have)"
        if ev_val not in VALID_EVIDENCE_LEVELS:
            return None, (
                f"item[{idx}] invalid evidence_in_profile={ev_val!r} "
                f"(expected yes | partial | no)"
            )
        normalized.append(
            {
                "requirement": req_name,
                "type": req_type,
                "evidence_in_profile": ev_val,
            }
        )

    return normalized, None


def build_experience_gap_info(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    jd_raw_exp: str = "",
) -> Optional[Dict[str, Any]]:
    """Build a separate informational years-of-experience gap record (never a knockout)."""
    exp_req = (structured_jd or {}).get("experience_requirement") or {}
    min_yrs = exp_req.get("min_years")
    if min_yrs is None and jd_raw_exp:
        m = re.search(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", str(jd_raw_exp), re.I)
        if m:
            min_yrs = float(m.group(1))

    if min_yrs is None or float(min_yrs) <= 0.0:
        return None

    jd_years = float(min_yrs)
    tl = (candidate_profile or {}).get("experience_timeline") or {}
    prof_yrs = tl.get("effective_years")
    if prof_yrs is None:
        prof_yrs = tl.get("scalar_years")

    if prof_yrs is not None and float(prof_yrs) + 0.1 >= jd_years:
        return None

    if prof_yrs is not None:
        prof_f = round(float(prof_yrs), 1)
        gap_yrs = round(max(0.0, jd_years - prof_f), 1)
        text = (
            f"Experience gap (info, not a knockout): JD asks ~{jd_years:g} yrs "
            f"vs ~{prof_f:g} yrs in profile (gap: {gap_yrs:g} yrs)."
        )
    else:
        prof_f = None
        gap_yrs = None
        text = (
            f"Experience note (info, not a knockout): JD asks ~{jd_years:g} yrs; "
            "profile experience duration is unspecified."
        )

    return {
        "jd_years": jd_years,
        "profile_years": prof_f,
        "gap_years": gap_yrs,
        "is_knockout": False,
        "text": text,
    }


def _classify_evidence_level(
    *,
    in_allowlist: bool,
    mapped_assessment: Optional[Dict[str, Any]] = None,
) -> str:
    """Classify verified profile evidence as yes | partial | no for knockout determination.

    A missing specific framework (e.g. CodeIgniter when only PHP or learning-level
    Laravel is present) has no direct framework evidence ('no') unless a genuine
    high-credit non-learning superset equivalent (>= 0.75, closely_related) exists.
    """
    a = mapped_assessment or {}
    cls = str(a.get("match_classification") or "missing")
    cand_lvl = str(a.get("candidate_skill_level") or "none").lower()
    try:
        credit = float(a.get("skill_credit") or 0.0)
    except (TypeError, ValueError):
        credit = 0.0

    if in_allowlist or cls in ("exact", "mention_only"):
        if cls == "mention_only" or cand_lvl == "learning":
            return "partial"
        return "yes"
    if cls == "closely_related" and credit >= 0.75 and cand_lvl not in ("learning", "none"):
        return "partial"
    return "no"


def _deterministic_requirements_list(
    structured_jd: Dict[str, Any],
    mapped: Dict[str, Any],
    *,
    profile: Optional[Dict[str, Any]] = None,
    secondary_flags: Optional[Set[str]] = None,
) -> List[Dict[str, str]]:
    """Convert structured_jd + requirement assessments into canonical requirement entries."""
    from core.claims_validator import build_skill_allowlist, resolve_term_to_canonical

    allowlist = build_skill_allowlist(profile) if profile else {}
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    sec_low = {s.lower() for s in (secondary_flags or set())}
    req_tier_by_id = {
        r.get("req_id", ""): str(r.get("tier") or "")
        for r in (structured_jd.get("requirements") or [])
        if r.get("req_id")
    }
    has_explicit_mand = any(t == "mandatory" for t in req_tier_by_id.values())

    items: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for a in (mapped.get("skill_assessments") or []):
        req_name = str(a.get("requirement") or "").strip()
        if not req_name or _is_years_requirement_text(req_name):
            continue
        low = req_name.lower()
        if low in seen:
            continue
        seen.add(low)

        raw_tier = req_tier_by_id.get(a.get("req_id", ""), "")
        mand_pref = str(a.get("mandatory_or_preferred") or "mandatory")
        if low in sec_low or mand_pref == "preferred" or raw_tier == "preferred":
            req_type = "nice_to_have"
        elif raw_tier == "mandatory" or mand_pref == "mandatory":
            req_type = "nice_to_have" if (raw_tier == "important" and has_explicit_mand) else "must_have"
        else:
            req_type = "nice_to_have"

        ck, _ = resolve_term_to_canonical(req_name, allowlist) if allowlist else ("", "")
        if not ck:
            ck, _, _ = normalize_skill_v2(req_name)
        in_allowlist = (bool(ck and ck in allowed_keys) if allowlist else (a.get("match_classification") in ("exact", "mention_only")))
        ev = _classify_evidence_level(in_allowlist=in_allowlist, mapped_assessment=a)

        items.append(
            {
                "requirement": req_name,
                "type": req_type,
                "evidence_in_profile": ev,
            }
        )
    return items


def _reconcile_ai_requirements(
    ai_items: List[Dict[str, str]],
    profile: Optional[Dict[str, Any]],
    mapped: Dict[str, Any],
    secondary_flags: Optional[Set[str]] = None,
) -> List[Dict[str, str]]:
    """Ground AI-extracted requirements against candidate allowlist & junior secondary guard."""
    from core.claims_validator import build_skill_allowlist, resolve_term_to_canonical

    allowlist = build_skill_allowlist(profile)
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    sec_low = {s.lower() for s in (secondary_flags or set())}
    assess_by_key: Dict[str, Dict[str, Any]] = {}
    for a in (mapped.get("skill_assessments") or []):
        ck, _, _ = normalize_skill_v2(str(a.get("requirement") or ""))
        if ck:
            assess_by_key[ck] = a

    reconciled: List[Dict[str, str]] = []
    seen: Set[str] = set()
    for it in ai_items:
        req_name = str(it.get("requirement") or "").strip()
        if not req_name or _is_years_requirement_text(req_name):
            continue
        req_low = req_name.lower()
        if req_low in seen:
            continue
        seen.add(req_low)

        req_type = "nice_to_have" if req_low in sec_low else str(it.get("type") or "nice_to_have")
        ev = str(it.get("evidence_in_profile") or "no")

        ck, _ = resolve_term_to_canonical(req_name, allowlist)
        if not ck:
            ck, _, _ = normalize_skill_v2(req_name)
        in_allowlist = bool(ck and ck in allowed_keys)
        mapped_a = assess_by_key.get(ck)

        if in_allowlist:
            if ev == "no":
                ev = _classify_evidence_level(in_allowlist=True, mapped_assessment=mapped_a)
        elif ck:
            # Never trust LLM hallucinating "yes" when candidate allowlist lacks this skill
            if ev == "yes":
                ev = _classify_evidence_level(in_allowlist=False, mapped_assessment=mapped_a)

        reconciled.append(
            {
                "requirement": req_name,
                "type": req_type if req_type in VALID_REQUIREMENT_TYPES else "nice_to_have",
                "evidence_in_profile": ev if ev in VALID_EVIDENCE_LEVELS else "no",
            }
        )
    return reconciled


def analyze_requirements_with_ai(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    profile: Optional[Dict[str, Any]],
    mapped: Dict[str, Any],
    *,
    use_ai: bool = False,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
    secondary_flags: Optional[Set[str]] = None,
) -> Dict[str, Any]:
    """Analyze JD into must_have vs nice_to_have with profile evidence via Gemini (+1 retry) or deterministic fallback."""
    det_items = _deterministic_requirements_list(
        structured_jd,
        mapped,
        profile=profile,
        secondary_flags=secondary_flags,
    )
    meta: Dict[str, Any] = {
        "used_ai": False,
        "attempts": 0,
        "valid_schema": False,
        "fallback_used": True,
        "error": "",
    }

    if not use_ai or not ai_caller:
        return {"requirements": det_items, "meta": meta}

    from core.claims_validator import build_skill_allowlist

    allowlist = build_skill_allowlist(profile)
    allowlist_disp = ", ".join(allowlist.get("display_names") or []) or "none"
    jd_title = str((structured_jd or {}).get("job_title") or "")
    jd_text = str((structured_jd or {}).get("raw_text") or "")[:4000]

    base_prompt = (
        "Analyze the job description and classify every technical/functional requirement "
        "(do NOT include years-of-experience as a requirement item; years gaps are handled separately).\n"
        f"JOB TITLE: {jd_title}\n"
        f"JOB DESCRIPTION:\n{jd_text}\n\n"
        f"CANDIDATE VERIFIED ALLOWLIST SKILLS (ONLY skills present in profile): {allowlist_disp}\n\n"
        "Return STRICT JSON ONLY as a list of objects matching this exact schema:\n"
        '[{"requirement": "<skill or requirement>", "type": "must_have" | "nice_to_have", '
        '"evidence_in_profile": "yes" | "partial" | "no"}]\n'
        "Rules: mark 'no' if absent from candidate allowlist; never invent evidence; no prose outside JSON."
    )

    meta["used_ai"] = True
    parsed_items: Optional[List[Dict[str, str]]] = None
    last_err: Optional[str] = None

    for attempt in range(1, 3):  # Initial attempt + max 1 retry on invalid JSON/schema
        meta["attempts"] = attempt
        prompt = (
            base_prompt
            if attempt == 1
            else (
                f"{base_prompt}\n\n"
                f"PREVIOUS RESPONSE INVALID ({last_err}). "
                "Retry: return ONLY a valid JSON array where each element has keys "
                "'requirement', 'type' ('must_have' or 'nice_to_have'), and "
                "'evidence_in_profile' ('yes', 'partial', or 'no')."
            )
        )
        try:
            raw_resp = ai_caller(prompt)
            parsed_items, last_err = validate_requirements_json_schema(raw_resp)
            if parsed_items is not None:
                meta["valid_schema"] = True
                meta["fallback_used"] = False
                break
        except Exception as exc:
            last_err = str(exc)

    if parsed_items is not None:
        reconciled = _reconcile_ai_requirements(
            parsed_items, profile, mapped, secondary_flags=secondary_flags
        )
        # Merge any critical mandatory JD skills missed by LLM so no must_have gap slips through
        seen_low = {it["requirement"].lower() for it in reconciled}
        for dt in det_items:
            if dt["requirement"].lower() not in seen_low and dt["type"] == "must_have":
                reconciled.append(dt)
                seen_low.add(dt["requirement"].lower())
        return {"requirements": reconciled, "meta": meta}

    meta["error"] = last_err or "invalid JSON schema"
    return {"requirements": det_items, "meta": meta}


def compute_knockouts(
    requirements_analysis: Sequence[Dict[str, Any]],
    *,
    secondary_flags: Optional[Set[str]] = None,
) -> List[str]:
    """Return unique must-have requirements lacking profile evidence (`evidence_in_profile == 'no'`)."""
    sec_low = {s.lower() for s in (secondary_flags or set())}
    knockouts: List[str] = []
    seen: Set[str] = set()
    for item in (requirements_analysis or []):
        if not isinstance(item, dict):
            continue
        req = str(item.get("requirement") or "").strip()
        if not req or _is_years_requirement_text(req):
            continue
        req_type = str(item.get("type") or "").strip().lower()
        ev = str(item.get("evidence_in_profile") or "").strip().lower()
        if req_type == "must_have" and ev == "no" and req.lower() not in sec_low:
            key = req.lower()
            if key not in seen:
                seen.add(key)
                knockouts.append(req)
    return knockouts


def format_knockout_badge_html(
    knockouts: Optional[Sequence[str]],
    experience_gap: Optional[Dict[str, Any]] = None,
    *,
    compact: bool = False,
    cap_applied: Optional[int] = None,
) -> str:
    """Render accessible, dark-theme UI HTML for missing must-have knockouts and years gap info."""
    parts: List[str] = []
    ko_list = [str(k).strip() for k in (knockouts or []) if str(k or "").strip()]
    if ko_list:
        cap_note = f" (match score capped at {int(cap_applied)}%)" if cap_applied is not None else ""
        cls = "knockout-badge-box compact" if compact else "knockout-badge-box"
        parts.append(
            f'<div class="{cls}">'
            f'<div class="ko-title">⚠️ Missing must-have: {html.escape(", ".join(ko_list))}</div>'
            f'<div class="ko-note">{html.escape(LOW_ODDS_HONEST_NOTE)}{html.escape(cap_note)}</div>'
            f'</div>'
        )
    if isinstance(experience_gap, dict) and experience_gap.get("text"):
        parts.append(
            f'<div class="exp-gap-info-line">ℹ️ {html.escape(str(experience_gap["text"]))}</div>'
        )
    return "".join(parts)

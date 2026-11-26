"""Canonical candidate evidence profile builder.

Consolidates skills, verified timeline intervals (without double-counting overlaps
or confusing projects/internships with full-time work), education, certifications,
and demonstrated activity evidence without modifying or fabricating candidate facts.
"""
from datetime import date, datetime
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from core.job_fit.skill_relations import (
    extract_activity_facets,
    extract_skills_from_text_v2,
    normalize_skill_v2,
)
from core.resume_optimizer import (
    _EXP_DATE_RANGE_RE,
    _PROJ_GUARDRAIL_RE,
    _SKILL_GUARDRAIL_LINE_RE,
    _parse_date_point,
    build_skill_evidence_inventory,
    deduplicate_projects,
    filter_non_confidential_projects,
    normalize_education_entries,
    normalize_experience_entries,
    redact_confidential_resume_text,
)

# Map resume_optimizer evidence categories to Task 10 internal strength labels
_EVIDENCE_STRENGTH_MAP = {
    "professional": "Strong",
    "project": "Moderate",
    "education": "Moderate",
    "profile_listed": "Limited",
}

_EDU_DEGREE_RANK = [
    ("doctorate", 4, re.compile(r"\b(?:ph\.?\s*d|doctorate|doctoral)\b", re.I)),
    ("masters", 3, re.compile(r"\b(?:master|m\.?\s*tech|m\.?\s*sc|m\.?\s*e\b|mba|mca|m\.?\s*com|m\.?\s*a\b|post[\s-]?graduate)\b", re.I)),
    ("bachelors", 2, re.compile(r"\b(?:bachelor|b\.?\s*tech|b\.?\s*e\b|b\.?\s*sc|bca|bba|b\.?\s*com|b\.?\s*a\b|bs\b|ba\b)\b", re.I)),
    ("associate_diploma", 1, re.compile(r"\b(?:associate|diploma|polytechnic)\b", re.I)),
    ("secondary", 0, re.compile(r"\b(?:high\s+school|higher\s+secondary|senior\s+secondary|hsc|ssc|class\s+x)\b", re.I)),
]

_DEGREE_FIELD_HINTS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Computer Science / Software Engineering", ("computer science", "software engineering", "computer applications", "information technology", "computing", "cse", "bca", "mca")),
    ("Data Science / AI / Statistics", ("data science", "artificial intelligence", "machine learning", "statistics", "analytics", "mathematics")),
    ("Mathematics / Engineering", ("mathematics", "engineering", "electronics", "electrical")),
    ("Finance / Accounting / Economics", ("finance", "accounting", "economics", "commerce", "chartered accountancy")),
    ("Business / Marketing", ("business", "marketing", "management", "mba", "bba")),
    ("Healthcare / Nursing / Life Sciences", ("nursing", "healthcare", "medicine", "pharmacy", "biology")),
]

_CERT_DETECT_RE = re.compile(
    r"\b(?:cpa|cfa|pmp|cissp|csm|registered\s+nurse|aws\s+certified(?:\s+[a-z\s]+)?|chartered\s+accountant)\b",
    re.I,
)


def _to_month_index(ym: Tuple[int, int]) -> int:
    return ym[0] * 12 + (ym[1] - 1)


def _resolve_point(pt: Optional[Tuple[int, int]], ref_date: date) -> Optional[Tuple[int, int]]:
    if pt is None:
        return None
    if pt[0] >= 9999:
        return (ref_date.year, ref_date.month)
    return pt


def _match_single_work_type(text: str) -> Optional[str]:
    low = str(text or "").strip().lower()
    if not low:
        return None
    has_intern = bool(re.search(r"\b(?:intern|internship|trainee|apprentice)\b", low))
    has_free = bool(re.search(r"\b(?:freelance|contract(?:or)?|consultant)\b", low))
    has_pt = bool(re.search(r"\b(?:part[- ]?time)\b", low))
    has_ft = bool(re.search(r"\b(?:full[- ]?time)\b", low))
    if has_ft and not (has_intern or has_free or has_pt):
        return "full_time"
    if has_intern:
        return "internship"
    if has_free:
        return "freelance"
    if has_pt:
        return "part_time"
    if has_ft:
        return "full_time"
    return None


def _classify_work_type(label: str, role_title: str = "") -> str:
    return _match_single_work_type(label) or _match_single_work_type(role_title) or "full_time"


def _extract_experience_segments(exp: Dict[str, Any], ref_date: date) -> List[Dict[str, Any]]:
    """Extract dated or undated typed segments from one employment entry."""
    segments: List[Dict[str, Any]] = []
    role = str(exp.get("role") or "")
    emp_type = str(exp.get("employment_type") or "")
    period = str(exp.get("period") or "")

    # 1. Explicit transitions list
    for tr in (exp.get("transitions") or []):
        if not isinstance(tr, dict):
            continue
        sp = _resolve_point(_parse_date_point(tr.get("start_date", ""), is_end=False), ref_date)
        ep = _resolve_point(_parse_date_point(tr.get("end_date", ""), is_end=True), ref_date)
        tr_emp = str(tr.get("employment_type") or "").strip()
        tr_role = str(tr.get("role") or "").strip()
        wtype = _match_single_work_type(tr_emp) or _match_single_work_type(tr_role) or _classify_work_type(emp_type, role)
        segments.append({"start": sp, "end": ep, "work_type": wtype})
    if segments:
        return segments

    # 2. Composite pipe/dot segments inside period (e.g. "Internship: Nov 2025 - Jan 2026 | Full-Time: Feb 2026 - Present")
    if period:
        for seg in re.split(r"\s*[|·]\s*", period):
            m_rng = _EXP_DATE_RANGE_RE.search(seg)
            if m_rng:
                sp = _resolve_point(_parse_date_point(m_rng.group(1), is_end=False), ref_date)
                ep = _resolve_point(_parse_date_point(m_rng.group(2), is_end=True), ref_date)
                wtype = _classify_work_type(seg.split(":", 1)[0] if ":" in seg else emp_type, role)
                segments.append({"start": sp, "end": ep, "work_type": wtype})
        if segments:
            return segments

    # 3. Direct start_date / end_date
    sp_main = _resolve_point(_parse_date_point(exp.get("start_date", ""), is_end=False), ref_date)
    ep_main = _resolve_point(_parse_date_point(exp.get("end_date", ""), is_end=True), ref_date)
    wtype = _classify_work_type(emp_type or period, role)
    segments.append({"start": sp_main, "end": ep_main, "work_type": wtype})
    return segments


def _extract_certifications(profile: Dict[str, Any]) -> List[Dict[str, Any]]:
    certs: List[Dict[str, Any]] = []
    seen: Set[str] = set()

    for raw in (profile.get("certifications") or profile.get("licenses") or []):
        name = str(raw.get("name") if isinstance(raw, dict) else raw or "").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            certs.append({"name": name, "source": "profile"})

    # Scan Certifications section in resume_text if present
    rt = str(profile.get("resume_text") or "")
    if rt:
        m_sec = re.search(
            r"(?im)^[ \t]*(?:\d+[\.\)]\s*)?(?:certifications?|licenses?(?:\s*&\s*certifications?)?)\s*[:\-–—]?\s*$\n(.*?)(?=\n[ \t]*(?:education|experience|skills|projects|summary)\b|\Z)",
            rt,
            re.DOTALL,
        )
        if m_sec:
            for ln in m_sec.group(1).splitlines():
                clean = ln.strip("•-*‣▪ \t")
                if clean and len(clean) <= 100 and not _SKILL_GUARDRAIL_LINE_RE.search(clean) and clean.lower() not in seen:
                    seen.add(clean.lower())
                    certs.append({"name": clean, "source": "resume_text"})
        for m in _CERT_DETECT_RE.finditer(rt):
            c_name = m.group(0).strip()
            if c_name.lower() not in seen and not _SKILL_GUARDRAIL_LINE_RE.search(rt[max(0, m.start() - 40):m.end() + 20]):
                seen.add(c_name.lower())
                certs.append({"name": c_name, "source": "resume_text"})
    return certs


def _classify_education_entry(edu: Dict[str, Any]) -> Dict[str, Any]:
    deg = str(edu.get("degree") or "").strip()
    fld = str(edu.get("field") or "").strip()
    inst = str(edu.get("institution") or "").strip()
    combined = f"{deg} {fld}".strip()
    low = combined.lower()

    lvl = "unknown"
    rank = -1
    for nm, rk, rx in _EDU_DEGREE_RANK:
        if rx.search(combined):
            lvl, rank = nm, rk
            break

    inferred_fields: List[str] = []
    for f_lbl, f_terms in _DEGREE_FIELD_HINTS:
        if any(re.search(rf"\b{re.escape(ft)}\b", low) for ft in f_terms):
            inferred_fields.append(f_lbl)
    if not inferred_fields:
        # Capture non-stem or explicit specialization so e.g. B.A. History is never treated as CS
        if re.search(r"\b(?:b\.?\s*a\.?|m\.?\s*a\.?|bachelor\s+of\s+arts|master\s+of\s+arts)\b", low):
            inferred_fields.append("Arts / Humanities")
        elif re.search(r"\b(?:b\.?\s*com\.?|m\.?\s*com\.?|bachelor\s+of\s+commerce)\b", low):
            inferred_fields.append("Finance / Accounting / Economics")
        m_in_fld = re.search(r"\b(?:in|of)\s+([a-z][a-z\s&]{2,35})$", low)
        if m_in_fld and m_in_fld.group(1).strip() not in {"science", "arts", "engineering", "technology"}:
            inferred_fields.append(m_in_fld.group(1).strip().title())
        elif fld:
            inferred_fields.append(fld)

    status_low = str(edu.get("status") or "").lower()
    year_low = str(edu.get("year") or "").lower()
    is_pursuing = bool(edu.get("is_current")) or any(
        k in f"{status_low} {year_low}" for k in ("pursuing", "ongoing", "expected", "in progress", "present")
    )
    has_grad_year = bool(re.search(r"\b(?:19|20)\d{2}\b", f"{edu.get('end_date', '')} {edu.get('year', '')}"))
    if is_pursuing:
        completion_status = "pursuing"
    elif has_grad_year or "completed" in status_low or "graduated" in status_low:
        completion_status = "completed"
    else:
        completion_status = "unverified"

    return {
        **edu,
        "normalized_level": lvl,
        "level_rank": rank,
        "inferred_fields": inferred_fields,
        "completion_status": completion_status,
        "has_institution": bool(inst),
    }


def _fallback_parse_resume_sections(resume_text: str) -> Dict[str, Any]:
    """Minimal safe extraction when structured profile lists are missing, without inventing facts."""
    out: Dict[str, Any] = {"experience": [], "education": []}
    if not resume_text:
        return out
    lines = [ln.strip() for ln in resume_text.splitlines() if ln.strip()]
    # Only extract explicit Education lines if structured education is empty
    in_edu = False
    for ln in lines:
        low = ln.lower().rstrip(":- ")
        if low in ("education", "academic background", "qualifications"):
            in_edu = True
            continue
        if in_edu and low in ("experience", "work experience", "professional experience", "skills", "projects", "certifications"):
            in_edu = False
            continue
        if in_edu:
            for _, _, rx in _EDU_DEGREE_RANK:
                if rx.search(ln):
                    yr_m = re.search(r"\b((?:19|20)\d{2})\b", ln)
                    out["education"].append({
                        "degree": ln[:90],
                        "institution": "",
                        "year": yr_m.group(1) if yr_m else ("Currently Pursuing" if "pursuing" in low else ""),
                        "is_current": "pursuing" in low,
                    })
                    break
    return out


def build_candidate_evidence_profile(
    profile: Optional[Dict[str, Any]],
    *,
    reference_date: Optional[date] = None,
) -> Dict[str, Any]:
    """Build the unified canonical candidate evidence profile without mutating input."""
    p = profile if isinstance(profile, dict) else {}
    ref_date = reference_date or date.today()
    resume_text = redact_confidential_resume_text(str(p.get("resume_text") or ""), p)
    fallback_parsed = _fallback_parse_resume_sections(resume_text)

    # 1. Unified Skill Evidence Inventory (reusing resume_optimizer + extending cross-domain)
    base_inv = build_skill_evidence_inventory(p)
    skill_inventory: Dict[str, Dict[str, Any]] = {}
    for raw_k, entry in base_inv.items():
        # Re-normalize key with v2 in case extended catalog maps it more specifically
        ck, cdisp, cfac = normalize_skill_v2(entry.get("display_name") or raw_k)
        final_k = ck or raw_k
        prim = entry.get("primary_evidence") or "profile_listed"
        strength = _EVIDENCE_STRENGTH_MAP.get(prim, "Limited")
        skill_inventory[final_k] = {
            **entry,
            "key": final_k,
            "facet": cfac or entry.get("facet", "tools"),
            "evidence_strength": strength,
            "is_demonstrated": strength in ("Strong", "Moderate"),
            "skill_level": entry.get("skill_level") or "unrated",
        }

    # Scan experience, non-confidential projects, education, and safe skills for extended domain tokens
    clean_exps = normalize_experience_entries(
        [e for e in (p.get("experience") or []) if isinstance(e, dict)],
        sort_reverse_chrono=True,
    )
    clean_projs = deduplicate_projects(
        filter_non_confidential_projects([pr for pr in (p.get("projects") or []) if isinstance(pr, dict)], p)
    )
    raw_edu = [e for e in (p.get("education") or []) if isinstance(e, dict)]
    if not raw_edu and fallback_parsed["education"]:
        raw_edu = fallback_parsed["education"]
    clean_edus = [_classify_education_entry(e) for e in normalize_education_entries(raw_edu, sort_reverse_chrono=True)]
    certifications = _extract_certifications(p)

    def _merge_extended_hit(ck: str, cdisp: str, cfac: str, ev_type: str, src_name: str, detail: str) -> None:
        tier_order = {"professional": 4, "project": 3, "education": 2, "profile_listed": 1}
        existing = skill_inventory.get(ck)
        if not existing:
            strength = _EVIDENCE_STRENGTH_MAP.get(ev_type, "Limited")
            skill_inventory[ck] = {
                "key": ck,
                "display_name": cdisp,
                "literal_variants": [cdisp],
                "facet": cfac,
                "evidence_types": [ev_type],
                "primary_evidence": ev_type,
                "evidence_strength": strength,
                "is_demonstrated": strength in ("Strong", "Moderate"),
                "sources": [{"category": ev_type, "source": src_name, "detail": detail}],
                "skill_level": "unrated",
                "proficiency_note": "",
            }
            return
        if ev_type not in existing["evidence_types"]:
            existing["evidence_types"].append(ev_type)
            existing["evidence_types"].sort(key=lambda t: tier_order.get(t, 0), reverse=True)
        if tier_order.get(ev_type, 0) > tier_order.get(existing["primary_evidence"], 0):
            existing["primary_evidence"] = ev_type
            existing["evidence_strength"] = _EVIDENCE_STRENGTH_MAP.get(ev_type, "Limited")
            existing["is_demonstrated"] = existing["evidence_strength"] in ("Strong", "Moderate")
        if not any((s["category"], s["source"]) == (ev_type, src_name) for s in existing["sources"]):
            existing["sources"].append({"category": ev_type, "source": src_name, "detail": detail})

    for exp in clean_exps:
        src_lbl = " — ".join(v for v in (exp.get("company"), exp.get("role")) if v) or "Professional Experience"
        for ln in [exp.get("role", "")] + list(exp.get("bullets") or []):
            if not ln or _SKILL_GUARDRAIL_LINE_RE.search(ln):
                continue
            for ck, cdisp, cfac in extract_skills_from_text_v2(ln):
                _merge_extended_hit(ck, cdisp, cfac, "professional", src_lbl, "Verified in employment bullets")

    for prj in clean_projs:
        pname = prj.get("name") or "Project"
        for ln in [prj.get("stack", "")] + list(prj.get("bullets") or []):
            if not ln or _PROJ_GUARDRAIL_RE.search(ln):
                continue
            for ck, cdisp, cfac in extract_skills_from_text_v2(ln):
                _merge_extended_hit(ck, cdisp, cfac, "project", pname, "Demonstrated in project work")

    for sk in (p.get("skills") or []):
        if isinstance(sk, str) and sk.strip():
            ck, cdisp, cfac = normalize_skill_v2(sk)
            if ck:
                _merge_extended_hit(ck, cdisp, cfac, "profile_listed", "Master Profile Skills", "Explicitly listed by candidate")

    for cert in certifications:
        for ck, cdisp, cfac in extract_skills_from_text_v2(cert["name"]):
            _merge_extended_hit(ck, cdisp, cfac, "education", cert["name"], "Supported by certification")

    # 2. Verified Experience Timeline (Interval Union — no double counting, internships != full-time)
    ft_months: Set[int] = set()
    intern_months: Set[int] = set()
    freelance_months: Set[int] = set()
    part_time_months: Set[int] = set()
    all_prof_months: Set[int] = set()
    latest_end_idx: Optional[int] = None
    missing_dates_count = 0
    role_entries_analyzed: List[Dict[str, Any]] = []

    for exp in clean_exps:
        segs = _extract_experience_segments(exp, ref_date)
        entry_months: Set[int] = set()
        entry_work_types: Set[str] = set()
        has_valid_dates = False
        for seg in segs:
            sp, ep, wtype = seg["start"], seg["end"], seg["work_type"]
            entry_work_types.add(wtype)
            if sp and ep:
                s_idx = _to_month_index(sp)
                e_idx = max(s_idx, _to_month_index(ep))
                has_valid_dates = True
                span = set(range(s_idx, e_idx + 1))
                entry_months.update(span)
                all_prof_months.update(span)
                if latest_end_idx is None or e_idx > latest_end_idx:
                    latest_end_idx = e_idx
                if wtype == "internship":
                    intern_months.update(span)
                elif wtype == "freelance":
                    freelance_months.update(span)
                elif wtype == "part_time":
                    part_time_months.update(span)
                else:
                    ft_months.update(span)
        if not has_valid_dates:
            missing_dates_count += 1
        role_entries_analyzed.append({
            "company": exp.get("company", ""),
            "role": exp.get("role", ""),
            "work_types": sorted(entry_work_types),
            "verified_months": len(entry_months),
            "month_indices": entry_months,
            "has_valid_dates": has_valid_dates,
            "bullets": list(exp.get("bullets") or []),
            "skills": [ck for ck, _, _ in extract_skills_from_text_v2(
                " ".join([exp.get("role", "")] + list(exp.get("bullets") or []))
            )],
        })

    # Effective years: full-time = 1.0x, freelance = 0.75x, part-time = 0.6x, internship = 0.5x
    # Overlapping months across categories credit the higher tier once (never double-counted).
    weighted_months = 0.0
    for m_idx in all_prof_months:
        if m_idx in ft_months:
            weighted_months += 1.0
        elif m_idx in freelance_months:
            weighted_months += 0.75
        elif m_idx in part_time_months:
            weighted_months += 0.60
        elif m_idx in intern_months:
            weighted_months += 0.50

    dates_verified = bool(all_prof_months)
    raw_scalar_years = p.get("experience_years")
    scalar_years: Optional[float] = None
    if raw_scalar_years is not None and str(raw_scalar_years).strip() != "":
        try:
            scalar_years = max(0.0, float(raw_scalar_years))
        except (TypeError, ValueError):
            scalar_years = None

    effective_years: Optional[float]
    if dates_verified:
        effective_years = round(weighted_months / 12.0, 2)
    elif scalar_years is not None:
        effective_years = round(scalar_years, 2)
    elif not clean_exps and (clean_projs or clean_edus) and not re.search(r"\b(?:work|professional)\s+experience\b", resume_text, re.I):
        # Structured graduate/project-only profile with zero listed employment entries -> 0.0 yrs
        effective_years = 0.0
    else:
        effective_years = None

    ref_month_idx = ref_date.year * 12 + (ref_date.month - 1)
    recency_months = max(0, ref_month_idx - latest_end_idx) if latest_end_idx is not None else None

    # 3. Demonstrated Activity Statements (strictly from verified work & projects; never skill lists)
    activity_evidence: List[Dict[str, Any]] = []
    seen_acts: Set[str] = set()

    for exp in clean_exps:
        src_lbl = " — ".join(v for v in (exp.get("company"), exp.get("role")) if v) or "Professional Experience"
        wtype = _classify_work_type(exp.get("employment_type", "") or exp.get("period", ""), exp.get("role", ""))
        src_type = "professional_internship" if wtype == "internship" else "professional_full_time"
        for b in (exp.get("bullets") or []):
            if not b or _SKILL_GUARDRAIL_LINE_RE.search(b):
                continue
            sig = re.sub(r"[^a-z0-9]", "", b.lower())
            if sig and sig not in seen_acts:
                seen_acts.add(sig)
                activity_evidence.append({
                    "id": f"act_{len(activity_evidence) + 1}",
                    "text": b,
                    "source_type": src_type,
                    "source_label": src_lbl,
                    "facets": extract_activity_facets(b),
                    "skills": {ck for ck, _, _ in extract_skills_from_text_v2(b)},
                    "weight": 0.85 if wtype == "internship" else 1.0,
                })

    for prj in clean_projs:
        pname = prj.get("name") or "Project"
        for b in (prj.get("bullets") or []):
            if not b or _PROJ_GUARDRAIL_RE.search(b) or _SKILL_GUARDRAIL_LINE_RE.search(b):
                continue
            sig = re.sub(r"[^a-z0-9]", "", b.lower())
            if sig and sig not in seen_acts:
                seen_acts.add(sig)
                activity_evidence.append({
                    "id": f"act_{len(activity_evidence) + 1}",
                    "text": b,
                    "source_type": "project",
                    "source_label": pname,
                    "facets": extract_activity_facets(b),
                    "skills": {ck for ck, _, _ in extract_skills_from_text_v2(b)},
                    "weight": 0.70,
                })

    # 4. Profile Data Quality & Conflict Detection
    quality_issues: List[str] = []
    if not clean_exps and not clean_projs:
        quality_issues.append("No structured work experience or project descriptions provided in profile.")
    if clean_exps and missing_dates_count > 0:
        quality_issues.append(f"Employment dates are missing on {missing_dates_count} experience entry/entries; tenure cannot be fully verified.")
    if dates_verified and scalar_years is not None and abs((len(all_prof_months) / 12.0) - scalar_years) > 1.5:
        quality_issues.append(
            f"Profile experience_years ({scalar_years:g}y) differs from verified employment dates ({len(all_prof_months) / 12.0:.1f}y)."
        )
    if any(not e.get("has_institution") for e in clean_edus) or any(e.get("completion_status") == "unverified" for e in clean_edus):
        quality_issues.append("Education entry is missing institution or graduation status/year.")
    sparse_projs = sum(1 for pr in clean_projs if not (pr.get("bullets") or []))
    if sparse_projs > 0:
        quality_issues.append(f"{sparse_projs} project(s) lack implementation descriptions.")

    return {
        "raw_profile": p,
        "base_role": str(p.get("base_role") or "").strip(),
        "location": p.get("location"),
        "work_preferences": p.get("work_preferences") if isinstance(p.get("work_preferences"), dict) else {},
        "work_authorization": p.get("work_authorization") or (p.get("additional") or {}).get("work_authorization", ""),
        "skill_inventory": skill_inventory,
        "experience_entries": clean_exps,
        "role_entries_analyzed": role_entries_analyzed,
        "experience_timeline": {
            "dates_verified": dates_verified,
            "total_professional_months": len(all_prof_months),
            "full_time_months": len(ft_months),
            "internship_months": len(intern_months),
            "freelance_months": len(freelance_months),
            "part_time_months": len(part_time_months),
            "effective_years": effective_years,
            "scalar_years": scalar_years,
            "missing_dates_count": missing_dates_count,
            "recency_months": recency_months,
        },
        "projects": clean_projs,
        "education": clean_edus,
        "certifications": certifications,
        "activity_evidence": activity_evidence,
        "data_quality": {
            "has_structured_experience": bool(clean_exps),
            "has_verified_dates": dates_verified,
            "has_projects": bool(clean_projs),
            "has_education": bool(clean_edus),
            "has_activity_bullets": bool(activity_evidence),
            "issues": quality_issues,
        },
    }

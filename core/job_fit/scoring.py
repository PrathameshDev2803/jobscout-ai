"""Transparent 5-dimensional scoring, adaptive weighting, confidence & explainability."""
import copy
from typing import Any, Dict, List, Optional, Set, Tuple

from core.job_fit.knockout import DEFAULT_KNOCKOUT_SCORE_CAP, resolve_knockout_score_cap
from core.job_fit.skill_relations import extract_skills_from_text_v2, normalize_skill_v2

METHODOLOGY_VERSION = "2.0.0"

DEFAULT_DIMENSION_WEIGHTS: Dict[str, float] = {
    "skill_match": 0.30,
    "evidence_match": 0.25,
    "experience_alignment": 0.20,
    "responsibility_alignment": 0.15,
    "education_alignment": 0.10,
}


def _compute_adaptive_weights(
    structured_jd: Dict[str, Any],
    base_weights: Optional[Dict[str, float]] = None,
) -> Dict[str, float]:
    """Adjust dimension importance based on actual JD structure (zero job-specific hardcoding)."""
    w = dict(DEFAULT_DIMENSION_WEIGHTS)
    if isinstance(base_weights, dict):
        for k, v in base_weights.items():
            if k in w:
                try:
                    w[k] = max(0.0, float(v))
                except (TypeError, ValueError):
                    pass

    # If base weights were explicitly customized, keep ratios untouched
    if base_weights:
        total = sum(w.values()) or 1.0
        return {k: round(v / total, 4) for k, v in w.items()}

    has_mand_edu = any(e.get("is_mandatory") for e in (structured_jd.get("education_requirements") or []))
    has_mand_cert = any(c.get("is_mandatory") for c in (structured_jd.get("certifications_licenses") or []))
    exp_req = structured_jd.get("experience_requirement") or {}
    min_yrs = exp_req.get("min_years")
    seniority = structured_jd.get("seniority_level") or "unspecified"

    if has_mand_edu or has_mand_cert:
        w["education_alignment"] = 0.18
        w["skill_match"] = 0.27
        w["evidence_match"] = 0.23
        w["experience_alignment"] = 0.18
        w["responsibility_alignment"] = 0.14
    elif seniority in ("senior", "lead_staff") or (min_yrs is not None and min_yrs >= 4):
        w["experience_alignment"] = 0.25
        w["responsibility_alignment"] = 0.20
        w["skill_match"] = 0.25
        w["evidence_match"] = 0.22
        w["education_alignment"] = 0.08
    elif seniority in ("intern", "entry_junior") or (min_yrs is not None and min_yrs <= 1):
        w["experience_alignment"] = 0.14
        w["skill_match"] = 0.32
        w["evidence_match"] = 0.28
        w["responsibility_alignment"] = 0.16
        w["education_alignment"] = 0.10

    total = sum(w.values()) or 1.0
    return {k: round(v / total, 4) for k, v in w.items()}


def assess_junior_secondary_gaps(
    structured_jd: Dict[str, Any],
    skill_assessments: List[Dict[str, Any]],
    candidate_profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Identify when a reasonable junior role is only missing secondary technologies so it is flagged, not rejected."""
    jd = structured_jd or {}
    seniority = jd.get("seniority_level") or "unspecified"
    exp_req = jd.get("experience_requirement") or {}
    min_yrs = exp_req.get("min_years")
    role_family = jd.get("role_family") or "general"
    is_junior_role = (
        seniority in ("intern", "entry_junior")
        or (min_yrs is not None and min_yrs <= 2.0 and seniority not in ("senior", "lead_staff"))
    )

    if not is_junior_role or not skill_assessments:
        return {
            "is_junior_role": is_junior_role,
            "has_core_alignment": False,
            "only_secondary_missing": False,
            "secondary_req_ids": set(),
            "flagged_secondary_skills": [],
            "missing_core_skills": [],
            "advisory": "",
        }

    title_skill_keys: Set[str] = {
        ck for ck, _, _ in extract_skills_from_text_v2(str(jd.get("job_title") or ""))
    }
    req_by_id: Dict[str, Dict[str, Any]] = {
        r.get("req_id", ""): r for r in (jd.get("requirements") or []) if r.get("req_id")
    }

    core_items: List[Dict[str, Any]] = []
    secondary_items: List[Dict[str, Any]] = []

    for a in skill_assessments:
        rid = a.get("req_id") or ""
        req_meta = req_by_id.get(rid) or {}
        rk, _, facet = normalize_skill_v2(a.get("requirement") or "")
        src_sec = req_meta.get("source_section") or ""
        tier = a.get("tier") or req_meta.get("tier") or "important"
        is_title_skill = bool(rk and rk in title_skill_keys)

        is_secondary = False
        if not is_title_skill:
            if tier == "preferred" or a.get("mandatory_or_preferred") == "preferred":
                is_secondary = True
            elif facet in ("cloud_devops", "tools", "concepts") and role_family not in ("devops_cloud", "qa_testing"):
                is_secondary = True
            elif src_sec in ("body", "responsibilities", "extracted_skills") and facet not in ("backend", "frontend", "data_ai"):
                is_secondary = True

        if is_secondary:
            secondary_items.append(a)
        else:
            core_items.append(a)

    # Also treat non-title secondary frameworks/caches as secondary once the candidate clearly hits core stack
    matched_core = [
        a for a in core_items
        if a.get("match_classification") in ("exact", "mention_only", "closely_related")
    ]
    exact_core = [
        a for a in core_items
        if a.get("match_classification") in ("exact", "mention_only")
    ]
    # If core has e.g. PHP+MySQL+JS+HTML+CSS matched and 1-2 non-title secondary DB/framework siblings (Redis/GraphQL/etc.)
    # are missing, keep primary/title skills in core and move non-title auxiliary missing items to secondary
    if len(exact_core) >= 2:
        refined_core: List[Dict[str, Any]] = []
        for a in core_items:
            rk, _, facet = normalize_skill_v2(a.get("requirement") or "")
            is_title_skill = bool(rk and rk in title_skill_keys)
            if (
                not is_title_skill
                and a.get("match_classification") in ("missing", "transferable")
                and len(exact_core) >= len(core_items) / 2.0
                and rk in {"redis", "graphql", "typescript", "nextjs", "laravel", "mongodb", "sqlite", "redux", "sass"}
            ):
                secondary_items.append(a)
            else:
                refined_core.append(a)
        core_items = refined_core
        matched_core = [
            a for a in core_items
            if a.get("match_classification") in ("exact", "mention_only", "closely_related")
        ]
        exact_core = [
            a for a in core_items
            if a.get("match_classification") in ("exact", "mention_only")
        ]

    if core_items:
        has_core_alignment = bool(exact_core) and (len(matched_core) / len(core_items) >= 0.5)
    else:
        has_core_alignment = any(
            a.get("match_classification") in ("exact", "mention_only") for a in skill_assessments
        )

    missing_core = [
        a["requirement"] for a in core_items if a.get("match_classification") == "missing"
    ]
    flagged_secondary = (
        [
            a["requirement"]
            for a in secondary_items
            if a.get("match_classification") in ("missing", "transferable")
        ]
        if (is_junior_role and has_core_alignment and not missing_core)
        else []
    )
    only_secondary_missing = bool(is_junior_role and has_core_alignment and flagged_secondary and not missing_core)
    advisory = (
        f"Reasonable junior role: core stack aligns; missing secondary technologies flagged (not rejected): {', '.join(flagged_secondary)}."
        if only_secondary_missing
        else ""
    )
    return {
        "is_junior_role": is_junior_role,
        "has_core_alignment": has_core_alignment,
        "only_secondary_missing": only_secondary_missing,
        "secondary_req_ids": {a.get("req_id") for a in secondary_items if a.get("req_id")},
        "flagged_secondary_skills": flagged_secondary,
        "missing_core_skills": missing_core,
        "advisory": advisory,
    }


def _score_skill_dimension(
    skill_assessments: List[Dict[str, Any]],
    junior_gap_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not skill_assessments:
        return {
            "score": None,
            "status": "unavailable_in_jd",
            "evidence": [],
            "gaps": [],
            "explanation": "No explicit technical or domain skills were extracted from the job description.",
        }

    j_info = junior_gap_info or {}
    only_sec = bool(j_info.get("only_secondary_missing"))
    sec_ids: Set[str] = set(j_info.get("secondary_req_ids") or set())

    def _eff_weight(a: Dict[str, Any]) -> float:
        w = float(a["importance"])
        if only_sec and a.get("req_id") in sec_ids and a.get("match_classification") in ("missing", "transferable"):
            return w * 0.35
        return w

    total_w = sum(_eff_weight(a) for a in skill_assessments) or 1.0
    earned = sum(_eff_weight(a) * a["skill_credit"] for a in skill_assessments)
    raw_score = 100.0 * earned / total_w

    mand_items = [
        a for a in skill_assessments
        if a["mandatory_or_preferred"] == "mandatory"
        and not (only_sec and a.get("req_id") in sec_ids)
    ]
    if mand_items:
        mand_earned = sum(a["skill_credit"] for a in mand_items) / len(mand_items)
        if mand_earned < 0.5:
            raw_score *= 0.85

    score = round(max(0.0, min(100.0, raw_score)), 1)
    exact_hits = [a["requirement"] for a in skill_assessments if a["match_classification"] in ("exact", "mention_only")]
    partial_hits = [a["requirement"] for a in skill_assessments if a["match_classification"] in ("closely_related", "transferable")]
    missing = [a["requirement"] for a in skill_assessments if a["match_classification"] == "missing"]
    listed_only = [a["requirement"] for a in skill_assessments if a["match_classification"] == "mention_only"]

    expl_parts = [f"{len(exact_hits)} exact skill match(es)"]
    if partial_hits:
        expl_parts.append(f"{len(partial_hits)} related/transferable")
    if listed_only:
        expl_parts.append(f"{len(listed_only)} listed without proof")
    if missing:
        expl_parts.append(f"{len(missing)} missing")

    gaps = [a["gap_or_uncertainty"] for a in skill_assessments if a["gap_or_uncertainty"]]
    evidence = [f"{a['requirement']}: {a['explanation']}" for a in skill_assessments if a["match_classification"] != "missing"]
    return {
        "score": score,
        "status": "evaluated",
        "evidence": evidence[:8],
        "gaps": gaps[:8],
        "explanation": "; ".join(expl_parts) + ".",
        "matched_exact": exact_hits,
        "matched_partial": partial_hits,
        "listed_only": listed_only,
        "missing": missing,
    }


def _score_evidence_dimension(assessments: List[Dict[str, Any]], candidate_profile: Dict[str, Any]) -> Dict[str, Any]:
    if not assessments:
        return {
            "score": None,
            "status": "unavailable_in_jd",
            "evidence": [],
            "gaps": [],
            "explanation": "No structured requirements extracted to evaluate evidence strength.",
        }

    total_w = sum(a["importance"] for a in assessments) or 1.0
    earned = sum(a["importance"] * a.get("evidence_credit", 0.0) for a in assessments)
    score = round(max(0.0, min(100.0, 100.0 * earned / total_w)), 1)

    counts = {"Strong": 0, "Moderate": 0, "Limited": 0, "Missing": 0}
    for a in assessments:
        st = a.get("evidence_strength") or "Missing"
        counts[st] = counts.get(st, 0) + 1

    gaps = [a["gap_or_uncertainty"] for a in assessments if a.get("evidence_strength") in ("Limited", "Missing") and a.get("gap_or_uncertainty")]
    evidence = [
        f"{a['requirement']} [{a['evidence_strength']}]: {a['candidate_evidence'][0]}"
        for a in assessments
        if a.get("evidence_strength") in ("Strong", "Moderate") and a.get("candidate_evidence")
    ]

    dq_issues = candidate_profile["data_quality"]["issues"]
    expl = (
        f"Requirement proof breakdown — {counts['Strong']} Strong (work), "
        f"{counts['Moderate']} Moderate (project/education), "
        f"{counts['Limited']} Limited (listed only), {counts['Missing']} Missing."
    )
    if counts["Limited"] > counts["Strong"] + counts["Moderate"]:
        expl += " Most matched capabilities are only listed without implementation proof."

    return {
        "score": score,
        "status": "evaluated",
        "evidence": evidence[:8],
        "gaps": (gaps + dq_issues)[:8],
        "explanation": expl,
        "level_counts": counts,
    }


def _score_experience_dimension(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    skill_assessments: List[Dict[str, Any]],
) -> Dict[str, Any]:
    exp_req = structured_jd.get("experience_requirement") or {}
    min_yrs: Optional[float] = exp_req.get("min_years")
    seniority = structured_jd.get("seniority_level") or "unspecified"
    tl = candidate_profile["experience_timeline"]
    eff_yrs: Optional[float] = tl.get("effective_years")
    ft_months = tl.get("full_time_months", 0)
    intern_months = tl.get("internship_months", 0)
    proj_count = len(candidate_profile.get("projects") or [])
    recency_months = tl.get("recency_months")
    dates_verified = tl.get("dates_verified", False)

    # Check how much of the candidate's verified employment actually exercises JD-relevant skills/role
    jd_skill_keys = {k for a in skill_assessments for k in ([a.get("matched_candidate_skill")] if False else [])}
    jd_req_keys = {r["normalized_terms"][0] for r in (structured_jd.get("requirements") or []) if r["category"] == "skill" and r["normalized_terms"]}
    relevant_months = 0
    total_role_months = 0
    for r_entry in candidate_profile.get("role_entries_analyzed") or []:
        r_m = r_entry.get("verified_months", 0)
        total_role_months += r_m
        r_skills = set(r_entry.get("skills") or [])
        r_title = (r_entry.get("role") or "").lower()
        jd_title_words = {w for w in (structured_jd.get("job_title") or "").lower().split() if len(w) > 3}
        title_hit = any(w in r_title for w in jd_title_words)
        if (r_skills & jd_req_keys) or title_hit:
            relevant_months += r_m

    relevance_ratio = 1.0
    if total_role_months > 0 and jd_req_keys:
        relevance_ratio = max(0.35, min(1.0, (relevant_months / total_role_months) * 0.75 + 0.25))

    # If JD specifies neither experience years nor seniority, mark Experience unavailable in JD
    if min_yrs is None and seniority == "unspecified":
        ev = []
        if dates_verified:
            ev.append(
                f"Candidate has {ft_months} full-time mo(s), {intern_months} internship mo(s) "
                f"(effective ~{eff_yrs:.1f} yrs)."
            )
        if proj_count:
            ev.append(f"{proj_count} project(s) documented (not counted as employment years).")
        return {
            "score": None,
            "status": "unavailable_in_jd",
            "evidence": ev,
            "gaps": [],
            "explanation": "The job description did not state experience years or seniority expectations.",
        }

    # Handle missing candidate experience duration honestly (no silent 0 or 2y assumption)
    if eff_yrs is None:
        return {
            "score": 45.0 if proj_count else 35.0,
            "status": "insufficient_profile_data",
            "evidence": [f"{proj_count} documented project(s) provide practical exposure (distinct from employment)."] if proj_count else [],
            "gaps": ["Candidate employment dates and years of experience are missing/unverified."],
            "explanation": "Candidate experience duration could not be verified from profile dates.",
        }

    # Determine target years benchmark
    target_yrs = min_yrs if min_yrs is not None else (
        5.0 if seniority == "senior" else (7.0 if seniority == "lead_staff" else (2.5 if seniority == "mid" else 0.0))
    )

    adjusted_eff = round(eff_yrs * relevance_ratio, 2)
    if target_yrs <= 0:
        base_dur_score = 92.0 if eff_yrs >= 0.5 else (78.0 if proj_count >= 1 else 65.0)
    else:
        gap = target_yrs - adjusted_eff
        if gap <= 0:
            base_dur_score = 95.0
        elif gap <= 0.5:
            base_dur_score = 82.0
        elif gap <= 1.25:
            base_dur_score = 64.0
        elif gap <= 2.5:
            base_dur_score = 42.0
        else:
            base_dur_score = 22.0

        # Entry-level project readiness buffer (never inflates professional years; small boost only when target <= 1 yr)
        if target_yrs <= 1.0 and gap > 0 and proj_count >= 2:
            base_dur_score = min(82.0, base_dur_score + 10.0)

    # Recency adjustment
    recency_adj = 0.0
    if recency_months is not None:
        if recency_months <= 12:
            recency_adj = 4.0
        elif recency_months > 36:
            recency_adj = -8.0

    # Uncertainty penalty when dates weren't verified (scalar-only)
    unverified_adj = -5.0 if not dates_verified else 0.0

    score = round(max(0.0, min(100.0, base_dur_score + recency_adj + unverified_adj)), 1)

    ev_notes: List[str] = []
    if dates_verified:
        ev_notes.append(
            f"Verified professional timeline: {ft_months} full-time mo(s), {intern_months} internship mo(s) "
            f"(effective ~{eff_yrs:.1f} yrs; relevant ~{adjusted_eff:.1f} yrs)."
        )
    else:
        ev_notes.append(f"Self-reported {eff_yrs:g} year(s); employment dates not verified.")
    if proj_count:
        ev_notes.append(f"{proj_count} project(s) recognized separately from employment tenure.")

    gap_notes: List[str] = []
    if target_yrs > 0 and adjusted_eff < target_yrs:
        shortfall = round(target_yrs - adjusted_eff, 1)
        sev = "Minor" if shortfall <= 1.0 else "Significant"
        gap_notes.append(
            f"{sev} experience gap: role expects ~{target_yrs:g}+ years ({seniority}), candidate has ~{adjusted_eff:.1f} relevant effective years."
        )
    if relevance_ratio < 0.7 and total_role_months > 0:
        gap_notes.append("Prior employment roles show limited alignment with this target role's core domain/stack.")
    if not dates_verified:
        gap_notes.append("Missing structured employment dates prevent exact tenure verification.")

    expl = " ".join(ev_notes + (gap_notes[:1] if gap_notes else []))
    return {
        "score": score,
        "status": "evaluated",
        "evidence": ev_notes,
        "gaps": gap_notes,
        "explanation": expl,
        "effective_years": eff_yrs,
        "relevant_effective_years": adjusted_eff,
        "target_years": target_yrs,
        "dates_verified": dates_verified,
    }


def _score_responsibility_dimension(resp_assessments: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not resp_assessments:
        return {
            "score": None,
            "status": "unavailable_in_jd",
            "evidence": [],
            "gaps": [],
            "explanation": "The job description did not specify distinct functional responsibilities to evaluate.",
        }

    total_w = sum(a["importance"] for a in resp_assessments) or 1.0
    earned = sum(a["importance"] * a.get("credit", 0.0) for a in resp_assessments)
    score = round(max(0.0, min(100.0, 100.0 * earned / total_w)), 1)

    direct = [a for a in resp_assessments if a["match_classification"] == "exact"]
    partial = [a for a in resp_assessments if a["match_classification"] in ("closely_related", "transferable")]
    missing = [a for a in resp_assessments if a["match_classification"] == "missing"]

    evidence = [f"{a['requirement']} → {a['candidate_evidence'][0]}" for a in (direct + partial) if a.get("candidate_evidence")]
    gaps = [f"Unproven duty: {a['requirement']} ({a['gap_or_uncertainty']})" for a in (partial + missing) if a.get("gap_or_uncertainty")]
    expl = (
        f"{len(direct)} direct responsibility match(es), {len(partial)} closely related/transferable, "
        f"{len(missing)} missing evidence."
    )
    return {
        "score": score,
        "status": "evaluated",
        "evidence": evidence[:6],
        "gaps": gaps[:6],
        "explanation": expl,
    }


def _score_education_dimension(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    eligibility: Dict[str, Any],
) -> Dict[str, Any]:
    edu_reqs = structured_jd.get("education_requirements") or []
    cert_reqs = structured_jd.get("certifications_licenses") or []
    cand_edus = candidate_profile.get("education") or []
    cand_certs = candidate_profile.get("certifications") or []

    if not edu_reqs and not cert_reqs:
        ev = [f"{e.get('degree', '')} ({e.get('institution') or 'institution unverified'})" for e in cand_edus[:2] if e.get("degree")]
        return {
            "score": None,
            "status": "unavailable_in_jd",
            "evidence": ev,
            "gaps": [],
            "explanation": "No formal degree or certification requirement was stated in the job description.",
        }

    scores: List[Tuple[float, float]] = []
    ev_notes: List[str] = []
    gap_notes: List[str] = []

    for edu_r in edu_reqs:
        w = 1.0 if edu_r.get("is_mandatory") else 0.5
        if not cand_edus:
            scores.append((50.0, w))
            gap_notes.append(f"Education requirement '{edu_r['original_text']}' is unverified (no education listed).")
            continue

        min_rank = int(edu_r.get("min_rank", 2))
        req_fields = set(edu_r.get("fields_of_study") or [])
        allows_pursuing = bool(edu_r.get("allows_pursuing"))
        qual = [e for e in cand_edus if int(e.get("level_rank", -1)) >= min_rank]
        if not qual:
            scores.append((25.0 if edu_r.get("is_mandatory") else 55.0, w))
            gap_notes.append(f"Candidate degree level does not satisfy '{edu_r['original_text']}'.")
            continue

        completed = [e for e in qual if e.get("completion_status") == "completed"]
        target_pool = completed or qual
        field_ok = True
        field_unverified = False
        if req_fields:
            if any(bool(set(e.get("inferred_fields") or []) & req_fields) for e in target_pool):
                field_ok = True
            elif any(not e.get("inferred_fields") for e in target_pool):
                field_ok = False
                field_unverified = True
            else:
                field_ok = False
        if completed and field_ok:
            scores.append((100.0, w))
            ev_notes.append(f"Completed {completed[0].get('degree', 'degree')} aligns with '{edu_r['original_text']}'.")
        elif field_ok and (allows_pursuing or not edu_r.get("is_mandatory")):
            scores.append((80.0, w))
            ev_notes.append(f"Pursuing/listed {target_pool[0].get('degree', 'degree')} aligns with requirement.")
        elif field_unverified:
            scores.append((65.0, w))
            gap_notes.append(f"Degree '{target_pool[0].get('degree', '')}' lacks specialization details for ({', '.join(sorted(req_fields))}).")
        elif not field_ok:
            scores.append((55.0, w))
            gap_notes.append(
                f"Degree '{target_pool[0].get('degree', '')}' differs from requested specialization ({', '.join(sorted(req_fields))})."
            )
        else:
            scores.append((65.0, w))
            gap_notes.append(f"Degree '{target_pool[0].get('degree', '')}' status is in-progress or unverified.")

    for cert_r in cert_reqs:
        w = 1.0 if cert_r.get("is_mandatory") else 0.45
        cname = cert_r.get("normalized_name", "")
        accepted = [a.lower() for a in (cert_r.get("accepted_names") or [cname]) if a]
        searchable = [c["name"].lower() for c in cand_certs] + [
            v.get("display_name", "").lower() for v in (candidate_profile.get("skill_inventory") or {}).values()
        ]
        if any(any(ac in s for s in searchable) for ac in accepted):
            scores.append((100.0, w))
            ev_notes.append(f"Verified certification: {cname}.")
        else:
            scores.append((15.0 if cert_r.get("is_mandatory") else 55.0, w))
            gap_notes.append(f"Missing {'mandatory' if cert_r.get('is_mandatory') else 'preferred'} certification: {cname}.")

    tot_w = sum(w for _, w in scores) or 1.0
    final = round(sum(sc * w for sc, w in scores) / tot_w, 1)
    return {
        "score": final,
        "status": "evaluated",
        "evidence": ev_notes[:5],
        "gaps": gap_notes[:5],
        "explanation": (" ".join(ev_notes[:2] + gap_notes[:2])).strip() or "Education evaluated.",
    }


def _compute_confidence(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    dimensions: Dict[str, Dict[str, Any]],
    eligibility: Dict[str, Any],
) -> Dict[str, Any]:
    score = 100.0
    limitations: List[str] = []

    dq = candidate_profile["data_quality"]
    jq = structured_jd["jd_quality"]

    if not dq["has_structured_experience"]:
        score -= 22.0
        limitations.append("No structured work experience entries provided.")
    elif not dq["has_verified_dates"]:
        score -= 22.0
        limitations.append("Employment dates missing; tenure cannot be verified accurately.")
    act_ev = candidate_profile.get("activity_evidence") or []
    concrete_acts = [a for a in act_ev if a.get("facets") or a.get("skills")]
    if not dq["has_activity_bullets"]:
        score -= 20.0
        limitations.append("Missing work/project activity descriptions; responsibility and evidence verification rely on listed keywords.")
    elif len(concrete_acts) == 0:
        score -= 16.0
        limitations.append("Activity descriptions are too generic to verify specific skills or responsibilities.")
    elif len(act_ev) <= 1 and not dq["has_verified_dates"]:
        score -= 12.0
        limitations.append("Only minimal unverified activity detail provided; evidence confidence is limited.")
    if not dq["has_education"]:
        score -= 10.0
        limitations.append("No education records provided in profile.")
    for iss in dq["issues"]:
        if "differs from verified employment dates" in iss:
            score -= 10.0
            limitations.append(iss)
        elif "missing institution or graduation status" in iss:
            score -= 6.0
            limitations.append(iss)
        elif "lack implementation descriptions" in iss:
            score -= 8.0
            limitations.append(iss)

    if jq["is_sparse_jd"]:
        score -= 20.0
        limitations.append("Job description is brief or unstructured; requirement coverage is partial.")
    if not jq["has_responsibilities"]:
        score -= 8.0
        limitations.append("Job description omitted clear responsibilities.")
    if eligibility.get("has_unverified_mandatory"):
        score -= 10.0
        limitations.append("One or more mandatory eligibility conditions could not be verified from profile data.")

    final = round(max(15.0, min(100.0, score)), 1)
    level = "High" if final >= 75 else ("Medium" if final >= 50 else "Low")
    return {
        "score": final,
        "level": level,
        "limitations": list(dict.fromkeys(limitations)),
    }


def _build_explanations_and_recommendations(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    mapped: Dict[str, Any],
    dimensions: Dict[str, Dict[str, Any]],
    eligibility: Dict[str, Any],
    junior_gap_info: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    assessments = mapped["assessments"]
    strong_matches: List[Dict[str, str]] = []
    partial_matches: List[Dict[str, str]] = []
    missing_or_unsupported: List[Dict[str, str]] = []
    transferable_strengths: List[Dict[str, str]] = []
    presentation_improvements: List[str] = []
    genuine_gaps: List[str] = []

    for a in assessments:
        cls = a["match_classification"]
        ev_str = a["evidence_strength"]
        if cls == "exact" and ev_str == "Strong":
            strong_matches.append({
                "requirement": a["requirement"],
                "category": a["category"],
                "evidence": (a.get("candidate_evidence") or [a["explanation"]])[0],
                "explanation": a["explanation"],
            })
        elif cls == "exact" and ev_str == "Moderate":
            strong_matches.append({
                "requirement": a["requirement"],
                "category": a["category"],
                "evidence": (a.get("candidate_evidence") or [a["explanation"]])[0],
                "explanation": a["explanation"],
            })
        elif cls in ("closely_related", "transferable"):
            item = {
                "requirement": a["requirement"],
                "category": a["category"],
                "classification": cls,
                "evidence": (a.get("candidate_evidence") or [""])[0],
                "explanation": a["explanation"],
            }
            partial_matches.append(item)
            if cls == "transferable" or a["category"] == "responsibility":
                transferable_strengths.append(item)
        elif cls == "mention_only":
            missing_or_unsupported.append({
                "requirement": a["requirement"],
                "category": a["category"],
                "status": "Listed without proof",
                "explanation": a["explanation"],
            })
            # Check if candidate has related project/work context to guide honest presentation vs skill gap
            presentation_improvements.append(
                f"'{a['requirement']}' is listed in your profile skills without project/work examples. "
                "Add concrete implementation details only if you have genuinely built or used it; otherwise treat it as a skill gap."
            )
        else:
            missing_or_unsupported.append({
                "requirement": a["requirement"],
                "category": a["category"],
                "status": "Missing",
                "explanation": a["explanation"],
            })
            if a.get("mandatory_or_preferred") == "mandatory":
                genuine_gaps.append(f"Required capability missing: {a['requirement']}.")

    # Distinguish Presentation Improvements (verified evidence exists in projects/work, just under-highlighted)
    # e.g., candidate demonstrated SQL queries/joins in MySQL project or work -> recommend highlighting SQL clearly
    for a in assessments:
        if a["match_classification"] in ("exact", "closely_related") and a["evidence_strength"] == "Moderate":
            if a.get("candidate_evidence"):
                presentation_improvements.append(
                    f"Highlight verified project evidence for '{a['requirement']}' ({a['candidate_evidence'][0][:110]}) more prominently in your resume summary/projects."
                )
        elif a["match_classification"] == "closely_related" and a.get("candidate_evidence"):
            presentation_improvements.append(
                f"Clarify scope for '{a['requirement']}': {a['gap_or_uncertainty']}"
            )

    # Experience & Education warnings into genuine gaps
    for gap_msg in (dimensions["experience_alignment"].get("gaps") or [])[:2]:
        if gap_msg not in genuine_gaps:
            genuine_gaps.append(gap_msg)
    for gap_msg in (dimensions["education_alignment"].get("gaps") or [])[:2]:
        if gap_msg not in genuine_gaps:
            genuine_gaps.append(gap_msg)

    # Tailoring guidance for resume optimizer / Gemini tailor (verified facts only)
    jd_req_keys = {r["normalized_terms"][0] for r in (structured_jd.get("requirements") or []) if r["category"] == "skill" and r["normalized_terms"]}
    ranked_roles = []
    for r_e in candidate_profile.get("role_entries_analyzed") or []:
        overlap = len(set(r_e.get("skills") or []) & jd_req_keys)
        ranked_roles.append((overlap, r_e.get("verified_months", 0), f"{r_e.get('company', '')} — {r_e.get('role', '')}".strip(" —")))
    ranked_roles.sort(reverse=True)

    ranked_projects = []
    for pr in candidate_profile.get("projects") or []:
        pr_skills = {k for k in (candidate_profile["skill_inventory"].keys()) if any(s.get("source") == pr.get("name") for s in candidate_profile["skill_inventory"][k]["sources"])}
        ranked_projects.append((len(pr_skills & jd_req_keys), len(pr.get("bullets") or []), pr.get("name", "")))
    ranked_projects.sort(reverse=True)

    j_info = junior_gap_info or {}
    explanations = {
        "strong_matches": strong_matches[:10],
        "partial_matches": partial_matches[:10],
        "missing_or_unsupported": missing_or_unsupported[:12],
        "transferable_strengths": transferable_strengths[:8],
        "eligibility_warnings": eligibility.get("warnings") or [],
        "secondary_technology_flags": list(j_info.get("flagged_secondary_skills") or []),
        "junior_role_advisory": j_info.get("advisory") or "",
        "improvement_priorities": {
            "resume_presentation": list(dict.fromkeys(presentation_improvements))[:6],
            "skill_and_experience_gaps": list(dict.fromkeys(genuine_gaps))[:6],
        },
    }
    tailoring_guidance = {
        "top_relevant_roles": [lbl for _, _, lbl in ranked_roles if lbl][:3],
        "top_relevant_projects": [nm for _, _, nm in ranked_projects if nm][:4],
        "strongest_skill_evidence": [m["requirement"] for m in strong_matches if m["category"] == "skill"][:8],
        "responsibilities_to_emphasize": [m["requirement"] for m in (strong_matches + partial_matches) if m["category"] == "responsibility"][:6],
        "weak_or_missing_requirements": [m["requirement"] for m in missing_or_unsupported][:8],
        "flagged_secondary_skills": list(j_info.get("flagged_secondary_skills") or []),
        "junior_role_advisory": j_info.get("advisory") or "",
        "relevant_education": [
            f"{e.get('degree', '')} ({e.get('completion_status', '')})".strip()
            for e in (candidate_profile.get("education") or [])
            if e.get("degree")
        ][:3],
        "eligibility_warnings": eligibility.get("warnings") or [],
    }
    return explanations, tailoring_guidance


def compute_fit_scores(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    mapped: Dict[str, Any],
    eligibility: Dict[str, Any],
    *,
    weights: Optional[Dict[str, float]] = None,
    knockouts: Optional[List[str]] = None,
    knockout_score_cap: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute independent 5D scores, weighted overall score, confidence, and explanations."""
    junior_gap_info = assess_junior_secondary_gaps(
        structured_jd, mapped["skill_assessments"], candidate_profile
    )
    skill_dim = _score_skill_dimension(mapped["skill_assessments"], junior_gap_info=junior_gap_info)
    evid_dim = _score_evidence_dimension(mapped["assessments"], candidate_profile)
    exp_dim = _score_experience_dimension(structured_jd, candidate_profile, mapped["skill_assessments"])
    resp_dim = _score_responsibility_dimension(mapped["responsibility_assessments"])
    edu_dim = _score_education_dimension(structured_jd, candidate_profile, eligibility)

    dimensions = {
        "skill_match": skill_dim,
        "evidence_match": evid_dim,
        "experience_alignment": exp_dim,
        "responsibility_alignment": resp_dim,
        "education_alignment": edu_dim,
    }

    configured_w = _compute_adaptive_weights(structured_jd, weights)
    active_dims = {k: d["score"] for k, d in dimensions.items() if d.get("score") is not None}

    if active_dims:
        active_w_sum = sum(configured_w[k] for k in active_dims) or 1.0
        effective_w = {
            k: round((configured_w[k] / active_w_sum) if k in active_dims else 0.0, 4)
            for k in configured_w
        }
        overall_raw = sum(active_dims[k] * effective_w[k] for k in active_dims)
        uncapped_score = int(round(max(0.0, min(100.0, overall_raw))))
    else:
        effective_w = {k: 0.0 for k in configured_w}
        uncapped_score = 35 if candidate_profile["data_quality"]["has_structured_experience"] else 0

    eff_cap = resolve_knockout_score_cap(candidate_profile.get("raw_profile"), knockout_score_cap)
    has_knockout = bool(knockouts)
    overall_score = min(uncapped_score, eff_cap) if has_knockout else uncapped_score
    score_capped_by_knockout = bool(has_knockout and uncapped_score > eff_cap)

    confidence = _compute_confidence(structured_jd, candidate_profile, dimensions, eligibility)
    explanations, tailoring_guidance = _build_explanations_and_recommendations(
        structured_jd, candidate_profile, mapped, dimensions, eligibility, junior_gap_info=junior_gap_info
    )

    only_sec_missing = bool(junior_gap_info.get("only_secondary_missing"))
    if not has_knockout and overall_score >= 65 and (only_sec_missing or not (skill_dim.get("score") is not None and skill_dim["score"] < 45)):
        fit_tier = "Strong fit"
    elif overall_score >= 40 or (only_sec_missing and eligibility.get("eligible", True)):
        fit_tier = "Possible fit"
    else:
        fit_tier = "Weak fit"

    active_names = [f"{k.replace('_', ' ').title()} ({round(effective_w[k]*100)}%)" for k in active_dims]
    formula_summary = (
        "Weighted average of active dimensions: " + ", ".join(active_names)
        if active_names
        else "Insufficient structured requirements in job description."
    )

    return {
        "overall_score": overall_score,
        "uncapped_score": uncapped_score,
        "score_capped_by_knockout": score_capped_by_knockout,
        "knockout_score_cap": eff_cap,
        "fit_tier": fit_tier,
        "dimensions": dimensions,
        "confidence": confidence,
        "explanations": explanations,
        "tailoring_guidance": tailoring_guidance,
        "flagged_secondary_skills": list(junior_gap_info.get("flagged_secondary_skills") or []),
        "junior_role_advisory": junior_gap_info.get("advisory") or "",
        "methodology": {
            "version": METHODOLOGY_VERSION,
            "weights_configured": configured_w,
            "weights_effective": effective_w,
            "inactive_dimensions": [k for k, d in dimensions.items() if d.get("score") is None],
            "formula_summary": formula_summary,
        },
    }

"""Single unified entrypoint for JobScout's evidence-based job-fit engine."""
from datetime import date
from typing import Any, Callable, Dict, List, Optional

from core.job_fit.candidate_evidence import build_candidate_evidence_profile
from core.job_fit.eligibility import evaluate_hard_eligibility
from core.job_fit.jd_extractor import extract_structured_jd
from core.job_fit.knockout import (
    LOW_ODDS_HONEST_NOTE,
    analyze_requirements_with_ai,
    build_experience_gap_info,
    compute_knockouts,
)
from core.job_fit.requirement_mapper import map_requirements_to_evidence
from core.job_fit.scoring import assess_junior_secondary_gaps, compute_fit_scores


def evaluate_job_fit(
    profile: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]],
    *,
    use_ai: bool = False,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
    weights: Optional[Dict[str, float]] = None,
    reference_date: Optional[date] = None,
    knockout_score_cap: Optional[int] = None,
) -> Dict[str, Any]:
    """Run the full 5-dimensional job-fit pipeline and return structured + legacy-compatible output."""
    j = job or {}
    p = profile or {}

    structured_jd = extract_structured_jd(
        j.get("description") or "",
        title=j.get("title") or "",
        company=j.get("company") or "",
        location=j.get("location") or "",
        experience_raw=j.get("experience_raw") or "",
        extracted_skills=j.get("extracted_skills") or j.get("skills"),
        extracted_responsibilities=j.get("extracted_responsibilities"),
        use_ai=False,
        ai_caller=None,
    )
    candidate_profile = build_candidate_evidence_profile(p, reference_date=reference_date)
    mapped = map_requirements_to_evidence(
        structured_jd,
        candidate_profile,
        use_ai=False,
        ai_caller=None,
    )
    eligibility = evaluate_hard_eligibility(structured_jd, candidate_profile)
    junior_preview = assess_junior_secondary_gaps(
        structured_jd, mapped["skill_assessments"], candidate_profile
    )
    secondary_flags = set(junior_preview.get("flagged_secondary_skills") or [])
    req_analysis_res = analyze_requirements_with_ai(
        structured_jd,
        candidate_profile,
        p,
        mapped,
        use_ai=use_ai,
        ai_caller=ai_caller,
        secondary_flags=secondary_flags,
    )
    requirements_analysis = req_analysis_res["requirements"]
    knockouts = compute_knockouts(requirements_analysis, secondary_flags=secondary_flags)
    experience_gap = build_experience_gap_info(
        structured_jd, candidate_profile, jd_raw_exp=str(j.get("experience_raw") or "")
    )
    scored = compute_fit_scores(
        structured_jd,
        candidate_profile,
        mapped,
        eligibility,
        weights=weights,
        knockouts=knockouts,
        knockout_score_cap=knockout_score_cap,
    )

    # Derive legacy-compatible fields cleanly from requirement assessments
    skill_assessments = mapped["skill_assessments"]
    matched_skills: List[str] = []
    missing_core_skills: List[str] = []
    partial_skills: List[str] = []
    listed_only_skills: List[str] = []
    for a in skill_assessments:
        req_name = a["requirement"]
        cls = a["match_classification"]
        if cls in ("exact", "mention_only"):
            if req_name not in matched_skills:
                matched_skills.append(req_name)
            if cls == "mention_only" and req_name not in listed_only_skills:
                listed_only_skills.append(req_name)
        elif cls in ("closely_related", "transferable"):
            if req_name not in partial_skills:
                partial_skills.append(req_name)
            if a.get("mandatory_or_preferred") == "mandatory" and req_name not in missing_core_skills:
                missing_core_skills.append(req_name)
        else:
            if req_name not in missing_core_skills:
                missing_core_skills.append(req_name)

    tiers = {
        "must_have": list(structured_jd.get("mandatory_skills") or []),
        "important": list(structured_jd.get("important_skills") or []),
        "nice_to_have": list(structured_jd.get("preferred_skills") or []),
    }

    overall_score = scored["overall_score"]
    eligible = eligibility["eligible"]
    if not eligible:
        legacy_cat = "Filtered out"
    elif scored["fit_tier"] == "Strong fit":
        legacy_cat = "Strong match"
    elif scored["fit_tier"] == "Possible fit":
        legacy_cat = "Possible"
    else:
        legacy_cat = "Weak match"

    exp_check = next((c for c in eligibility["checks"] if c["category"] == "experience"), None)
    exp_ok = (exp_check["status"] != "Not satisfied") if exp_check else True
    exp_detail = scored["dimensions"]["experience_alignment"].get("explanation") or "not specified"

    from core.claims_validator import build_skill_allowlist, compute_gap_skills

    allowlist = build_skill_allowlist(p)
    gap_skills = compute_gap_skills(structured_jd, allowlist, structured_jd=structured_jd, job=j)

    return {
        # Legacy-compatible keys consumed by app.py / tests
        "eligible": eligible,
        "match_score": overall_score,
        "category": legacy_cat,
        "location_match": eligibility["location_match"],
        "location_reason": eligibility["location_reason"],
        "experience_match": exp_ok,
        "experience_detail": exp_detail,
        "core_stack_match": None,
        "jd_primary_stack": structured_jd.get("role_family"),
        "matched_skills": matched_skills,
        "partial_skills": partial_skills,
        "listed_only_skills": listed_only_skills,
        "missing_core_skills": gap_skills or missing_core_skills,
        "gap_skills": gap_skills,
        "tiers": tiers,
        "rejection_reasons": [
            f"{c['condition']}: {c['explanation']}"
            for c in eligibility["not_satisfied"]
        ],

        # V2 multi-dimensional evidence-based assessment payload
        "overall_score": overall_score,
        "uncapped_score": scored.get("uncapped_score", overall_score),
        "score_capped_by_knockout": bool(scored.get("score_capped_by_knockout", False)),
        "knockout_score_cap": scored.get("knockout_score_cap"),
        "fit_tier": scored["fit_tier"],
        "requirements_analysis": requirements_analysis,
        "knockouts": knockouts,
        "knockout_note": LOW_ODDS_HONEST_NOTE if knockouts else "",
        "experience_gap": experience_gap,
        "ai_requirements_meta": req_analysis_res["meta"],
        "dimensions": scored["dimensions"],
        "eligibility": eligibility,
        "confidence": scored["confidence"],
        "requirement_assessments": mapped["assessments"],
        "explanations": scored["explanations"],
        "tailoring_guidance": scored["tailoring_guidance"],
        "flagged_secondary_skills": scored.get("flagged_secondary_skills") or [],
        "junior_role_advisory": scored.get("junior_role_advisory") or "",
        "methodology": scored["methodology"],
        "structured_jd": structured_jd,
        "candidate_evidence_summary": {
            "timeline": candidate_profile["experience_timeline"],
            "education_count": len(candidate_profile["education"]),
            "project_count": len(candidate_profile["projects"]),
            "certification_count": len(candidate_profile["certifications"]),
            "data_quality": candidate_profile["data_quality"],
        },
    }

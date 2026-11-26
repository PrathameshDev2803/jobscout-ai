"""Independent Hard Eligibility Gate.

Evaluates explicit mandatory constraints (education, regulated certifications,
mandatory experience minimums, work authorization, strict location/work mode)
and classifies each as Satisfied, Not satisfied, Unverified, or Not applicable.
Hard eligibility warnings remain visible regardless of overall score.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

_OTHER_INDIAN_METROS = {
    "bangalore", "bengaluru", "delhi", "new delhi", "noida", "gurgaon", "gurugram",
    "hyderabad", "chennai", "pune", "kolkata", "ahmedabad", "kochi", "coimbatore",
    "jaipur", "lucknow", "indore", "surat", "nagpur", "chandigarh", "bhubaneswar",
}
_MUMBAI_MMR = {
    "mumbai", "bombay", "navi mumbai", "thane", "kalyan", "dombivli",
    "mira bhayandar", "airoli", "ghansoli", "rabale", "mahape", "vashi",
    "nerul", "andheri", "bkc", "kurla", "dadar", "borivali", "goregaon", "malad", "powai",
}
_FOREIGN_LOC_HINTS = {
    "usa", "united states", "us", "u.s.", "uk", "united kingdom", "germany",
    "canada", "singapore", "australia", "berlin", "london", "paris", "europe",
    "brazil", "poland", "netherlands", "switzerland", "ireland", "spain",
    "france", "austria", "sweden", "japan", "new zealand", "dubai", "uae",
}
_OTHER_INDIAN_STATES = {
    "karnataka", "tamil nadu", "telangana", "andhra pradesh", "kerala",
    "west bengal", "gujarat", "rajasthan", "punjab", "uttar pradesh",
    "madhya pradesh", "bihar", "odisha", "assam", "haryana", "uttarakhand",
    "chhattisgarh", "jharkhand", "himachal pradesh", "goa", "delhi",
}
_INDIAN_STATE_CODES = {
    "ka": "karnataka", "mh": "maharashtra", "tn": "tamil nadu",
    "ap": "andhra pradesh", "ts": "telangana", "kl": "kerala",
    "dl": "delhi", "wb": "west bengal", "gj": "gujarat",
    "rj": "rajasthan", "pb": "punjab", "up": "uttar pradesh",
    "mp": "madhya pradesh", "hr": "haryana", "uk": "uttarakhand",
    "ga": "goa",
}
_REMOTE_HINTS = ("remote", "work from home", "wfh", "anywhere", "work-from-home")


def _parse_candidate_location(candidate_profile: Dict[str, Any]) -> Tuple[str, str, str, Dict[str, bool]]:
    loc = candidate_profile.get("location")
    if isinstance(loc, dict):
        city = str(loc.get("city") or "").strip()
        state = str(loc.get("state") or "").strip()
        country = str(loc.get("country") or "").strip()
    elif loc:
        parts = [x.strip() for x in str(loc).split(",") if x.strip()]
        city = parts[0] if len(parts) >= 1 else ""
        state = parts[1] if len(parts) >= 2 else ""
        country = parts[2] if len(parts) >= 3 else ""
    else:
        city, state, country = "", "", ""

    wp = candidate_profile.get("work_preferences") or {}
    prefs = {
        "remote": bool(wp.get("remote", True)),
        "hybrid": bool(wp.get("hybrid", True)),
        "onsite": bool(wp.get("onsite", True)),
    }
    return city, state, country, prefs


def check_location_eligibility(job_location: str, candidate_profile: Dict[str, Any]) -> Tuple[bool, str, str]:
    """Generic global location & work-mode check.

    Returns ``(ok, reason_code, explanation)`` where ``ok=True`` when compatible or unknown.
    """
    city, state, country, prefs = _parse_candidate_location(candidate_profile)
    raw = (job_location or "").strip()
    l = raw.lower()
    if not l or l in ("not detected", "not specified", "unknown"):
        return True, "location unknown", "Job location was not specified."

    is_remote = any(h in l for h in _REMOTE_HINTS)
    is_hybrid = "hybrid" in l
    is_onsite = bool(re.search(r"\b(?:on[- ]?site|onsite|on site|in[- ]?office)\b", l))

    city_l = city.lower()
    state_l = state.lower()
    country_l = country.lower()

    if is_remote and not is_hybrid and not is_onsite:
        # Check if remote is restricted to a different country
        if country_l:
            foreign_blocks = [
                f for f in (_FOREIGN_LOC_HINTS | {"us only", "usa only", "uk only", "canada only", "europe only"})
                if f != country_l and re.search(rf"\b{re.escape(f)}\b", l)
            ]
            if foreign_blocks and country_l not in l and not any(g in l for g in ("worldwide", "anywhere", "global")):
                return False, "foreign restricted remote", f"Remote role restricted to '{raw}', outside candidate country '{country}'."
        if not prefs["remote"]:
            return False, "remote not preferred", "Candidate preferences exclude remote roles."
        return True, "remote ok", f"Remote arrangement matches candidate preferences ({raw})."

    # Candidate city match (including Mumbai MMR cluster)
    if not city_l and not state_l and not country_l:
        return True, "candidate location unspecified", f"Job lists '{raw}', but candidate location is not specified."

    home_hit = False
    if city_l in ("mumbai", "bombay"):
        home_hit = any(re.search(rf"\b{re.escape(c)}\b", l) for c in _MUMBAI_MMR)
    elif city_l:
        home_hit = bool(re.search(rf"\b{re.escape(city_l)}\b", l))

    if home_hit:
        if is_hybrid and not prefs["hybrid"]:
            return False, "hybrid not preferred", f"Hybrid role in {raw}, but candidate preference excludes hybrid."
        if is_onsite and not prefs["onsite"]:
            return False, "onsite not preferred", f"Onsite role in {raw}, but candidate preference excludes onsite."
        return True, "home city/state", f"Location '{raw}' aligns with candidate location '{city}'."

    # Explicitly listed other metro when candidate city is known
    if country_l in ("", "india") and city_l:
        other_metro_hit = any(
            re.search(rf"\b{re.escape(m)}\b", l)
            for m in _OTHER_INDIAN_METROS
            if not (city_l in ("mumbai", "bombay") and m in _MUMBAI_MMR) and m != city_l
        )
        if other_metro_hit and not is_remote:
            return False, "other city onsite", f"Role requires presence in '{raw}', whereas candidate is based in '{city}'."

        other_state_hit = any(re.search(rf"\b{re.escape(s)}\b", l) for s in _OTHER_INDIAN_STATES if s != state_l)
        if other_state_hit and not is_remote:
            return False, "other state onsite", f"Role is located in another state ('{raw}') from '{city or state}'."

    tokens = re.findall(r"[a-z]+", l)
    india_ctx = "india" in l or "bharat" in l or "in" in tokens
    if india_ctx and state_l:
        for tok in tokens:
            mapped = _INDIAN_STATE_CODES.get(tok)
            if mapped and mapped != state_l and not is_remote:
                return False, f"other state onsite ({tok.upper()})", f"Role location '{raw}' is in a different state ({tok.upper()})."
            if mapped and mapped == state_l:
                return True, "home state code", f"Location '{raw}' matches candidate state '{state}'."

    # Global cross-country / cross-city check for non-India candidates
    if country_l and country_l != "india":
        if country_l in l and not city_l:
            return True, "country-level", f"Role location '{raw}' matches candidate country '{country}'."
        if any(re.search(rf"\b{re.escape(f)}\b", l) for f in _FOREIGN_LOC_HINTS if f != country_l) and not is_remote:
            return False, "other location onsite", f"Role requires location '{raw}', differing from '{city or country}'."

    if country_l in ("india", "") and any(re.search(rf"\b{re.escape(f)}\b", l) for f in _FOREIGN_LOC_HINTS) and not india_ctx and not is_remote:
        return False, "foreign onsite", f"Role requires onsite presence abroad ('{raw}')."

    if (country_l and country_l in l) or (country_l in ("", "india") and india_ctx):
        if is_hybrid and not prefs["hybrid"]:
            return False, "hybrid not preferred", "Candidate preferences exclude hybrid."
        if is_onsite and not prefs["onsite"]:
            return False, "onsite not preferred", "Candidate preferences exclude onsite."
        return True, "country-level", f"Location '{raw}' matches candidate country."

    if city_l and not is_remote:
        return False, "other location onsite", f"Role location '{raw}' does not match candidate city '{city}'."

    return True, "no city conflict", f"No hard location conflict detected for '{raw}'."


def _check_mandatory_education(
    edu_reqs: List[Dict[str, Any]],
    candidate_profile: Dict[str, Any],
) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    mandatory_edus = [e for e in edu_reqs if e.get("is_mandatory")]
    if not mandatory_edus:
        return checks

    cand_edus = candidate_profile.get("education") or []
    exp_years = candidate_profile["experience_timeline"].get("effective_years") or 0.0

    for edu_r in mandatory_edus:
        req_label = edu_r.get("original_text") or edu_r.get("min_level", "Required degree")
        if not cand_edus:
            checks.append({
                "condition": req_label,
                "category": "education",
                "status": "Unverified",
                "source_text": edu_r.get("source_text", ""),
                "explanation": "Mandatory qualification cannot be verified because no education entries are present in the candidate profile.",
            })
            continue

        min_rank = int(edu_r.get("min_rank", 2))
        req_fields = set(edu_r.get("fields_of_study") or [])
        allows_equiv = bool(edu_r.get("allows_equivalent"))
        allows_pursuing = bool(edu_r.get("allows_pursuing"))

        qualifying = [e for e in cand_edus if int(e.get("level_rank", -1)) >= min_rank]
        if not qualifying:
            if allows_equiv and exp_years >= 3.0:
                checks.append({
                    "condition": req_label,
                    "category": "education",
                    "status": "Unverified",
                    "source_text": edu_r.get("source_text", ""),
                    "explanation": "Degree level is below stated requirement, though JD allows equivalent experience (requires verification).",
                })
            else:
                highest = max(cand_edus, key=lambda e: int(e.get("level_rank", -1)))
                checks.append({
                    "condition": req_label,
                    "category": "education",
                    "status": "Not satisfied",
                    "source_text": edu_r.get("source_text", ""),
                    "explanation": f"Candidate's highest listed qualification ('{highest.get('degree', 'Unknown')}') does not meet the mandatory {edu_r.get('min_level', 'degree')} requirement.",
                })
            continue

        # Check completion status & specialization
        completed_match = [e for e in qualifying if e.get("completion_status") == "completed"]
        pursuing_match = [e for e in qualifying if e.get("completion_status") == "pursuing"]
        pool_to_check = completed_match or qualifying

        field_matched = True
        field_unverified = False
        if req_fields:
            exact_field_hits = [
                e for e in pool_to_check
                if bool(set(e.get("inferred_fields") or []) & req_fields)
            ]
            if exact_field_hits:
                field_matched = True
            elif any(not e.get("inferred_fields") for e in pool_to_check):
                field_matched = False
                field_unverified = True
            else:
                field_matched = False

        if completed_match and field_matched:
            checks.append({
                "condition": req_label,
                "category": "education",
                "status": "Satisfied",
                "source_text": edu_r.get("source_text", ""),
                "explanation": f"Satisfied by completed qualification: {completed_match[0].get('degree', '')}.",
            })
        elif field_unverified:
            checks.append({
                "condition": req_label,
                "category": "education",
                "status": "Unverified",
                "source_text": edu_r.get("source_text", ""),
                "explanation": (
                    f"Qualification '{pool_to_check[0].get('degree', '')}' lacks specialization details to verify against ({', '.join(sorted(req_fields))})."
                ),
            })
        elif not field_matched and not allows_equiv:
            checks.append({
                "condition": req_label,
                "category": "education",
                "status": "Not satisfied",
                "source_text": edu_r.get("source_text", ""),
                "explanation": (
                    f"Candidate holds '{pool_to_check[0].get('degree', '')}', which does not match the mandatory specialization ({', '.join(sorted(req_fields))})."
                ),
            })
        elif pursuing_match and not completed_match:
            if allows_pursuing:
                checks.append({
                    "condition": req_label,
                    "category": "education",
                    "status": "Satisfied",
                    "source_text": edu_r.get("source_text", ""),
                    "explanation": f"Pursuing qualification '{pursuing_match[0].get('degree', '')}' aligns with JD allowance.",
                })
            else:
                checks.append({
                    "condition": req_label,
                    "category": "education",
                    "status": "Unverified",
                    "source_text": edu_r.get("source_text", ""),
                    "explanation": f"Qualification '{pursuing_match[0].get('degree', '')}' is currently in progress; completion is unverified.",
                })
        else:
            checks.append({
                "condition": req_label,
                "category": "education",
                "status": "Unverified",
                "source_text": edu_r.get("source_text", ""),
                "explanation": "Degree listed without verifiable completion status/graduation year or exact specialization match.",
            })

    return checks


def _check_mandatory_certifications(
    cert_reqs: List[Dict[str, Any]],
    candidate_profile: Dict[str, Any],
) -> List[Dict[str, Any]]:
    checks: List[Dict[str, Any]] = []
    mandatory_certs = [c for c in cert_reqs if c.get("is_mandatory")]
    if not mandatory_certs:
        return checks

    cand_certs = [c["name"].lower() for c in (candidate_profile.get("certifications") or [])]
    skill_names = [v.get("display_name", "").lower() for v in (candidate_profile.get("skill_inventory") or {}).values()]
    edu_names = [f"{e.get('degree', '')} {e.get('field', '')}".lower() for e in (candidate_profile.get("education") or [])]
    searchable = cand_certs + skill_names + edu_names
    has_profile_substance = bool(candidate_profile.get("experience_entries") or candidate_profile.get("education"))

    for cert_r in mandatory_certs:
        cname = cert_r.get("normalized_name") or cert_r.get("original_text", "Certification")
        accepted = cert_r.get("accepted_names") or [cname]
        tokens: List[str] = []
        for ac in accepted:
            ac_low = ac.lower()
            tokens.append(ac_low)
            c_abbr = re.search(r"\(([^)]+)\)", ac_low)
            if c_abbr:
                tokens.append(c_abbr.group(1))
        found = any(any(tok in s for s in searchable) for tok in tokens)
        if found:
            checks.append({
                "condition": f"Certification/License: {cname}",
                "category": "certification",
                "status": "Satisfied",
                "source_text": cert_r.get("source_text", ""),
                "explanation": f"Verified '{cname}' in candidate profile/credentials.",
            })
        else:
            status = "Not satisfied" if has_profile_substance else "Unverified"
            checks.append({
                "condition": f"Certification/License: {cname}",
                "category": "certification",
                "status": status,
                "source_text": cert_r.get("source_text", ""),
                "explanation": (
                    f"Mandatory credential '{cname}' is not found in candidate certifications or qualifications."
                    if status == "Not satisfied"
                    else f"Mandatory credential '{cname}' could not be verified from incomplete profile."
                ),
            })
    return checks


def evaluate_hard_eligibility(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
) -> Dict[str, Any]:
    """Evaluate mandatory eligibility conditions independently from weighted fit score."""
    checks: List[Dict[str, Any]] = []

    # 1. Mandatory Education
    checks.extend(_check_mandatory_education(structured_jd.get("education_requirements") or [], candidate_profile))

    # 2. Mandatory Certifications / Licenses
    checks.extend(_check_mandatory_certifications(structured_jd.get("certifications_licenses") or [], candidate_profile))

    # 3. Explicit Mandatory Minimum Experience
    exp_req = structured_jd.get("experience_requirement") or {}
    min_yrs = exp_req.get("min_years")
    tl = candidate_profile.get("experience_timeline") or {}
    eff_yrs: Optional[float] = tl.get("effective_years")
    if min_yrs is not None and exp_req.get("is_mandatory") and min_yrs > 0:
        cond_lbl = f"Minimum {min_yrs:g} years experience"
        if eff_yrs is None:
            checks.append({
                "condition": cond_lbl,
                "category": "experience",
                "status": "Unverified",
                "source_text": exp_req.get("source_text", ""),
                "explanation": "Mandatory experience requirement cannot be verified because employment dates and years are missing.",
            })
        elif eff_yrs + 0.1 >= min_yrs:
            checks.append({
                "condition": cond_lbl,
                "category": "experience",
                "status": "Satisfied",
                "source_text": exp_req.get("source_text", ""),
                "explanation": f"Candidate has ~{eff_yrs:.1f} effective years of professional experience (meets {min_yrs:g}+ yrs).",
            })
        else:
            gap = round(min_yrs - eff_yrs, 1)
            severity = "minor" if gap <= 1.0 else "significant"
            checks.append({
                "condition": cond_lbl,
                "category": "experience",
                "status": "Informational",
                "source_text": exp_req.get("source_text", ""),
                "explanation": (
                    f"Experience gap ({severity}, informational — not a knockout): role asks {min_yrs:g}+ years, "
                    f"whereas profile duration is ~{eff_yrs:.1f} years (gap: {gap:g} yrs)."
                ),
            })

    # 4. Work Authorization Restrictions
    work_auth_cand = str(candidate_profile.get("work_authorization") or "").strip()
    for rest in (structured_jd.get("eligibility_restrictions") or []):
        if rest.get("type") == "work_authorization":
            if work_auth_cand:
                checks.append({
                    "condition": "Work Authorization",
                    "category": "work_authorization",
                    "status": "Satisfied" if "authorized" in work_auth_cand.lower() else "Unverified",
                    "source_text": rest.get("source_text", ""),
                    "explanation": f"Candidate listed work authorization: {work_auth_cand}. Verify compatibility with: {rest['original_text']}",
                })
            else:
                checks.append({
                    "condition": "Work Authorization",
                    "category": "work_authorization",
                    "status": "Unverified",
                    "source_text": rest.get("source_text", ""),
                    "explanation": f"JD states authorization constraint ('{rest['original_text']}'), which is not documented in candidate profile.",
                })

    # 5. Location & Work Arrangement Constraint
    loc_info = structured_jd.get("location_and_work_mode") or {}
    loc_raw = loc_info.get("raw") or ""
    loc_ok, loc_reason, loc_expl = check_location_eligibility(loc_raw, candidate_profile)
    has_strict_loc = bool(loc_info.get("is_hard_constraint")) or any(
        r.get("type") == "strict_location" for r in (structured_jd.get("eligibility_restrictions") or [])
    )
    if loc_raw:
        if not loc_ok:
            loc_status = "Not satisfied"
        elif loc_reason in ("location unknown", "candidate location unspecified"):
            loc_status = "Unverified" if has_strict_loc else "Not applicable"
        else:
            loc_status = "Satisfied"
        checks.append({
            "condition": f"Location / Arrangement ({loc_raw})",
            "category": "location",
            "status": loc_status,
            "source_text": loc_raw,
            "explanation": loc_expl,
        })

    not_satisfied = [c for c in checks if c["status"] == "Not satisfied"]
    unverified = [c for c in checks if c["status"] == "Unverified"]
    warnings = [f"[{c['status']}] {c['condition']}: {c['explanation']}" for c in (not_satisfied + unverified)]

    if not_satisfied:
        overall_status = "Not satisfied"
    elif unverified:
        overall_status = "Unverified"
    elif checks:
        overall_status = "Satisfied"
    else:
        overall_status = "Not applicable"

    return {
        "eligible": len(not_satisfied) == 0,
        "overall_status": overall_status,
        "has_unverified_mandatory": len(unverified) > 0,
        "location_match": loc_ok,
        "location_reason": loc_reason,
        "checks": checks,
        "warnings": warnings,
        "not_satisfied": not_satisfied,
        "unverified": unverified,
    }

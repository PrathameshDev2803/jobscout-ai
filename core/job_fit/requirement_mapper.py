"""Requirement-level evidence mapping layer.

Maps every extracted JD requirement against canonical candidate evidence
without duplicating identical proof or conflating keyword mentions with work.
"""
import json
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.job_fit.skill_relations import (
    FACET_RELATIONS,
    facet_display_name,
    normalize_skill_v2,
    resolve_skill_relation,
)

_TOKEN_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in",
    "into", "is", "it", "of", "on", "or", "the", "to", "using", "with",
    "via", "through", "across", "ability", "experience", "strong", "good",
    "knowledge", "working", "skills", "skill", "work", "tasks", "systems",
    "solutions", "projects", "applications", "application", "team", "members",
}

_SYNONYM_GROUPS: Dict[str, str] = {
    "authored": "write",
    "wrote": "write",
    "written": "write",
    "writing": "write",
    "built": "build",
    "building": "build",
    "developed": "build",
    "developing": "build",
    "develop": "build",
    "created": "build",
    "creating": "build",
    "designed": "design",
    "designing": "design",
    "architected": "design",
    "architecting": "design",
    "modeled": "design",
    "modeling": "design",
    "schemas": "schema",
    "tables": "schema",
    "models": "schema",
    "queries": "query",
    "querying": "query",
    "optimized": "optimize",
    "optimizing": "optimize",
    "optimization": "optimize",
    "tuning": "optimize",
    "tuned": "optimize",
    "performance": "optimize",
    "troubleshoot": "debug",
    "troubleshooting": "debug",
    "debugged": "debug",
    "debugging": "debug",
    "investigated": "debug",
    "investigating": "debug",
    "discrepancies": "issue",
    "anomalies": "issue",
    "bugs": "issue",
    "defects": "issue",
    "issues": "issue",
    "dashboards": "dashboard",
    "visualizations": "dashboard",
    "visualizing": "dashboard",
    "reporting": "report",
    "reports": "report",
    "metrics": "metric",
    "kpis": "metric",
    "reconciled": "reconcile",
    "reconciling": "reconcile",
    "reconciliation": "reconcile",
    "ledgers": "ledger",
    "forecasts": "forecast",
    "forecasting": "forecast",
    "stakeholders": "stakeholder",
    "executive": "stakeholder",
    "executives": "stakeholder",
    "collaborated": "collaborate",
    "partnered": "collaborate",
    "maintained": "maintain",
    "maintaining": "maintain",
    "maintenance": "maintain",
    "integrated": "integrate",
    "integrating": "integrate",
    "integration": "integrate",
    "consuming": "integrate",
    "automated": "automate",
    "automating": "automate",
    "automation": "automate",
    "containerized": "container",
    "containerizing": "container",
    "containers": "container",
    "deployments": "deploy",
    "deployed": "deploy",
    "deploying": "deploy",
    "pipelines": "pipeline",
}


def _stem_concept_tokens(text: str) -> Set[str]:
    out: Set[str] = set()
    for tok in re.findall(r"[a-z0-9]{3,}", (text or "").lower()):
        if tok in _TOKEN_STOPWORDS:
            continue
        mapped = _SYNONYM_GROUPS.get(tok)
        if mapped:
            out.add(mapped)
            continue
        stem = re.sub(r"(?:ations?|ments?|ing|ed|es|s)$", "", tok)
        if len(stem) >= 3:
            out.add(_SYNONYM_GROUPS.get(stem, stem))
        else:
            out.add(tok)
    return out


def _evidence_credit_from_strength(strength: str) -> float:
    return {
        "Strong": 1.0,
        "Moderate": 0.65,
        "Limited": 0.25,
        "Missing": 0.0,
    }.get(strength, 0.0)


def _map_skill_requirement(
    req: Dict[str, Any],
    candidate_profile: Dict[str, Any],
) -> Dict[str, Any]:
    skill_inv = candidate_profile["skill_inventory"]
    activity_ev = candidate_profile["activity_evidence"]
    req_key = (req.get("normalized_terms") or [""])[0]
    disp = req.get("display_name") or req.get("original_text") or req_key
    action_intents: List[str] = list(req.get("action_intent") or [])
    candidate_keys = set(skill_inv.keys())

    matched_key, rel_type, rel_credit, rationale = resolve_skill_relation(candidate_keys, req_key)

    if matched_key is None:
        return {
            "req_id": req["req_id"],
            "requirement": disp,
            "original_text": req["original_text"],
            "category": "skill",
            "mandatory_or_preferred": req["mandatory_or_preferred"],
            "tier": req["tier"],
            "importance": req["importance"],
            "candidate_evidence": [],
            "evidence_sources": [],
            "evidence_strength": "Missing",
            "candidate_skill_level": "none",
            "match_classification": "missing",
            "skill_credit": 0.0,
            "evidence_credit": 0.0,
            "confidence": 0.90,
            "gap_or_uncertainty": f"No evidence found for '{disp}'.",
            "explanation": f"'{disp}' is not present in the candidate's verified experience, projects, education, or skills list.",
            "sub_assessments": [],
        }

    entry = skill_inv[matched_key]
    ev_strength = entry.get("evidence_strength") or "Limited"
    prof_note = entry.get("proficiency_note") or ""
    skill_level = entry.get("skill_level") or ("learning" if prof_note == "learning" else "unrated")
    sources = list(entry.get("sources") or [])
    cand_disp = entry.get("display_name") or disp

    # Gather supporting snippets from verified activity bullets when available
    supporting_snippets: List[str] = []
    supporting_facets: Set[str] = set()
    for act in activity_ev:
        if matched_key in act["skills"]:
            supporting_snippets.append(f"{act['source_label']}: {act['text']}")
            supporting_facets.update(act["facets"])

    if not supporting_snippets:
        for s in sources[:2]:
            supporting_snippets.append(f"{s.get('source', 'Profile')}: {s.get('detail', '')}")

    # Check action-context nuance strictly for API skill requirements (e.g., "developing REST APIs" vs "integrating REST APIs")
    action_note = ""
    if rel_type == "exact" and req_key in {"rest_apis", "graphql", "openapi"} and action_intents and ev_strength in ("Strong", "Moderate"):
        if "api_design_development" in action_intents and "api_design_development" not in supporting_facets and "api_integration" in supporting_facets:
            rel_type = "closely_related"
            rel_credit = 0.70
            action_note = (
                f"Candidate integrated third-party {disp} services, but direct experience designing/building "
                f"{disp} endpoints from scratch is not established."
            )

    if rel_type == "exact" and ev_strength == "Limited":
        match_cls = "mention_only"
        # Mentioned in skills/profile only without implementation proof
        skill_credit = 0.50 if skill_level == "learning" else 0.72
        ev_credit = _evidence_credit_from_strength("Limited")
        gap = (
            f"'{disp}' is marked as learning/beginner in your profile without supporting work or project evidence."
            if skill_level == "learning"
            else f"'{disp}' is listed in the profile ({prof_note or 'skills section'}) without supporting work or project evidence."
        )
        explanation = gap
    elif rel_type == "exact":
        match_cls = "exact"
        if skill_level == "learning":
            skill_credit = 0.75
            ev_credit = min(0.55, _evidence_credit_from_strength(ev_strength))
            gap = f"'{disp}' is demonstrated in project work, but declared as learning/beginner in skill_levels."
            explanation = gap
        else:
            skill_credit = 1.0
            ev_credit = _evidence_credit_from_strength(ev_strength)
            gap = "" if ev_strength == "Strong" else (
                f"'{disp}' is supported by {entry.get('primary_evidence', 'project')} work rather than professional employment."
            )
            explanation = f"'{disp}' is supported ({ev_strength}) via {sources[0]['source']}." if sources else f"'{disp}' matched."
    else:
        match_cls = rel_type  # "closely_related" or "transferable"
        # Credibility scaling when the related skill itself is only profile-listed
        cred_scale = 1.0 if ev_strength in ("Strong", "Moderate") else 0.70
        skill_credit = round(rel_credit * cred_scale, 3)
        ev_credit = round(_evidence_credit_from_strength(ev_strength) * rel_credit, 3)
        if action_note:
            gap = action_note
            explanation = action_note
        else:
            gap = f"'{disp}' is not directly demonstrated; candidate has related '{cand_disp}' ({ev_strength}). {rationale}".strip()
            explanation = gap

    sub_assessments = []
    if action_note:
        sub_assessments = [
            {"component": disp, "classification": "exact", "evidence_strength": ev_strength},
            {"component": "Action ownership (build vs. integrate)", "classification": "closely_related", "evidence_strength": ev_strength},
        ]

    return {
        "req_id": req["req_id"],
        "requirement": disp,
        "original_text": req["original_text"],
        "category": "skill",
        "mandatory_or_preferred": req["mandatory_or_preferred"],
        "tier": req["tier"],
        "importance": req["importance"],
        "matched_candidate_skill": cand_disp,
        "candidate_evidence": supporting_snippets[:3],
        "evidence_sources": [
            {"type": s.get("category", "profile_listed"), "label": s.get("source", "")}
            for s in sources[:3]
        ],
        "evidence_strength": ev_strength,
        "candidate_skill_level": skill_level,
        "match_classification": match_cls,
        "skill_credit": round(skill_credit, 3),
        "evidence_credit": round(ev_credit, 3),
        "confidence": 0.90 if ev_strength in ("Strong", "Moderate") else 0.65,
        "gap_or_uncertainty": gap,
        "explanation": explanation,
        "sub_assessments": sub_assessments,
    }


def _map_responsibility_requirement(
    req: Dict[str, Any],
    candidate_profile: Dict[str, Any],
) -> Dict[str, Any]:
    """Map one JD responsibility against demonstrated work/project activities (never bare skill lists)."""
    activity_ev = candidate_profile["activity_evidence"]
    jd_text = req["original_text"]
    jd_facets: Set[str] = set(req.get("action_intent") or [])
    jd_skills: Set[str] = set(req.get("related_skills") or [])
    jd_stems = _stem_concept_tokens(jd_text)

    if not activity_ev:
        return {
            "req_id": req["req_id"],
            "requirement": jd_text,
            "original_text": jd_text,
            "category": "responsibility",
            "mandatory_or_preferred": req["mandatory_or_preferred"],
            "tier": req["tier"],
            "importance": req["importance"],
            "candidate_evidence": [],
            "evidence_sources": [],
            "evidence_strength": "Missing",
            "candidate_skill_level": "none",
            "match_classification": "missing",
            "credit": 0.0,
            "evidence_credit": 0.0,
            "confidence": 0.45,
            "gap_or_uncertainty": "Profile contains no work or project descriptions to verify this responsibility.",
            "explanation": "Responsibility cannot be verified because no work experience or project activity bullets were provided.",
            "sub_assessments": [],
        }

    # Evaluate each activity item independently and take the strongest canonical match (no duplicate inflation)
    scored_acts: List[Tuple[float, str, Dict[str, Any], str]] = []
    for act in activity_ev:
        act_facets = act["facets"]
        act_stems = _stem_concept_tokens(act["text"])
        act_skills = act["skills"]

        # 1. Exact or closely related activity facet overlap
        best_facet_score = 0.0
        best_facet_cls = "missing"
        facet_notes: List[str] = []

        direct_facets = jd_facets & act_facets
        if direct_facets:
            if len(jd_facets) >= 2:
                facet_recall = len(direct_facets) / len(jd_facets)
                best_facet_score = 0.50 + 0.50 * facet_recall
                best_facet_cls = "exact" if facet_recall >= 0.70 else "closely_related"
            else:
                best_facet_score = 0.92
                best_facet_cls = "exact"
            facet_notes.append(f"Activity match ({', '.join(facet_display_name(f) for f in sorted(direct_facets))})")
        elif jd_facets and act_facets:
            for cf in act_facets:
                for jf in jd_facets:
                    edge = (FACET_RELATIONS.get(cf) or {}).get(jf)
                    if edge and edge[1] > best_facet_score:
                        best_facet_score = edge[1]
                        best_facet_cls = edge[0]
                        facet_notes = [edge[2]]

        # 2. Stem / synonym lexical alignment (supports wording differences & custom domains)
        stem_overlap = jd_stems & act_stems
        stem_ratio = (len(stem_overlap) / max(1, min(len(jd_stems), 6))) if jd_stems else 0.0
        lex_score = 0.0
        if len(stem_overlap) >= 2 and stem_ratio >= 0.40:
            lex_score = min(0.88, 0.45 + 0.45 * stem_ratio)
        elif len(stem_overlap) >= 1 and stem_ratio >= 0.30 and (jd_skills & act_skills):
            lex_score = 0.65

        raw_match = max(best_facet_score, lex_score)
        if raw_match <= 0.0:
            continue

        # 3. Check if JD responsibility mandates a specific missing skill (e.g., "in Laravel" when candidate used PHP)
        skill_penalty = 1.0
        skill_gap_notes: List[str] = []
        if jd_skills:
            exact_hits = len(jd_skills & act_skills)
            if exact_hits == 0:
                # Check if candidate has related skill in same activity or inventory
                rel_credits = []
                for req_sk in jd_skills:
                    _, r_cls, r_cred, _ = resolve_skill_relation(act_skills, req_sk)
                    if r_cred > 0:
                        rel_credits.append((req_sk, r_cls, r_cred))
                if rel_credits:
                    avg_rc = sum(c for _, _, c in rel_credits) / len(jd_skills)
                    skill_penalty = max(0.50, min(0.85, 0.45 + 0.40 * avg_rc))
                    if best_facet_cls == "exact":
                        best_facet_cls = "closely_related"
                    missing_names = [s for s in sorted(jd_skills) if s not in act_skills]
                    skill_gap_notes.append(f"Activity demonstrated with related tools rather than {', '.join(missing_names)}.")
                else:
                    skill_penalty = 0.55
                    if best_facet_cls == "exact":
                        best_facet_cls = "transferable"
                    skill_gap_notes.append("Functional activity aligns, though the specific technology named in this requirement was not used.")

        # Weight project-only activity conservatively vs professional work (0.70 vs 1.0)
        final_credit = round(raw_match * skill_penalty * act["weight"], 3)
        note = " ".join(facet_notes + skill_gap_notes).strip() or "Demonstrated related functional activity."
        cls = best_facet_cls if best_facet_cls != "missing" else ("closely_related" if final_credit >= 0.55 else "transferable")
        scored_acts.append((final_credit, cls, act, note))

    if not scored_acts:
        return {
            "req_id": req["req_id"],
            "requirement": jd_text,
            "original_text": jd_text,
            "category": "responsibility",
            "mandatory_or_preferred": req["mandatory_or_preferred"],
            "tier": req["tier"],
            "importance": req["importance"],
            "candidate_evidence": [],
            "evidence_sources": [],
            "evidence_strength": "Missing",
            "candidate_skill_level": "none",
            "match_classification": "missing",
            "credit": 0.0,
            "evidence_credit": 0.0,
            "confidence": 0.85,
            "gap_or_uncertainty": "No professional or project activity found demonstrating this responsibility.",
            "explanation": "Neither work experience nor project descriptions establish this responsibility.",
            "sub_assessments": [],
        }

    scored_acts.sort(key=lambda x: x[0], reverse=True)
    best_credit, best_cls, best_act, best_note = scored_acts[0]
    ev_strength = "Strong" if best_act["source_type"].startswith("professional") else "Moderate"

    # Build distinct corroborating sources (max 2) for explanation only — never sum credits!
    snippets = [f"{best_act['source_label']}: {best_act['text']}"]
    sources = [{"type": best_act["source_type"], "label": best_act["source_label"]}]
    for _, _, oth_act, _ in scored_acts[1:]:
        if oth_act["id"] != best_act["id"] and len(snippets) < 2:
            snippets.append(f"{oth_act['source_label']}: {oth_act['text']}")
            if not any(s["label"] == oth_act["source_label"] for s in sources):
                sources.append({"type": oth_act["source_type"], "label": oth_act["source_label"]})

    gap = "" if (best_cls == "exact" and ev_strength == "Strong") else best_note
    return {
        "req_id": req["req_id"],
        "requirement": jd_text,
        "original_text": jd_text,
        "category": "responsibility",
        "mandatory_or_preferred": req["mandatory_or_preferred"],
        "tier": req["tier"],
        "importance": req["importance"],
        "candidate_evidence": snippets,
        "evidence_sources": sources,
        "evidence_strength": ev_strength,
        "match_classification": best_cls,
        "credit": round(min(1.0, best_credit), 3),
        "evidence_credit": round(min(1.0, best_credit), 3),
        "confidence": 0.88 if ev_strength == "Strong" else 0.78,
        "gap_or_uncertainty": gap,
        "explanation": f"{best_note} Supported by {best_act['source_label']}.",
        "sub_assessments": [],
    }


def _apply_validated_llm_activity_mapping(
    assessments: List[Dict[str, Any]],
    candidate_profile: Dict[str, Any],
    ai_caller: Optional[Callable[[str], Optional[str]]],
) -> List[Dict[str, Any]]:
    """Use optional LLM semantic comparison for unmapped responsibilities, strictly grounded by act_id."""
    activity_ev = candidate_profile.get("activity_evidence") or []
    if not ai_caller or not activity_ev:
        return assessments

    unmapped = [
        a for a in assessments
        if a["category"] == "responsibility" and a["match_classification"] in ("missing", "transferable")
    ]
    if not unmapped:
        return assessments

    act_by_id = {act["id"]: act for act in activity_ev}
    reqs_payload = [{"req_id": u["req_id"], "requirement": u["requirement"]} for u in unmapped[:8]]
    acts_payload = [
        {"act_id": act["id"], "source": act["source_label"], "type": act["source_type"], "text": act["text"]}
        for act in activity_ev[:18]
    ]
    prompt = (
        "Compare these job responsibilities against candidate activity statements. "
        "Only cite act_id values from CANDIDATE_ACTIVITIES when there is real semantic alignment.\n"
        f"REQUIREMENTS: {json.dumps(reqs_payload)}\n"
        f"CANDIDATE_ACTIVITIES: {json.dumps(acts_payload)}\n\n"
        'Return STRICT JSON array only:\n'
        '[{"req_id":"...","act_id":"...","relation":"direct|closely_related|transferable","reason":"..."}]'
    )
    try:
        raw = ai_caller(prompt)
        if not raw:
            return assessments
        txt = re.sub(r"```json|```", "", raw).strip()
        m = re.search(r"\[.*\]", txt, re.DOTALL)
        if not m:
            return assessments
        rows = json.loads(m.group(0))
        if not isinstance(rows, list):
            return assessments
    except Exception:
        return assessments

    by_req_id = {a["req_id"]: a for a in assessments}
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = str(row.get("req_id") or "")
        aid = str(row.get("act_id") or "")
        rel = str(row.get("relation") or "").lower()
        reason = str(row.get("reason") or "").strip()
        target = by_req_id.get(rid)
        act = act_by_id.get(aid)
        if not target or not act or target["category"] != "responsibility":
            continue
        if rel not in ("direct", "closely_related", "transferable"):
            continue
        base_c = {"direct": 0.88, "closely_related": 0.68, "transferable": 0.45}[rel] * act["weight"]
        if base_c > target.get("credit", 0.0):
            ev_strength = "Strong" if act["source_type"].startswith("professional") else "Moderate"
            target["match_classification"] = "exact" if rel == "direct" else rel
            target["credit"] = round(base_c, 3)
            target["evidence_credit"] = round(base_c, 3)
            target["evidence_strength"] = ev_strength
            target["candidate_evidence"] = [f"{act['source_label']}: {act['text']}"]
            target["evidence_sources"] = [{"type": act["source_type"], "label": act["source_label"]}]
            target["explanation"] = f"{reason or 'Semantic responsibility alignment.'} Supported by {act['source_label']}."
            target["gap_or_uncertainty"] = "" if rel == "direct" and ev_strength == "Strong" else target["explanation"]

    return assessments


def map_requirements_to_evidence(
    structured_jd: Dict[str, Any],
    candidate_profile: Dict[str, Any],
    *,
    use_ai: bool = False,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
) -> Dict[str, Any]:
    """Map all extracted JD requirements to verifiable candidate evidence."""
    assessments: List[Dict[str, Any]] = []
    for req in (structured_jd.get("requirements") or []):
        cat = req.get("category")
        if cat == "skill":
            assessments.append(_map_skill_requirement(req, candidate_profile))
        elif cat == "responsibility":
            assessments.append(_map_responsibility_requirement(req, candidate_profile))

    if use_ai and ai_caller:
        assessments = _apply_validated_llm_activity_mapping(assessments, candidate_profile, ai_caller)

    skill_assessments = [a for a in assessments if a["category"] == "skill"]
    resp_assessments = [a for a in assessments if a["category"] == "responsibility"]
    return {
        "assessments": assessments,
        "skill_assessments": skill_assessments,
        "responsibility_assessments": resp_assessments,
    }

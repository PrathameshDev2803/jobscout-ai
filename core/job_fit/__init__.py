"""Evidence-based, multi-dimensional job-fit evaluation engine.

Public entrypoint: ``evaluate_job_fit(profile, job, ...)``.
"""
from core.job_fit.candidate_evidence import build_candidate_evidence_profile
from core.job_fit.eligibility import evaluate_hard_eligibility
from core.job_fit.engine import evaluate_job_fit
from core.job_fit.jd_extractor import extract_structured_jd
from core.job_fit.requirement_mapper import map_requirements_to_evidence
from core.job_fit.scoring import (
    DEFAULT_DIMENSION_WEIGHTS,
    METHODOLOGY_VERSION,
    compute_fit_scores,
)

__all__ = [
    "DEFAULT_DIMENSION_WEIGHTS",
    "METHODOLOGY_VERSION",
    "build_candidate_evidence_profile",
    "compute_fit_scores",
    "evaluate_hard_eligibility",
    "evaluate_job_fit",
    "extract_structured_jd",
    "map_requirements_to_evidence",
]

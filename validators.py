"""
Resume Leak Validation Module for JobScout AI.

Prevents Gemini AI from copying job advertisement text, target company names,
target job titles, or banned JD phrasing into the tailored resume body.
"""

import re
from typing import Any, Dict, List, Optional

BANNED_PHRASES = [
    "Position:",
    "Job Title:",
    "Job Description:",
    "the job description",
    "this job description",
    "as per the JD",
    "the JD",
    "requirements at",
    "this role",
    "the position",
    "your company",
    "[",
    "]",
    "{{",
    "}}",
    "TODO",
    "lorem ipsum",
]

# Rule b regex: "aligned with" or "tailored to" followed within 10 words by
# "requirement", "position", "role", or "JD"
RULE_B_REGEX = re.compile(
    r"\b(?:aligned\s+with|tailored\s+to)\b(?:\s+\S+){0,10}?\s+\b(?:requirements?|positions?|roles?|jd)\b",
    re.IGNORECASE,
)


def _is_comma_separated_skills(text: str) -> bool:
    """Check if a text slice is a comma-separated list of skills (e.g. 'REST APIs, MySQL, Laravel, Git')."""
    parts = [p.strip() for p in text.split(",") if p.strip()]
    return len(parts) >= 3 and all(len(p.split()) <= 4 for p in parts)


def extract_resume_body(tailored_data: Optional[Dict[str, Any]], profile: Optional[Dict[str, Any]] = None) -> str:
    """Flatten all text sections of the generated resume into a single string for leak inspection."""
    if not tailored_data or not isinstance(tailored_data, dict):
        return ""

    chunks: List[str] = []

    # 1. Headline / Title
    title = tailored_data.get("tailored_title")
    if title:
        chunks.append(str(title))

    # 2. Professional Summary
    summary = tailored_data.get("tailored_summary")
    if summary:
        chunks.append(str(summary))

    # 3. Bullets (tailored_bullets or traction_shastra_bullets)
    bullets = tailored_data.get("tailored_bullets") or tailored_data.get("traction_shastra_bullets") or []
    if isinstance(bullets, list):
        for b in bullets:
            if b:
                chunks.append(str(b))

    # 4. Categorized technical skills
    cat_skills = tailored_data.get("categorized_skills") or {}
    if isinstance(cat_skills, dict):
        for cat_k, cat_v in cat_skills.items():
            chunks.append(f"{cat_k} {cat_v}")
    elif isinstance(cat_skills, list):
        chunks.extend(str(s) for s in cat_skills if s)

    # 5. Canonical resume content (if present)
    canonical = tailored_data.get("canonical")
    if isinstance(canonical, dict):
        if canonical.get("role_title"):
            chunks.append(str(canonical["role_title"]))
        if canonical.get("summary"):
            chunks.append(str(canonical["summary"]))
        for exp in canonical.get("experience", []):
            if isinstance(exp, dict):
                if exp.get("role"):
                    chunks.append(str(exp["role"]))
                for b in exp.get("bullets", []):
                    if b:
                        chunks.append(str(b))
        for prj in canonical.get("projects", []):
            if isinstance(prj, dict):
                if prj.get("name"):
                    chunks.append(str(prj["name"]))
                for b in prj.get("bullets", []):
                    if b:
                        chunks.append(str(b))

    return "\n".join(chunks)


def check_resume_leaks(
    resume_text: str,
    jd_text: str,
    company_name: str,
    job_title: str,
) -> List[Dict[str, str]]:
    """
    Check for leaks of target job details, company name, banned phrasing, or JD copy in resume_text.
    Returns list of {"rule": ..., "snippet": ...}. Returns [] if clean.

    Rules:
    a) Banned phrases (case-insensitive): 'Position:', 'Job Title:', 'Job Description',
       'as per the JD', 'the JD', 'requirements at', 'this role', 'the position',
       'your company', '[', ']', '{{', '}}', 'TODO', 'lorem ipsum'.
    b) Regex: 'aligned with' or 'tailored to' followed within 10 words by
       'requirement', 'position', 'role', or 'JD'. Plain 'aligned with Agile practices' must NOT be flagged.
    c) The target company_name or the exact job_title appearing anywhere in the resume body.
    d) Copy detection: any run of 8 or more consecutive words from jd_text that appears verbatim in resume_text.
       Ignores comma-separated skill lists.
    """
    if not resume_text:
        return []

    issues: List[Dict[str, str]] = []
    text_lower = resume_text.lower()

    # -------------------------------------------------------------------------
    # Rule a: Banned phrases (case-insensitive)
    # -------------------------------------------------------------------------
    for phrase in BANNED_PHRASES:
        p_lower = phrase.lower()
        if p_lower in text_lower:
            # Find the actual casing in resume_text for snippet reporting
            idx = text_lower.find(p_lower)
            snippet = resume_text[idx : idx + len(phrase)]
            issues.append({"rule": "a", "snippet": snippet})

    # -------------------------------------------------------------------------
    # Rule b: Proximity regex
    # -------------------------------------------------------------------------
    for m in RULE_B_REGEX.finditer(resume_text):
        issues.append({"rule": "b", "snippet": m.group(0)})

    # -------------------------------------------------------------------------
    # Rule c: Target company_name or exact job_title in resume body
    # -------------------------------------------------------------------------
    def _check_entity(entity: str) -> None:
        if not entity:
            return
        cleaned = entity.strip()
        # Skip generic placeholder names or the fixed candidate header role prefix
        if len(cleaned) < 2 or cleaned.lower() in (
            "target company",
            "company",
            "unknown",
            "role",
            "full stack developer",
            "full-stack developer",
        ):
            return
        pattern = r"(?:\b|^)" + re.escape(cleaned) + r"(?:\b|$)"
        m = re.search(pattern, resume_text, re.IGNORECASE)
        if m:
            issues.append({"rule": "c", "snippet": m.group(0)})

    _check_entity(company_name)
    _check_entity(job_title)

    # -------------------------------------------------------------------------
    # Rule d: Copy detection of 8+ consecutive words from jd_text
    # -------------------------------------------------------------------------
    if jd_text and jd_text.strip():
        jd_words = jd_text.split()
        if len(jd_words) >= 8:
            i = 0
            while i <= len(jd_words) - 8:
                window = jd_words[i : i + 8]
                window_raw = " ".join(window)

                # Skip if this window in JD is a comma-separated skill list
                if _is_comma_separated_skills(window_raw):
                    i += 1
                    continue

                pattern = r"\s+".join(re.escape(w) for w in window)
                m = re.search(r"(?:\b|^)" + pattern + r"(?:\b|$)", resume_text, re.IGNORECASE)
                if m:
                    # Greedily expand the matching run forward as long as words match
                    end = i + 8
                    while end < len(jd_words):
                        next_window = jd_words[i : end + 1]
                        next_pattern = r"\s+".join(re.escape(w) for w in next_window)
                        m_next = re.search(r"(?:\b|^)" + next_pattern + r"(?:\b|$)", resume_text, re.IGNORECASE)
                        if m_next:
                            end += 1
                            m = m_next
                        else:
                            break

                    snippet = m.group(0)
                    if not _is_comma_separated_skills(snippet):
                        issues.append({"rule": "d", "snippet": snippet})
                    i = end
                else:
                    i += 1

    return issues

"""Bullet quality template, linter, and single-retry regenerator.

Enforces concise, verifiable resume bullets following:
  <strong verb> + <what was built> + <tech, max 3 items> + <what it does/delivers>

Linter rejects (and triggers at most 1 regeneration retry before deterministic
template repair/fallback) any bullet that:
  - lists more than 3 technologies,
  - opens with a weak verb phrase ('Responsible for', 'Worked on', 'Helped', ...),
  - contains numbers/metrics not present in the master profile, or
  - exceeds 25 words.
"""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from core.claims_validator import (
    ALLOWLIST_PROMPT_CONSTRAINT,
    DEFAULT_MASTER_PROFILE_PATH,
    build_skill_allowlist,
    extract_terms_from_section,
)
from core.experience_generator import load_master_profile_experience

MAX_TECHS_PER_BULLET = 3
MAX_WORDS_PER_BULLET = 25

# Match weak passive/helper starters without rejecting exact approved phrasing such as
# "Worked within a senior code-review process using Git."
WEAK_VERB_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"(?:was\s+|were\s+)?responsible\s+for|"
    r"duties\s+included?|"
    r"work(?:ed|ing)?\s+on|"
    r"work(?:ed|ing)?\s+(?:primarily|mainly)\s+with|"
    r"helped(?:\s+(?:to|with|in|build|develop|create|maintain|design|implement))?|"
    r"assisted(?:\s+(?:in|with))?|"
    r"participated\s+in|"
    r"involved\s+in"
    r")\b",
    re.I,
)

# General software practices / concepts excluded when counting "max 3 technologies"
_CONCEPT_NON_TECH_KEYS = frozenset(
    {
        "crud",
        "mvc",
        "oop",
        "seo",
        "responsive_design",
        "unit_testing",
        "accessibility",
        "json",
    }
)

_WEAK_TO_STRONG_REWRITES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^\s*(?:was\s+|were\s+)?responsible\s+for\s+([a-z]+ing)\b", re.I), ""),
    (re.compile(r"^\s*(?:was\s+|were\s+)?responsible\s+for\s+", re.I), "Implemented "),
    (re.compile(r"^\s*worked\s+on\s+([a-z]+ing)\b", re.I), ""),
    (re.compile(r"^\s*worked\s+on\s+", re.I), "Built "),
    (re.compile(r"^\s*work(?:ing)?\s+on\s+", re.I), "Built "),
    (re.compile(r"^\s*work(?:ed|ing)?\s+(?:primarily|mainly)\s+with\s+", re.I), "Built applications using "),
    (re.compile(r"^\s*helped\s+(?:to\s+)?(?:build|develop|implement|design|create|maintain)\b", re.I), "Built"),
    (re.compile(r"^\s*helped\s+(?:with|in)?\s*", re.I), "Built "),
    (re.compile(r"^\s*assisted\s+(?:in|with)\s+", re.I), "Supported "),
    (re.compile(r"^\s*(?:participated|involved)\s+in\s+", re.I), "Contributed to "),
    (re.compile(r"^\s*duties\s+included?\s+", re.I), "Implemented "),
)

_ING_TO_PAST = {
    "building": "Built",
    "developing": "Developed",
    "implementing": "Implemented",
    "designing": "Designed",
    "creating": "Created",
    "maintaining": "Maintained",
    "integrating": "Integrated",
    "managing": "Managed",
    "testing": "Tested",
    "debugging": "Debugged",
    "generating": "Generated",
    "optimizing": "Optimized",
}


def count_bullet_words(bullet: str) -> int:
    """Count words in a single bullet cleanly."""
    clean = re.sub(r"\s+", " ", str(bullet or "").strip("•-*‣▪ \t")).strip()
    if not clean:
        return 0
    return len(clean.split())


def extract_bullet_tech_terms(
    bullet: str,
    *,
    allowlist: Optional[Dict[str, Any]] = None,
    extra_terms: Optional[Sequence[str]] = None,
    include_concepts: bool = False,
) -> List[Dict[str, Any]]:
    """Extract unique canonical technologies referenced inside a single bullet."""
    hits = extract_terms_from_section(str(bullet or ""), allowlist=allowlist, extra_terms=extra_terms)
    out: List[Dict[str, Any]] = []
    seen_keys: Set[str] = set()
    for h in hits:
        ck = str(h.get("key") or "").lower()
        if not ck:
            continue
        if not include_concepts and ck in _CONCEPT_NON_TECH_KEYS:
            continue
        if ck not in seen_keys:
            seen_keys.add(ck)
            out.append(h)
    return out


def _mask_versioned_tech_spans(
    text: str,
    allowlist: Optional[Dict[str, Any]] = None,
) -> str:
    """Blank out recognized tech spans containing version numbers (HTML5, CSS3, PHP 8, fpdf2, WCAG 2.2 AA)."""
    s = str(text or "")
    if not s:
        return ""
    hits = extract_terms_from_section(s, allowlist=allowlist)
    chars = list(s)
    for h in hits:
        surf = str(h.get("surface") or "")
        if re.search(r"\d", surf):
            for idx in range(h["start"], min(h["end"], len(chars))):
                chars[idx] = " "
    masked = "".join(chars)
    masked = re.sub(
        r"\b(?:html5|css3|php\s*[578]|python\s*\d+(?:\.\d+)*\+?|es6\+?|sqlite3|fpdf2|bootstrap\s*[345]|wcag\s*\d+(?:\.\d+)*)\b",
        " ",
        masked,
        flags=re.I,
    )
    return masked


def extract_allowed_profile_numbers(
    profile: Optional[Dict[str, Any]] = None,
    *,
    exp_entry: Optional[Dict[str, Any]] = None,
    project_entry: Optional[Dict[str, Any]] = None,
    extra_texts: Sequence[str] = (),
    include_master_defaults: bool = False,
) -> Set[str]:
    """Collect numeric tokens verified in the candidate/master profile sources."""
    p = profile if isinstance(profile, dict) else {}
    parts: List[str] = []

    if isinstance(exp_entry, dict):
        for k in ("period", "start_date", "end_date"):
            if exp_entry.get(k):
                parts.append(str(exp_entry[k]))
        for b in (exp_entry.get("bullets") or []):
            if b:
                parts.append(str(b))
        for r in (exp_entry.get("responsibilities") or []):
            if isinstance(r, dict):
                parts.append(f"{r.get('text', '')} {r.get('bullet', '')}")
            elif isinstance(r, str):
                parts.append(r)

    if isinstance(project_entry, dict):
        parts.append(f"{project_entry.get('name', '')} {project_entry.get('stack', '')}")
        for key in ("bullets", "description", "contributions"):
            for item in (project_entry.get(key) or []):
                if item:
                    parts.append(str(item))

    if p:
        for ex in (p.get("experience") or []):
            if not isinstance(ex, dict):
                continue
            for k in ("period", "start_date", "end_date"):
                if ex.get(k):
                    parts.append(str(ex[k]))
            for b in (ex.get("bullets") or []):
                if b:
                    parts.append(str(b))
            for r in (ex.get("responsibilities") or []):
                if isinstance(r, dict):
                    parts.append(f"{r.get('text', '')} {r.get('bullet', '')}")
        for sx in (p.get("structured_experience") or []):
            if isinstance(sx, dict):
                for r in (sx.get("responsibilities") or []):
                    if isinstance(r, dict):
                        parts.append(f"{r.get('text', '')} {r.get('bullet', '')}")
        for prj in (p.get("projects") or []):
            if isinstance(prj, dict):
                parts.append(f"{prj.get('name', '')} {prj.get('stack', '')}")
                for key in ("bullets", "description", "contributions"):
                    for item in (prj.get(key) or []):
                        if item:
                            parts.append(str(item))
        if not exp_entry and not project_entry and p.get("resume_text"):
            parts.append(str(p["resume_text"]))
    elif include_master_defaults and os.path.exists(DEFAULT_MASTER_PROFILE_PATH):
        m_exp = load_master_profile_experience(DEFAULT_MASTER_PROFILE_PATH)
        for ex in (m_exp.get("experience") or []):
            for r in (ex.get("responsibilities") or []):
                if isinstance(r, dict):
                    parts.append(f"{r.get('text', '')} {r.get('bullet', '')}")

    for et in (extra_texts or ()):
        if et:
            parts.append(str(et))

    blob = " ".join(parts)
    nums: Set[str] = set()
    for m in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", blob):
        nums.add(m.group(0).replace(",", ""))
    return nums


def lint_bullet(
    bullet: str,
    *,
    profile: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    allowed_numbers: Optional[Set[str]] = None,
    max_techs: int = MAX_TECHS_PER_BULLET,
    max_words: int = MAX_WORDS_PER_BULLET,
    extra_tech_terms: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Lint a single bullet against technology cap, strong verb, profile numbers, and word count."""
    b = re.sub(r"\s+", " ", str(bullet or "").strip("•-*‣▪ \t")).strip()
    reasons: List[str] = []

    if not b:
        return {
            "bullet": "",
            "passed": False,
            "reasons": ["empty_bullet"],
            "messages": ["bullet is empty"],
            "techs": [],
            "tech_count": 0,
            "word_count": 0,
            "bad_numbers": [],
        }

    messages: List[str] = []
    al = allowlist if allowlist is not None else (build_skill_allowlist(profile) if profile else None)

    tech_hits = extract_bullet_tech_terms(b, allowlist=al, extra_terms=extra_tech_terms)
    tech_names = [h["canonical"] for h in tech_hits]
    if len(tech_names) > max_techs:
        reasons.append("too_many_technologies")
        messages.append(f"lists {len(tech_names)} technologies ({', '.join(tech_names)}; max {max_techs})")

    if WEAK_VERB_PREFIX_RE.match(b):
        reasons.append("weak_opening_verb")
        messages.append("starts with a weak verb phrase")

    nums_allowed = (
        allowed_numbers
        if allowed_numbers is not None
        else extract_allowed_profile_numbers(profile, include_master_defaults=(profile is None))
    )
    masked = _mask_versioned_tech_spans(b, allowlist=al)
    bad_nums: List[str] = []
    for m_num in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", masked):
        tok_clean = m_num.group(0).replace(",", "")
        if tok_clean and tok_clean not in nums_allowed:
            bad_nums.append(m_num.group(0))
    if bad_nums:
        reasons.append("unverified_number")
        messages.append(f"contains number/metric not in profile ({', '.join(bad_nums)})")

    word_count = count_bullet_words(b)
    if word_count > max_words:
        reasons.append("over_word_limit")
        messages.append(f"exceeds {max_words}-word limit ({word_count} words)")

    return {
        "bullet": b,
        "passed": len(reasons) == 0,
        "reasons": reasons,
        "messages": messages,
        "techs": tech_names,
        "tech_count": len(tech_names),
        "word_count": word_count,
        "bad_numbers": bad_nums,
    }


def lint_bullets(
    bullets: Sequence[str],
    *,
    profile: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    allowed_numbers: Optional[Set[str]] = None,
    max_techs: int = MAX_TECHS_PER_BULLET,
    max_words: int = MAX_WORDS_PER_BULLET,
    extra_tech_terms: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Lint a sequence of bullets and summarize passing vs failing items."""
    al = allowlist if allowlist is not None else (build_skill_allowlist(profile) if profile else None)
    nums_allowed = (
        allowed_numbers
        if allowed_numbers is not None
        else extract_allowed_profile_numbers(profile, include_master_defaults=(profile is None))
    )
    reports = [
        lint_bullet(
            b,
            profile=profile,
            allowlist=al,
            allowed_numbers=nums_allowed,
            max_techs=max_techs,
            max_words=max_words,
            extra_tech_terms=extra_tech_terms,
        )
        for b in (bullets or [])
        if str(b or "").strip()
    ]
    failing = [r for r in reports if not r["passed"]]
    return {
        "valid": len(failing) == 0,
        "reports": reports,
        "failing": failing,
        "passing_bullets": [r["bullet"] for r in reports if r["passed"]],
    }


def _repair_bullet_to_template(
    bullet: str,
    *,
    profile: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    allowed_numbers: Optional[Set[str]] = None,
    max_techs: int = MAX_TECHS_PER_BULLET,
    max_words: int = MAX_WORDS_PER_BULLET,
    extra_tech_terms: Optional[Sequence[str]] = None,
) -> Optional[str]:
    """Deterministically repair a failing bullet into compliant <=3 tech, <=25 word template form."""
    s = re.sub(r"\s+", " ", str(bullet or "").strip("•-*‣▪ \t")).strip()
    if not s:
        return None
    al = allowlist if allowlist is not None else (build_skill_allowlist(profile) if profile else None)
    nums_allowed = (
        allowed_numbers
        if allowed_numbers is not None
        else extract_allowed_profile_numbers(profile, include_master_defaults=(profile is None))
    )

    # 1. Replace weak starter verb cleanly
    for pat, repl in _WEAK_TO_STRONG_REWRITES:
        m = pat.match(s)
        if m:
            if m.lastindex and m.group(1):
                ing = m.group(1).lower()
                strong = _ING_TO_PAST.get(ing, ing.capitalize())
                s = f"{strong}{s[m.end():]}"
            else:
                s = f"{repl}{s[m.end():]}"
            break
    if s and s[0].islower():
        s = s[0].upper() + s[1:]

    # 2. If unprofiled numbers/metrics appear, strip fabricated numeric clauses before final check
    masked = _mask_versioned_tech_spans(s, allowlist=al)
    has_bad_num = any(
        m_num.group(0).replace(",", "") not in nums_allowed
        for m_num in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", masked)
    )
    if has_bad_num:
        # Remove fabricated percentage/multiplier/count phrases safely
        s = re.sub(
            r"\s*\b(?:by|across|over|under|for|with)?\s*\d+(?:,\d{3})*(?:\.\d+)?\s*(?:%|x|\+|ms|sec|seconds|minutes|hours|days|users|clients|requests|queries|endpoints|tables|modules|pages)?\b",
            " ",
            s,
            flags=re.I,
        )
        s = re.sub(r"\s+", " ", s).strip(" ,;:-")

    # 3. Reduce technologies above max_techs (keep top 3 in priority order)
    tech_hits = extract_bullet_tech_terms(s, allowlist=al, extra_terms=extra_tech_terms)
    if len(tech_hits) > max_techs:
        to_drop = tech_hits[max_techs:]
        spans = sorted(
            [(h["start"], h["end"]) for h in to_drop],
            key=lambda sp: sp[0],
            reverse=True,
        )
        for st, en in spans:
            s = s[:st] + s[en:]
        s = re.sub(r"\s*,\s*(?:and\s+)?(?=[.,;:]|$)", "", s)
        s = re.sub(r",\s*,+", ", ", s)
        s = re.sub(r"\b(?:and|using|with)\s*(?=[.,;:]|$)", "", s, flags=re.I)
        s = re.sub(r"\b(using|with)\s+(?:and|or)\s+", r"\1 ", s, flags=re.I)
        s = re.sub(r"\s+", " ", s).strip(" ,;:-")

    # 4. Trim filler/excess words while keeping within <= max_words
    if count_bullet_words(s) > max_words:
        # Take first sentence and trim trailing parenthetical or ';'-joined tail first
        s = re.split(r"(?<=[.!?])\s+", s, maxsplit=1)[0].strip()
        for tail_pat in (
            r"\s*;\s*[^;]{8,}$",
            r",\s+(?:while|ensuring|allowing|including|supporting|resulting\s+in)\s+[^,]{8,}$",
            r"\s+\([^)]{8,}\)\.?$",
        ):
            if count_bullet_words(s) <= max_words:
                break
            cand = re.sub(tail_pat, "", s, flags=re.I).strip(" ,;:-")
            if count_bullet_words(cand) >= 6:
                s = cand
        words = s.split()
        if len(words) > max_words:
            # Trim dangling trailing conjunctions/prepositions after word cap
            capped = words[:max_words]
            while len(capped) > 6 and capped[-1].lower().rstrip(".,;:") in {
                "and", "or", "with", "using", "via", "for", "to", "in", "on", "of", "by", "across", "the", "a", "an",
            }:
                capped.pop()
            s = " ".join(capped).rstrip(" ,;:-")

    if not s or count_bullet_words(s) < 5:
        return None
    if not s.endswith((".", "!", "?")):
        s += "."

    recheck = lint_bullet(
        s,
        profile=profile,
        allowlist=al,
        allowed_numbers=nums_allowed,
        max_techs=max_techs,
        max_words=max_words,
        extra_tech_terms=extra_tech_terms,
    )
    return recheck["bullet"] if recheck["passed"] else None


def build_bullet_lint_regen_prompt(
    bad_items: Sequence[Dict[str, Any]],
    *,
    section_label: str = "bullets",
    verified_evidence: str = "",
    allowlist: Optional[Dict[str, Any]] = None,
    max_techs: int = MAX_TECHS_PER_BULLET,
    max_words: int = MAX_WORDS_PER_BULLET,
) -> str:
    """Build a targeted single-retry regeneration prompt for bullets that failed lint rules."""
    issues_lines = []
    for item in bad_items:
        reasons_str = "; ".join(item.get("messages") or item.get("reasons") or ["failed lint"])
        issues_lines.append(f'- "{item.get("bullet", "")}" -> FIX: {reasons_str}')
    allow_txt = (allowlist or {}).get("prompt_allowlist_text") or ""

    return (
        f"{ALLOWLIST_PROMPT_CONSTRAINT}\n"
        f"Rewrite ONLY the failing {section_label} so every bullet strictly follows this template:\n"
        f"  <strong verb> + <what was built> + <tech, max {max_techs} items> + <what it does/delivers>\n\n"
        f"MANDATORY LINTER RULES:\n"
        f"1. List AT MOST {max_techs} technologies per bullet.\n"
        f"2. NEVER start with weak verbs ('Responsible for', 'Worked on', 'Helped', 'Assisted with').\n"
        f"3. NEVER invent numbers, percentages, or metrics not in the verified profile.\n"
        f"4. Keep EVERY bullet <= {max_words} words and focused on a single verified contribution.\n\n"
        f"FAILING BULLETS TO FIX:\n" + "\n".join(issues_lines) + "\n\n"
        + (f"ALLOWED SKILLS:\n{allow_txt}\n\n" if allow_txt else "")
        + (f"VERIFIED EVIDENCE (DO NOT INVENT):\n{verified_evidence[:2000]}\n\n" if verified_evidence else "")
        + 'Return STRICT JSON: {"bullets": ["Compliant bullet 1", "..."]}. No commentary.'
    )


def lint_and_regenerate_bullets(
    bullets: Sequence[str],
    *,
    profile: Optional[Dict[str, Any]] = None,
    allowlist: Optional[Dict[str, Any]] = None,
    allowed_numbers: Optional[Set[str]] = None,
    section_label: str = "bullets",
    verified_evidence: str = "",
    regenerator: Optional[Callable[[str], Optional[Sequence[str]]]] = None,
    max_retries: int = 1,
    fallback_bullets: Optional[Sequence[str]] = None,
    extra_tech_terms: Optional[Sequence[str]] = None,
    max_techs: int = MAX_TECHS_PER_BULLET,
    max_words: int = MAX_WORDS_PER_BULLET,
) -> Dict[str, Any]:
    """Lint bullets, retry once via `regenerator` if rejected, then repair/fallback deterministically."""
    al = allowlist if allowlist is not None else (build_skill_allowlist(profile) if profile else None)
    nums_allowed = (
        allowed_numbers
        if allowed_numbers is not None
        else extract_allowed_profile_numbers(profile, include_master_defaults=(profile is None))
    )

    initial_list = [str(b).strip() for b in (bullets or []) if str(b or "").strip()]
    first_res = lint_bullets(
        initial_list,
        profile=profile,
        allowlist=al,
        allowed_numbers=nums_allowed,
        max_techs=max_techs,
        max_words=max_words,
        extra_tech_terms=extra_tech_terms,
    )
    if first_res["valid"]:
        return {
            "bullets": list(first_res["passing_bullets"]),
            "regenerated": False,
            "retries_used": 0,
            "initial_failures": [],
            "remaining_failures": [],
            "repaired_count": 0,
        }

    retries_used = 0
    candidate_list = list(initial_list)
    if regenerator is not None and max_retries >= 1:
        retries_used = 1
        regen_prompt = build_bullet_lint_regen_prompt(
            first_res["failing"],
            section_label=section_label,
            verified_evidence=verified_evidence,
            allowlist=al,
            max_techs=max_techs,
            max_words=max_words,
        )
        try:
            regen_out = regenerator(regen_prompt)
            if isinstance(regen_out, (list, tuple)) and any(str(x or "").strip() for x in regen_out):
                candidate_list = [str(x).strip() for x in regen_out if str(x or "").strip()]
        except Exception:
            pass

    after_res = lint_bullets(
        candidate_list,
        profile=profile,
        allowlist=al,
        allowed_numbers=nums_allowed,
        max_techs=max_techs,
        max_words=max_words,
        extra_tech_terms=extra_tech_terms,
    )
    if after_res["valid"]:
        return {
            "bullets": list(after_res["passing_bullets"]),
            "regenerated": retries_used > 0,
            "retries_used": retries_used,
            "initial_failures": first_res["failing"],
            "remaining_failures": [],
            "repaired_count": 0,
        }

    # Deterministic template repair / fallback so failing bullets never leak through
    final_bullets: List[str] = []
    repaired_count = 0
    seen_norm: Set[str] = set()
    for rep in after_res["reports"]:
        chosen: Optional[str] = rep["bullet"] if rep["passed"] else None
        if not chosen:
            chosen = _repair_bullet_to_template(
                rep["bullet"],
                profile=profile,
                allowlist=al,
                allowed_numbers=nums_allowed,
                max_techs=max_techs,
                max_words=max_words,
                extra_tech_terms=extra_tech_terms,
            )
            if chosen:
                repaired_count += 1
        if chosen:
            sig = re.sub(r"[^a-z0-9]", "", chosen.lower())
            if sig and sig not in seen_norm:
                seen_norm.add(sig)
                final_bullets.append(chosen)

    if not final_bullets and fallback_bullets:
        for fb in fallback_bullets:
            chk = lint_bullet(
                fb,
                profile=profile,
                allowlist=al,
                allowed_numbers=nums_allowed,
                max_techs=max_techs,
                max_words=max_words,
                extra_tech_terms=extra_tech_terms,
            )
            if chk["passed"]:
                final_bullets.append(chk["bullet"])

    return {
        "bullets": final_bullets,
        "regenerated": retries_used > 0,
        "retries_used": retries_used,
        "initial_failures": first_res["failing"],
        "remaining_failures": after_res["failing"],
        "repaired_count": repaired_count,
    }

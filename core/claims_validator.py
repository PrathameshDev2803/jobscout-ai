"""Post-generation resume claims validator and JD gap report builder.

Validates tailored resume content across all five key sections
(`title`, `summary`, `skills_section`, `experience_bullets`, `project_bullets`)
against the candidate's structured skill allowlist (`data/master_profile.json`
and/or verified profile evidence), resolves aliases (e.g. JS -> JavaScript,
Postgres -> PostgreSQL), strips or guides regeneration of disallowed claims,
computes uncapped JD `gap_skills`, and logs every stripped claim.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_MASTER_PROFILE_PATH = os.path.join(BASE_DIR, "data", "master_profile.json")
DEFAULT_CLAIMS_LOG_PATH = os.path.join(BASE_DIR, "stripped_claims.log")

ALLOWLIST_PROMPT_CONSTRAINT = (
    "Only use skills from this allowlist. Never state proficiency in anything outside it."
)

VALID_LEVELS = frozenset({"professional", "advanced", "intermediate", "learning", "unrated"})
VALIDATED_SECTIONS = (
    "title",
    "summary",
    "skills_section",
    "experience_bullets",
    "project_bullets",
)
_FACET_CATEGORY_MAP = {
    "frontend": "Frontend",
    "backend": "Backend",
    "database": "Database",
    "tools": "Tools & Technologies",
    "concepts": "Web & Concepts",
    "cloud_devops": "Cloud & DevOps",
    "data_ai": "Data & AI",
    "domain": "Domain",
}

logger = logging.getLogger("jobscout.claims_validator")


def _ro():
    import core.resume_optimizer as ro
    return ro


def _sr():
    import core.job_fit.skill_relations as sr
    return sr


# Common canonical aliases & technologies ensured detectable regardless of profile skills
_COMMON_TECH_SPECS: List[Tuple[str, str, Tuple[str, ...]]] = [
    ("javascript", "JavaScript", ("javascript", "js", "ecmascript", "es6", "es6+")),
    ("typescript", "TypeScript", ("typescript", "ts")),
    ("postgresql", "PostgreSQL", ("postgresql", "postgres", "psql", "pg")),
    ("mysql", "MySQL", ("mysql",)),
    ("php", "PHP", ("php", "php 8", "php8", "php 7", "php7")),
    ("codeigniter", "CodeIgniter", ("codeigniter", "code igniter", "ci3", "ci4")),
    ("ajax", "AJAX", ("ajax",)),
    ("jquery", "jQuery", ("jquery",)),
    ("laravel", "Laravel", ("laravel",)),
    ("symfony", "Symfony", ("symfony",)),
    ("cakephp", "CakePHP", ("cakephp",)),
    ("yii", "Yii", ("yii", "yii2")),
    ("wordpress", "WordPress", ("wordpress",)),
    ("shopify", "Shopify", ("shopify", "shopify liquid")),
    ("magento", "Magento", ("magento",)),
    ("html", "HTML", ("html", "html5")),
    ("css", "CSS", ("css", "css3")),
    ("tailwind_css", "Tailwind CSS", ("tailwind css", "tailwindcss", "tailwind")),
    ("bootstrap", "Bootstrap", ("bootstrap", "bootstrap 5", "bootstrap 4")),
    ("sass___scss", "Sass / SCSS", ("sass", "scss")),
    ("react", "React", ("react", "reactjs", "react.js")),
    ("react_router", "React Router", ("react router", "react-router", "react-router-dom")),
    ("nextjs", "Next.js", ("next.js", "nextjs", "next js")),
    ("vuejs", "Vue.js", ("vue", "vuejs", "vue.js", "nuxt", "nuxtjs", "nuxt.js")),
    ("angular", "Angular", ("angular", "angularjs", "angular.js")),
    ("redux", "Redux", ("redux", "redux toolkit")),
    ("nodejs", "Node.js", ("node.js", "nodejs", "node js")),
    ("expressjs", "Express.js", ("express.js", "expressjs")),
    ("nestjs", "NestJS", ("nestjs", "nest.js")),
    ("mongodb", "MongoDB", ("mongodb", "mongo")),
    ("mongoose", "Mongoose", ("mongoose",)),
    ("redis", "Redis", ("redis",)),
    ("ms_sql", "SQL Server", ("sql server", "mssql", "ms sql")),
    ("oracle_db", "Oracle DB", ("oracle db", "oracle sql", "pl/sql")),
    ("sqlite", "SQLite", ("sqlite", "sqlite3")),
    ("sql", "SQL", ("sql",)),
    ("python", "Python", ("python", "python3")),
    ("django", "Django", ("django",)),
    ("flask", "Flask", ("flask",)),
    ("fastapi", "FastAPI", ("fastapi",)),
    ("java", "Java", ("java",)),
    ("spring_boot", "Spring Boot", ("spring boot", "springboot", "spring framework")),
    ("csharp", "C#", ("c#", "csharp")),
    ("dotnet", ".NET", (".net", "asp.net", "asp.net core", "dotnet")),
    ("go", "Go", ("golang",)),
    ("rust", "Rust", ("rust",)),
    ("ruby_on_rails", "Ruby on Rails", ("ruby on rails", "rails")),
    ("git", "Git", ("git",)),
    ("github", "GitHub", ("github",)),
    ("github_actions", "GitHub Actions", ("github actions",)),
    ("gitlab", "GitLab", ("gitlab",)),
    ("ci_cd", "CI/CD", ("ci/cd", "cicd", "ci cd")),
    ("docker", "Docker", ("docker", "dockerfile")),
    ("kubernetes", "Kubernetes", ("kubernetes", "k8s")),
    ("aws", "AWS", ("aws", "amazon web services")),
    ("azure", "Azure", ("azure", "microsoft azure")),
    ("gcp", "GCP", ("gcp", "google cloud", "google cloud platform")),
    ("terraform", "Terraform", ("terraform",)),
    ("jenkins", "Jenkins", ("jenkins",)),
    ("graphql", "GraphQL", ("graphql",)),
    ("rest_apis", "REST APIs", ("rest api", "rest apis", "restful api", "restful apis", "restful", "rest")),
    ("xampp", "XAMPP", ("xampp",)),
    ("phpmyadmin", "phpMyAdmin", ("phpmyadmin",)),
    ("phpmailer", "PHPMailer", ("phpmailer",)),
    ("composer", "Composer", ("composer",)),
    ("phpoffice", "PhpOffice", ("phpoffice", "phpspreadsheet", "phpword")),
    ("tiptap", "Tiptap", ("tiptap",)),
    ("streamlit", "Streamlit", ("streamlit",)),
    ("gemini_api", "Gemini API", ("gemini api", "google gemini api", "google gemini")),
    ("fpdf2", "fpdf2", ("fpdf2", "fpdf")),
    ("pymupdf", "PyMuPDF", ("pymupdf", "fitz")),
    ("scikit_learn", "scikit-learn", ("scikit-learn", "sklearn")),
    ("pandas", "pandas", ("pandas",)),
    ("playwright", "Playwright", ("playwright",)),
    ("webpack", "Webpack", ("webpack",)),
    ("vite", "Vite", ("vite",)),
]

_COMMON_ALIAS_TO_KEY: Dict[str, str] = {}
_COMMON_KEY_TO_DISPLAY: Dict[str, str] = {}
_COMMON_TERM_PATTERNS: List[Tuple[str, str, str, re.Pattern[str]]] = []


def _compile_term_regex(alias: str) -> re.Pattern[str]:
    escaped = re.escape(alias.strip())
    # Preserve multi-whitespace flexibility inside phrases
    escaped = escaped.replace(r"\ ", r"\s+")
    if re.search(r"^[A-Za-z0-9]", alias) and re.search(r"[A-Za-z0-9]$", alias):
        pat = rf"(?<!\w){escaped}(?!\w)"
    else:
        pat = rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])"
    return re.compile(pat, re.I)


def _init_common_patterns() -> None:
    seen_pairs: Set[Tuple[str, str]] = set()
    all_specs: List[Tuple[str, str, str]] = []
    for key, disp, aliases in _COMMON_TECH_SPECS:
        _COMMON_KEY_TO_DISPLAY[key] = disp
        _COMMON_ALIAS_TO_KEY[key.lower()] = key
        _COMMON_ALIAS_TO_KEY[disp.lower()] = key
        for al in aliases:
            al_low = al.strip().lower()
            if al_low:
                _COMMON_ALIAS_TO_KEY[al_low] = key
                if (key, al_low) not in seen_pairs:
                    seen_pairs.add((key, al_low))
                    all_specs.append((key, disp, al.strip()))
    # Longer phrases first to reduce partial overlaps
    all_specs.sort(key=lambda item: len(item[2]), reverse=True)
    for key, disp, alias in all_specs:
        _COMMON_TERM_PATTERNS.append((key, disp, alias, _compile_term_regex(alias)))


_init_common_patterns()


def load_master_profile_skills(path: Optional[str] = None) -> List[Dict[str, Any]]:
    """Load structured candidate skill entries from `data/master_profile.json`."""
    target = path or DEFAULT_MASTER_PROFILE_PATH
    if not target or not os.path.exists(target):
        return []
    try:
        with open(target, encoding="utf-8") as fh:
            raw = json.load(fh)
    except Exception:
        return []

    raw_skills = raw.get("skills", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    entries: List[Dict[str, Any]] = []
    seen_names: Set[str] = set()
    for item in raw_skills:
        if not isinstance(item, dict):
            continue
        skill_name = str(item.get("skill") or "").strip()
        if not skill_name:
            continue
        low_name = skill_name.lower()
        if low_name in seen_names:
            continue
        seen_names.add(low_name)

        level_raw = str(item.get("level") or "unrated").strip().lower()
        level = level_raw if level_raw in VALID_LEVELS else "unrated"
        category = str(item.get("category") or "Other").strip() or "Other"
        raw_aliases = item.get("aliases") or []
        aliases: List[str] = []
        seen_al: Set[str] = set()
        for al in [skill_name, *(raw_aliases if isinstance(raw_aliases, list) else [])]:
            al_s = str(al or "").strip()
            if al_s and al_s.lower() not in seen_al:
                seen_al.add(al_s.lower())
                aliases.append(al_s)

        entries.append(
            {
                "skill": skill_name,
                "level": level,
                "aliases": aliases,
                "category": category,
            }
        )
    return entries


def _normalize_with_all_catalogs(raw: str) -> Tuple[str, str, str]:
    """Normalize a raw term using common aliases + skill_relations + resume_optimizer."""
    s = re.sub(r"\s+", " ", str(raw or "").strip(" \t•-*‣▪:,;"))
    if not s:
        return "", "", "tools"
    low = s.lower()
    if low in _COMMON_ALIAS_TO_KEY:
        ck = _COMMON_ALIAS_TO_KEY[low]
        disp = _COMMON_KEY_TO_DISPLAY.get(ck, s)
        # Check canonical facet from skill_relations/resume_optimizer if available
        _, _, cfac = _sr().normalize_skill_v2(disp)
        return ck, disp, cfac
    ck, cdisp, cfac = _sr().normalize_skill_v2(s)
    if low == "go" and ck == "golang":
        return "golang", "Go", "backend"
    return ck, cdisp, cfac


def resolve_term_to_canonical(
    term: str,
    allowlist: Optional[Dict[str, Any]] = None,
) -> Tuple[str, str]:
    """Resolve a term or alias (e.g. 'JS', 'Postgres') to (canonical_key, display_name)."""
    s = re.sub(r"\s+", " ", str(term or "").strip(" \t•-*‣▪:,;"))
    if not s:
        return "", ""
    low = s.lower()
    if allowlist:
        al_map = allowlist.get("alias_to_key") or {}
        k2d = allowlist.get("key_to_display") or {}
        if low in al_map:
            ck = al_map[low]
            return ck, k2d.get(ck, s)

    ck, cdisp, _ = _normalize_with_all_catalogs(s)
    if allowlist:
        k2d = allowlist.get("key_to_display") or {}
        if ck in k2d:
            return ck, k2d[ck]
    return ck, cdisp


def _format_prompt_allowlist(entries: Dict[str, Dict[str, Any]], display_names: List[str]) -> str:
    if not display_names:
        return "(no verified skills listed)"
    by_cat: Dict[str, List[str]] = {}
    for disp in display_names:
        low = disp.lower()
        matched_entry = None
        for entry in entries.values():
            if entry.get("skill", "").lower() == low:
                matched_entry = entry
                break
        cat = (matched_entry or {}).get("category") or "Verified Skills"
        lvl = (matched_entry or {}).get("level") or "unrated"
        label = f"{disp} ({lvl})" if lvl != "unrated" else f"{disp} (unrated)"
        by_cat.setdefault(cat, []).append(label)
    lines = [f"- {cat}: {', '.join(items)}" for cat, items in by_cat.items()]
    return "\n".join(lines)


def build_skill_allowlist(
    profile: Optional[Dict[str, Any]] = None,
    master_path: Optional[str] = None,
) -> Dict[str, Any]:
    """Build the alias-aware skill allowlist from `profile` and structured skill entries.

    Isolation rule: synthetic dicts passed without `structured_skills` (such as
    unit-test or uploaded profiles) never inherit `data/master_profile.json`
    implicitly unless `profile is None` or `master_path` is explicitly provided.
    """
    ro = _ro()
    p = profile if isinstance(profile, dict) else {}

    structured_entries: List[Dict[str, Any]] = []
    if profile is None or master_path is not None:
        structured_entries = load_master_profile_skills(master_path)
    elif isinstance(p.get("structured_skills"), list) and p.get("structured_skills"):
        # Explicit structured skills attached to profile (e.g. local owner profile)
        structured_entries = [e for e in p["structured_skills"] if isinstance(e, dict) and e.get("skill")]

    allowed_keys: Set[str] = set()
    alias_to_key: Dict[str, str] = {}
    key_to_display: Dict[str, str] = {}
    key_to_level: Dict[str, str] = {}
    key_to_category: Dict[str, str] = {}
    custom_lookup: Dict[str, Tuple[str, str]] = {}
    entries: Dict[str, Dict[str, Any]] = {}

    def _add_entry(skill_disp: str, level: str, aliases: Iterable[str], category: str) -> None:
        ck, norm_disp, cfac = _normalize_with_all_catalogs(skill_disp)
        if not ck:
            return
        canon_disp = skill_disp.strip() or norm_disp or _COMMON_KEY_TO_DISPLAY.get(ck, skill_disp)
        allowed_keys.add(ck)
        key_to_display.setdefault(ck, canon_disp)
        cur_lvl = key_to_level.get(ck, "unrated")
        norm_lvl = str(level or "unrated").strip().lower()
        if norm_lvl not in VALID_LEVELS:
            norm_lvl = "unrated"
        if cur_lvl == "unrated" and norm_lvl != "unrated":
            key_to_level[ck] = norm_lvl
        else:
            key_to_level.setdefault(ck, norm_lvl)
        if category and (ck not in key_to_category or key_to_category[ck] in ("", "Other", "Verified Skills")):
            key_to_category[ck] = category

        all_al: List[str] = []
        seen_al: Set[str] = set()
        for candidate in [canon_disp, norm_disp, ck, *list(aliases)]:
            cand_s = str(candidate or "").strip()
            if not cand_s:
                continue
            cand_low = cand_s.lower()
            alias_to_key[cand_low] = ck
            # Also register _normalize_with_all_catalogs result of alias ONLY if unmapped
            al_ck, _, _ = _normalize_with_all_catalogs(cand_s)
            if al_ck == ck:
                alias_to_key[al_ck] = ck
            if cand_low not in seen_al:
                seen_al.add(cand_low)
                all_al.append(cand_s)

        if ck not in ro._SKILL_SPEC_BY_KEY and ck not in _sr()._EXTENDED_SPEC_BY_KEY:
            custom_lookup[ck] = (key_to_display[ck], cfac or "tools")

        existing = entries.get(ck)
        if not existing:
            entries[ck] = {
                "skill": key_to_display[ck],
                "level": key_to_level[ck],
                "aliases": all_al,
                "category": key_to_category.get(ck, "Other"),
            }
        else:
            existing["level"] = key_to_level[ck]
            existing["category"] = key_to_category.get(ck, existing["category"])
            merged_low = {a.lower() for a in existing["aliases"]}
            for a in all_al:
                if a.lower() not in merged_low:
                    existing["aliases"].append(a)
                    merged_low.add(a.lower())

    for se in structured_entries:
        _add_entry(
            str(se.get("skill") or ""),
            str(se.get("level") or "unrated"),
            se.get("aliases") or [],
            str(se.get("category") or "Other"),
        )

    # Also include verified profile evidence (respecting rule that profile.json levels stay canonical)
    if p:
        inv = ro.build_skill_evidence_inventory(p)
        for ck, item in inv.items():
            disp = str(item.get("display_name") or "").strip() or ck
            lvl = str(item.get("skill_level") or "unrated").strip().lower()
            fac = str(item.get("facet") or "tools")
            variants = list(item.get("literal_variants") or [])
            # Keep structured category if already populated, else derive from facet
            cat = key_to_category.get(ck) or _FACET_CATEGORY_MAP.get(fac, "Tools & Technologies")
            _add_entry(disp, lvl, variants, cat)
            if ck not in allowed_keys:
                allowed_keys.add(ck)
                key_to_display[ck] = disp

    # Seed common aliases matching any allowed key
    for al_low, common_ck in _COMMON_ALIAS_TO_KEY.items():
        if common_ck in allowed_keys:
            alias_to_key.setdefault(al_low, common_ck)

    display_names = [key_to_display[k] for k in sorted(allowed_keys, key=lambda k: key_to_display[k].lower())]
    return {
        "allowed_keys": allowed_keys,
        "alias_to_key": alias_to_key,
        "key_to_display": key_to_display,
        "key_to_level": key_to_level,
        "key_to_category": key_to_category,
        "custom_lookup": custom_lookup,
        "entries": entries,
        "display_names": display_names,
        "prompt_allowlist_text": _format_prompt_allowlist(entries, display_names),
    }


def _strip_parenthetical_level(token: str) -> str:
    return re.sub(r"\s*\([^)]*\)\s*$", "", str(token or "")).strip()


def extract_terms_from_section(
    text: str,
    allowlist: Optional[Dict[str, Any]] = None,
    extra_terms: Optional[Sequence[str]] = None,
) -> List[Dict[str, Any]]:
    """Extract every recognized technology/tool/skill term and span from section text."""
    s = str(text or "")
    if not s.strip():
        return []

    raw_hits: List[Tuple[int, int, str, str, str]] = []  # (start, end, key, canonical, surface)
    custom_lookup = dict((allowlist or {}).get("custom_lookup") or {})

    # 1. Include dynamic custom aliases from allowlist & extra_terms (e.g. JD skills)
    dynamic_specs: List[Tuple[str, str, str, re.Pattern[str]]] = []
    seen_dyn: Set[Tuple[str, str]] = set()

    if allowlist:
        k2d = allowlist.get("key_to_display") or {}
        for al_low, ck in (allowlist.get("alias_to_key") or {}).items():
            if len(al_low) < 2 and al_low not in ("c", "r"):
                continue
            disp = k2d.get(ck, al_low)
            if (ck, al_low) not in seen_dyn:
                seen_dyn.add((ck, al_low))
                dynamic_specs.append((ck, disp, al_low, _compile_term_regex(al_low)))

    for raw_ext in (extra_terms or []):
        ext_s = _strip_parenthetical_level(str(raw_ext or "").strip())
        if not ext_s or len(ext_s) < 2:
            continue
        ck, disp = resolve_term_to_canonical(ext_s, allowlist)
        if ck:
            for cand in (ext_s.lower(), disp.lower()):
                if len(cand) >= 2 and (ck, cand) not in seen_dyn:
                    seen_dyn.add((ck, cand))
                    dynamic_specs.append((ck, disp, cand, _compile_term_regex(cand)))
            if ck not in custom_lookup and ck not in _ro()._SKILL_SPEC_BY_KEY:
                custom_lookup[ck] = (disp, "tools")

    # 2. Scan with compiled resume_optimizer + skill_relations catalogs
    ro = _ro()
    sr = _sr()
    for ck, cdisp, rx, _ in ro._COMPILED_SKILL_CATALOG:
        ck_norm, disp_norm = resolve_term_to_canonical(cdisp, allowlist)
        use_key = ck_norm or ck
        use_disp = disp_norm or cdisp
        for m in rx.finditer(s):
            raw_hits.append((m.start(), m.end(), use_key, use_disp, m.group(0)))

    for ek, disp, rx, _ in sr._EXTENDED_COMPILED:
        ck_norm, disp_norm = resolve_term_to_canonical(disp, allowlist)
        use_key = ck_norm or ek
        use_disp = disp_norm or disp
        for m in rx.finditer(s):
            raw_hits.append((m.start(), m.end(), use_key, use_disp, m.group(0)))

    # 3. Scan with common tech aliases (JS, Postgres, CodeIgniter, Ajax, jQuery, etc.)
    for ck, disp, _, rx in _COMMON_TERM_PATTERNS:
        ck_norm, disp_norm = resolve_term_to_canonical(disp, allowlist)
        use_key = ck_norm or ck
        use_disp = disp_norm or disp
        for m in rx.finditer(s):
            raw_hits.append((m.start(), m.end(), use_key, use_disp, m.group(0)))

    # 4. Scan dynamic allowlist / JD-specific patterns
    for ck, disp, _, rx in dynamic_specs:
        for m in rx.finditer(s):
            raw_hits.append((m.start(), m.end(), ck, disp, m.group(0)))

    if not raw_hits:
        return []

    # Resolve overlapping spans: prefer longer match (e.g. 'React Router' beats 'React',
    # 'Tailwind CSS' beats 'CSS', 'Node.js' beats 'JS'), keeping equal spans by first priority.
    raw_hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    accepted: List[Tuple[int, int, str, str, str]] = []
    for start, end, ck, disp, surface in raw_hits:
        # Guard against "node.js" matching "js" inside it
        if ck == "javascript" and surface.lower() == "js":
            before = s[max(0, start - 6):start].lower()
            if re.search(r"(?:node|express|next|vue|react|angular|nuxt|nest)\.$", before):
                continue
        if any(s_a < end and start < e_a for s_a, e_a, *_ in accepted):
            # Overlapping longer span already claimed this text region
            continue
        accepted.append((start, end, ck, disp, surface))

    accepted.sort(key=lambda h: h[0])
    return [
        {
            "key": ck,
            "canonical": disp,
            "surface": surface,
            "start": start,
            "end": end,
        }
        for start, end, ck, disp, surface in accepted
    ]


def _iter_section_texts(tailored_data: Dict[str, Any]) -> Dict[str, List[Tuple[Optional[int], str]]]:
    """Collect section texts across all 5 validated resume sections."""
    data = tailored_data if isinstance(tailored_data, dict) else {}
    canon = data.get("canonical") if isinstance(data.get("canonical"), dict) else {}

    title_val = str(data.get("tailored_title") or canon.get("role_title") or "").strip()
    summary_val = str(data.get("tailored_summary") or canon.get("summary") or "").strip()

    # Experience bullets: combine tailored_bullets / traction_shastra_bullets and canonical experience
    exp_items: List[Tuple[Optional[int], str]] = []
    seen_exp: Set[str] = set()
    primary_bullets = data.get("tailored_bullets") or data.get("traction_shastra_bullets") or []
    if isinstance(primary_bullets, list):
        for idx, b in enumerate(primary_bullets):
            bs = str(b or "").strip()
            if bs and bs not in seen_exp:
                seen_exp.add(bs)
                exp_items.append((idx, bs))
    if isinstance(canon.get("experience"), list):
        for exp in canon["experience"]:
            if not isinstance(exp, dict):
                continue
            for b in (exp.get("bullets") or []):
                bs = str(b or "").strip()
                if bs and bs not in seen_exp:
                    seen_exp.add(bs)
                    exp_items.append((len(exp_items), bs))

    # Project bullets & stacks: both tailored_projects and canonical projects
    proj_items: List[Tuple[Optional[int], str]] = []
    seen_proj: Set[str] = set()
    for proj_list in (data.get("tailored_projects"), canon.get("projects")):
        if not isinstance(proj_list, list):
            continue
        for pidx, prj in enumerate(proj_list):
            if not isinstance(prj, dict):
                continue
            stack_val = str(prj.get("stack") or "").strip()
            if stack_val and stack_val not in seen_proj:
                seen_proj.add(stack_val)
                proj_items.append((pidx, stack_val))
            techs = prj.get("technologies") or []
            if isinstance(techs, list):
                t_str = ", ".join(str(t).strip() for t in techs if str(t or "").strip())
                if t_str and t_str not in seen_proj:
                    seen_proj.add(t_str)
                    proj_items.append((pidx, t_str))
            for b in (prj.get("bullets") or []):
                bs = str(b or "").strip()
                if bs and bs not in seen_proj:
                    seen_proj.add(bs)
                    proj_items.append((pidx, bs))

    return {
        "title": [(0, title_val)] if title_val else [],
        "summary": [(0, summary_val)] if summary_val else [],
        "experience_bullets": exp_items,
        "project_bullets": proj_items,
    }


def validate_resume_claims(
    tailored_data: Dict[str, Any],
    allowlist: Dict[str, Any],
    jd_skills: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Validate every technology/tool/skill mentioned across all 5 resume sections."""
    data = tailored_data if isinstance(tailored_data, dict) else {}
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    violations: List[Dict[str, Any]] = []
    extracted_by_section: Dict[str, List[str]] = {sec: [] for sec in VALIDATED_SECTIONS}
    seen_viol: Set[Tuple[str, str, Optional[int]]] = set()

    def _record_extracted(section: str, canon_name: str) -> None:
        if canon_name and canon_name not in extracted_by_section[section]:
            extracted_by_section[section].append(canon_name)

    def _add_violation(section: str, surface: str, canon_name: str, ck: str, ctx: str, idx: Optional[int]) -> None:
        sig = (section, (ck or surface.lower()), idx)
        if sig in seen_viol:
            return
        seen_viol.add(sig)
        violations.append(
            {
                "section": section,
                "term": surface,
                "canonical": canon_name or surface,
                "key": ck or surface.lower(),
                "context": str(ctx or "")[:140],
                "index": idx,
            }
        )

    section_texts = _iter_section_texts(data)
    key_to_level: Dict[str, str] = dict(allowlist.get("key_to_level") or {})
    for sec in ("title", "summary", "experience_bullets", "project_bullets"):
        for idx, txt in section_texts.get(sec, []):
            hits = extract_terms_from_section(txt, allowlist=allowlist, extra_terms=jd_skills)
            for h in hits:
                _record_extracted(sec, h["canonical"])
                if h["key"] not in allowed_keys:
                    _add_violation(sec, h["surface"], h["canonical"], h["key"], txt, idx)
                elif sec == "title" and key_to_level.get(h["key"], "unrated") in ("learning", "unrated"):
                    _add_violation(sec, h["surface"], h["canonical"], h["key"], txt, idx)

    # Title must conform to the fixed 'Full Stack Developer (<up to 3 skills>)' header template
    for _, title_txt in section_texts.get("title", []):
        m_hdr = re.match(r"^Full Stack Developer \(([^()]+)\)$", title_txt)
        has_eligible_rated = any(lvl in ("professional", "advanced", "intermediate") for lvl in key_to_level.values())
        if has_eligible_rated:
            if not m_hdr:
                _add_violation("title", title_txt, title_txt, "__invalid_header_format__", title_txt, 0)
            else:
                parts = [p_item.strip() for p_item in m_hdr.group(1).split(",") if p_item.strip()]
                if not (1 <= len(parts) <= 3):
                    _add_violation("title", title_txt, title_txt, "__invalid_header_count__", title_txt, 0)

    # Skills section (categorized_skills from tailored_data and canonical)
    cat_sources: List[Dict[str, Any]] = []
    if isinstance(data.get("categorized_skills"), dict):
        cat_sources.append(data["categorized_skills"])
    canon = data.get("canonical") if isinstance(data.get("canonical"), dict) else {}
    if isinstance(canon.get("categorized_skills"), dict) and canon["categorized_skills"] is not data.get("categorized_skills"):
        cat_sources.append(canon["categorized_skills"])

    ro = _ro()
    for cat_map in cat_sources:
        for cat_lbl, raw_vals in cat_map.items():
            tokens = (
                [str(x).strip() for x in raw_vals if str(x or "").strip()]
                if isinstance(raw_vals, list)
                else [t.strip() for t in str(raw_vals or "").split(",") if t.strip()]
            )
            for tidx, tok in enumerate(tokens):
                clean_tok = _strip_parenthetical_level(tok)
                if not clean_tok:
                    continue
                if ro.is_banned_skills_section_term(clean_tok) or ro.is_banned_skills_section_term(tok):
                    _add_violation("skills_section", clean_tok, clean_tok, "__banned_non_skill__", f"{cat_lbl}: {tok}", tidx)
                    continue
                ck, disp = resolve_term_to_canonical(clean_tok, allowlist)
                # Also scan inside token in case multiple terms are packed together
                hits = extract_terms_from_section(tok, allowlist=allowlist, extra_terms=jd_skills)
                if hits:
                    for h in hits:
                        _record_extracted("skills_section", h["canonical"])
                        if ro.is_banned_skills_section_term(h["surface"]) or ro.is_banned_skills_section_term(h["canonical"]):
                            _add_violation("skills_section", h["surface"], h["canonical"], h["key"], f"{cat_lbl}: {tok}", tidx)
                        elif h["key"] not in allowed_keys:
                            _add_violation("skills_section", h["surface"], h["canonical"], h["key"], f"{cat_lbl}: {tok}", tidx)
                else:
                    _record_extracted("skills_section", disp or clean_tok)
                    if not ck or ck not in allowed_keys:
                        _add_violation("skills_section", clean_tok, disp or clean_tok, ck or clean_tok.lower(), f"{cat_lbl}: {tok}", tidx)

    sections_to_regenerate: List[str] = []
    for v in violations:
        sec = v["section"]
        if sec not in sections_to_regenerate:
            sections_to_regenerate.append(sec)

    return {
        "valid": len(violations) == 0,
        "violations": violations,
        "sections_to_regenerate": sections_to_regenerate,
        "extracted_by_section": extracted_by_section,
    }


def _collect_disallowed_surfaces(
    text: str,
    allowlist: Dict[str, Any],
    extra_terms: Optional[Sequence[str]] = None,
) -> List[Dict[str, str]]:
    """Return all disallowed term occurrences detected inside `text`."""
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    hits = extract_terms_from_section(text, allowlist=allowlist, extra_terms=extra_terms)
    bad: List[Dict[str, str]] = []
    for h in hits:
        if h["key"] not in allowed_keys:
            bad.append(h)
    return bad


def _clean_text_after_removal(text: str) -> str:
    """Repair punctuation, conjunctions, and spacing after inline skill stripping."""
    s = str(text or "")
    s = re.sub(r"\(\s*[,;/|&\-\s]*\)", "", s)
    s = re.sub(r"\[\s*[,;/|&\-\s]*\]", "", s)
    # Remove duplicate separators
    s = re.sub(r"\s*,\s*(?:,\s*)+", ", ", s)
    s = re.sub(r"\s*(?:/|\||•)\s*(?:(?:/|\||•)\s*)+", " / ", s)
    # Repair ', and ' or ', or ' left orphaned with nothing before or after
    s = re.sub(
        r"\b(using|with|via|including|like|such as|leveraging|utilizing|in|from|and)\s*[,/&|]+\s*",
        r"\1 ",
        s,
        flags=re.I,
    )
    # Remove ', and' / ', or' when followed by punctuation, preposition, or end of string
    s = re.sub(
        r",?\s*\b(?:and|or|&)\s*(?=(?:[.,;:)\]]|$|\b(?:for|with|using|to|in|on|at|from|via|by|into|across|that|which)\b))",
        "",
        s,
        flags=re.I,
    )
    # Remove dangling leading connector right after preposition ("using and MySQL" -> "using MySQL")
    s = re.sub(
        r"\b(using|with|via|including|such as|leveraging|utilizing|of|in|for|across)\s+(?:and|or|&)\s+",
        r"\1 ",
        s,
        flags=re.I,
    )
    # Remove orphaned trailing preposition right before punctuation/end ("built modules using." -> "built modules.")
    s = re.sub(
        r",?\s*\b(?:using|with|via|including|such as|leveraging|utilizing|and|or)\s*(?=[.,;:]|$)",
        "",
        s,
        flags=re.I,
    )
    s = re.sub(r"(?:^|\s)[/|&,]\s*(?=[.,;:]|$|\s+(?:Developer|Engineer|Intern|Specialist|Role)\b)", " ", s)
    s = re.sub(r"\s+([.,;:!?])", r"\1", s)
    s = re.sub(r"([,;:])\s*[.,]", ".", s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,/|&-")
    return s


def _strip_disallowed_from_sentence_or_bullet(
    text: str,
    allowlist: Dict[str, Any],
    *,
    extra_terms: Optional[Sequence[str]] = None,
    allow_sentence_drop: bool = True,
) -> Tuple[str, List[Dict[str, str]]]:
    """Strip disallowed terms cleanly from a sentence/bullet, dropping hollow fragments."""
    raw = str(text or "").strip()
    if not raw:
        return "", []
    bad = _collect_disallowed_surfaces(raw, allowlist, extra_terms=extra_terms)
    if not bad:
        return raw, []

    # Remove unique bad surfaces + canonical forms + hyphenated "-based" suffix
    surfaces = sorted(
        {h["surface"] for h in bad if h.get("surface")} | {h["canonical"] for h in bad if h.get("canonical")},
        key=len,
        reverse=True,
    )
    cleaned = raw
    for surf in surfaces:
        rx = _compile_term_regex(surf)
        # Also remove trailing '-based' / '-driven' if attached to removed tech (e.g. 'CodeIgniter-based')
        ext_rx = re.compile(rx.pattern + r"(?:[-–](?:based|driven|powered))?", re.I)
        cleaned = ext_rx.sub("", cleaned)

    cleaned = _clean_text_after_removal(cleaned)

    # Re-verify nothing disallowed remains; if still tainted or hollow, drop if permitted
    remaining = _collect_disallowed_surfaces(cleaned, allowlist, extra_terms=extra_terms)
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    allowed_hits = [h for h in extract_terms_from_section(cleaned, allowlist=allowlist) if h["key"] in allowed_keys]
    meaningful_words = [
        w for w in re.findall(r"[A-Za-z]{2,}", cleaned)
        if w.lower() not in {"and", "or", "with", "using", "via", "for", "the", "a", "an", "in", "on", "to"}
    ]
    is_hollow = (len(meaningful_words) < 3) or (not allowed_hits and len(meaningful_words) < 4)
    if remaining or (allow_sentence_drop and is_hollow):
        return "", bad
    if cleaned and cleaned[-1] not in ".!?" and raw[-1] in ".!?":
        cleaned += "."
    return cleaned, bad


def _write_claims_log_entry(entry: Dict[str, Any], log_file: Optional[str]) -> None:
    logger.warning(
        "CLAIMS_VALIDATOR action=%s section=%s term=%r canonical=%r retry=%s",
        entry.get("action", "stripped"),
        entry.get("section", "unknown"),
        entry.get("claimed_term", ""),
        entry.get("canonical", ""),
        entry.get("retry", 0),
    )
    if log_file:
        try:
            with open(log_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass


def _strip_categorized_skills_map(
    cat_map: Dict[str, Any],
    allowlist: Dict[str, Any],
    *,
    profile: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]],
    extra_terms: Optional[Sequence[str]],
    records: List[Dict[str, Any]],
    log_file: Optional[str],
    action_label: str,
) -> Dict[str, str]:
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    ro = _ro()
    cleaned_map: Dict[str, str] = {}
    for cat_lbl, raw_vals in (cat_map or {}).items():
        tokens = (
            [str(x).strip() for x in raw_vals if str(x or "").strip()]
            if isinstance(raw_vals, list)
            else [t.strip() for t in str(raw_vals or "").split(",") if t.strip()]
        )
        kept: List[str] = []
        for tok in tokens:
            base_tok = _strip_parenthetical_level(tok)
            ck, disp = resolve_term_to_canonical(base_tok, allowlist)
            bad = _collect_disallowed_surfaces(tok, allowlist, extra_terms=extra_terms)
            is_banned = ro.is_banned_skills_section_term(base_tok) or ro.is_banned_skills_section_term(tok)
            if bad or is_banned or not ck or ck not in allowed_keys:
                claimed = base_tok if is_banned else (bad[0]["surface"] if bad else (base_tok or tok))
                canon_name = base_tok if is_banned else (bad[0]["canonical"] if bad else (disp or base_tok or tok))
                entry = {
                    "section": "skills_section",
                    "claimed_term": claimed,
                    "canonical": canon_name,
                    "action": action_label,
                    "retry": 0,
                    "context": f"{cat_lbl}: {tok}"[:120],
                }
                records.append(entry)
                _write_claims_log_entry(entry, log_file)
                continue
            kept.append(tok)
        if kept:
            cleaned_map[str(cat_lbl).rstrip(":")] = ", ".join(kept)

    if profile:
        p = profile if isinstance(profile, dict) else {}
        safe_cat, _ = ro.validate_and_sanitize_categorized_skills(
            cleaned_map,
            p,
            jd_analysis=jd_analysis,
            job=job,
            fallback_on_empty=True,
        )
        return safe_cat
    return cleaned_map


def compute_gap_skills(
    jd_analysis: Optional[Dict[str, Any]],
    allowlist: Dict[str, Any],
    *,
    structured_jd: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Compute uncapped list of JD-requested skills absent from the candidate allowlist."""
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    sjd = structured_jd if isinstance(structured_jd, dict) else {}
    j = job if isinstance(job, dict) else {}

    ordered_candidates: List[str] = []
    for src in (
        jd.get("mandatory_skills"),
        sjd.get("mandatory_skills"),
        jd.get("important_skills"),
        sjd.get("important_skills"),
        jd.get("preferred_skills"),
        sjd.get("preferred_skills"),
        jd.get("all_skills"),
        sjd.get("all_skills"),
    ):
        if isinstance(src, list):
            ordered_candidates.extend(str(x).strip() for x in src if str(x or "").strip())

    raw_job_skills = j.get("extracted_skills") or j.get("skills") or []
    if isinstance(raw_job_skills, str):
        ordered_candidates.extend(t.strip() for t in raw_job_skills.split(",") if t.strip())
    elif isinstance(raw_job_skills, list):
        ordered_candidates.extend(str(x).strip() for x in raw_job_skills if str(x or "").strip())

    # Scan raw JD title + description so no tech token like CodeIgniter, Ajax, jQuery is missed
    jd_text = "\n".join(
        str(x or "")
        for x in (
            j.get("title"),
            jd.get("title"),
            jd.get("raw_text"),
            j.get("description"),
        )
        if x
    )
    if jd_text.strip():
        for hit in extract_terms_from_section(jd_text, allowlist=allowlist, extra_terms=ordered_candidates):
            ordered_candidates.append(hit["canonical"])

    gaps: List[str] = []
    seen_keys: Set[str] = set()
    for raw_term in ordered_candidates:
        clean_term = _strip_parenthetical_level(raw_term)
        if not clean_term:
            continue
        ck, disp = resolve_term_to_canonical(clean_term, allowlist)
        norm_key = ck or clean_term.lower()
        if norm_key in allowed_keys or norm_key in seen_keys:
            continue
        seen_keys.add(norm_key)
        # Preserve clear canonical display name (e.g., CodeIgniter, AJAX, jQuery)
        display_val = disp or _COMMON_KEY_TO_DISPLAY.get(norm_key, clean_term)
        if len(clean_term) <= 32 and norm_key not in _COMMON_KEY_TO_DISPLAY and display_val.lower() == clean_term.lower():
            display_val = clean_term
        gaps.append(display_val)
    return gaps


def strip_unallowed_claims(
    tailored_data: Dict[str, Any],
    allowlist: Dict[str, Any],
    *,
    profile: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    jd_skills: Optional[Sequence[str]] = None,
    attempt_records: Optional[List[Dict[str, Any]]] = None,
    log_file: Optional[str] = None,
    action_label: str = "stripped",
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Strip any disallowed skill/tool claims across all sections and return logs + gap skills."""
    data = copy.deepcopy(tailored_data) if isinstance(tailored_data, dict) else {}
    p = profile if isinstance(profile, dict) else None
    j = job if isinstance(job, dict) else None
    ro = _ro()

    all_jd_terms: List[str] = list(jd_skills or [])
    computed_gaps = compute_gap_skills(jd_analysis, allowlist, job=j)
    for g in computed_gaps:
        if g not in all_jd_terms:
            all_jd_terms.append(g)

    records: List[Dict[str, Any]] = []
    pre_stripped_pairs: Set[Tuple[str, str]] = set()
    for pre in (attempt_records or []):
        rec_copy = dict(pre)
        records.append(rec_copy)
        if "stripped" in str(rec_copy.get("action", "")):
            pre_stripped_pairs.add((str(rec_copy.get("section", "")), str(rec_copy.get("canonical") or rec_copy.get("claimed_term") or "").lower()))
        _write_claims_log_entry(rec_copy, log_file)

    canon = data.get("canonical") if isinstance(data.get("canonical"), dict) else None
    inv = ro.build_skill_evidence_inventory(p) if p is not None else {}

    def _log_bad_hits(section: str, bad_hits: List[Dict[str, str]], ctx: str) -> None:
        for bh in bad_hits:
            pair_canon = (section, str(bh.get("canonical") or "").lower())
            pair_surf = (section, str(bh.get("surface") or "").lower())
            if pair_canon in pre_stripped_pairs or pair_surf in pre_stripped_pairs:
                continue
            pre_stripped_pairs.add(pair_canon)
            pre_stripped_pairs.add(pair_surf)
            entry = {
                "section": section,
                "claimed_term": bh["surface"],
                "canonical": bh["canonical"],
                "action": action_label,
                "retry": 0,
                "context": ctx[:120],
            }
            records.append(entry)
            _write_claims_log_entry(entry, log_file)

    # 1. Title (always enforce fixed 'Full Stack Developer (<up to 3 skills>)' template)
    allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
    raw_title = str(data.get("tailored_title") or (canon.get("role_title") if canon else "") or "").strip()
    key_to_level_map: Dict[str, str] = dict(allowlist.get("key_to_level") or {})
    bad_t: List[Dict[str, str]] = []
    if raw_title:
        bad_t = _collect_disallowed_surfaces(raw_title, allowlist, extra_terms=all_jd_terms)
        # Also flag learning/unrated skills inside the title
        for h in extract_terms_from_section(raw_title, allowlist=allowlist, extra_terms=all_jd_terms):
            if h["key"] in allowed_keys and key_to_level_map.get(h["key"], "unrated") in ("learning", "unrated"):
                if not any(b.get("key") == h["key"] for b in bad_t):
                    bad_t.append(h)
        if bad_t:
            _log_bad_hits("title", bad_t, raw_title)

    if p is not None and any(lvl in ("professional", "advanced", "intermediate") for lvl in key_to_level_map.values()):
        fixed_title = ro.build_header_role_title(p, job=j, jd_analysis=jd_analysis, skill_inventory=inv)
    elif p is not None:
        fixed_title = ro.sanitize_title_against_profile(raw_title, p, inv, job=j, jd_analysis=jd_analysis)
    else:
        fixed_title = "Full Stack Developer"

    if raw_title and raw_title != fixed_title and not bad_t:
        # Log if the raw model title deviated from fixed template (e.g. JD title copy or company name)
        _log_bad_hits("title", [{"surface": raw_title, "canonical": raw_title, "key": "__header_template__"}], raw_title)

    data["tailored_title"] = fixed_title
    if canon is not None:
        canon["role_title"] = fixed_title

    # 2. Summary
    raw_summary = str(data.get("tailored_summary") or (canon.get("summary") if canon else "") or "").strip()
    if raw_summary:
        kept_sents: List[str] = []
        for sent in [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw_summary) if s.strip()]:
            c_sent, bad_s = _strip_disallowed_from_sentence_or_bullet(
                sent, allowlist, extra_terms=all_jd_terms, allow_sentence_drop=True
            )
            if bad_s:
                _log_bad_hits("summary", bad_s, sent)
            if c_sent:
                kept_sents.append(c_sent)
        joined_summary = " ".join(kept_sents).strip()
        if p is not None:
            joined_summary, _ = ro.sanitize_summary_against_profile(
                joined_summary, p, inv, jd_analysis=jd_analysis, role_title=data.get("tailored_title", "")
            )
        elif not joined_summary:
            joined_summary = f"{data.get('tailored_title') or 'Software Developer'} focused on reliable engineering delivery."
        data["tailored_summary"] = joined_summary
        if canon is not None:
            canon["summary"] = joined_summary

    # 3. Skills section
    if isinstance(data.get("categorized_skills"), dict):
        data["categorized_skills"] = _strip_categorized_skills_map(
            data["categorized_skills"],
            allowlist,
            profile=p,
            job=j,
            jd_analysis=jd_analysis,
            extra_terms=all_jd_terms,
            records=records,
            log_file=log_file,
            action_label=action_label,
        )
    if canon is not None:
        if data.get("categorized_skills"):
            canon["categorized_skills"] = copy.deepcopy(data["categorized_skills"])
        elif isinstance(canon.get("categorized_skills"), dict):
            canon["categorized_skills"] = _strip_categorized_skills_map(
                canon["categorized_skills"],
                allowlist,
                profile=p,
                job=j,
                jd_analysis=jd_analysis,
                extra_terms=all_jd_terms,
                records=records,
                log_file=log_file,
                action_label=action_label,
            )

    # 4. Experience bullets (tailored_bullets, traction_shastra_bullets, canonical experience)
    def _clean_bullets(raw_list: Sequence[Any], sec_name: str) -> List[str]:
        out_b: List[str] = []
        for item in raw_list:
            b_str = str(item or "").strip()
            if not b_str:
                continue
            c_b, bad_b = _strip_disallowed_from_sentence_or_bullet(
                b_str, allowlist, extra_terms=all_jd_terms, allow_sentence_drop=True
            )
            if bad_b:
                _log_bad_hits(sec_name, bad_b, b_str)
            if c_b:
                out_b.append(c_b)
        return out_b

    for b_key in ("tailored_bullets", "traction_shastra_bullets"):
        if isinstance(data.get(b_key), list):
            data[b_key] = _clean_bullets(data[b_key], "experience_bullets")
    if isinstance(data.get("tailored_bullets"), list) and not data.get("traction_shastra_bullets"):
        data["traction_shastra_bullets"] = list(data["tailored_bullets"])
    elif isinstance(data.get("traction_shastra_bullets"), list) and not data.get("tailored_bullets"):
        data["tailored_bullets"] = list(data["traction_shastra_bullets"])

    if canon is not None and isinstance(canon.get("experience"), list):
        for idx, exp in enumerate(canon["experience"]):
            if not isinstance(exp, dict):
                continue
            if idx == 0 and isinstance(data.get("tailored_bullets"), list) and data["tailored_bullets"]:
                exp["bullets"] = list(data["tailored_bullets"])
            elif isinstance(exp.get("bullets"), list):
                exp["bullets"] = _clean_bullets(exp["bullets"], "experience_bullets")

    # 5. Project bullets & stacks
    def _clean_projects(proj_list: Sequence[Any]) -> List[Dict[str, Any]]:
        allowed_keys: Set[str] = set(allowlist.get("allowed_keys") or set())
        cleaned_projs: List[Dict[str, Any]] = []
        for prj in proj_list:
            if not isinstance(prj, dict):
                continue
            cp = copy.deepcopy(prj)
            if isinstance(cp.get("stack"), str) and cp["stack"].strip():
                raw_st = cp["stack"].strip()
                st_toks = [t.strip() for t in re.split(r"[,|/]", raw_st) if t.strip()]
                ok_st: List[str] = []
                for tok in st_toks:
                    bad_t = _collect_disallowed_surfaces(tok, allowlist, extra_terms=all_jd_terms)
                    ck, _ = resolve_term_to_canonical(tok, allowlist)
                    if bad_t or (len(tok.split()) <= 2 and ck and ck not in allowed_keys):
                        if bad_t:
                            _log_bad_hits("project_bullets", bad_t, raw_st)
                        else:
                            _log_bad_hits("project_bullets", [{"surface": tok, "canonical": tok, "key": ck}], raw_st)
                        continue
                    ok_st.append(tok)
                cp["stack"] = ", ".join(ok_st)
            if isinstance(cp.get("technologies"), list):
                ok_techs: List[str] = []
                for t in cp["technologies"]:
                    ts = str(t or "").strip()
                    if not ts:
                        continue
                    bad_t = _collect_disallowed_surfaces(ts, allowlist, extra_terms=all_jd_terms)
                    ck, _ = resolve_term_to_canonical(ts, allowlist)
                    if bad_t or (ck and ck not in allowed_keys):
                        _log_bad_hits("project_bullets", bad_t or [{"surface": ts, "canonical": ts, "key": ck or ts.lower()}], ts)
                        continue
                    ok_techs.append(ts)
                cp["technologies"] = ok_techs
            if isinstance(cp.get("bullets"), list):
                cp["bullets"] = _clean_bullets(cp["bullets"], "project_bullets")
            cleaned_projs.append(cp)
        return cleaned_projs

    if isinstance(data.get("tailored_projects"), list):
        data["tailored_projects"] = _clean_projects(data["tailored_projects"])
    if canon is not None and isinstance(canon.get("projects"), list):
        canon["projects"] = _clean_projects(canon["projects"])

    # 6. Cover line hygiene
    if isinstance(data.get("cover_line"), str) and data["cover_line"].strip():
        raw_cl = data["cover_line"].strip()
        c_cl, bad_cl = _strip_disallowed_from_sentence_or_bullet(
            raw_cl, allowlist, extra_terms=all_jd_terms, allow_sentence_drop=True
        )
        if bad_cl:
            _log_bad_hits("cover_line", bad_cl, raw_cl)
        if p is not None:
            c_cl = ro.sanitize_cover_line_against_profile(c_cl, p, inv)
        data["cover_line"] = c_cl

    # Recompute gap skills (uncapped) and keep missing_skills synchronized
    existing_gaps = [str(g).strip() for g in (data.get("gap_skills") or []) if str(g or "").strip()]
    merged_gaps: List[str] = []
    seen_gap_keys: Set[str] = set()
    for raw_g in [*computed_gaps, *existing_gaps]:
        ck, disp = resolve_term_to_canonical(raw_g, allowlist)
        gk = ck or raw_g.lower()
        if gk in allowed_keys or gk in seen_gap_keys:
            continue
        seen_gap_keys.add(gk)
        merged_gaps.append(disp or raw_g)

    data["gap_skills"] = merged_gaps
    if merged_gaps:
        data["missing_skills"] = list(merged_gaps)
    if canon is not None:
        canon["gap_skills"] = list(merged_gaps)
        if merged_gaps:
            canon["missing_skills"] = list(merged_gaps)

    # Deduplicate records while preserving action order
    deduped_logs: List[Dict[str, Any]] = []
    seen_log_sigs: Set[Tuple[str, str, str, int]] = set()
    for rec in records:
        sig = (
            str(rec.get("section", "")),
            str(rec.get("claimed_term", "")).lower(),
            str(rec.get("action", "")),
            int(rec.get("retry", 0) or 0),
        )
        if sig not in seen_log_sigs:
            seen_log_sigs.add(sig)
            deduped_logs.append(rec)

    data["_stripped_claims_log"] = deduped_logs
    stripped_terms = []
    for rec in deduped_logs:
        if "stripped" in str(rec.get("action", "")):
            cn = str(rec.get("canonical") or rec.get("claimed_term") or "").strip()
            if cn and cn not in stripped_terms:
                stripped_terms.append(cn)
    existing_outside = [str(x) for x in (data.get("_outside_skills") or []) if str(x or "").strip()]
    for st_term in stripped_terms:
        if st_term not in existing_outside:
            existing_outside.append(st_term)
    data["_outside_skills"] = existing_outside

    post_check = validate_resume_claims(data, allowlist, jd_skills=all_jd_terms)
    data["_claims_valid"] = post_check["valid"]
    return data, deduped_logs


def build_targeted_regeneration_prompt(
    sections: Sequence[str],
    violations: Sequence[Dict[str, Any]],
    allowlist: Dict[str, Any],
    context: Dict[str, Any],
) -> str:
    """Build a strict targeted JSON regeneration prompt for only failing sections."""
    disallowed_list = sorted({str(v.get("canonical") or v.get("term") or "").strip() for v in violations if v})
    allowed_txt = allowlist.get("prompt_allowlist_text") or ", ".join(allowlist.get("display_names") or [])
    wanted_keys: List[str] = []
    if "title" in sections:
        wanted_keys.append('"tailored_title": "Full Stack Developer (Skill1, Skill2, Skill3)"')
    if "summary" in sections:
        wanted_keys.append('"tailored_summary": "string"')
    if "skills_section" in sections:
        wanted_keys.append('"categorized_skills": {"Category": "Skill1, Skill2"}')
    if "experience_bullets" in sections:
        wanted_keys.append('"tailored_bullets": ["bullet1", "bullet2"]')
    if "project_bullets" in sections:
        wanted_keys.append('"tailored_projects": [{"name": "string", "stack": "string", "bullets": ["bullet"]}]')

    return (
        f"{ALLOWLIST_PROMPT_CONSTRAINT}\n"
        f"Your previous draft used disallowed skills NOT in the candidate allowlist: {', '.join(disallowed_list)}.\n"
        f"Regenerate ONLY these sections cleanly without mentioning any disallowed skills:\n"
        f"Sections to regenerate: {', '.join(sections)}\n\n"
        f"CANDIDATE SKILL ALLOWLIST (ONLY ALLOWED SKILLS & LEVELS):\n{allowed_txt}\n\n"
        f"GROUNDED CANDIDATE EXPERIENCE/PROJECTS (for factual accuracy):\n"
        f"{str(context.get('verified_source_text') or '')[:2200]}\n\n"
        f"Target job title: {context.get('job_title', '')}\n"
        f"Return STRICT JSON containing ONLY these keys: {{{', '.join(wanted_keys)}}}."
    )

"""Structured Job Description requirement extraction across domains and formats.

Converts structured or unstructured JDs (headings, bullets, dense paragraphs, HTML)
into traceable requirement items without inventing absent fields or hardcoding roles.
"""
import html
import json
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.job_fit.skill_relations import extract_activity_facets, extract_skills_from_text_v2, normalize_skill_v2

_REQ_SECTION_RE = re.compile(
    r"^(?:key\s+|essential\s+|minimum\s+|mandatory\s+|core\s+|basic\s+)?(?:requirements?|qualifications?|"
    r"what\s+you(?:'ll|\s+will|\s+need\s+to)?\s+(?:need|bring|have)|must[\s-]haves?|"
    r"required\s+(?:skills?|qualifications?|experience)|skills?\s+required|"
    r"who\s+you\s+are|what\s+we(?:'re|\s+are)\s+looking\s+for|minimum\s+qualifications?)$",
    re.I,
)
_PREF_SECTION_RE = re.compile(
    r"^(?:nice[\s-]to[\s-]haves?|preferred(?:\s+(?:skills?|qualifications?|experience))?|"
    r"good[\s-]to[\s-]haves?|bonus(?:\s+points?)?|desired(?:\s+skills?)?|optional|plus|advantageous)$",
    re.I,
)
_RESP_SECTION_RE = re.compile(
    r"^(?:key\s+|core\s+|primary\s+|day[- ]to[- ]day\s+)?(?:responsibilities|duties|"
    r"what\s+you(?:'ll|\s+will)\s+do|role\s+overview|about\s+the\s+role|"
    r"key\s+deliverables|your\s+impact|in\s+this\s+role(?:\s+you\s+will)?)$",
    re.I,
)
_EDU_SECTION_RE = re.compile(
    r"^(?:education(?:al)?(?:\s+qualifications?)?|academic\s+requirements?|certifications?(?:\s*&\s*licenses?)?)$",
    re.I,
)
_ELIG_SECTION_RE = re.compile(
    r"^(?:eligibility(?:\s+criteria|\s+restrictions)?|work\s+authorization|legal\s+requirements?)$",
    re.I,
)

_INLINE_PREF_RE = re.compile(
    r"\b(?:nice[\s-]to[\s-]have|preferred|preferable|preferably|good[\s-]to[\s-]have|bonus|optional|"
    r"a\s+plus|is\s+a\s+plus|advantageous|ideally)\b",
    re.I,
)
_INLINE_SECONDARY_RE = re.compile(
    r"\b(?:familiar(?:ity)?\s+with|exposure\s+to|basic\s+(?:knowledge|understanding)\s+of|"
    r"working\s+knowledge\s+of|secondary|helpful)\b",
    re.I,
)
_INLINE_MAND_RE = re.compile(
    r"\b(?:mandatory|required|must\s+(?:have|hold|possess|be)|minimum\s+of|at\s+least|essential|non[- ]negotiable)\b",
    re.I,
)

# Broad cross-domain action verbs to detect responsibility sentences reliably
_ACTION_VERB_START_RE = re.compile(
    r"^(?:develop|build|design|architect|implement|create|maintain|debug|troubleshoot|"
    r"investigate|optimize|tune|integrate|deploy|automate|test|verify|validate|"
    r"manage|lead|own|coordinate|collaborate|partner|deliver|prepare|reconcile|"
    r"analyze|analyse|audit|monitor|review|refactor|migrate|write|draft|author|"
    r"present|communicate|mentor|coach|support|oversee|execute|drive|track|ensure)\b",
    re.I,
)

# Non-experience numeric contexts to strip before parsing years of experience
_SALARY_OR_NOISE_NUM_RE = re.compile(
    r"(?:₹|\$|€|£|\b(?:lpa|inr|usd|eur|ctc|compensation|salary|package|24\s*[x×]\s*7)\b)",
    re.I,
)

# Degree level classification
_DEGREE_LEVEL_PATTERNS: List[Tuple[str, int, re.Pattern]] = [
    ("doctorate", 4, re.compile(r"\b(?:ph\.?\s*d|doctorate|doctoral\s+degree)\b", re.I)),
    ("masters", 3, re.compile(r"\b(?:master(?:'s|\s+degree)?|m\.?\s*tech|m\.?\s*sc|m\.?\s*e\b|mba|mca|m\.?\s*com|m\.?\s*a\b|post[\s-]?graduate)\b", re.I)),
    ("bachelors", 2, re.compile(r"\b(?:bachelor(?:'s|\s+degree)?|undergraduate\s+degree|b\.?\s*tech|b\.?\s*e\b|b\.?\s*sc|bca|bba|b\.?\s*com|b\.?\s*a\b|bs\b|ba\b)\b", re.I)),
    ("associate_diploma", 1, re.compile(r"\b(?:associate(?:'s|\s+degree)?|diploma|polytechnic)\b", re.I)),
]

_DEGREE_FIELDS: List[Tuple[str, Tuple[str, ...]]] = [
    ("Computer Science / Software Engineering", ("computer science", "software engineering", "computer applications", "information technology", "it", "computing", "cse", "cs")),
    ("Data Science / AI / Statistics", ("data science", "artificial intelligence", "machine learning", "statistics", "applied mathematics", "analytics")),
    ("Mathematics / Engineering", ("mathematics", "engineering", "stem", "electronics", "electrical")),
    ("Finance / Accounting / Economics", ("finance", "accounting", "economics", "commerce", "chartered accountancy")),
    ("Business / Marketing", ("business", "business administration", "marketing", "management", "communications")),
    ("Healthcare / Nursing / Life Sciences", ("nursing", "healthcare", "medicine", "pharmacy", "biology", "life sciences")),
]

_CERT_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("CPA", re.compile(r"\bcpa\b|certified\s+public\s+accountant", re.I)),
    ("CFA", re.compile(r"\bcfa\b|chartered\s+financial\s+analyst", re.I)),
    ("PMP", re.compile(r"\bpmp\b|project\s+management\s+professional", re.I)),
    ("Registered Nurse (RN)", re.compile(r"\b(?:registered\s+nurse|\brn\b\s+(?:license|certification))\b", re.I)),
    ("AWS Certified", re.compile(r"\baws\s+certified\b", re.I)),
    ("CISSP", re.compile(r"\bcissp\b", re.I)),
    ("Chartered Accountant (CA)", re.compile(r"\bchartered\s+accountant\b", re.I)),
    ("Bar License", re.compile(r"\bbar\s+(?:admission|license)\b", re.I)),
    ("Scrum Master (CSM)", re.compile(r"\b(?:csm|certified\s+scrum\s+master)\b", re.I)),
]


def _clean_jd_lines(raw_text: str) -> List[str]:
    text = raw_text or ""
    text = re.sub(r"<br\s*/?>|</p>|</li>|</div>|</h[1-6]>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    out: List[str] = []
    for raw_ln in text.splitlines():
        ln = re.sub(r"\s+", " ", raw_ln).strip()
        if not ln:
            continue
        # Break dense single-line multi-sentence paragraphs into clauses when > 180 chars
        if len(ln) > 180 and ln.count(". ") >= 2 and ln[:1] not in "•-*‣▪":
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", ln) if p.strip()]
            out.extend(parts)
        else:
            out.append(ln)
    return out


def _infer_seniority(title: str, lines: List[str]) -> Tuple[str, str]:
    t = (title or "").strip()
    t_low = t.lower()
    if re.search(r"\bintern(?:ship)?\b", t_low):
        return "intern", f"Title contains '{t}'"
    if re.search(r"\b(?:principal|staff|architect|director|head\s+of|vp|vice\s+president|chief)\b", t_low):
        return "lead_staff", f"Title indicates leadership/staff seniority ('{t}')"
    if re.search(r"\b(?:senior|sr\.?|lead)\b", t_low):
        return "senior", f"Title indicates senior seniority ('{t}')"
    if re.search(r"\b(?:junior|jr\.?|entry[- ]level|fresher|associate|trainee|graduate)\b", t_low):
        return "entry_junior", f"Title indicates entry/junior level ('{t}')"
    if re.search(r"\bmid[- ]level\b", t_low):
        return "mid", f"Title indicates mid-level ('{t}')"

    # Check body text only for explicit seniority labels
    body_blob = " ".join(lines[:25]).lower()
    if re.search(r"\b(?:fresher|entry[- ]level|junior\s+(?:developer|engineer|role|position)|0\s*[-–to]+\s*[12]\s*(?:years?|yrs?))\b", body_blob):
        return "entry_junior", "JD specifies entry-level / junior / 0-2 years"
    if re.search(r"\b(?:senior[- ]level|5\+\s*(?:years?|yrs?))\b", body_blob):
        return "senior", "JD specifies 5+ years / senior level"
    return "unspecified", ""


def _infer_role_family(title: str, skills_by_cat: Dict[str, List[str]], all_skills: List[str], jd_blob: str) -> str:
    t_low = (title or "").lower()
    blob_low = f"{t_low} {jd_blob}".lower()
    if any(k in t_low for k in ("nurse", "clinical", "medical", "pharmac", "healthcare", "doctor", "therapist")):
        return "healthcare"
    if any(k in t_low for k in ("finance", "financial", "accountant", "accounting", "audit", "tax", "controller", "cpa")):
        return "finance_accounting"
    if any(k in t_low for k in ("marketing", "seo", "growth", "content", "copywriter", "brand", "social media")):
        return "marketing_content"
    if any(k in t_low for k in ("sales", "account executive", "business development", "recruiter", "hr ", "human resources", "talent")):
        return "sales_hr_operations"
    if any(k in t_low for k in ("product manager", "project manager", "scrum", "program manager", "operations")):
        return "product_operations"
    if any(k in t_low for k in ("designer", "ux", "ui/ux", "graphic")):
        return "design"
    if any(k in t_low for k in ("data", "analyst", "analytics", "bi ", "machine learning", "ai ", "scientist")):
        return "data_analytics"
    if any(k in t_low for k in ("devops", "sre", "cloud", "infrastructure", "platform engineer")):
        return "devops_cloud"
    if any(k in t_low for k in ("qa", "test", "sdet", "quality")):
        return "qa_testing"
    if any(k in t_low for k in ("full stack", "fullstack", "full-stack")):
        return "fullstack_engineering"
    if any(k in t_low for k in ("frontend", "front-end", "react", "angular", "vue")):
        return "frontend_engineering"
    if any(k in t_low for k in ("backend", "back-end", "php", "laravel", "python", "java", "node", ".net", "golang", "ruby")):
        return "backend_engineering"
    if any(k in blob_low for k in ("software", "developer", "engineer", "programmer")):
        return "software_engineering"
    return "general"


def _extract_experience_requirement(
    lines_with_sec: List[Tuple[str, str]],
    experience_raw: str,
    seniority_level: str,
) -> Dict[str, Any]:
    candidates: List[Tuple[float, Optional[float], bool, str]] = []
    search_pool: List[Tuple[str, str]] = list(lines_with_sec)
    if experience_raw and str(experience_raw).strip().lower() not in ("not specified", "not detected", "none", ""):
        search_pool.insert(0, (str(experience_raw).strip(), "metadata"))

    for raw_ln, sec in search_pool:
        ln = raw_ln.strip()
        if not ln or _SALARY_OR_NOISE_NUM_RE.search(ln):
            continue
        low = ln.lower()
        is_pref = bool(_INLINE_PREF_RE.search(low)) or sec == "preferred"
        explicit_mand = bool(_INLINE_MAND_RE.search(low)) or sec in ("requirements", "eligibility")
        is_mand = explicit_mand and not is_pref

        # Range: "2-5 years", "0 to 2 yrs"
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*(?:\+\s*)?(?:years?|yrs?)\b", low):
            lo, hi = float(m.group(1)), float(m.group(2))
            if 0 <= lo <= hi <= 25:
                candidates.append((lo, hi, is_mand, ln))

        # Plus: "minimum 5 years", "at least 3 years"
        for m in re.finditer(r"\b(?:minimum(?:\s+of)?|at\s+least|min\.?)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", low):
            lo = float(m.group(1))
            if 0 <= lo <= 25:
                candidates.append((lo, None, not is_pref, ln))
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*\+\s*(?:years?|yrs?)\b", low):
            lo = float(m.group(1))
            if 0 <= lo <= 25:
                candidates.append((lo, None, is_mand, ln))

        # Approximate / standalone experience cues: "~2 years", "around 2 years", "experience: 2 years"
        for m in re.finditer(r"(?:~|approx\.?|approximately|around|about|roughly)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", low):
            lo = float(m.group(1))
            if 0 <= lo <= 25:
                candidates.append((lo, None, is_mand or sec == "metadata", ln))
        for m in re.finditer(r"\bexperience\b[^\n\d]{0,20}(?:~|around|about|approx\.?)?\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)\b", low):
            lo = float(m.group(1))
            if 0 <= lo <= 25:
                candidates.append((lo, None, is_mand or sec == "metadata", ln))
        if sec in ("metadata", "requirements"):
            for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b", low):
                lo = float(m.group(1))
                if 0 <= lo <= 25:
                    candidates.append((lo, None, is_mand or sec == "metadata", ln))

        # Plain: "3 years of experience"
        for m in re.finditer(r"\b(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\s+(?:of\s+)?(?:[a-z]+\s+){0,4}experience\b", low):
            lo = float(m.group(1))
            if 0 <= lo <= 25:
                candidates.append((lo, None, is_mand, ln))

    if candidates:
        mandatory_cands = [c for c in candidates if c[2]]
        chosen = max(mandatory_cands or candidates, key=lambda c: c[0])
        pref_only = [c[0] for c in candidates if not c[2]]
        return {
            "min_years": chosen[0],
            "max_years": chosen[1],
            "preferred_years": max(pref_only) if pref_only else None,
            "is_mandatory": bool(mandatory_cands),
            "source_text": chosen[3],
        }

    # Explicit fresher / entry-level cue without digits
    if seniority_level in ("intern", "entry_junior"):
        return {
            "min_years": 0.0,
            "max_years": 1.0,
            "preferred_years": None,
            "is_mandatory": False,
            "source_text": f"Seniority cue: {seniority_level}",
        }

    # Senior title without explicit years -> non-mandatory seniority expectation, never fabricated hard year gate
    return {
        "min_years": None,
        "max_years": None,
        "preferred_years": None,
        "is_mandatory": False,
        "source_text": "",
    }


def _extract_education_and_certs(lines_with_sections: List[Tuple[str, str]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    edu_reqs: List[Dict[str, Any]] = []
    cert_reqs: List[Dict[str, Any]] = []
    seen_edu: Set[str] = set()
    seen_cert: Set[str] = set()

    for ln, sec in lines_with_sections:
        low = ln.lower()
        is_pref = bool(_INLINE_PREF_RE.search(low)) or sec == "preferred"
        is_mand = (bool(_INLINE_MAND_RE.search(low)) or sec in ("requirements", "education", "eligibility")) and not is_pref

        # Detect education lines
        matched_levels: List[Tuple[str, int]] = []
        for lvl_name, lvl_rank, rx in _DEGREE_LEVEL_PATTERNS:
            if rx.search(ln):
                matched_levels.append((lvl_name, lvl_rank))
        has_degree_word = bool(matched_levels) or bool(re.search(r"\b(?:degree|graduate\s+degree|qualification)\b", low))

        if matched_levels or (has_degree_word and sec in ("requirements", "education", "preferred", "eligibility")):
            if matched_levels:
                min_rank = min(r for _, r in matched_levels)
                min_lvl = next(nm for nm, rk in matched_levels if rk == min_rank)
                accepted = [nm for nm, rk, _ in _DEGREE_LEVEL_PATTERNS if rk >= min_rank]
            else:
                min_rank = 2
                min_lvl = "bachelors"
                accepted = ["bachelors", "masters", "doctorate"]

            fields: List[str] = []
            for f_label, f_terms in _DEGREE_FIELDS:
                if any(re.search(rf"\b{re.escape(ft)}\b", low) for ft in f_terms):
                    fields.append(f_label)

            allows_equiv = bool(re.search(r"\b(?:or\s+equivalent|equivalent\s+experience|related\s+field|or\s+related)\b", low))
            allows_pursuing = bool(re.search(r"\b(?:pursuing|final\s+year|graduating|enrolled|expected\s+graduation)\b", low))

            sig = f"{min_lvl}|{'|'.join(sorted(fields))}|{is_mand}"
            if sig not in seen_edu:
                seen_edu.add(sig)
                edu_reqs.append({
                    "id": f"edu_{len(edu_reqs) + 1}",
                    "original_text": ln,
                    "min_level": min_lvl,
                    "min_rank": min_rank,
                    "accepted_levels": accepted,
                    "fields_of_study": fields,
                    "is_mandatory": is_mand and not allows_equiv if not matched_levels else is_mand,
                    "allows_equivalent": allows_equiv,
                    "allows_pursuing": allows_pursuing,
                    "source_text": ln,
                })

        # Detect certifications / licenses (group alternatives like "CPA or CFA" into one requirement)
        line_certs: List[str] = []
        for cert_name, rx in _CERT_PATTERNS:
            if rx.search(ln):
                line_certs.append(cert_name)

        if line_certs:
            is_or_group = len(line_certs) > 1 and bool(re.search(r"\bor\b|/", ln, re.I))
            if is_or_group:
                grp_name = " or ".join(line_certs)
                sig_c = "|".join(sorted(c.lower() for c in line_certs))
                if sig_c not in seen_cert:
                    seen_cert.add(sig_c)
                    cert_reqs.append({
                        "id": f"cert_{len(cert_reqs) + 1}",
                        "original_text": ln,
                        "normalized_name": grp_name,
                        "accepted_names": line_certs,
                        "is_mandatory": is_mand,
                        "source_text": ln,
                    })
            else:
                for cname in line_certs:
                    sig_c = cname.lower()
                    if sig_c not in seen_cert:
                        seen_cert.add(sig_c)
                        cert_reqs.append({
                            "id": f"cert_{len(cert_reqs) + 1}",
                            "original_text": ln,
                            "normalized_name": cname,
                            "accepted_names": [cname],
                            "is_mandatory": is_mand,
                            "source_text": ln,
                        })
        else:
            # Generic certification / license statement only when no known cert hit on this line
            m_gen_cert = re.search(
                r"\b([A-Za-z0-9][A-Za-z0-9\s/\-]{2,40}?)\s+(?:certification|certificate|licen[cs]e)\s+(?:is\s+)?(?:required|mandatory|preferred)\b",
                ln,
                re.I,
            )
            if m_gen_cert:
                cname = m_gen_cert.group(1).strip()
                if cname.lower() not in seen_cert and len(cname) >= 2 and cname.lower() not in {"a", "the", "valid", "active", "professional"}:
                    seen_cert.add(cname.lower())
                    cert_reqs.append({
                        "id": f"cert_{len(cert_reqs) + 1}",
                        "original_text": ln,
                        "normalized_name": cname,
                        "accepted_names": [cname],
                        "is_mandatory": is_mand,
                        "source_text": ln,
                    })

    return edu_reqs, cert_reqs


def _extract_location_and_eligibility(
    raw_location: str,
    lines: List[str],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    loc_str = (raw_location or "").strip()
    if loc_str.lower() in ("not detected", "not specified", "none", "null"):
        loc_str = ""
    blob = f"{loc_str}\n" + "\n".join(lines[:40])
    low_loc = loc_str.lower()
    low_blob = blob.lower()

    is_remote = bool(re.search(r"\b(?:remote|work\s+from\s+home|wfh|anywhere)\b", low_loc or low_blob))
    is_hybrid = "hybrid" in (low_loc or low_blob)
    is_onsite = bool(re.search(r"\b(?:on[- ]?site|onsite|in[- ]?office)\b", low_loc or low_blob))

    if is_remote and not is_hybrid and not is_onsite:
        work_mode = "remote"
    elif is_hybrid:
        work_mode = "hybrid"
    elif is_onsite:
        work_mode = "onsite"
    else:
        work_mode = "unspecified"

    restrictions: List[Dict[str, Any]] = []
    seen_r: Set[str] = set()

    for ln in lines:
        l_low = ln.lower()
        # Work authorization / visa restriction
        if re.search(
            r"\b(?:work\s+authorization|authorized\s+to\s+work|eligible\s+to\s+work|"
            r"no\s+(?:visa\s+)?sponsorship|without\s+(?:visa\s+)?sponsorship|"
            r"citizenship\s+required|(?:us|uk|eu|indian)\s+citizen|valid\s+work\s+permit)\b",
            l_low,
        ):
            sig = f"work_auth:{l_low[:60]}"
            if sig not in seen_r:
                seen_r.add(sig)
                restrictions.append({
                    "type": "work_authorization",
                    "original_text": ln,
                    "is_mandatory": True,
                    "source_text": ln,
                })
        # Explicit relocation / strict physical presence constraint
        if re.search(r"\b(?:must\s+(?:be\s+(?:based|located)\s+in|relocate\s+to)|relocation\s+required|strictly\s+on[- ]?site)\b", l_low):
            sig = f"location:{l_low[:60]}"
            if sig not in seen_r:
                seen_r.add(sig)
                restrictions.append({
                    "type": "strict_location",
                    "original_text": ln,
                    "is_mandatory": True,
                    "source_text": ln,
                })

    loc_info = {
        "raw": loc_str,
        "work_mode": work_mode,
        "is_remote": is_remote,
        "is_hybrid": is_hybrid,
        "is_onsite": is_onsite,
        "is_hard_constraint": bool(loc_str and work_mode == "onsite") or any(r["type"] == "strict_location" for r in restrictions),
    }
    return loc_info, restrictions


def _merge_validated_llm_jd(
    base: Dict[str, Any],
    ai_caller: Optional[Callable[[str], Optional[str]]],
    raw_jd_text: str,
) -> Dict[str, Any]:
    """Optionally enrich extracted requirements using LLM, validating every item against raw JD text."""
    if not ai_caller or len((raw_jd_text or "").strip()) < 40:
        return base

    prompt = (
        "Extract structured job requirements from this job description. "
        "Every item MUST quote exact supporting words from the text.\n"
        f"JOB TITLE: {base.get('job_title', '')}\n"
        f"JD TEXT:\n{raw_jd_text[:4500]}\n\n"
        'Return STRICT JSON only:\n'
        '{"mandatory_skills":[{"skill":"...","source_text":"exact phrase from JD"}],'
        '"preferred_skills":[{"skill":"...","source_text":"exact phrase from JD"}],'
        '"responsibilities":[{"text":"...","source_text":"exact phrase from JD"}]}'
    )
    try:
        raw = ai_caller(prompt)
        if not raw:
            return base
        txt = re.sub(r"```json|```", "", raw).strip()
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if not m:
            return base
        parsed = json.loads(m.group(0))
        if not isinstance(parsed, dict):
            return base
    except Exception:
        return base

    jd_norm_blob = re.sub(r"\s+", " ", raw_jd_text.lower())
    existing_keys = {r["normalized_terms"][0] for r in base["requirements"] if r["category"] == "skill" and r["normalized_terms"]}
    existing_resp_low = {r["original_text"].lower() for r in base["requirements"] if r["category"] == "responsibility"}

    def _source_grounded(src: str) -> bool:
        s = re.sub(r"\s+", " ", str(src or "").strip().lower())
        if len(s) < 4:
            return False
        if s in jd_norm_blob:
            return True
        words = [w for w in re.findall(r"[a-z0-9+#.]{3,}", s)]
        return len(words) >= 2 and sum(1 for w in words if w in jd_norm_blob) >= max(2, len(words) // 2)

    next_idx = len(base["requirements"]) + 1
    for tier, items in (("mandatory", parsed.get("mandatory_skills")), ("preferred", parsed.get("preferred_skills"))):
        for it in (items if isinstance(items, list) else [])[:15]:
            if not isinstance(it, dict):
                continue
            sk = str(it.get("skill") or "").strip()
            src = str(it.get("source_text") or "").strip()
            if not sk or not _source_grounded(src):
                continue
            ck, cdisp, _ = normalize_skill_v2(sk)
            if not ck or ck in existing_keys:
                continue
            # Also require skill token itself in JD text
            if sk.lower() not in jd_norm_blob and cdisp.lower() not in jd_norm_blob:
                continue
            existing_keys.add(ck)
            base["requirements"].append({
                "req_id": f"req_{next_idx:03d}",
                "category": "skill",
                "original_text": src,
                "display_name": cdisp,
                "normalized_terms": [ck],
                "mandatory_or_preferred": tier,
                "importance": 1.0 if tier == "mandatory" else 0.45,
                "source_section": "llm_validated",
                "action_intent": sorted(extract_activity_facets(src)),
            })
            next_idx += 1
            if tier == "mandatory" and cdisp not in base["mandatory_skills"]:
                base["mandatory_skills"].append(cdisp)
            elif tier == "preferred" and cdisp not in base["preferred_skills"]:
                base["preferred_skills"].append(cdisp)
            if cdisp not in base["all_skills"]:
                base["all_skills"].append(cdisp)

    for it in (parsed.get("responsibilities") if isinstance(parsed.get("responsibilities"), list) else [])[:10]:
        if not isinstance(it, dict):
            continue
        r_txt = str(it.get("text") or "").strip()
        src = str(it.get("source_text") or r_txt).strip()
        if not r_txt or not _source_grounded(src):
            continue
        if r_txt.lower() in existing_resp_low or src.lower() in existing_resp_low:
            continue
        facets = sorted(extract_activity_facets(src))
        if not facets:
            continue
        existing_resp_low.add(r_txt.lower())
        base["requirements"].append({
            "req_id": f"req_{next_idx:03d}",
            "category": "responsibility",
            "original_text": r_txt,
            "display_name": r_txt,
            "normalized_terms": facets,
            "mandatory_or_preferred": "mandatory",
            "importance": 0.85,
            "source_section": "llm_validated",
            "action_intent": facets,
        })
        next_idx += 1
        base["responsibilities"].append(r_txt)

    return base


def extract_structured_jd(
    jd_text: str,
    title: str = "",
    company: str = "",
    *,
    location: str = "",
    experience_raw: str = "",
    extracted_skills: Optional[Any] = None,
    extracted_responsibilities: Optional[List[str]] = None,
    use_ai: bool = False,
    ai_caller: Optional[Callable[[str], Optional[str]]] = None,
) -> Dict[str, Any]:
    """Parse any Job Description into structured, traceable requirements."""
    raw_desc = jd_text or ""
    clean_title = re.sub(r"\s+", " ", str(title or "").strip()) or "Software Developer"
    clean_company = re.sub(r"\s+", " ", str(company or "").strip()) or "Target Company"
    lines = _clean_jd_lines(raw_desc)

    # 1. Assign section context to every line
    lines_with_sec: List[Tuple[str, str]] = []
    cur_sec = "body"
    for ln in lines:
        stripped = ln.strip("•-*‣▪ \t")
        hdr_candidate = stripped.rstrip(":-–— ").strip()
        if len(hdr_candidate) <= 80:
            if _REQ_SECTION_RE.match(hdr_candidate):
                cur_sec = "requirements"
                continue
            if _PREF_SECTION_RE.match(hdr_candidate):
                cur_sec = "preferred"
                continue
            if _RESP_SECTION_RE.match(hdr_candidate):
                cur_sec = "responsibilities"
                continue
            if _EDU_SECTION_RE.match(hdr_candidate):
                cur_sec = "education"
                continue
            if _ELIG_SECTION_RE.match(hdr_candidate):
                cur_sec = "eligibility"
                continue

        if ":" in stripped and len(stripped.split(":", 1)[0]) <= 45:
            head, tail = stripped.split(":", 1)
            head_c = head.strip()
            new_sec = None
            if _REQ_SECTION_RE.match(head_c):
                new_sec = "requirements"
            elif _PREF_SECTION_RE.match(head_c):
                new_sec = "preferred"
            elif _RESP_SECTION_RE.match(head_c):
                new_sec = "responsibilities"
            elif _EDU_SECTION_RE.match(head_c):
                new_sec = "education"
            elif _ELIG_SECTION_RE.match(head_c):
                new_sec = "eligibility"
            if new_sec:
                cur_sec = new_sec
                if tail.strip():
                    lines_with_sec.append((tail.strip(), cur_sec))
                continue

        lines_with_sec.append((stripped, cur_sec))

    # 2. Extract skills with provenance, tier (mandatory vs important vs preferred), and line action intent
    skill_records: Dict[str, Dict[str, Any]] = {}
    skills_by_cat: Dict[str, List[str]] = {
        "frontend": [],
        "backend": [],
        "database": [],
        "cloud_devops": [],
        "data_ai": [],
        "tools_mobile": [],
        "concepts": [],
        "domain": [],
    }
    tier_rank = {"mandatory": 3, "important": 2, "preferred": 1}

    def _register_skill(sk_key: str, sk_disp: str, facet: str, tier: str, src_line: str, src_sec: str) -> None:
        cat_key = "tools_mobile" if facet == "tools" else facet
        bucket = skills_by_cat.setdefault(cat_key, [])
        if sk_disp not in bucket:
            bucket.append(sk_disp)

        intents = extract_activity_facets(src_line)
        rec = skill_records.get(sk_key)
        if not rec:
            skill_records[sk_key] = {
                "key": sk_key,
                "display_name": sk_disp,
                "facet": facet,
                "tier": tier,
                "source_text": src_line,
                "source_section": src_sec,
                "action_intents": set(intents),
            }
        else:
            if tier_rank.get(tier, 0) > tier_rank.get(rec["tier"], 0):
                rec["tier"] = tier
                rec["source_text"] = src_line
                rec["source_section"] = src_sec
            rec["action_intents"].update(intents)

    # Title skills are mandatory
    for ck, cdisp, cfac in extract_skills_from_text_v2(clean_title):
        _register_skill(ck, cdisp, cfac, "mandatory", clean_title, "title")

    for ln, sec in lines_with_sec:
        low = ln.lower()
        if _INLINE_PREF_RE.search(low) or sec == "preferred":
            line_tier = "preferred"
        elif _INLINE_SECONDARY_RE.search(low) and sec not in ("requirements", "education", "eligibility") and not _INLINE_MAND_RE.search(low):
            line_tier = "preferred"
        elif sec in ("requirements", "education", "eligibility") or _INLINE_MAND_RE.search(low):
            line_tier = "mandatory"
        else:
            line_tier = "important"

        for ck, cdisp, cfac in extract_skills_from_text_v2(ln):
            _register_skill(ck, cdisp, cfac, line_tier, ln, sec)

    # Incorporate pre-extracted structured job skills (e.g. from Gemini JD parse or ATS API)
    if isinstance(extracted_skills, str):
        ext_list = [x.strip() for x in extracted_skills.split(",") if x.strip()]
    elif isinstance(extracted_skills, list):
        ext_list = [str(x).strip() for x in extracted_skills if str(x).strip()]
    else:
        ext_list = []

    for raw_sk in ext_list:
        ck, cdisp, cfac = normalize_skill_v2(raw_sk)
        if ck and ck not in skill_records:
            _register_skill(ck, cdisp, cfac, "important", raw_sk, "extracted_skills")

    # Promote top important skills to mandatory only if JD had no explicit requirements section
    has_mand_skills = any(r["tier"] == "mandatory" for r in skill_records.values())
    if not has_mand_skills:
        for r in list(skill_records.values()):
            if r["tier"] == "important":
                r["tier"] = "mandatory"

    mandatory_skills = sorted(r["display_name"] for r in skill_records.values() if r["tier"] == "mandatory")
    important_skills = sorted(r["display_name"] for r in skill_records.values() if r["tier"] == "important")
    preferred_skills = sorted(r["display_name"] for r in skill_records.values() if r["tier"] == "preferred")
    all_skills = sorted(dict.fromkeys(mandatory_skills + important_skills + preferred_skills))

    # 3. Extract responsibilities (from Responsibilities section + action lines across domains)
    resp_items: List[Dict[str, Any]] = []
    seen_resp: Set[str] = set()
    for ln, sec in lines_with_sec:
        clean_ln = ln.strip("•-*‣▪ \t")
        if len(clean_ln) < 18:
            continue
        words = clean_ln.lower().split()
        is_action = bool(words and _ACTION_VERB_START_RE.match(words[0]))
        facets = extract_activity_facets(clean_ln)
        if sec == "responsibilities" or (is_action and (facets or sec in ("requirements", "body"))) or (
            facets and re.search(r"\b(?:experience|ability\s+to|responsible\s+for|will)\b", clean_ln, re.I)
        ):
            sig = re.sub(r"[^a-z0-9]", "", clean_ln.lower())[:80]
            if sig and sig not in seen_resp:
                seen_resp.add(sig)
                is_pref = bool(_INLINE_PREF_RE.search(clean_ln)) or sec == "preferred"
                resp_items.append({
                    "text": clean_ln,
                    "facets": sorted(facets),
                    "skills": [d for _, d, _ in extract_skills_from_text_v2(clean_ln)],
                    "tier": "preferred" if is_pref else ("mandatory" if sec in ("requirements", "responsibilities") else "important"),
                    "source_section": sec,
                })

    for er in (extracted_responsibilities or []):
        er_s = str(er or "").strip()
        if len(er_s) >= 15:
            sig = re.sub(r"[^a-z0-9]", "", er_s.lower())[:80]
            if sig and sig not in seen_resp:
                seen_resp.add(sig)
                resp_items.append({
                    "text": er_s,
                    "facets": sorted(extract_activity_facets(er_s)),
                    "skills": [d for _, d, _ in extract_skills_from_text_v2(er_s)],
                    "tier": "important",
                    "source_section": "extracted_responsibilities",
                })

    # 4. Seniority, Experience, Education, Certifications, Location & Eligibility
    seniority_level, seniority_evidence = _infer_seniority(clean_title, lines)
    if seniority_level == "unspecified" and experience_raw:
        exp_r_low = str(experience_raw).lower()
        if re.search(r"\b(?:0\s*[-–to]+\s*[12]\s*(?:years?|yrs?)|fresher|entry[- ]level)\b", exp_r_low):
            seniority_level, seniority_evidence = "entry_junior", f"Experience metadata indicates junior/entry ('{experience_raw}')"
    exp_req = _extract_experience_requirement(lines_with_sec, experience_raw, seniority_level)
    edu_reqs, cert_reqs = _extract_education_and_certs(lines_with_sec)
    loc_info, eligibility_restrictions = _extract_location_and_eligibility(location, lines)
    role_family = _infer_role_family(clean_title, skills_by_cat, all_skills, raw_desc)

    # 5. Build unified traceable requirements list
    requirements: List[Dict[str, Any]] = []
    req_counter = 1

    for sk_key, rec in skill_records.items():
        tier = rec["tier"]
        mand_pref = "preferred" if tier == "preferred" else "mandatory"
        imp = 1.0 if tier == "mandatory" else (0.75 if tier == "important" else 0.45)
        requirements.append({
            "req_id": f"req_{req_counter:03d}",
            "category": "skill",
            "original_text": rec["source_text"],
            "display_name": rec["display_name"],
            "normalized_terms": [sk_key],
            "mandatory_or_preferred": mand_pref,
            "tier": tier,
            "importance": imp,
            "source_section": rec["source_section"],
            "action_intent": sorted(rec["action_intents"]),
        })
        req_counter += 1

    for r_item in resp_items[:12]:
        tier = r_item["tier"]
        mand_pref = "preferred" if tier == "preferred" else "mandatory"
        imp = 0.90 if tier == "mandatory" else (0.70 if tier == "important" else 0.40)
        requirements.append({
            "req_id": f"req_{req_counter:03d}",
            "category": "responsibility",
            "original_text": r_item["text"],
            "display_name": r_item["text"],
            "normalized_terms": r_item["facets"],
            "related_skills": [normalize_skill_v2(s)[0] for s in r_item["skills"] if normalize_skill_v2(s)[0]],
            "mandatory_or_preferred": mand_pref,
            "tier": tier,
            "importance": imp,
            "source_section": r_item["source_section"],
            "action_intent": r_item["facets"],
        })
        req_counter += 1

    if exp_req["min_years"] is not None:
        requirements.append({
            "req_id": f"req_{req_counter:03d}",
            "category": "experience",
            "original_text": exp_req["source_text"] or f"{exp_req['min_years']}+ years experience",
            "display_name": f"{exp_req['min_years']:g}+ years experience",
            "normalized_terms": [str(exp_req["min_years"])],
            "mandatory_or_preferred": "mandatory" if exp_req["is_mandatory"] else "preferred",
            "tier": "mandatory" if exp_req["is_mandatory"] else "important",
            "importance": 1.0 if exp_req["is_mandatory"] else 0.70,
            "source_section": "requirements",
            "action_intent": [],
        })
        req_counter += 1

    for edu_r in edu_reqs:
        requirements.append({
            "req_id": f"req_{req_counter:03d}",
            "category": "education",
            "original_text": edu_r["original_text"],
            "display_name": edu_r["original_text"],
            "normalized_terms": [edu_r["min_level"]] + edu_r["fields_of_study"],
            "mandatory_or_preferred": "mandatory" if edu_r["is_mandatory"] else "preferred",
            "tier": "mandatory" if edu_r["is_mandatory"] else "preferred",
            "importance": 1.0 if edu_r["is_mandatory"] else 0.45,
            "source_section": "education",
            "action_intent": [],
        })
        req_counter += 1

    for cert_r in cert_reqs:
        requirements.append({
            "req_id": f"req_{req_counter:03d}",
            "category": "certification",
            "original_text": cert_r["original_text"],
            "display_name": cert_r["normalized_name"],
            "normalized_terms": [cert_r["normalized_name"].lower()],
            "mandatory_or_preferred": "mandatory" if cert_r["is_mandatory"] else "preferred",
            "tier": "mandatory" if cert_r["is_mandatory"] else "preferred",
            "importance": 1.0 if cert_r["is_mandatory"] else 0.45,
            "source_section": "certification",
            "action_intent": [],
        })
        req_counter += 1

    # 6. JD Quality & Completeness Indicators
    has_skills = bool(skill_records)
    has_resp = bool(resp_items)
    has_exp = exp_req["min_years"] is not None or seniority_level != "unspecified"
    has_edu = bool(edu_reqs or cert_reqs)
    is_sparse_jd = len(raw_desc.strip()) < 80 or (not has_skills and not has_resp)
    jd_warnings: List[str] = []
    if not has_skills:
        jd_warnings.append("Job description did not list explicit technical or domain skills.")
    if not has_resp:
        jd_warnings.append("Job description did not clearly separate responsibilities; Responsibility Alignment is unavailable.")
    if not has_edu:
        jd_warnings.append("No academic or certification requirements were specified in the job description.")
    if exp_req["min_years"] is None and seniority_level == "unspecified":
        jd_warnings.append("Required years of experience were not specified in the job description.")

    result = {
        "job_title": clean_title,
        "company": clean_company,
        "role_family": role_family,
        "seniority_level": seniority_level,
        "seniority_evidence": seniority_evidence,
        "experience_requirement": exp_req,
        "mandatory_skills": mandatory_skills,
        "important_skills": important_skills,
        "preferred_skills": preferred_skills,
        "all_skills": all_skills,
        "skills_by_category": skills_by_cat,
        "responsibilities": [r["text"] for r in resp_items],
        "responsibility_items": resp_items,
        "education_requirements": edu_reqs,
        "certifications_licenses": cert_reqs,
        "location_and_work_mode": loc_info,
        "eligibility_restrictions": eligibility_restrictions,
        "requirements": requirements,
        "raw_text": raw_desc,
        "jd_quality": {
            "has_skills": has_skills,
            "has_responsibilities": has_resp,
            "has_experience_req": has_exp,
            "has_education_req": has_edu,
            "is_sparse_jd": is_sparse_jd,
            "line_count": len(lines),
            "warnings": jd_warnings,
        },
    }

    if use_ai and ai_caller:
        result = _merge_validated_llm_jd(result, ai_caller, raw_desc)

    return result

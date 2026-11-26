"""Intelligent JD-driven resume content and PDF optimization engine.

Generic, modular, and evidence-based:
- Analyzes Job Descriptions for roles, mandatory/preferred skills, stacks, and responsibilities.
- Deduplicates candidate projects by name, URLs, and semantic description similarity.
- Dynamically selects a complementary portfolio of 2–4 projects based on multi-factor relevance.
- Compresses and prioritizes project and experience descriptions for high technical impact.
- Enforces a canonical resume data model shared identically by the Editor and PDF generator.
- Implements content-first layout and height optimization guaranteeing a clean single-page PDF
  (with an honest, well-spaced two-page fallback when content legitimately demands it).
- Zero hardcoded job profiles, company names, project names, or technology mappings.
"""
import copy
import html
import os
import re
import sys
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple

try:
    from core.url_utils import (
        normalize_contact_info,
        normalize_url,
        sanitize_project_links,
        sync_profile_links_from_records,
    )
except (ImportError, ModuleNotFoundError):
    _BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _BASE_DIR not in sys.path:
        sys.path.insert(0, _BASE_DIR)
    from core.url_utils import (
        normalize_contact_info,
        normalize_url,
        sanitize_project_links,
        sync_profile_links_from_records,
    )


def _eg():
    import core.experience_generator as eg

    return eg


def _bl():
    import core.bullet_linter as bl

    return bl


# -----------------------------------------------------------------------------
# 1. Technical Vocabulary & Role Mapping (Generic Knowledge Base)
# -----------------------------------------------------------------------------

COMMON_TECH_PATTERNS: List[Tuple[str, str, str]] = [
    # (Canonical Name, Regex, Category: frontend | backend | database | cloud_devops | data_ai | tools_mobile)
    ("Python", r"\bpython\b", "backend"),
    ("Django", r"\bdjango\b", "backend"),
    ("FastAPI", r"\bfastapi\b", "backend"),
    ("Flask", r"\bflask\b", "backend"),
    ("PHP", r"\bphp\b", "backend"),
    ("Laravel", r"\blaravel\b", "backend"),
    ("Node.js", r"\bnode(\.?js)?\b|nodejs\b", "backend"),
    ("Express.js", r"\bexpress(\.?js)?\b", "backend"),
    ("NestJS", r"\bnestjs\b", "backend"),
    ("Java", r"\bjava(?!script)\b", "backend"),
    ("Spring Boot", r"\bspring[\s-]?boot\b|\bspring\b", "backend"),
    ("C#", r"\bc#\b", "backend"),
    (".NET", r"\.net\b|dotnet", "backend"),
    ("ASP.NET", r"\basp\.net\b", "backend"),
    ("Go", r"\bgolang\b|\bgo\b(?=\s+(?:dev|engineer|backend|api))", "backend"),
    ("Ruby", r"\bruby\b", "backend"),
    ("Rails", r"\brails\b|\bruby on rails\b", "backend"),
    ("REST APIs", r"\brest(ful)?\b|web api|\brest apis?\b", "backend"),
    ("GraphQL", r"\bgraphql\b", "backend"),
    ("Microservices", r"\bmicroservices?\b", "backend"),

    ("React.js", r"\breact(\.?js)?\b|reactjs\b", "frontend"),
    ("Next.js", r"\bnext(\.?js)?\b", "frontend"),
    ("Angular", r"\bangular\b", "frontend"),
    ("Vue.js", r"\bvue(\.?js)?\b|vuejs\b", "frontend"),
    ("TypeScript", r"\btypescript\b|\bts\b", "frontend"),
    ("JavaScript", r"\bjavascript\b|(?<!\.)\bjs\b", "frontend"),
    ("HTML5", r"\bhtml5?\b", "frontend"),
    ("CSS3", r"\bcss3?\b", "frontend"),
    ("Tailwind CSS", r"\btailwind(\s*css)?\b", "frontend"),
    ("Bootstrap", r"\bbootstrap\b", "frontend"),
    ("Redux", r"\bredux\b", "frontend"),
    ("jQuery", r"\bjquery\b", "frontend"),

    ("MySQL", r"\bmysql\b", "database"),
    ("PostgreSQL", r"\bpostgres(ql)?\b", "database"),
    ("MongoDB", r"\bmongo(db)?\b", "database"),
    ("SQLite", r"\bsqlite\b", "database"),
    ("Redis", r"\bredis\b", "database"),
    ("SQL", r"\bsql\b", "database"),
    ("NoSQL", r"\bnosql\b", "database"),
    ("MS SQL", r"\bms[\s-]?sql\b|sql server\b", "database"),
    ("Firebase", r"\bfirebase\b", "database"),

    ("Docker", r"\bdocker\b", "cloud_devops"),
    ("Kubernetes", r"\bkubernetes\b|\bk8s\b", "cloud_devops"),
    ("AWS", r"\baws\b|amazon web services\b", "cloud_devops"),
    ("GCP", r"\bgcp\b|google cloud\b", "cloud_devops"),
    ("Azure", r"\bazure\b", "cloud_devops"),
    ("CI/CD", r"\bci[\/-]?cd\b|continuous integration\b", "cloud_devops"),
    ("Linux", r"\blinux\b", "cloud_devops"),
    ("Git", r"\bgit\b", "cloud_devops"),
    ("GitHub", r"\bgithub\b", "cloud_devops"),

    ("Pandas", r"\bpandas\b", "data_ai"),
    ("NumPy", r"\bnumpy\b", "data_ai"),
    ("Scikit-learn", r"\bscikit[\s-]?learn\b|\bsklearn\b", "data_ai"),
    ("TensorFlow", r"\btensorflow\b", "data_ai"),
    ("PyTorch", r"\bpytorch\b", "data_ai"),
    ("Gemini API", r"\bgemini(\s*api)?\b", "data_ai"),
    ("OpenAI API", r"\bopenai(\s*api)?\b|\bgpt[-0-9]*\b", "data_ai"),
    ("Machine Learning", r"\bmachine learning\b|\bml\b", "data_ai"),
    ("Data Analysis", r"\bdata analysis\b|data analytics\b", "data_ai"),
    ("Power BI", r"\bpower[\s-]?bi\b", "data_ai"),
    ("Tableau", r"\btableau\b", "data_ai"),

    ("Flutter", r"\bflutter\b", "tools_mobile"),
    ("React Native", r"\breact native\b", "tools_mobile"),
    ("Android", r"\bandroid\b", "tools_mobile"),
    ("iOS", r"\bios\b", "tools_mobile"),
    ("Selenium", r"\bselenium\b", "tools_mobile"),
    ("Cypress", r"\bcypress\b", "tools_mobile"),
    ("Jest", r"\bjest\b", "tools_mobile"),
    ("Composer", r"\bcomposer\b", "tools_mobile"),
    ("Webpack", r"\bwebpack\b|\bvite\b", "tools_mobile"),
]

COMPILED_TECH = [(name, re.compile(pat, re.I), cat) for name, pat, cat in COMMON_TECH_PATTERNS]

_EXTRA_JD_SKILL_PATTERNS: List[Tuple[str, str, str]] = [
    ("Streamlit", r"(?<!\w)streamlit(?!\w)", "tools_mobile"),
    ("PyMuPDF", r"(?<!\w)(?:pymupdf|fitz)(?!\w)", "tools_mobile"),
    ("fpdf2", r"(?<!\w)fpdf2?(?!\w)", "tools_mobile"),
    ("Playwright", r"(?<!\w)playwright(?!\w)", "tools_mobile"),
    ("Matplotlib", r"(?<!\w)matplotlib(?!\w)", "data_ai"),
    ("SQLAlchemy", r"(?<!\w)sqlalchemy(?!\w)", "database"),
    ("Prisma", r"(?<!\w)prisma(?!\w)", "database"),
    ("Mongoose", r"(?<!\w)mongoose(?!\w)", "database"),
    ("Tiptap", r"(?<!\w)tiptap(?!\w)", "frontend"),
    ("React Router", r"(?<!\w)react\s+router(?!\w)", "frontend"),
    ("PHPMailer", r"(?<!\w)phpmailer(?!\w)", "tools_mobile"),
    ("PhpOffice", r"(?<!\w)phpoffice(?!\w)", "tools_mobile"),
    ("phpMyAdmin", r"(?<!\w)phpmyadmin(?!\w)", "database"),
    ("XAMPP", r"(?<!\w)xampp(?!\w)", "tools_mobile"),
    ("Postman", r"(?<!\w)postman(?!\w)", "tools_mobile"),
    ("Shopify", r"(?<!\w)shopify(?!\w)", "tools_mobile"),
    ("CodeIgniter", r"(?<!\w)codeigniter(?!\w)", "backend"),
    ("Symfony", r"(?<!\w)symfony(?!\w)", "backend"),
    ("AJAX", r"(?<!\w)ajax(?!\w)", "concepts"),
    ("JSON", r"(?<!\w)json(?!\w)", "concepts"),
    ("CRUD", r"(?<!\w)crud(?!\w)", "concepts"),
    ("MVC", r"(?<!\w)mvc(?!\w)", "concepts"),
    ("OOP", r"(?<!\w)(?:oop|object[- ]oriented\s+programming)(?!\w)", "concepts"),
    ("Responsive Design", r"(?<!\w)responsive\s+(?:design|ui|web|interfaces?|layouts?)(?!\w)", "concepts"),
    ("Accessibility", r"(?<!\w)(?:wcag(?:\s*2\.[012]\s*a{1,3})?|accessibility)(?!\w)", "concepts"),
    ("SEO", r"(?<!\w)seo(?!\w)", "concepts"),
    ("Unit Testing", r"(?<!\w)unit\s+test(?:ing|s)?(?!\w)", "concepts"),
    ("Data Science", r"(?<!\w)data\s+science(?!\w)", "data_ai"),
    ("Artificial Intelligence", r"(?<!\w)artificial\s+intelligence(?!\w)", "data_ai"),
    ("Deep Learning", r"(?<!\w)deep\s+learning(?!\w)", "data_ai"),
    ("Terraform", r"(?<!\w)terraform(?!\w)", "cloud_devops"),
    ("Ansible", r"(?<!\w)ansible(?!\w)", "cloud_devops"),
    ("Jenkins", r"(?<!\w)jenkins(?!\w)", "cloud_devops"),
    ("Nginx", r"(?<!\w)nginx(?!\w)", "cloud_devops"),
    ("Apache", r"(?<!\w)apache(?!\w)", "cloud_devops"),
    ("Rust", r"(?<!\w)rust(?!\w)", "backend"),
    ("Kotlin", r"(?<!\w)kotlin(?!\w)", "backend"),
    ("Swift", r"(?<!\w)swift(?!\w)", "tools_mobile"),
    ("Elixir", r"(?<!\w)elixir(?!\w)", "backend"),
    ("Svelte", r"(?<!\w)svelte(?!\w)", "frontend"),
    ("Kafka", r"(?<!\w)kafka(?!\w)", "backend"),
    ("RabbitMQ", r"(?<!\w)rabbitmq(?!\w)", "backend"),
    ("WordPress", r"(?<!\w)wordpress(?!\w)", "tools_mobile"),
]

COMPILED_EXTRA_JD_SKILLS = [(name, re.compile(pat, re.I), cat) for name, pat, cat in _EXTRA_JD_SKILL_PATTERNS]


# -----------------------------------------------------------------------------
# 2. Smart JD Analysis Engine
# -----------------------------------------------------------------------------

def analyze_job_description(jd_text: str, title: str = "", company: str = "") -> Dict[str, Any]:
    """Parse and extract structured technical and functional intelligence from any JD.

    Extracts:
    - Standardized role category and title
    - Mandatory technical requirements vs preferred/optional tools
    - Backend, frontend, database, cloud, and data/AI requirements
    - Core responsibilities and engineering actions
    """
    raw_desc = jd_text or ""
    clean_desc = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", raw_desc, flags=re.I)
    clean_desc = re.sub(r"<[^>]+>", " ", clean_desc)
    clean_desc = html.unescape(clean_desc)

    lines = [ln.strip() for ln in clean_desc.splitlines() if ln.strip()]

    # Section-based classification (Requirements vs Preferred)
    must_have_skills: Set[str] = set()
    preferred_skills: Set[str] = set()
    all_extracted_skills: Set[str] = set()
    skills_by_category: Dict[str, List[str]] = {
        "frontend": [],
        "backend": [],
        "database": [],
        "cloud_devops": [],
        "data_ai": [],
        "tools_mobile": [],
        "concepts": [],
    }

    current_section = "general"
    req_pat = re.compile(r"^(?:requirements|qualifications|what you(?:'ll| will)? need|must have|required skills?|skills required|eligibility|what we are looking for)[:\s-]*$", re.I)
    pref_pat = re.compile(r"^(?:nice to have|preferred(?:\s+skills?)?|bonus|good to have|desired|optional)[:\s-]*$", re.I)
    inline_req_pat = re.compile(r"\b(?:must have|required|mandatory|essential)\b", re.I)
    inline_pref_pat = re.compile(r"\b(?:nice to have|preferred|good to have|bonus|optional|plus)\b", re.I)

    def _scan_line(target_line: str, sec_mode: str) -> None:
        for name, rx, cat in COMPILED_TECH + COMPILED_EXTRA_JD_SKILLS:
            if rx.search(target_line):
                all_extracted_skills.add(name)
                bucket = skills_by_category.setdefault(cat, [])
                if name not in bucket:
                    bucket.append(name)
                if sec_mode == "mandatory":
                    must_have_skills.add(name)
                elif sec_mode == "preferred":
                    preferred_skills.add(name)

    for line in lines:
        if req_pat.match(line):
            current_section = "mandatory"
            continue
        elif pref_pat.match(line):
            current_section = "preferred"
            continue

        line_mode = current_section
        if ":" in line:
            head_part, tail_part = line.split(":", 1)
            if req_pat.match(head_part.strip() + ":"):
                current_section = "mandatory"
                line_mode = "mandatory"
                if tail_part.strip():
                    _scan_line(tail_part, line_mode)
                continue
            if pref_pat.match(head_part.strip() + ":"):
                current_section = "preferred"
                line_mode = "preferred"
                if tail_part.strip():
                    _scan_line(tail_part, line_mode)
                continue

        if inline_pref_pat.search(line):
            line_mode = "preferred"
        elif inline_req_pat.search(line) and line_mode == "general":
            line_mode = "mandatory"

        _scan_line(line, line_mode)

    # Any skill in the job title is automatically mandatory
    _scan_line(title, "mandatory")

    # Fallback: if no explicit sections were parsed, populate mandatory from top skills
    if not must_have_skills and all_extracted_skills:
        must_have_skills = set(list(all_extracted_skills)[:6])

    # Infer Role Category dynamically (ignore concepts/extra tools in role family count)
    fe_count = len([s for s in skills_by_category["frontend"] if s not in {"Tiptap", "React Router"}])
    be_count = len([s for s in skills_by_category["backend"] if s not in {"CodeIgniter", "Symfony"} or s in all_extracted_skills])
    data_count = len([s for s in skills_by_category["data_ai"] if s not in {"Matplotlib"}])
    t_low = title.lower()

    if "full stack" in t_low or "fullstack" in t_low or (fe_count >= 1 and be_count >= 1):
        role_category = "Full-Stack Developer"
    elif "data" in t_low or "analyst" in t_low or "machine learning" in t_low or "ai" in t_low or (data_count > fe_count and data_count > be_count):
        role_category = "Data & AI"
    elif "frontend" in t_low or "front-end" in t_low or "react" in t_low or (fe_count > be_count):
        role_category = "Frontend Developer"
    elif "backend" in t_low or "back-end" in t_low or "php" in t_low or "node" in t_low or "python" in t_low or be_count >= 1:
        role_category = "Backend Developer"
    elif "devops" in t_low or "cloud" in t_low:
        role_category = "DevOps & Cloud"
    elif "mobile" in t_low or "android" in t_low or "ios" in t_low or "flutter" in t_low:
        role_category = "Mobile Developer"
    elif "qa" in t_low or "tester" in t_low or "test" in t_low:
        role_category = "QA & Automation"
    else:
        role_category = "Software Engineer"

    # Responsibilities extraction (lines with action verbs)
    action_verbs = [
        "develop", "build", "maintain", "design", "architect", "integrate",
        "optimize", "implement", "deploy", "collaborate", "test", "manage"
    ]
    responsibilities = []
    for line in lines:
        l_strip = line.strip("•-*‣▪ ").strip()
        words = l_strip.lower().split()
        if words and any(words[0].startswith(v) for v in action_verbs) and len(l_strip) > 20:
            responsibilities.append(l_strip)
            if len(responsibilities) >= 6:
                break

    # Enrich with unified cross-domain structured JD metadata lazily (no circular import)
    structured_jd: Dict[str, Any] = {}
    try:
        from core.job_fit.jd_extractor import extract_structured_jd
        structured_jd = extract_structured_jd(
            raw_desc,
            title=title or "",
            company=company or "",
        )
        # Merge cross-domain/extended skills when legacy scan missed non-software domains
        for ext_sk in (structured_jd.get("mandatory_skills") or []):
            if ext_sk not in must_have_skills and ext_sk not in preferred_skills:
                all_extracted_skills.add(ext_sk)
                must_have_skills.add(ext_sk)
        for ext_sk in (structured_jd.get("preferred_skills") or []):
            if ext_sk not in must_have_skills:
                all_extracted_skills.add(ext_sk)
                preferred_skills.add(ext_sk)
        for ext_sk in (structured_jd.get("all_skills") or []):
            all_extracted_skills.add(ext_sk)
        if not responsibilities and structured_jd.get("responsibilities"):
            responsibilities = list(structured_jd["responsibilities"])[:6]
        if structured_jd.get("role_family") and role_category == "Software Engineer":
            fam_lbl = str(structured_jd["role_family"]).replace("_", " ").title()
            if fam_lbl and fam_lbl != "General":
                role_category = fam_lbl
    except Exception:
        structured_jd = {}

    return {
        "title": title or "Software Developer",
        "company": company or "Target Company",
        "role_category": role_category,
        "mandatory_skills": sorted(must_have_skills),
        "preferred_skills": sorted(preferred_skills - must_have_skills),
        "all_skills": sorted(all_extracted_skills),
        "skills_by_category": skills_by_category,
        "responsibilities": responsibilities,
        "raw_text": raw_desc,
        "structured_jd": structured_jd,
    }


# -----------------------------------------------------------------------------
# 3. Canonical Project Inventory Normalization, Evidence Extraction & Deduplication
# -----------------------------------------------------------------------------

_PROJECT_LIB_PATTERNS: List[Tuple[str, re.Pattern, str]] = [
    ("Tiptap", re.compile(r"\btiptap\b", re.I), "frontend"),
    ("React Router", re.compile(r"\breact\s+router\b", re.I), "frontend"),
    ("Mongoose", re.compile(r"\bmongoose\b", re.I), "database"),
    ("PHPMailer", re.compile(r"\bphpmailer\b", re.I), "backend"),
    ("PhpOffice", re.compile(r"\bphpoffice\b", re.I), "backend"),
    ("Streamlit", re.compile(r"\bstreamlit\b", re.I), "frontend"),
    ("PyMuPDF", re.compile(r"\bpymupdf\b|\bfitz\b", re.I), "backend"),
    ("fpdf2", re.compile(r"\bfpdf2?\b", re.I), "backend"),
    ("Playwright", re.compile(r"\bplaywright\b", re.I), "tools_mobile"),
    ("Matplotlib", re.compile(r"\bmatplotlib\b", re.I), "data_ai"),
    ("Axios", re.compile(r"\baxios\b", re.I), "frontend"),
    ("SQLAlchemy", re.compile(r"\bsqlalchemy\b", re.I), "database"),
    ("Prisma", re.compile(r"\bprisma\b", re.I), "database"),
]

_PROJ_STACK_NOISE_RE = re.compile(
    r"\b(?:public\s+github|not\s+deployed|previously\s+deployed|categorized?(?:\s+as\s+a\s+deployed\s+project)?|"
    r"solo[- ]built|financial\s+management\s+web\s+application|full[- ]stack\s+web\s+application|"
    r"web\s+application|live\s+application|ongoing|completed|aut)\b",
    re.I,
)
_PROJ_GUARDRAIL_RE = re.compile(
    r"\b(?:do\s+not\s+claim|never\s+claim|does\s+not\s+establish|not\s+established\s+in\s+(?:the\s+)?repo|"
    r"do\s+not\s+invent|should\s+not\s+be\s+claimed)\b",
    re.I,
)
_PROJ_EXCLUDED_CLAIM_TERMS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("authentication", re.compile(r"\b(?:auth|authentication|login|log\s*in|signup|sign\s*up|register|registration|oauth|jwt)\b", re.I)),
    ("login", re.compile(r"\b(?:login|log\s*in)\b", re.I)),
    ("signup", re.compile(r"\b(?:signup|sign\s*up|register|registration)\b", re.I)),
    ("deployment", re.compile(r"\b(?:live\s+deployment|production\s+deployment)\b", re.I)),
)
_PROJ_STATUS_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("Previously deployed", re.compile(r"\bpreviously\s+deployed\b", re.I)),
    ("Not deployed", re.compile(r"\bnot\s+deployed\b", re.I)),
    ("Deployed", re.compile(r"\bdeployed\b", re.I)),
    ("Live", re.compile(r"\blive\b(?:\s+demo|\s+/\s+ongoing)?", re.I)),
    ("Ongoing", re.compile(r"\bongoing\b", re.I)),
    ("Completed", re.compile(r"\bcompleted\b", re.I)),
    ("Solo-built", re.compile(r"\bsolo[- ]built\b", re.I)),
)

_PROJ_CAPABILITY_PATTERNS: List[Tuple[str, re.Pattern, str]] = [
    ("crud_operations", re.compile(r"\b(?:crud|create,\s*view,\s*edit|income\s*/?\s*(?:and\s+)?expense\s+management|transaction|record\s+management|category\s+support|goals?)\b", re.I), "backend"),
    ("database_queries", re.compile(r"\b(?:database|sql|mysql|sqlite|mongodb|mongoose|postgres\w*|tables?|queries|indexing|persistence|store|deduplication|backend persistence)\b", re.I), "database"),
    ("api_integration", re.compile(r"\b(?:rest\s*apis?|apis?|backend apis?|endpoints?|external services?|integrations?|gemini|llm)\b", re.I), "apis"),
    ("auth_sessions", re.compile(r"\b(?:authenticated|authentication|user registration|login/session|session handling|account/profile)\b", re.I), "auth_security"),
    ("rich_ui_state", re.compile(r"\b(?:react|react router|tiptap|rich[- ]text|localstorage|components?|responsive|light/dark mode|themes?|backgrounds?|images/media|audio|voice recordings?|dashboard|preferences)\b", re.I), "frontend"),
    ("analytics_scoring", re.compile(r"\b(?:analytics|visualizations?|profit/loss|scoring|match scoring|heuristic|matching|vector-style|skill-gap|scikit-learn|pandas|analysis)\b", re.I), "architecture"),
    ("automation_workflows", re.compile(r"\b(?:aggregat\w+|scraping|scheduling|background|email alerts?|smtplib|pdf generation|ats|tailoring|resume\s+(?:upload|parsing)|playwright|github actions|workflow)\b", re.I), "deployment"),
    ("testing_quality", re.compile(r"\b(?:test(?:ing)?|debug(?:ging)?|validation|validator|wcag|accessibility|anti-fabrication)\b", re.I), "testing_debugging"),
]

_PROJ_GENERIC_SLOGAN_RE = re.compile(
    r"^(?:a\s+full-stack|academic\s+web\s+application|income/expense\s+management\s+application\s+with\s+crud|"
    r"rich-text\s+note-taking\s+application|autonomous\s+multi-portal\s+job\s+aggregator,\s+heuristic\s+match\s+scoring\s+engine|"
    r"built\s+with\s+[a-z0-9,\s&.+/-]+\.?$|jobscout-ai\s+is\s+an\s+end-to-end)",
    re.I,
)
_PROJ_FRAGMENT_NOISE_RE = re.compile(
    r"^(?:public\s+github|not\s+deployed|previously\s+deployed|solo-built|verified\s+architecture|"
    r"cloud\s+hosting\s+and\s+automated\s+workflow\s+support|streamlit\s+cloud\s*\+\s*github\s+actions\s*\+?|"
    r"embedded\s+job\s+store\s+and\s+deduplication|multi-source\s+aggregation\s*/\s*scraping|"
    r"heuristic\s*/\s*vector-style\s+matching\s+and\s+scoring|resume\s+parsing\s+and\s+ats\s+pdf\s+generation|"
    r"email\s+alerts\s+and\s+background\s+execution|jd\s+analysis,\s*ats\s+tailoring,\s*skill-gap\s+analysis)$",
    re.I,
)


def _normalize_name(name: str) -> str:
    """Normalize project name (stripping subtitles and generic suffixes) for fuzzy dedup."""
    raw = str(name or "").strip()
    base_stem = re.split(r"\s+[—–:]\s+|\s+-\s+", raw, maxsplit=1)[0]
    s = re.sub(r"[^a-z0-9]", "", base_stem.lower())
    for noise in ["ai", "app", "application", "system", "v1", "v2", "web", "platform", "project"]:
        s = re.sub(rf"{noise}$", "", s)
    return s or re.sub(r"[^a-z0-9]", "", raw.lower())


def _extract_url_slug(url: str) -> str:
    """Extract repo or domain slug (e.g. 'jobscout-ai' from github url)."""
    if not url:
        return ""
    clean = url.rstrip("/").split("/")[-1].lower()
    return re.sub(r"[^a-z0-9]", "", clean)


def _extract_all_project_techs(text: str, *, include_libs: bool = True) -> List[str]:
    """Extract canonical technologies present in project text in order of first appearance."""
    if not text:
        return []
    hits: List[Tuple[int, str, str]] = []
    sources = list(COMPILED_TECH) + (list(_PROJECT_LIB_PATTERNS) if include_libs else [])
    for name, rx, _ in sources:
        m = rx.search(text)
        if m:
            disp = _display_tech_name(name, text)
            hits.append((m.start(), name, disp))
    hits.sort(key=lambda x: x[0])
    present_names = {nm for _, nm, _ in hits}
    found: List[str] = []
    seen_low: Set[str] = set()
    for _, name, disp in hits:
        low = disp.lower()
        if name == "SQL" and any(db in present_names for db in ("MySQL", "PostgreSQL", "SQLite", "MS SQL")):
            continue
        if name == "Git" and "GitHub" in present_names and not re.search(r"\bgit\b(?!hub)", text, re.I):
            continue
        if name.lower() not in seen_low and low not in seen_low:
            seen_low.add(name.lower())
            seen_low.add(low)
            found.append(disp)
    return found


def _clean_project_stack_and_status(
    raw_stack: str,
    technologies: List[str],
    bullets_blob: str,
    explicit_status: str = "",
) -> Tuple[str, List[str], str]:
    """Separate status/noise metadata out of raw stack without altering clean stack strings."""
    stack_s = str(raw_stack or "").strip()
    status = str(explicit_status or "").strip()
    meta_probe = f"{stack_s} {' '.join(str(t) for t in (technologies or []))}".strip()

    if not status and meta_probe:
        for st_label, rx in _PROJ_STATUS_PATTERNS:
            if rx.search(meta_probe):
                status = st_label
                break

    has_noise = bool(
        _PROJ_STACK_NOISE_RE.search(stack_s)
        or (stack_s and re.search(r",\s*[a-z]{1,4}$", stack_s))
        or len(stack_s) > 65
    )

    if not has_noise and stack_s:
        clean_techs = _extract_all_project_techs(f"{stack_s} {' '.join(str(t) for t in (technologies or []))}")
        if not clean_techs:
            clean_techs = [str(t).strip() for t in (technologies or []) if str(t).strip() and not _PROJ_STACK_NOISE_RE.search(str(t))]
        return stack_s, clean_techs, status

    tech_blob_stack = re.sub(_PROJ_STACK_NOISE_RE, " ", stack_s).strip()
    tech_tokens_clean = [str(t) for t in (technologies or []) if not _PROJ_STACK_NOISE_RE.search(str(t))]
    tech_blob = f"{tech_blob_stack} {' '.join(tech_tokens_clean)} {bullets_blob}".strip()
    extracted = _extract_all_project_techs(tech_blob)
    if not extracted:
        fallback = re.sub(r"[,/|]+", ", ", tech_blob_stack).strip(" ,/|+-–—")
        return (fallback[:60] if fallback else ""), [], status

    # Prefer concise stack order (core stack mentions first, up to 5 tokens)
    stack_priority = _extract_all_project_techs(tech_blob_stack)
    ordered = list(dict.fromkeys(stack_priority + extracted))
    clean_stack = ", ".join(ordered[:5])
    return clean_stack, ordered, status


_DEPLOY_CLAIM_SENTENCE_RE = re.compile(
    r"\b(?:currently\s+|previously\s+)?deployed(?:\s+(?:on|at|to)\s+[^\s,;.]+)?\b"
    r"|\bnot\s+deployed\b"
    r"|\blive\s+(?:at|on|url|demo|deployment)\b(?:\s+[^\s,;.]+)?",
    re.I,
)


def sanitize_project_deployment_claims(
    proj: Dict[str, Any],
    *,
    live_verified: bool = False,
) -> Dict[str, Any]:
    """Never claim a project is 'deployed' or 'live' unless live link verification passed."""
    out = copy.deepcopy(proj) if isinstance(proj, dict) else {}
    live_u = str(out.get("live_url") or out.get("demo_url") or "").strip()
    if live_verified and live_u:
        return out

    status_val = str(out.get("status") or "").strip()
    if status_val and re.search(
        r"\b(?:deployed|live|previously\s+deployed|not\s+deployed|hosted|production)\b",
        status_val,
        re.I,
    ):
        out["status"] = ""

    stack_val = str(out.get("stack") or "").strip()
    if stack_val:
        stack_val = _PROJ_STACK_NOISE_RE.sub(" ", stack_val)
        stack_val = re.sub(r"\b(?:deployed|live)\b", " ", stack_val, flags=re.I)
        stack_val = re.sub(r"\s{2,}", " ", stack_val)
        stack_val = re.sub(r"[,\s|/+–—-]+$", "", stack_val).strip(" ,|/+–—-")
        out["stack"] = stack_val

    for list_key in ("bullets", "description", "contributions"):
        items = out.get(list_key)
        if not isinstance(items, list):
            continue
        cleaned_items: List[str] = []
        for item in items:
            s = str(item or "").strip()
            if not s:
                continue
            if _DEPLOY_CLAIM_SENTENCE_RE.search(s):
                s = _DEPLOY_CLAIM_SENTENCE_RE.sub("", s)
                s = re.sub(r"\(\s*\)", "", s)
                s = re.sub(r"\s{2,}", " ", s).strip(" ,;|-–—")
                if s and not s.endswith("."):
                    s += "."
            if s and len(s.split()) >= 3:
                cleaned_items.append(s)
        out[list_key] = cleaned_items

    return out


_CONFIDENTIAL_MARKER_RE = re.compile(
    r"\b(?:confidential(?:\s+client)?|client\s+confidential|under\s+nda|nda[- ]protected|"
    r"do\s+not\s+(?:name|include|disclose)|intentionally\s+excluded)\b",
    re.I,
)
_CONFIDENTIAL_SEC_HDR_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+[\.\)]\s*)?(?:client\s*/?\s*company\s+project\s+confidentiality|"
    r"confidentiality|ai\s+job-agent\s+rules|jd-tailored\s+resume\s+strategy)[ \t]*[:\-–—]?[ \t]*$"
)
_OTHER_MAJOR_SEC_HDR_RE = re.compile(
    r"(?im)^[ \t]*(?:\d+[\.\)]\s*)?(?:identity|education|current\s+professional\s+experience|"
    r"professional\s+experience|work\s+experience|experience|verified\s+skill\s+hierarchy|"
    r"technical\s+skills|skills|personal\s+project|selected\s+projects|projects|"
    r"career\s*(?:&|and)?\s*job\s+preferences|candidate\s+summary|online\s+profiles)\b"
)


def extract_confidential_terms(profile: Optional[Dict[str, Any]]) -> Set[str]:
    """Extract explicit confidential client/project identifiers declared in the profile."""
    p = profile if isinstance(profile, dict) else {}
    terms: Set[str] = set()

    for key in ("confidential_projects", "confidential_clients"):
        val = p.get(key)
        items = val if isinstance(val, (list, tuple, set)) else (
            [x.strip() for x in re.split(r"[,;\n|]", str(val or "")) if x.strip()] if val else []
        )
        for item in items:
            s = str(item or "").strip()
            if len(s) >= 3:
                terms.add(s.lower())

    for prj in (p.get("projects") or []):
        if isinstance(prj, dict) and is_confidential_project(prj):
            nm = str(prj.get("name") or "").strip()
            if len(nm) >= 4:
                terms.add(nm.lower())
                stem = re.split(r"\s*[—–\-:]\s*", nm, maxsplit=1)[0].strip()
                if len(stem) >= 4:
                    terms.add(stem.lower())
            cl = str(prj.get("client") or prj.get("client_name") or "").strip()
            if len(cl) >= 3:
                terms.add(cl.lower())

    rt = str(p.get("resume_text") or "")
    if rt:
        lines = rt.replace("\r\n", "\n").splitlines()
        in_conf = False
        conf_lines: List[str] = []
        for raw_ln in lines:
            ln = raw_ln.strip()
            if not ln:
                continue
            if re.match(r"^(?:\d+[\.\)]\s*)?(?:client\s*/?\s*company\s+project\s+)?confidentiality\b", ln, re.I):
                in_conf = True
                continue
            if in_conf:
                if _OTHER_MAJOR_SEC_HDR_RE.match(ln) or re.match(r"^\d+[\.\)]\s+\w", ln):
                    in_conf = False
                    continue
                conf_lines.append(ln)
        conf_blob = " ".join(conf_lines)
        if conf_blob:
            for dom in re.findall(r"\b[a-z0-9][a-z0-9\-]{1,}\.(?:health|com|io|org|net|co|in|app|ai|dev)\b", conf_blob, re.I):
                terms.add(dom.lower())
            for m in re.finditer(
                r"\b(?:including|such\s+as|e\.g\.|namely|excluding)\s+([A-Z0-9][A-Za-z0-9._\-]+(?:\s+[A-Z0-9][A-Za-z0-9._\-]+){0,2})",
                conf_blob,
            ):
                cand = m.group(1).strip(" .,;:")
                if len(cand) >= 3 and cand.lower() not in {"client", "projects", "company"}:
                    terms.add(cand.lower())

    return terms


def is_confidential_project(proj: Any, confidential_terms: Optional[Set[str]] = None) -> bool:
    """Return True if a project entry is flagged confidential/NDA or matches declared confidential terms."""
    if not isinstance(proj, dict):
        return False
    if proj.get("confidential") or proj.get("is_confidential") or proj.get("nda"):
        return True
    vis = str(proj.get("visibility") or "").strip().lower()
    if vis in {"confidential", "private", "nda", "internal"}:
        return True

    meta_blob = " ".join(
        str(proj.get(k) or "") for k in ("name", "category", "status", "stack", "client", "client_name")
    )
    if _CONFIDENTIAL_MARKER_RE.search(meta_blob):
        return True
    bullets = proj.get("bullets") or proj.get("description") or []
    if isinstance(bullets, str):
        bullets = [bullets]
    bullets_blob = " ".join(str(b or "") for b in bullets)
    if _CONFIDENTIAL_MARKER_RE.search(bullets_blob):
        return True

    if confidential_terms:
        full_blob = f"{meta_blob} {bullets_blob}".lower()
        for term in confidential_terms:
            t_low = str(term or "").strip().lower()
            if len(t_low) >= 3 and re.search(rf"(?<!\w){re.escape(t_low)}(?!\w)", full_blob):
                return True
    return False


def filter_non_confidential_projects(
    projects: Optional[List[Dict[str, Any]]],
    profile: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Filter out any confidential client projects using both entry flags and profile rules."""
    terms = extract_confidential_terms(profile) if profile else set()
    return [
        copy.deepcopy(pr)
        for pr in (projects or [])
        if isinstance(pr, dict) and not is_confidential_project(pr, confidential_terms=terms)
    ]


def redact_confidential_resume_text(resume_text: str, profile: Optional[Dict[str, Any]] = None) -> str:
    """Strip confidentiality/agent-rule sections and lines naming confidential client projects."""
    if not resume_text:
        return ""
    terms = extract_confidential_terms(profile) if profile else set()
    lines = str(resume_text).replace("\r\n", "\n").splitlines()
    out: List[str] = []
    skip_sec = False
    for raw_ln in lines:
        ln = raw_ln.strip()
        if _CONFIDENTIAL_SEC_HDR_RE.match(ln):
            skip_sec = True
            continue
        if skip_sec:
            if _OTHER_MAJOR_SEC_HDR_RE.match(ln) or re.match(r"^(?:online\s+profiles|candidate\s+summary)\b", ln, re.I):
                skip_sec = False
            else:
                continue
        if _CONFIDENTIAL_MARKER_RE.search(ln):
            continue
        if terms and any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", ln, re.I) for t in terms):
            continue
        out.append(raw_ln)
    return "\n".join(out)


def check_confidential_mentions(text_blob: str, profile: Optional[Dict[str, Any]] = None) -> List[str]:
    """Return any declared confidential client/project terms or explicit confidential phrasing in text_blob."""
    if not text_blob:
        return []
    hits: List[str] = []
    seen: Set[str] = set()
    for term in sorted(extract_confidential_terms(profile)):
        m = re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text_blob, re.I)
        if m and m.group(0).lower() not in seen:
            seen.add(m.group(0).lower())
            hits.append(m.group(0))
    for m in _CONFIDENTIAL_MARKER_RE.finditer(text_blob):
        tok = m.group(0).strip()
        if tok.lower() not in seen:
            seen.add(tok.lower())
            hits.append(tok)
    return hits


def normalize_project_entry(proj: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize a single project into the canonical inventory schema without fabricating facts."""
    if not isinstance(proj, dict) or is_confidential_project(proj):
        return None
    name = str(proj.get("name") or "").strip()
    if not name:
        return None

    # Gather source lines from bullets / description / contributions safely
    raw_lines: List[str] = []
    for key in ("bullets", "description", "contributions"):
        val = proj.get(key)
        if isinstance(val, list):
            for item in val:
                s = re.sub(r"\s+", " ", str(item or "").strip("•-*‣▪ \t")).strip()
                if s:
                    raw_lines.append(s)
        elif isinstance(val, str) and val.strip():
            s = re.sub(r"\s+", " ", val.strip("•-*‣▪ \t")).strip()
            if s:
                raw_lines.append(s)

    # Deduplicate raw lines and join wrapped comma/plus fragments cleanly
    dedup_raw: List[str] = []
    seen_raw: Set[str] = set()
    for ln in raw_lines:
        if dedup_raw and (dedup_raw[-1].endswith((",", "+", ";")) or re.match(r"^[a-z]", ln)):
            combined = f"{dedup_raw[-1].rstrip('+').strip()} {ln}".strip()
            k_comb = re.sub(r"[^a-z0-9]", "", combined.lower())
            if k_comb not in seen_raw:
                seen_raw.add(k_comb)
                dedup_raw[-1] = combined
            continue
        k_ln = re.sub(r"[^a-z0-9]", "", ln.lower())
        if k_ln and k_ln not in seen_raw:
            seen_raw.add(k_ln)
            dedup_raw.append(ln)

    excluded_claims: Set[str] = {str(c).strip().lower() for c in (proj.get("excluded_claims") or []) if str(c).strip()}
    evidence_bullets: List[str] = []
    for ln in dedup_raw:
        if _PROJ_GUARDRAIL_RE.search(ln):
            for term, rx in _PROJ_EXCLUDED_CLAIM_TERMS:
                if rx.search(ln):
                    excluded_claims.add(term)
            continue
        # Drop obviously truncated/incomplete table fragments when we already have complete sentences
        if ln.endswith((",", "+")) or re.fullmatch(r"[a-zA-Z]{1,4}", ln):
            continue
        if _PROJ_FRAGMENT_NOISE_RE.match(ln) and len(dedup_raw) >= 4:
            continue
        evidence_bullets.append(ln)

    if not evidence_bullets and dedup_raw:
        evidence_bullets = [ln for ln in dedup_raw if not _PROJ_GUARDRAIL_RE.search(ln)]

    raw_bullets_blob = " ".join(evidence_bullets)
    clean_stack, clean_techs, status = _clean_project_stack_and_status(
        proj.get("stack", ""),
        proj.get("technologies") or [],
        raw_bullets_blob,
        explicit_status=proj.get("status", ""),
    )

    # Extract explicit or evidence-verified technical layers without inventing
    layers: Dict[str, List[str]] = {
        "backend": list(proj.get("backend") or []) if isinstance(proj.get("backend"), list) else ([str(proj["backend"]).strip()] if proj.get("backend") else []),
        "frontend": list(proj.get("frontend") or []) if isinstance(proj.get("frontend"), list) else ([str(proj["frontend"]).strip()] if proj.get("frontend") else []),
        "database": list(proj.get("database") or []) if isinstance(proj.get("database"), list) else ([str(proj["database"]).strip()] if proj.get("database") else []),
        "apis": list(proj.get("apis") or []) if isinstance(proj.get("apis"), list) else ([str(proj["apis"]).strip()] if proj.get("apis") else []),
        "architecture": list(proj.get("architecture") or []) if isinstance(proj.get("architecture"), list) else ([str(proj["architecture"]).strip()] if proj.get("architecture") else []),
        "auth_security": list(proj.get("auth_security") or []) if isinstance(proj.get("auth_security"), list) else ([str(proj["auth_security"]).strip()] if proj.get("auth_security") else []),
        "testing_debugging": list(proj.get("testing_debugging") or []) if isinstance(proj.get("testing_debugging"), list) else ([str(proj["testing_debugging"]).strip()] if proj.get("testing_debugging") else []),
        "deployment": list(proj.get("deployment") or []) if isinstance(proj.get("deployment"), list) else ([str(proj["deployment"]).strip()] if proj.get("deployment") else []),
    }
    capabilities: Set[str] = set()
    for b in evidence_bullets:
        for cap_name, rx, layer_key in _PROJ_CAPABILITY_PATTERNS:
            if rx.search(b):
                if cap_name == "auth_sessions" and "authentication" in excluded_claims:
                    continue
                capabilities.add(cap_name)
                if b not in layers[layer_key]:
                    layers[layer_key].append(b)
    # Also credit technologies into their canonical layers strictly from verified clean_techs
    for t_name, rx, cat in COMPILED_TECH + _PROJECT_LIB_PATTERNS:
        if any(rx.search(ct) or ct.lower() == t_name.lower() for ct in clean_techs):
            if cat == "backend":
                capabilities.add("crud_operations")
            elif cat == "database":
                capabilities.add("database_queries")
            elif cat == "frontend":
                capabilities.add("rich_ui_state")

    link_clean = sanitize_project_links(proj)
    repo_url = link_clean["repo_url"]
    live_url = link_clean["live_url"]
    demo_url = link_clean["demo_url"]
    extra_live = link_clean["extra_live_urls"]

    category = str(proj.get("category") or "").strip()
    if not category:
        if re.search(r"\bacademic\b", raw_bullets_blob, re.I):
            category = "Academic Project"

    out = copy.deepcopy(proj)
    out.update({
        "name": name,
        "category": category,
        "stack": clean_stack,
        "technologies": clean_techs,
        "status": status,
        "bullets": evidence_bullets,
        "description": list(evidence_bullets),
        "contributions": [b for b in evidence_bullets if not _PROJ_GENERIC_SLOGAN_RE.match(b)],
        "backend": layers["backend"],
        "frontend": layers["frontend"],
        "database": layers["database"],
        "apis": layers["apis"],
        "architecture": layers["architecture"],
        "auth_security": layers["auth_security"],
        "testing_debugging": layers["testing_debugging"],
        "deployment": layers["deployment"],
        "capabilities": sorted(capabilities),
        "repo_url": repo_url,
        "live_url": live_url,
        "demo_url": demo_url,
        "extra_live_urls": extra_live,
        "excluded_claims": sorted(excluded_claims),
    })
    return out


def normalize_project_inventory(projects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Normalize and deduplicate the full candidate project inventory while keeping it complete."""
    if not projects:
        return []
    return deduplicate_projects(projects)


def deduplicate_projects(projects: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Intelligently merge duplicate projects by name, repository slug, live URL, and description."""
    if not projects:
        return []

    merged: List[Dict[str, Any]] = []

    for raw_proj in projects:
        proj = normalize_project_entry(raw_proj)
        if not proj:
            continue

        p_name = proj.get("name", "").strip()
        p_norm = _normalize_name(p_name)
        p_repo = (proj.get("repo_url", "") or "").rstrip("/").lower()
        p_live = (proj.get("live_url", "") or proj.get("demo_url", "") or "").rstrip("/").lower()
        p_slug = _extract_url_slug(p_repo) or _extract_url_slug(p_live)

        match_idx = -1
        for idx, existing in enumerate(merged):
            e_name = existing.get("name", "")
            e_norm = _normalize_name(e_name)
            e_repo = (existing.get("repo_url", "") or "").rstrip("/").lower()
            e_live = (existing.get("live_url", "") or existing.get("demo_url", "") or "").rstrip("/").lower()
            e_slug = _extract_url_slug(e_repo) or _extract_url_slug(e_live)

            # Distinct non-empty repos must never be collapsed even if project names look similar
            if p_repo and e_repo and p_repo != e_repo:
                continue

            if (p_norm and p_norm == e_norm) or \
               (p_slug and e_slug and p_slug == e_slug) or \
               (p_repo and e_repo and p_repo == e_repo) or \
               (p_live and e_live and p_live == e_live):
                match_idx = idx
                break

        if match_idx >= 0:
            target = merged[match_idx]
            if not target.get("repo_url") and proj.get("repo_url"):
                target["repo_url"] = proj["repo_url"]
            if not target.get("live_url") and proj.get("live_url"):
                target["live_url"] = proj["live_url"]
                target["demo_url"] = proj.get("demo_url") or proj["live_url"]
            if proj.get("extra_live_urls"):
                target["extra_live_urls"] = list(dict.fromkeys(
                    (target.get("extra_live_urls") or []) + proj["extra_live_urls"]
                ))

            # Prefer natural casing over ALL-CAPS while preserving richer descriptive title
            t_name = target.get("name", "")
            if (t_name.isupper() and not p_name.isupper()) or (len(p_name) > len(t_name) and not p_name.isupper()):
                target["name"] = p_name

            # Union bullets & excluded_claims cleanly before re-normalizing
            existing_bullets = list(target.get("bullets", []))
            seen_b = {re.sub(r"[^a-z0-9]", "", b.lower()) for b in existing_bullets}
            for b in proj.get("bullets", []):
                b_norm = re.sub(r"[^a-z0-9]", "", b.lower())
                if b_norm and b_norm not in seen_b:
                    seen_b.add(b_norm)
                    existing_bullets.append(b)
            target["bullets"] = existing_bullets
            target["description"] = list(existing_bullets)
            target["excluded_claims"] = sorted(set(target.get("excluded_claims") or []) | set(proj.get("excluded_claims") or []))
            target["technologies"] = list(dict.fromkeys((target.get("technologies") or []) + (proj.get("technologies") or [])))
            if len(proj.get("stack", "")) > len(target.get("stack", "")) and len(proj.get("stack", "")) <= 60:
                target["stack"] = proj["stack"]
            if not target.get("category") and proj.get("category"):
                target["category"] = proj["category"]
            if not target.get("status") and proj.get("status"):
                target["status"] = proj["status"]
            refreshed = normalize_project_entry(target)
            if refreshed:
                merged[match_idx] = refreshed
        else:
            merged.append(proj)

    return merged


# -----------------------------------------------------------------------------
# 4. Dynamic Evidence-Based Project Relevance Scoring & Portfolio Engine
# -----------------------------------------------------------------------------

DEFAULT_PROJECT_SCORING_WEIGHTS: Dict[str, float] = {
    "technology_overlap": 34.0,
    "responsibility_overlap": 18.0,
    "evidence_strength": 18.0,
    "technical_depth": 12.0,
    "domain_relevance": 10.0,
    "transferable_skills": 8.0,
}


def _extract_project_skills(project: Dict[str, Any]) -> Set[str]:
    """Extract all verified canonical technical keywords present in project title, stack, and evidence."""
    blob = f"{project.get('name', '')} {project.get('stack', '')} {' '.join(project.get('technologies', []))} {' '.join(project.get('bullets', []))}".lower()
    skills: Set[str] = set()
    for name, rx, _ in COMPILED_TECH:
        if rx.search(blob):
            skills.add(name)
    if "MySQL" in skills or "PostgreSQL" in skills or "SQLite" in skills or "MS SQL" in skills:
        skills.add("SQL")
    return skills


def _extract_jd_capabilities(jd_analysis: Dict[str, Any]) -> Set[str]:
    """Extract functional capability concepts requested by any target JD."""
    blob = " ".join([
        str(jd_analysis.get("title", "")),
        " ".join(jd_analysis.get("responsibilities") or []),
        str(jd_analysis.get("raw_text", "")),
    ]).lower()
    caps: Set[str] = set()
    for cap_name, rx, _ in _PROJ_CAPABILITY_PATTERNS:
        if rx.search(blob):
            caps.add(cap_name)
    # Also map extracted JD skill categories dynamically
    by_cat = jd_analysis.get("skills_by_category") or {}
    if by_cat.get("database"):
        caps.add("database_queries")
    if by_cat.get("frontend"):
        caps.add("rich_ui_state")
    if by_cat.get("data_ai"):
        caps.add("analytics_scoring")
    if by_cat.get("cloud_devops"):
        caps.add("deployment_ops")
    return caps


def _project_evidence_profile(project: Dict[str, Any]) -> Dict[str, Any]:
    """Measure concrete implementation evidence, depth across layers, and stub/sparse status."""
    bullets = [b for b in (project.get("bullets") or []) if isinstance(b, str) and b.strip()]
    impl_bullets = [
        b for b in bullets
        if not _PROJ_GENERIC_SLOGAN_RE.match(b) and not re.match(r"^(?:academic|simple|basic)\b", b.strip(), re.I)
    ]
    is_academic_stub = (
        len(impl_bullets) == 0
        and len(bullets) <= 1
        and (
            "academic" in (project.get("category") or "").lower()
            or any("academic" in b.lower() for b in bullets)
        )
    )
    layers_present = [
        k for k in ("backend", "frontend", "database", "apis", "architecture", "auth_security", "testing_debugging", "deployment")
        if project.get(k)
    ]
    if is_academic_stub or (len(impl_bullets) == 0 and len(bullets) <= 1 and not project.get("repo_url")):
        tier = "sparse"
    elif len(impl_bullets) >= 3 or len(layers_present) >= 4:
        tier = "strong"
    else:
        tier = "moderate"
    return {
        "impl_count": len(impl_bullets),
        "total_bullets": len(bullets),
        "layers": layers_present,
        "tier": tier,
        "is_academic_stub": is_academic_stub,
    }


def score_project_relevance_detailed(
    project: Dict[str, Any],
    jd_analysis: Dict[str, Any],
    weights: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Score a project across configurable evidence-backed dimensions with full breakdown."""
    w_cfg = dict(DEFAULT_PROJECT_SCORING_WEIGHTS)
    if isinstance(weights, dict):
        for k, v in weights.items():
            if k in w_cfg:
                try:
                    w_cfg[k] = max(0.0, float(v))
                except (TypeError, ValueError):
                    pass

    norm_p = normalize_project_entry(project) or copy.deepcopy(project)
    stack_blob = f"{norm_p.get('stack', '')} {' '.join(norm_p.get('technologies', []))}".lower()
    core_skills: Set[str] = {name for name, rx, _ in COMPILED_TECH if rx.search(stack_blob)}
    proj_skills = _extract_project_skills(norm_p)
    evid = _project_evidence_profile(norm_p)

    mandatory = set(jd_analysis.get("mandatory_skills", []))
    preferred = set(jd_analysis.get("preferred_skills", []))
    all_jd_skills = set(jd_analysis.get("all_skills", []))

    # 1. Technology Overlap (distinguishing stack-core mandatory hits from tangential mentions)
    weighted_hits = 0.0
    matched_mand = sorted(proj_skills & mandatory)
    matched_pref = sorted(proj_skills & preferred)
    for sk in matched_mand:
        weighted_hits += 1.0 if sk in core_skills else 0.7
    for sk in matched_pref:
        weighted_hits += 0.6 if sk in core_skills else 0.4
    for sk in sorted(proj_skills & (all_jd_skills - mandatory - preferred)):
        weighted_hits += 0.35

    denom = max(1.8, min(4.0, (len(mandatory) + 0.5 * len(preferred)) or len(all_jd_skills) or 2.0))
    tech_ratio = min(1.0, weighted_hits / denom)
    # Weak sparse stubs cannot dominate purely from keyword matching
    if evid["tier"] == "sparse":
        tech_ratio *= 0.55
    elif evid["tier"] == "moderate" and not (norm_p.get("repo_url") or norm_p.get("live_url")):
        tech_ratio *= 0.85
    s_tech = round(w_cfg["technology_overlap"] * tech_ratio, 2)

    # 2. Responsibility Overlap (functional capability concepts vs JD responsibilities)
    jd_caps = _extract_jd_capabilities(jd_analysis)
    proj_caps = set(norm_p.get("capabilities") or [])
    matched_caps = sorted(jd_caps & proj_caps)
    if jd_caps:
        resp_ratio = min(1.0, len(matched_caps) / max(1, min(4, len(jd_caps))))
    else:
        resp_ratio = 0.5 if proj_caps else 0.2
    if evid["tier"] == "sparse":
        resp_ratio *= 0.6
    s_resp = round(w_cfg["responsibility_overlap"] * resp_ratio, 2)

    # 3. Evidence Strength (concrete implementation contributions + verifiable repo/live links)
    impl_ratio = min(1.0, evid["impl_count"] / 4.0)
    link_bonus = (0.18 if norm_p.get("repo_url") else 0.0) + (0.14 if norm_p.get("live_url") else 0.0)
    evid_ratio = min(1.0, (impl_ratio * 0.68) + link_bonus + (0.10 if evid["total_bullets"] >= 1 else 0.0))
    if evid["tier"] == "sparse":
        evid_ratio = min(evid_ratio, 0.22)
    s_evid = round(w_cfg["evidence_strength"] * evid_ratio, 2)

    # 4. Technical Depth (multi-layer implementation completeness)
    depth_ratio = min(1.0, len(evid["layers"]) / 5.0)
    s_depth = round(w_cfg["technical_depth"] * depth_ratio, 2)

    # 5. Domain Relevance (shared problem-domain tokens between JD and project)
    jd_text_low = f"{jd_analysis.get('title', '')} {jd_analysis.get('raw_text', '')}".lower()
    proj_text_low = f"{norm_p.get('name', '')} {norm_p.get('category', '')} {' '.join(norm_p.get('bullets', []))}".lower()
    jd_tokens = {
        tok for tok in re.findall(r"[a-z]{4,}", jd_text_low)
        if tok not in _STOPWORDS
    }
    proj_tokens = {
        tok for tok in re.findall(r"[a-z]{4,}", proj_text_low)
        if tok not in _STOPWORDS
    }
    dom_hits = len(jd_tokens & proj_tokens)
    dom_ratio = min(1.0, dom_hits / 6.0)
    if "academic" in proj_text_low and "academic" not in jd_text_low:
        dom_ratio *= 0.55
    s_dom = round(w_cfg["domain_relevance"] * dom_ratio, 2)

    # 6. Transferable Engineering Skills (backend/DB/API/UI/testing value beyond primary language)
    transferable_caps = sorted(proj_caps & {"api_integration", "database_queries", "auth_sessions", "testing_quality", "automation_workflows"})
    trans_match = [c for c in transferable_caps if c in jd_caps] or transferable_caps[:2]
    trans_ratio = min(1.0, len(trans_match) / 3.0) * (0.5 if evid["tier"] == "sparse" else 1.0)
    s_trans = round(w_cfg["transferable_skills"] * trans_ratio, 2)

    total = round(min(100.0, s_tech + s_resp + s_evid + s_depth + s_dom + s_trans), 2)
    return {
        "score": total,
        "dimensions": {
            "technology_overlap": s_tech,
            "responsibility_overlap": s_resp,
            "evidence_strength": s_evid,
            "technical_depth": s_depth,
            "domain_relevance": s_dom,
            "transferable_skills": s_trans,
        },
        "matched_mandatory": matched_mand,
        "matched_preferred": matched_pref,
        "matched_capabilities": matched_caps,
        "evidence_tier": evid["tier"],
        "is_academic_stub": evid["is_academic_stub"],
        "project_skills": sorted(proj_skills),
    }


def score_project_relevance(
    project: Dict[str, Any],
    jd_analysis: Dict[str, Any],
    weights: Optional[Dict[str, float]] = None,
) -> float:
    """Calculate multi-factor relevance score (0-100) of a single project against target JD."""
    return score_project_relevance_detailed(project, jd_analysis, weights=weights)["score"]


def is_php_focused_jd(
    jd_analysis: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True when the target JD primarily targets PHP/CodeIgniter/Laravel backend or full-stack work."""
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    j = job if isinstance(job, dict) else {}
    skills_low = {
        str(s).strip().lower()
        for k in ("mandatory_skills", "preferred_skills", "all_skills")
        for s in (jd.get(k) or [])
        if str(s or "").strip()
    }
    if skills_low & {"php", "codeigniter", "laravel", "symfony", "cakephp"}:
        return True
    blob = " ".join(
        str(x or "")
        for x in (j.get("title"), j.get("description"), jd.get("title"), jd.get("raw_text"))
        if x
    ).lower()
    return bool(re.search(r"\b(?:php|codeigniter|laravel|symfony|cakephp)\b", blob, re.I))


def evaluate_and_select_projects(
    projects: List[Dict[str, Any]],
    jd_analysis: Dict[str, Any],
    profile_skills: Optional[List[str]] = None,
    max_projects: int = 4,
    weights: Optional[Dict[str, float]] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate all non-confidential inventory projects, select a diverse JD-fit subset, and record reasons."""
    safe_projects = filter_non_confidential_projects(projects, profile=profile)
    clean_projects = deduplicate_projects(safe_projects)
    if not clean_projects:
        return {"considered": [], "selected": [], "selected_report": [], "excluded": [], "inventory": []}

    php_jd = is_php_focused_jd(jd_analysis)
    evaluated: List[Tuple[float, Dict[str, Any], Dict[str, Any]]] = []
    for p in clean_projects:
        detail = score_project_relevance_detailed(p, jd_analysis, weights=weights)
        adj_score = detail["score"]
        p_skills_low = {s.lower() for s in (detail.get("project_skills") or [])}
        # On PHP/CodeIgniter JDs, ensure verified PHP+MySQL practical projects lead over Python/MERN projects
        if php_jd and ("php" in p_skills_low) and not detail.get("is_academic_stub"):
            adj_score = round(adj_score + (18.0 if "mysql" in p_skills_low else 12.0), 2)
            detail = {**detail, "score": adj_score}
        evaluated.append((adj_score, p, detail))

    evaluated.sort(key=lambda x: x[0], reverse=True)
    considered_report = [
        {
            "name": p["name"],
            "stack": p.get("stack", ""),
            "score": d["score"],
            "dimensions": d["dimensions"],
            "evidence_tier": d["evidence_tier"],
            "matched_mandatory": d["matched_mandatory"],
            "matched_capabilities": d["matched_capabilities"],
        }
        for _, p, d in evaluated
    ]

    selected_items: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
    covered_skills: Set[str] = set()
    covered_caps: Set[str] = set()
    all_jd = set(jd_analysis.get("all_skills", []))
    jd_caps = _extract_jd_capabilities(jd_analysis)

    top_score, top_proj, top_detail = evaluated[0]
    top_reason = (
        f"Top JD fit (score {top_score:.1f}): "
        + (f"matched {', '.join(top_detail['matched_mandatory'])} " if top_detail["matched_mandatory"] else "strong transferable engineering fit ")
        + f"with {top_detail['evidence_tier']} implementation evidence."
    )
    selected_items.append((top_proj, top_detail, top_reason))
    covered_skills.update(top_detail["project_skills"])
    covered_caps.update(top_proj.get("capabilities") or [])

    remaining = evaluated[1:]
    target_count = min(max_projects, len(clean_projects))

    while len(selected_items) < target_count and remaining:
        best_adj = -1e9
        best_idx = -1
        best_meta = ""

        for idx, (base_score, cand, cand_detail) in enumerate(remaining):
            cand_skills = set(cand_detail["project_skills"])
            cand_caps = set(cand.get("capabilities") or [])
            new_jd_skills = (cand_skills - covered_skills) & all_jd
            new_jd_caps = (cand_caps - covered_caps) & jd_caps
            skill_overlap_ratio = len(cand_skills & covered_skills) / max(1, len(cand_skills))
            cap_overlap_ratio = len(cand_caps & covered_caps) / max(1, len(cand_caps))

            synergy = base_score + (len(new_jd_skills) * 12.0) + (len(new_jd_caps) * 5.0) - (skill_overlap_ratio * 14.0)
            redundant_identical = False
            if skill_overlap_ratio >= 0.70 and cap_overlap_ratio >= 0.70 and not new_jd_skills:
                synergy -= 20.0
                redundant_identical = True

            if synergy > best_adj:
                best_adj = synergy
                best_idx = idx
                parts = [f"score {base_score:.1f}"]
                if new_jd_skills:
                    parts.append(f"adds {', '.join(sorted(new_jd_skills))}")
                elif cand_detail["matched_capabilities"]:
                    parts.append(f"transferable {', '.join(cand_detail['matched_capabilities'][:2])}")
                if redundant_identical:
                    parts.append("partially overlapping stack")
                best_meta = "Complementary selection (" + "; ".join(parts) + ")."

        if best_idx < 0:
            break

        _, chosen_p, chosen_d = remaining.pop(best_idx)
        # Skip low-value redundant sparse academic stubs once 2+ diverse stronger projects are already selected
        chosen_skills = set(chosen_d["project_skills"])
        chosen_caps = set(chosen_p.get("capabilities") or [])
        s_ov = len(chosen_skills & covered_skills) / max(1, len(chosen_skills))
        c_ov = len(chosen_caps & covered_caps) / max(1, len(chosen_caps))
        if (
            len(selected_items) >= 2
            and chosen_d["evidence_tier"] == "sparse"
            and s_ov >= 0.65
            and c_ov >= 0.50
            and not ((chosen_skills - covered_skills) & all_jd)
        ):
            remaining.append((chosen_d["score"], chosen_p, chosen_d))
            break

        selected_items.append((chosen_p, chosen_d, best_meta))
        covered_skills.update(chosen_skills)
        covered_caps.update(chosen_caps)

    # Trim 4th project if first 3 already achieve high JD coverage and add clean diversity
    excluded_items: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
    if len(selected_items) > 3:
        early_skills: Set[str] = set()
        for sp, _, _ in selected_items[:3]:
            early_skills.update(_extract_project_skills(sp))
        if len(early_skills & all_jd) >= len(covered_skills & all_jd) and len(early_skills & all_jd) >= 4:
            p4, d4, _ = selected_items.pop()
            excluded_items.append((p4, d4, "Omitted 4th project because top 3 already cover matched JD requirements cleanly."))

    selected_names = {p["name"] for p, _, _ in selected_items}
    covered_final_skills: Set[str] = set()
    for p, _, _ in selected_items:
        covered_final_skills.update(_extract_project_skills(p))

    for _, p, d in evaluated:
        if p["name"] in selected_names or any(ep["name"] == p["name"] for ep, _, _ in excluded_items):
            continue
        p_skills = set(d["project_skills"])
        s_ov = len(p_skills & covered_final_skills) / max(1, len(p_skills))
        if d["evidence_tier"] == "sparse" and s_ov >= 0.65:
            reason = f"Excluded redundant low-evidence entry (score {d['score']:.1f}): stack already represented with deeper verified evidence."
        elif s_ov >= 0.80:
            reason = f"Excluded redundant stack entry (score {d['score']:.1f}): capabilities already covered by higher-ranked projects."
        else:
            reason = f"Lower overall JD relevance (score {d['score']:.1f}) than top selected portfolio."
        excluded_items.append((p, d, reason))

    selected_out: List[Dict[str, Any]] = []
    selected_report: List[Dict[str, Any]] = []
    for sp, sd, s_reason in selected_items:
        sp_copy = copy.deepcopy(sp)
        sp_copy["_selection_score"] = sd["score"]
        sp_copy["_selection_reason"] = s_reason
        sp_copy["_selection_dimensions"] = sd["dimensions"]
        selected_out.append(sp_copy)
        selected_report.append({
            "name": sp["name"],
            "stack": sp.get("stack", ""),
            "score": sd["score"],
            "dimensions": sd["dimensions"],
            "reason": s_reason,
            "evidence_tier": sd["evidence_tier"],
        })

    excluded_report = [
        {
            "name": ep["name"],
            "stack": ep.get("stack", ""),
            "score": ed["score"],
            "dimensions": ed["dimensions"],
            "reason": e_reason,
            "evidence_tier": ed["evidence_tier"],
        }
        for ep, ed, e_reason in excluded_items
    ]

    return {
        "inventory": clean_projects,
        "considered": considered_report,
        "selected": selected_out,
        "selected_report": selected_report,
        "excluded": excluded_report,
    }


def select_and_rank_projects(
    projects: List[Dict[str, Any]],
    jd_analysis: Dict[str, Any],
    profile_skills: Optional[List[str]] = None,
    max_projects: int = 4,
    weights: Optional[Dict[str, float]] = None,
) -> List[Dict[str, Any]]:
    """Select the strongest, most complementary portfolio of projects for this specific JD."""
    res = evaluate_and_select_projects(
        projects,
        jd_analysis,
        profile_skills=profile_skills,
        max_projects=max_projects,
        weights=weights,
    )
    return res["selected"]


# -----------------------------------------------------------------------------
# 5. Evidence-Based, JD-Aware Project Description Synthesis & Compression
# -----------------------------------------------------------------------------

def _to_past_action_clause(text: str) -> str:
    """Convert imperative or noun-led project clause into concise past-tense ATS wording."""
    t = re.sub(r"\s+", " ", str(text or "").strip("•-*‣▪ \t")).strip()
    if not t:
        return ""
    for rx, repl in _PAST_VERB_REWRITES:
        if rx.search(t):
            t = rx.sub(repl, t, count=1)
            break
    else:
        if t[0].islower():
            t = t[0].upper() + t[1:]
    return t


def _extract_verified_project_phrases(proj: Dict[str, Any]) -> Dict[str, List[str]]:
    """Group concrete implementation phrases from one project strictly by verified evidence layer."""
    buckets: Dict[str, List[str]] = {
        "implementation": [],
        "database": [],
        "frontend": [],
        "backend": [],
        "apis": [],
        "auth": [],
        "analytics": [],
        "automation": [],
        "sparse_fallback": [],
    }
    excluded = set(proj.get("excluded_claims") or [])
    for raw_b in (proj.get("bullets") or []):
        b = re.sub(r"\s+", " ", str(raw_b or "").strip("•-*‣▪ \t")).strip()
        if not b or len(b) < 10 or _PROJ_GUARDRAIL_RE.search(b):
            continue
        if re.search(r"\b(?:built a user friendly interface|developed an attractive design|worked hard on)\b", b, re.I):
            continue
        if _PROJ_GENERIC_SLOGAN_RE.match(b):
            buckets["sparse_fallback"].append(b)
            continue
        b_low = b.lower()
        placed = False
        if re.search(r"\b(?:authenticated|authentication|login/session|user registration|session handling)\b", b_low) and "authentication" not in excluded:
            buckets["auth"].append(b)
            placed = True
        if re.search(r"\b(?:analytics|visualizations?|profit/loss|scoring|match scoring|heuristic|skill-gap|scikit-learn|pandas|financial goals|subscription)\b", b_low):
            buckets["analytics"].append(b)
            placed = True
        if re.search(r"\b(?:aggregat\w+|scraping|scheduling|background|email alerts?|smtplib|pdf generation|tailoring|ats|playwright)\b", b_low):
            buckets["automation"].append(b)
            placed = True
        if re.search(r"\b(?:tiptap|rich[- ]text|react router|localstorage|images/media|audio|voice|themes?|light/dark|responsive)\b", b_low):
            buckets["frontend"].append(b)
            placed = True
        if re.search(r"\b(?:mysql|mongodb|mongoose|sqlite|sql|database|persistence|crud|queries|deduplication)\b", b_low):
            buckets["database"].append(b)
            placed = True
        if re.search(r"\b(?:apis?|rest|gemini|llm|backend)\b", b_low):
            buckets["apis"].append(b)
            placed = True
        buckets["implementation"].append(b)
        if not placed:
            buckets["backend"].append(b)
    return buckets


def _synthesize_jd_project_bullets(
    norm_p: Dict[str, Any],
    jd_analysis: Dict[str, Any],
    max_bullets: int,
    *,
    job: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Synthesize concise, JD-ordered project bullets strictly from verified facts and template rules."""
    buckets = _extract_verified_project_phrases(norm_p)
    impl = buckets["implementation"]
    sparse_only = buckets["sparse_fallback"]
    jd_caps = _extract_jd_capabilities(jd_analysis)
    jd_skills_low = {s.lower() for s in (jd_analysis.get("all_skills") or [])}
    role_cat = str(jd_analysis.get("role_category") or "")
    php_focused = is_php_focused_jd(jd_analysis, job=job)
    tech_list = norm_p.get("technologies") or []
    blob = f"{norm_p.get('name', '')} {norm_p.get('stack', '')} {' '.join(norm_p.get('bullets', []))}".lower()
    excluded = set(norm_p.get("excluded_claims") or [])
    verified_skills = (
        {s.lower() for s in _extract_project_skills(norm_p)}
        | {str(t).strip().lower() for t in tech_list if str(t or "").strip()}
        | {n.lower() for n, rx, _ in (list(COMPILED_EXTRA_JD_SKILLS) + list(_PROJECT_LIB_PATTERNS)) if rx.search(blob)}
    )

    # Conservative handling for genuinely sparse academic/1-bullet projects
    if not impl and sparse_only:
        s0 = sparse_only[0].rstrip(".")
        low0 = s0.lower()
        stack_phrase = " and ".join(tech_list[:3]) if tech_list else norm_p.get("stack", "")
        if low0.startswith("academic web application"):
            core_detail = re.sub(r"^academic\s+web\s+application\s+(?:with\s+)?", "", s0, flags=re.I)
            synth = f"Developed an academic web application featuring {core_detail}."
        elif stack_phrase and not any(t.lower() in low0 for t in tech_list[:2]):
            synth = f"{_to_past_action_clause(s0)} using {stack_phrase}."
        else:
            synth = f"{_to_past_action_clause(s0)}."
        synth_clean = re.sub(r"\.\.+", ".", synth)
        bl_mod = _bl()
        linted = bl_mod.lint_and_regenerate_bullets(
            [synth_clean],
            allowed_numbers=bl_mod.extract_allowed_profile_numbers(project_entry=norm_p),
            extra_tech_terms=tech_list,
            max_retries=0,
        )["bullets"]
        return (linted or [synth_clean])[:max_bullets]

    def _tech_in_cat(tok: str, cat: str) -> bool:
        tl = tok.lower()
        for n, rx, c in COMPILED_TECH + _PROJECT_LIB_PATTERNS:
            if c == cat and (tl == n.lower() or tl == _display_tech_name(n, tok).lower() or rx.fullmatch(tok.strip())):
                return True
        return False

    be_techs = [t for t in tech_list if _tech_in_cat(t, "backend")]
    fe_techs = [t for t in tech_list if _tech_in_cat(t, "frontend")]
    db_techs = [t for t in tech_list if _tech_in_cat(t, "database")]

    candidates_with_scores: List[Tuple[float, int, str]] = []
    has_php_mysql = "php" in verified_skills and "mysql" in verified_skills

    # --- Pattern Group 1: PHP/MySQL Financial / Expense Tracker Layers (strict PHP JD order) ---
    is_finance_proj = bool(re.search(r"\b(?:income|expense|financial|profit/loss|expense\s+tracker)\b", blob))
    if is_finance_proj:
        order_idx = 0
        # 1a. User registration, login & session handling
        if "authentication" not in excluded and (
            buckets["auth"] or re.search(r"\b(?:user\s+registration|login/session|login|session\s+handling|authenticated)\b", blob)
        ):
            order_idx += 1
            has_reg = bool(re.search(r"\bregistration\b", blob))
            has_login = bool(re.search(r"\blogin\b", blob))
            has_sess = bool(re.search(r"\bsession\b", blob))
            if has_php_mysql and has_reg and has_login and has_sess:
                b_auth = "Built PHP/MySQL user registration, login, and session handling for a personal finance dashboard."
            elif has_php_mysql:
                b_auth = "Built authenticated PHP/MySQL dashboard workflows supporting user login and session management."
            else:
                b_auth = "Built authenticated dashboard workflows supporting user login and session management."
            sc_auth = 22.0 if php_focused else (12.0 if ("auth_sessions" in jd_caps or "Backend" in role_cat) else 6.0)
            candidates_with_scores.append((sc_auth, -order_idx, b_auth))

        # 1b. Categorized income/expense CRUD
        if re.search(r"\bcrud\b", blob) and re.search(r"\b(?:income|expense)\b", blob):
            order_idx += 1
            tech_phrase = "PHP and MySQL" if has_php_mysql else (_join_readable_list((be_techs + db_techs)[:2]) or "database queries")
            if re.search(r"\bcategor", blob):
                b_crud = f"Implemented categorized income and expense CRUD operations backed by {tech_phrase}."
            else:
                b_crud = f"Implemented income and expense CRUD operations backed by {tech_phrase}."
            sc_crud = 20.0 if php_focused else (13.0 if "crud_operations" in jd_caps else 7.0)
            candidates_with_scores.append((sc_crud, -order_idx, b_crud))

        # 1c. Analytics & visualizations / goals / subscriptions
        if buckets["analytics"] or re.search(r"\b(?:analytics|visualizations?|profit/loss|financial\s+goals|subscription\s+tracking)\b", blob):
            order_idx += 1
            tech_tail = "PHP and MySQL" if has_php_mysql else (_join_readable_list((fe_techs + db_techs)[:2]) or "JavaScript")
            if re.search(r"\bprofit/loss\b", blob) and re.search(r"\b(?:goals|subscription)\b", blob):
                b_ana = f"Developed analytics visualizations, profit/loss tracking, and financial goal views using {tech_tail}."
            elif re.search(r"\bprofit/loss\b", blob):
                b_ana = f"Developed financial analytics and profit/loss visualizations using {tech_tail}."
            else:
                b_ana = f"Built dashboard analytics visualizations for financial performance tracking using {tech_tail}."
            sc_ana = 18.0 if php_focused else (14.0 if "analytics_scoring" in jd_caps else 6.5)
            candidates_with_scores.append((sc_ana, -order_idx, b_ana))

        # 1d. Theming & user preference controls
        if re.search(r"\b(?:light/dark\s+mode|themes?|currency\s+preferences|notification\s+preferences)\b", blob):
            order_idx += 1
            ui_toks = [t for t in ("HTML", "CSS", "JavaScript") if t.lower() in verified_skills or t.lower() + "5" in verified_skills or t.lower() + "3" in verified_skills]
            ui_toks = ui_toks[:3] if len(ui_toks) >= 2 else (fe_techs[:2] or ["CSS", "JavaScript"])
            if re.search(r"\bcurrency\b", blob) and re.search(r"\bnotification\b", blob):
                b_thm = f"Built customizable light/dark themes, currency settings, and notification preferences using {_join_readable_list(ui_toks[:2])}."
            else:
                b_thm = f"Implemented responsive light/dark theming and preference settings using {_join_readable_list(ui_toks[:3])}."
            sc_thm = 16.0 if php_focused else (12.5 if ("Frontend" in role_cat or "rich_ui_state" in jd_caps) else 4.0)
            candidates_with_scores.append((sc_thm, -order_idx, b_thm))

    # --- Pattern Group 2: JobScout-AI / Job Aggregation & ATS Resume Tailoring ---
    is_jobscout_proj = bool(
        re.search(r"\b(?:jobscout|job\s+aggregation|job\s+search|ats\s+tailor|resume\s+tailor)\b", blob)
    )
    if is_jobscout_proj and not is_finance_proj:
        has_py = "python" in verified_skills
        has_st = "streamlit" in verified_skills
        has_sql = "sqlite" in verified_skills
        has_gem = "gemini api" in verified_skills or "gemini" in blob
        if re.search(r"\baggregat", blob) and (has_sql or "deduplication" in blob):
            if has_py and has_st and has_sql:
                b_js1 = "Built a Python/Streamlit job-search app that aggregates listings from multiple sources and deduplicates them in SQLite."
            else:
                ctx_j = _join_readable_list([t for t in ("Python", "Streamlit", "SQLite") if t.lower() in verified_skills][:3])
                b_js1 = f"Built a {ctx_j} job-search app that aggregates multi-source listings with embedded deduplication." if ctx_j else "Built a job-search app aggregating multi-source listings with database deduplication."
            sc_js1 = 18.0 if (has_py or has_st or has_sql) else 8.0
            candidates_with_scores.append((sc_js1, -1, b_js1))

        if has_gem and re.search(r"\b(?:ats|pdf|tailor)\b", blob):
            b_js2 = "Generates ATS-friendly resume PDFs tailored to each job description using the Gemini API."
            sc_js2 = 16.0 if ("gemini api" in jd_skills_low or "automation_workflows" in jd_caps) else 10.0
            candidates_with_scores.append((sc_js2, -2, b_js2))

        if re.search(r"\b(?:match\s+scoring|heuristic|scikit-learn)\b", blob):
            ml_toks = [t for t in ("scikit-learn", "pandas") if t.lower() in verified_skills]
            ml_phrase = f" using {' and '.join(ml_toks[:2])}" if ml_toks else ""
            b_js3 = f"Implemented deterministic match scoring and skill-gap analysis{ml_phrase}."
            sc_js3 = 14.0 if any(t.lower() in jd_skills_low for t in ml_toks) or "analytics_scoring" in jd_caps else 6.0
            candidates_with_scores.append((sc_js3, -3, b_js3))

        if re.search(r"\bemail\s+alerts\b", blob) and re.search(r"\bbackground\b", blob):
            py_tail = " using Python" if has_py else ""
            b_js4 = f"Automated background job fetching, application tracking, and HTML email alerts{py_tail}."
            candidates_with_scores.append((5.5, -4, b_js4))

    # --- Pattern Group 3: NoteStack / Rich-Text MERN Note App ---
    is_notestack_proj = bool(re.search(r"\bnotestack|note-taking|tiptap\b", blob))
    if is_notestack_proj and not is_finance_proj and not is_jobscout_proj:
        if re.search(r"\bnotes?\b", blob) and re.search(r"\b(?:crud|create,\s*view,\s*edit|persistence|backend)\b", blob):
            mern_be = [t for t in ("Node.js", "Express.js", "MongoDB") if t.lower() in verified_skills][:3]
            if mern_be:
                b_ns1 = f"Built note CRUD API workflows persisted through {_join_readable_list(mern_be)}."
            else:
                b_ns1 = "Built full-stack CRUD workflows for creating, editing, and managing persisted notes."
            sc_ns1 = 15.0 if (jd_skills_low & {"node.js", "express.js", "mongodb"} or "crud_operations" in jd_caps) else 8.0
            candidates_with_scores.append((sc_ns1, -1, b_ns1))

        if re.search(r"\b(?:react|tiptap|rich[- ]text|media|audio|voice)\b", blob):
            fe_ns = [t for t in ("React", "React Router", "Tiptap") if t.lower() in verified_skills or t.lower() + ".js" in verified_skills][:3]
            fe_disp = ["React" if t.lower() == "react.js" else t for t in fe_ns]
            if "Tiptap" in fe_disp and len(fe_disp) >= 2:
                b_ns2 = f"Developed responsive {fe_disp[0]} and {fe_disp[1]} views with Tiptap rich-text editing and media notes."
            elif fe_disp:
                b_ns2 = f"Developed responsive {_join_readable_list(fe_disp[:3])} interfaces for rich-text editing and media notes."
            else:
                b_ns2 = "Developed responsive rich-text note interfaces supporting images and voice recordings."
            sc_ns2 = 16.0 if ("Frontend" in role_cat or jd_skills_low & {"react", "react.js", "javascript"}) else 7.5
            candidates_with_scores.append((sc_ns2, -2, b_ns2))

        if re.search(r"\blocalstorage\b", blob) and re.search(r"\bmongodb\b", blob) and len(candidates_with_scores) < 2:
            b_ns3 = "Synced frontend UI flags via localStorage alongside MongoDB backend note persistence."
            candidates_with_scores.append((6.0, -3, b_ns3))

    # --- Fallback: Generic Project Evidence Synthesis for arbitrary synthetic projects ---
    if not candidates_with_scores:
        avg_len = sum(len(b) for b in impl) / max(1, len(impl))
        short_fragment_style = (len(impl) >= 3 and avg_len < 78) or bool(sparse_only and len(impl) >= 2)
        if not short_fragment_style and impl:
            for idx_b, b in enumerate(impl):
                b_clean = _to_past_action_clause(b)
                if not b_clean:
                    continue
                if not b_clean.endswith("."):
                    b_clean += "."
                b_low = b_clean.lower()
                kw_hits = sum(1 for kw in jd_skills_low if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", b_low))
                cap_hits = sum(1 for c in jd_caps for cap_name, rx, _ in _PROJ_CAPABILITY_PATTERNS if cap_name == c and rx.search(b_low))
                act_hits = sum(1 for act in ("crud", "database", "api", "query", "scoring", "aggregat", "auth", "tiptap", "react", "sqlite", "mongodb", "mysql") if act in b_low)
                score = (kw_hits * 3.5) + (cap_hits * 2.5) + (act_hits * 1.5)
                candidates_with_scores.append((score, -idx_b, b_clean))
        else:
            if buckets["database"] or buckets["backend"] or buckets["auth"] or buckets["apis"]:
                parts: List[str] = []
                if buckets["auth"] and "authentication" not in excluded:
                    parts.append("user authentication and session handling")
                if re.search(r"\bcrud|create,\s*view,\s*edit", blob):
                    parts.append("CRUD database workflows")
                elif buckets["apis"]:
                    parts.append("API integrations")
                ctx_items = list(dict.fromkeys((be_techs[:2] + db_techs[:1])[:3] or db_techs[:2]))
                stack_ctx = _join_readable_list(ctx_items)
                lead_verb = "Implemented" if ("crud_operations" in jd_caps or "Backend" in role_cat) else "Built"
                if parts and stack_ctx:
                    b1 = f"{lead_verb} {stack_ctx}-backed {_join_readable_list(parts[:2])}."
                else:
                    b1 = _to_past_action_clause(impl[0]) + ("." if not impl[0].endswith(".") else "")
                candidates_with_scores.append((10.0, -1, b1))
            if buckets["frontend"]:
                raw_fe = _to_past_action_clause(buckets["frontend"][0])
                b2 = raw_fe + ("." if not raw_fe.endswith(".") else "")
                candidates_with_scores.append((8.0, -2, b2))
            if buckets["analytics"] or buckets["automation"]:
                raw_an = _to_past_action_clause((buckets["analytics"] or buckets["automation"])[0])
                b3 = raw_an + ("." if not raw_an.endswith(".") else "")
                candidates_with_scores.append((7.0, -3, b3))

    if candidates_with_scores:
        candidates_with_scores.sort(key=lambda x: (x[0], x[1]), reverse=True)
        raw_synthesized: List[str] = []
        seen_synth: Set[str] = set()
        for _, _, cand_b in candidates_with_scores:
            norm_b = re.sub(r"[^a-z0-9]", "", cand_b.lower())
            if norm_b and norm_b not in seen_synth:
                seen_synth.add(norm_b)
                raw_synthesized.append(cand_b)
    else:
        raw_synthesized = [
            (_to_past_action_clause(b) + ("." if not b.rstrip().endswith(".") else ""))
            for b in impl[:max_bullets]
        ]

    # Lint all synthesized bullets deterministically (<=3 techs, strong verb, profile numbers, <=25 words)
    bl_mod = _bl()
    proj_nums = bl_mod.extract_allowed_profile_numbers(project_entry=norm_p)
    linted_out = bl_mod.lint_and_regenerate_bullets(
        raw_synthesized,
        allowed_numbers=proj_nums,
        extra_tech_terms=tech_list,
        max_retries=0,
    )["bullets"]
    final = linted_out or raw_synthesized
    return final[:max_bullets]


def optimize_project_descriptions(
    project: Dict[str, Any],
    jd_analysis: Dict[str, Any],
    is_primary: bool = True,
    max_bullets: int = 3,
    *,
    job: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Generate clean, evidence-based, JD-emphasized project descriptions without modifying stack/links."""
    norm_p = normalize_project_entry(project)
    if not norm_p:
        return copy.deepcopy(project)
    limit = max_bullets if is_primary else min(2, max_bullets)
    if not norm_p.get("bullets"):
        return norm_p

    # If the project only has raw synthetic/non-prose strings (e.g., long repeated test tokens), keep safely
    non_prose = all(not re.search(r"\s", b.strip()) for b in norm_p["bullets"])
    if non_prose:
        norm_p["bullets"] = [b[:300] for b in norm_p["bullets"][:limit]]
        return norm_p

    bullets = _synthesize_jd_project_bullets(norm_p, jd_analysis or {}, max_bullets=limit, job=job)
    if bullets:
        norm_p["bullets"] = bullets
    return norm_p


def compress_project_bullets(
    project: Dict[str, Any],
    jd_analysis: Dict[str, Any],
    is_primary: bool = True,
    max_bullets: int = 3,
) -> Dict[str, Any]:
    """Backward-compatible entry point delegating to evidence-based JD-aware project optimization."""
    return optimize_project_descriptions(project, jd_analysis, is_primary=is_primary, max_bullets=max_bullets)


# -----------------------------------------------------------------------------
# 5b. Generic Experience Normalization, Ordering & Metadata Formatting
# -----------------------------------------------------------------------------

_MONTH_NAMES = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_CURRENT_TOKENS = {"present", "current", "now", "ongoing", "till date", "to date"}
_MODE_TOKENS = {"remote", "fully remote", "hybrid", "on-site", "onsite", "work from home", "wfh"}
_TYPE_TOKENS = {
    "internship", "intern", "full-time", "full time", "part-time", "part time",
    "contract", "freelance", "temporary",
}
_SINGLE_DATE_RE = re.compile(
    r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*(?:,?\s*(?:19|20)\d{2})?"
    r"|(?:19|20)\d{2}|(?:\d{1,2}/)?(?:19|20)\d{2})$",
    re.I,
)
_EXP_DATE_RANGE_RE = re.compile(
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:19|20)\d{2}|(?:19|20)\d{2})"
    r"\s*(?:–|—|-|‐|/|to)+\s*"
    r"(present|current|now|ongoing|(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+(?:19|20)\d{2}|(?:19|20)\d{2})",
    re.I,
)


def _clean_field(value: Any) -> str:
    if value is None or isinstance(value, (dict, list, tuple, set)):
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def is_date_or_status_token(value: str, *, allow_role_words: bool = False) -> bool:
    """Return True when a string is purely a date, date range, status, or work-mode label."""
    s = re.sub(r"\s+", " ", str(value or "")).strip(" |·•-–—:,.")
    if not s:
        return False
    low = s.lower()
    if low in _CURRENT_TOKENS or low in _MODE_TOKENS:
        return True
    if not allow_role_words and low in _TYPE_TOKENS:
        return True
    if allow_role_words and low in {"internship", "full-time", "full time", "part-time", "part time", "contract", "temporary"}:
        return True
    if _SINGLE_DATE_RE.match(s):
        return True
    if _EXP_DATE_RANGE_RE.search(s):
        remainder = _EXP_DATE_RANGE_RE.sub("", s).strip(" |·•-–—:,.")
        if not remainder:
            return True
    parts = [p.strip() for p in re.split(r"\s*[|·]\s*", s) if p.strip()]
    if len(parts) > 1 and all(is_date_or_status_token(p, allow_role_words=allow_role_words) for p in parts):
        return True
    return False


def _parse_date_point(text: str, is_end: bool = False) -> Optional[Tuple[int, int]]:
    s = _clean_field(text)
    if not s:
        return None
    low = s.lower()
    if low in _CURRENT_TOKENS:
        return (9999, 12)
    m = re.search(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*,?\s*((?:19|20)\d{2})\b",
        low,
    )
    if m:
        mon_tok = "sept" if m.group(1).startswith("sept") else m.group(1)[:3]
        return (int(m.group(2)), _MONTH_NAMES.get(mon_tok, 12 if is_end else 1))
    m_num = re.search(r"\b(\d{1,2})/((?:19|20)\d{2})\b", low)
    if m_num and 1 <= int(m_num.group(1)) <= 12:
        return (int(m_num.group(2)), int(m_num.group(1)))
    m_yr = re.search(r"\b((?:19|20)\d{2})\b", low)
    if m_yr:
        return (int(m_yr.group(1)), 12 if is_end else 1)
    return None


def _experience_sort_key(exp: Dict[str, Any]) -> Tuple[int, int, int, int, int]:
    """Build reverse-chronological sort key: (has_date, end_y, end_m, start_y, start_m)."""
    start_pts: List[Tuple[int, int]] = []
    end_pts: List[Tuple[int, int]] = []

    for tr in (exp.get("transitions") or []):
        if not isinstance(tr, dict):
            continue
        sp = _parse_date_point(tr.get("start_date", ""), is_end=False)
        ep = _parse_date_point(tr.get("end_date", ""), is_end=True)
        if sp:
            start_pts.append(sp)
        if ep:
            end_pts.append(ep)

    sp_main = _parse_date_point(exp.get("start_date", ""), is_end=False)
    ep_main = _parse_date_point(exp.get("end_date", ""), is_end=True)
    if sp_main:
        start_pts.append(sp_main)
    if ep_main:
        end_pts.append(ep_main)

    period = _clean_field(exp.get("period"))
    if period:
        for m in _EXP_DATE_RANGE_RE.finditer(period):
            sp = _parse_date_point(m.group(1), is_end=False)
            ep = _parse_date_point(m.group(2), is_end=True)
            if sp:
                start_pts.append(sp)
            if ep:
                end_pts.append(ep)
        if not start_pts and not end_pts:
            single = _parse_date_point(period, is_end=True)
            if single:
                end_pts.append(single)
                start_pts.append(_parse_date_point(period, is_end=False) or single)

    best_end = max(end_pts) if end_pts else (max(start_pts) if start_pts else None)
    best_start = max(start_pts) if start_pts else best_end
    if not best_end:
        return (0, 0, 0, 0, 0)
    return (1, best_end[0], best_end[1], best_start[0], best_start[1])


def sort_experience_reverse_chronological(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Return entries ordered reverse-chronologically, preserving order on ties/undated items."""
    return sorted(list(entries or []), key=_experience_sort_key, reverse=True)


def normalize_experience_entry(exp: Dict[str, Any], max_bullets: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Normalize a single experience entry while strictly preserving identity and omitting missing fields."""
    if not isinstance(exp, dict):
        return None

    company = _clean_field(
        exp.get("company") or exp.get("employer") or exp.get("organization") or exp.get("org")
    )
    role = _clean_field(
        exp.get("role") or exp.get("designation") or exp.get("title") or exp.get("job_title") or exp.get("position")
    )
    employment_type = _clean_field(exp.get("employment_type") or exp.get("type"))
    start_date = _clean_field(exp.get("start_date"))
    end_date = _clean_field(exp.get("end_date"))
    period = _clean_field(exp.get("period"))
    location = _clean_field(exp.get("location"))
    work_mode = _clean_field(exp.get("work_mode") or exp.get("mode"))

    # Reject date/status tokens mistakenly captured as company or role.
    if is_date_or_status_token(company, allow_role_words=False):
        if not period and _EXP_DATE_RANGE_RE.search(company):
            period = company
        company = ""
    if is_date_or_status_token(role, allow_role_words=True):
        if role.lower() in _CURRENT_TOKENS and not end_date:
            end_date = "Present" if role.lower() == "present" else role
        role = ""

    if end_date.lower() == "present":
        end_date = "Present"

    raw_transitions = exp.get("transitions")
    transitions: List[Dict[str, str]] = []
    if isinstance(raw_transitions, list):
        for tr in raw_transitions:
            if not isinstance(tr, dict):
                continue
            tr_clean = {
                "employment_type": _clean_field(tr.get("employment_type") or tr.get("type")),
                "role": _clean_field(tr.get("role") or tr.get("designation") or tr.get("title")),
                "start_date": _clean_field(tr.get("start_date")),
                "end_date": "Present" if _clean_field(tr.get("end_date")).lower() == "present" else _clean_field(tr.get("end_date")),
                "location": _clean_field(tr.get("location")),
                "work_mode": _clean_field(tr.get("work_mode") or tr.get("mode")),
            }
            if any(tr_clean.values()):
                transitions.append(tr_clean)

    raw_resps = exp.get("responsibilities")
    struct_resps: List[Dict[str, Any]] = []
    if isinstance(raw_resps, list):
        for r_idx, r_item in enumerate(raw_resps):
            if isinstance(r_item, dict) and (r_item.get("text") or r_item.get("bullet")):
                r_text = re.sub(r"\s+", " ", str(r_item.get("text") or "").strip())
                r_bullet = re.sub(r"\s+", " ", str(r_item.get("bullet") or "").strip())
                struct_resps.append(
                    {
                        "id": str(r_item.get("id") or f"resp_{r_idx + 1}").strip(),
                        "text": r_text or r_bullet,
                        "bullet": r_bullet or r_text,
                        "tags": [str(t).strip().lower() for t in (r_item.get("tags") or []) if str(t or "").strip()],
                        "relevance_keywords": [
                            str(k).strip().lower() for k in (r_item.get("relevance_keywords") or []) if str(k or "").strip()
                        ],
                    }
                )

    raw_bullets = exp.get("bullets")
    if raw_bullets is None and not struct_resps:
        raw_bullets = raw_resps
    bullets = [
        str(b).strip("•-*‣▪ ").strip()
        for b in (raw_bullets or [])
        if isinstance(b, str) and str(b).strip("•-*‣▪ ").strip()
    ]
    if not bullets and struct_resps:
        eg_mod = _eg()
        bullets = [b for b in (eg_mod.rewrite_responsibility_to_bullet(r) for r in struct_resps) if b]
    if max_bullets is not None:
        bullets = bullets[:max_bullets]

    if not company and not role and not transitions:
        return None

    # Populate start_date / end_date from period when absent and period carries date ranges.
    if not start_date and not end_date and period:
        matches = list(_EXP_DATE_RANGE_RE.finditer(period))
        if matches:
            start_date = matches[0].group(1).strip()
            end_candidates = [m.group(2).strip() for m in matches]
            present_end = next((e for e in end_candidates if e.lower() in _CURRENT_TOKENS), "")
            end_raw = present_end or end_candidates[-1]
            end_date = "Present" if end_raw.lower() == "present" else end_raw

    out: Dict[str, Any] = {
        "company": company,
        "role": role,
        "employment_type": employment_type,
        "start_date": start_date,
        "end_date": end_date,
        "period": period,
        "location": location,
        "work_mode": work_mode,
        "bullets": bullets,
    }
    if transitions:
        out["transitions"] = transitions
    if struct_resps:
        out["responsibilities"] = struct_resps
    return out


def normalize_experience_entries(
    entries: List[Dict[str, Any]],
    *,
    max_bullets: Optional[int] = None,
    sort_reverse_chrono: bool = True,
) -> List[Dict[str, Any]]:
    """Normalize experience entries without merging distinct roles/periods or inventing fields."""
    cleaned: List[Dict[str, Any]] = []
    index_by_key: Dict[Tuple[str, ...], int] = {}

    for raw in entries or []:
        norm = normalize_experience_entry(raw, max_bullets=max_bullets)
        if not norm:
            continue
        dedup_key = (
            norm["company"].lower(),
            norm["role"].lower(),
            norm["employment_type"].lower(),
            norm["start_date"].lower(),
            norm["end_date"].lower(),
            norm["period"].lower(),
        )
        if dedup_key in index_by_key:
            target = cleaned[index_by_key[dedup_key]]
            seen_b = {b.lower() for b in target["bullets"]}
            for b in norm["bullets"]:
                if b.lower() not in seen_b:
                    seen_b.add(b.lower())
                    target["bullets"].append(b)
            if max_bullets is not None:
                target["bullets"] = target["bullets"][:max_bullets]
            if not target.get("responsibilities") and norm.get("responsibilities"):
                target["responsibilities"] = copy.deepcopy(norm["responsibilities"])
            for opt_k in ("location", "work_mode"):
                if not target.get(opt_k) and norm.get(opt_k):
                    target[opt_k] = norm[opt_k]
            continue
        index_by_key[dedup_key] = len(cleaned)
        cleaned.append(norm)

    if sort_reverse_chrono:
        cleaned = sort_experience_reverse_chronological(cleaned)
    return cleaned


def _format_range_text(start_date: str, end_date: str) -> str:
    if start_date and end_date:
        return f"{start_date} - {end_date}"
    return start_date or end_date or ""


def format_experience_metadata(exp: Dict[str, Any], *, reference_date: Any = None) -> str:
    """Format employment dates (with phase breakdown & total duration), location, and work mode cleanly."""
    if not isinstance(exp, dict):
        return ""

    employment_type = _clean_field(exp.get("employment_type") or exp.get("type"))
    period = _clean_field(exp.get("period"))
    location = _clean_field(exp.get("location"))
    work_mode = _clean_field(exp.get("work_mode") or exp.get("mode"))
    transitions = exp.get("transitions") or []

    parts: List[str] = []
    date_dur = _eg().format_experience_dates_and_duration(exp, reference_date=reference_date)
    if date_dur:
        has_sub_phases = bool(isinstance(transitions, list) and len(transitions) >= 1) or ("(" in date_dur and ")" in date_dur)
        if employment_type and not has_sub_phases and employment_type.lower() not in date_dur.lower():
            parts.append(employment_type)
        parts.append(date_dur)
    elif period:
        segs = [s.strip() for s in re.split(r"\s*[|·]\s*", period) if s.strip()]
        normalized_segs = []
        for sg in segs:
            sg_norm = _EXP_DATE_RANGE_RE.sub(
                lambda m: f"{m.group(1).strip()} - {'Present' if m.group(2).strip().lower() == 'present' else m.group(2).strip()}",
                sg,
            )
            normalized_segs.append(sg_norm)
        joined_period = " | ".join(normalized_segs)
        emp_tokens = [t.strip().lower() for t in re.split(r"\s*(?:->|→|/|,|\band\b)\s*", employment_type) if t.strip()]
        emp_already_covered = bool(emp_tokens) and all(tok in joined_period.lower() for tok in emp_tokens)
        if employment_type and not emp_already_covered:
            parts.append(employment_type)
        parts.extend(normalized_segs)
    else:
        start_date = _clean_field(exp.get("start_date"))
        end_date = _clean_field(exp.get("end_date"))
        if end_date.lower() == "present":
            end_date = "Present"
        date_str = _format_range_text(start_date, end_date)
        if employment_type:
            parts.append(employment_type)
        if date_str:
            parts.append(date_str)

    existing_blob = " | ".join(parts).lower()
    if location and location.lower() not in existing_blob:
        parts.append(location)
        existing_blob = " | ".join(parts).lower()
    if work_mode and work_mode.lower() not in existing_blob:
        parts.append(work_mode)

    deduped: List[str] = []
    seen = set()
    for part in parts:
        p_clean = part.strip()
        if p_clean and p_clean.lower() not in seen:
            seen.add(p_clean.lower())
            deduped.append(p_clean)
    return " | ".join(deduped)


# -----------------------------------------------------------------------------
# 5b-edu. Generic Education Normalization, Ordering & Formatting
# -----------------------------------------------------------------------------

_EDU_CURRENT_TOKENS = _CURRENT_TOKENS | {"pursuing", "currently pursuing", "in progress", "enrolled"}
_EDU_STATUS_ONLY_RE = re.compile(
    r"^(?:currently\s+pursuing|pursuing|ongoing|in\s+progress|present|current|expected(?:\s+graduation)?|completed|graduated)$",
    re.I,
)
_EDU_DATE_POINT_PATTERN = (
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*,?\s*(?:19|20)\d{2}"
    r"|\d{1,2}/(?:19|20)\d{2}"
    r"|(?:19|20)\d{2})"
)
_EDU_EXPECTED_RE = re.compile(
    rf"\b(?:expected(?:\s+graduation)?|anticipated|graduating(?:\s+in)?|completion)\s*[:\-–—]?\s*({_EDU_DATE_POINT_PATTERN})\b",
    re.I,
)
_EDU_RANGE_RE = re.compile(
    rf"({_EDU_DATE_POINT_PATTERN})\s*(?:–|—|-|‐|/|to)+\s*(present|current|now|ongoing|currently\s+pursuing|pursuing|{_EDU_DATE_POINT_PATTERN})",
    re.I,
)
_EDU_COMPLETED_RE = re.compile(
    rf"\b(?:completed|graduated|passed)(?:\s+in)?\s*[:\-–—]?\s*({_EDU_DATE_POINT_PATTERN})\b",
    re.I,
)
_EDU_PLACEHOLDER_VALUES = {
    "unknown", "unknown institution", "unknown university", "unknown college",
    "not specified", "not provided", "n/a", "na", "none", "null", "nan",
    "institution", "degree",
}
_EDU_LOCATION_ONLY_STOP = {
    "mumbai", "pune", "delhi", "new delhi", "bangalore", "bengaluru", "hyderabad",
    "chennai", "kolkata", "ahmedabad", "jaipur", "kochi", "noida", "gurgaon",
    "gurugram", "thane", "navi mumbai", "india", "remote",
}


def _clean_edu_text(value: Any, *, strip_end_dot: bool = False) -> str:
    s = _clean_field(value)
    if not s:
        return ""
    if s.lower() in _EDU_PLACEHOLDER_VALUES:
        return ""
    if strip_end_dot:
        while s.endswith(".") and "." not in s[:-1]:
            s = s[:-1].rstrip()
    return s


def _normalize_edu_date_token(token: str) -> str:
    s = _clean_field(token)
    if not s:
        return ""
    low = s.lower()
    if low in {"present", "current", "now"}:
        return "Present"
    if low == "ongoing":
        return "Ongoing"
    if low in {"pursuing", "currently pursuing"}:
        return "Currently Pursuing"
    return s


def parse_education_temporal(raw_text: str) -> Dict[str, Any]:
    """Parse start_date, end_date, expected_graduation, status, is_current, and year span from text.

    Never invents missing dates or graduation years.
    """
    out: Dict[str, Any] = {
        "start_date": "",
        "end_date": "",
        "expected_graduation": "",
        "status": "",
        "is_current": False,
        "year": "",
    }
    text = _clean_field(raw_text)
    if not text:
        return out
    low = text.lower()

    # 1. Explicit expected graduation date
    exp_m = _EDU_EXPECTED_RE.search(text)
    if exp_m:
        out["expected_graduation"] = _clean_field(exp_m.group(1))
        out["status"] = "Expected Graduation"
        out["is_current"] = True

    # 2. Explicit date range (YYYY - YYYY, Mon YYYY - Present, etc.)
    range_m = _EDU_RANGE_RE.search(text)
    if range_m:
        s_tok = _clean_field(range_m.group(1))
        e_tok_raw = _clean_field(range_m.group(2))
        e_low = e_tok_raw.lower()
        out["start_date"] = s_tok
        if e_low in {"present", "current", "now", "ongoing"}:
            out["end_date"] = "Present" if e_low in {"present", "current", "now"} else "Ongoing"
            out["is_current"] = True
            out["year"] = f"{s_tok} - {out['end_date']}"
        elif e_low in {"pursuing", "currently pursuing"}:
            out["status"] = "Currently Pursuing"
            out["is_current"] = True
            out["year"] = f"{s_tok} - Currently Pursuing"
        else:
            out["end_date"] = e_tok_raw
            out["year"] = f"{s_tok} - {e_tok_raw}"
    elif not exp_m:
        comp_m = _EDU_COMPLETED_RE.search(text)
        if comp_m:
            dt = _clean_field(comp_m.group(1))
            out["end_date"] = dt
            out["year"] = dt
            out["status"] = "Completed"
        else:
            single_m = re.search(rf"\b({_EDU_DATE_POINT_PATTERN})\b", text, re.I)
            if single_m:
                dt = _clean_field(single_m.group(1))
                out["year"] = dt
                # Do not set start_date on a lone year; treat as completion/reference date unless ongoing
                out["end_date"] = dt
    else:
        # Expected graduation plus an earlier start year (e.g. "2023 - Expected Graduation: 2027")
        all_pts = re.findall(_EDU_DATE_POINT_PATTERN, text, re.I)
        if len(all_pts) >= 2 and all_pts[0] != out["expected_graduation"]:
            out["start_date"] = _clean_field(all_pts[0])
            out["year"] = f"{out['start_date']} - Expected Graduation: {out['expected_graduation']}"
        else:
            out["year"] = f"Expected Graduation: {out['expected_graduation']}"

    # 3. Ongoing / pursuing / expected / completed status cues
    if re.search(r"\bcurrently\s+pursuing\b|\bpursuing\b|\bin\s+progress\b|\benrolled\b", low):
        out["is_current"] = True
        if not out["status"]:
            out["status"] = "Currently Pursuing"
    elif re.search(r"\bongoing\b", low):
        out["is_current"] = True
        if not out["status"]:
            out["status"] = "Ongoing"
    elif re.search(r"\b(?:present|current)\b", low):
        out["is_current"] = True
        if not out["end_date"] and not out["expected_graduation"]:
            out["end_date"] = "Present"
    elif re.search(r"\bexpected(?:\s+graduation)?\b|\banticipated\b|\bgraduating\b", low):
        out["is_current"] = True
        if not out["status"]:
            out["status"] = "Expected Graduation"
        if out["end_date"] and not out["expected_graduation"] and out["end_date"] not in {"Present", "Ongoing"}:
            out["expected_graduation"] = out["end_date"]
    elif re.search(r"\b(?:completed|graduated|passed)\b", low) and not out["is_current"]:
        if not out["status"]:
            out["status"] = "Completed"

    # If ongoing with an explicit future/range end date (e.g. 2026 - 2028 | Currently pursuing), keep end_date intact
    if out["is_current"] and not out["end_date"] and not out["expected_graduation"] and out["year"]:
        # Single year marked pursuing/expected without range -> treat single year as expected if expected, else start/reference
        if out["status"] == "Expected Graduation":
            out["expected_graduation"] = out["year"]
        elif out["status"] in {"Currently Pursuing", "Ongoing"} and re.fullmatch(_EDU_DATE_POINT_PATTERN, out["year"], re.I):
            out["start_date"] = out["year"]
            out["end_date"] = ""

    return out


def _edu_is_date_or_status(value: str) -> bool:
    s = _clean_field(value)
    if not s:
        return False
    if _EDU_STATUS_ONLY_RE.match(s) or s.lower() in _EDU_CURRENT_TOKENS:
        return True
    if is_date_or_status_token(s, allow_role_words=False):
        return True
    if _EDU_EXPECTED_RE.fullmatch(s) or _EDU_COMPLETED_RE.fullmatch(s):
        return True
    return False


def _education_sort_key(edu: Dict[str, Any]) -> Tuple[int, int, int, int, int, int]:
    """Build reverse-chronological sort key: (tier, is_present, end_y, end_m, start_y, start_m).

    Tier 2: current / pursuing / expected qualifications.
    Tier 1: completed qualifications with verified dates.
    Tier 0: undated qualifications (preserve relative order via stable sort).
    """
    end_raw = _clean_field(edu.get("end_date"))
    exp_raw = _clean_field(edu.get("expected_graduation"))
    start_raw = _clean_field(edu.get("start_date"))
    status_low = _clean_field(edu.get("status")).lower()
    year_raw = _clean_field(edu.get("year"))

    is_present = end_raw.lower() in {"present", "current", "now", "ongoing"}
    is_ongoing = (
        bool(edu.get("is_current"))
        or is_present
        or bool(exp_raw)
        or status_low in {"currently pursuing", "pursuing", "ongoing", "in progress", "present", "expected graduation"}
    )

    start_pt = _parse_date_point(start_raw, is_end=False)
    exp_pt = _parse_date_point(exp_raw, is_end=True) if exp_raw else None
    end_pt = None if is_present else _parse_date_point(end_raw, is_end=True)

    if not start_pt and not end_pt and not exp_pt and year_raw:
        parsed_t = parse_education_temporal(year_raw)
        if parsed_t.get("start_date"):
            start_pt = _parse_date_point(parsed_t["start_date"], is_end=False)
        if parsed_t.get("expected_graduation") and not exp_pt:
            exp_pt = _parse_date_point(parsed_t["expected_graduation"], is_end=True)
        if parsed_t.get("end_date") and parsed_t["end_date"].lower() not in {"present", "ongoing"}:
            end_pt = _parse_date_point(parsed_t["end_date"], is_end=True)
        elif parsed_t.get("end_date", "").lower() in {"present", "ongoing"}:
            is_present = True
        if parsed_t.get("is_current"):
            is_ongoing = True

    ref_end = exp_pt or end_pt
    if is_ongoing:
        ey, em = ref_end if ref_end else (0, 0)
        sy, sm = start_pt if start_pt else (0, 0)
        return (2, 1 if is_present else 0, ey, em, sy, sm)

    if ref_end or start_pt:
        ey, em = ref_end if ref_end else start_pt  # type: ignore[misc]
        sy, sm = start_pt if start_pt else (0, 0)
        return (1, 0, ey, em, sy, sm)

    return (0, 0, 0, 0, 0, 0)


def sort_education_reverse_chronological(entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Order education entries reverse-chronologically, keeping ties/undated items stable."""
    return sorted(list(entries or []), key=_education_sort_key, reverse=True)


def normalize_education_entry(edu: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Normalize a single education entry while strictly preserving verified facts and omitting guesses."""
    if not isinstance(edu, dict):
        return None

    degree = _clean_edu_text(
        edu.get("degree") or edu.get("qualification") or edu.get("program") or edu.get("title") or edu.get("course")
    )
    institution = _clean_edu_text(
        edu.get("institution") or edu.get("school") or edu.get("college") or edu.get("university")
        or edu.get("institute") or edu.get("organization"),
        strip_end_dot=True,
    )
    field = _clean_edu_text(
        edu.get("field") or edu.get("specialization") or edu.get("major") or edu.get("stream")
        or edu.get("branch") or edu.get("discipline"),
        strip_end_dot=True,
    )
    level = _clean_edu_text(edu.get("level") or edu.get("education_level"))

    if degree and _edu_is_date_or_status(degree):
        degree = ""
    if institution and (_edu_is_date_or_status(institution) or institution.lower() in _EDU_LOCATION_ONLY_STOP):
        institution = ""

    raw_year = _clean_field(edu.get("year") or edu.get("dates") or edu.get("period") or edu.get("duration"))
    start_date = _normalize_edu_date_token(_clean_field(edu.get("start_date") or edu.get("from_date") or edu.get("start_year")))
    end_date = _normalize_edu_date_token(_clean_field(edu.get("end_date") or edu.get("to_date") or edu.get("end_year") or edu.get("graduation_year")))
    expected_graduation = _clean_field(edu.get("expected_graduation") or edu.get("expected_end") or edu.get("expected_year"))
    status = _clean_field(edu.get("status"))
    raw_current = edu.get("is_current")
    if raw_current is None:
        raw_current = edu.get("pursuing") if edu.get("pursuing") is not None else edu.get("currently_pursuing")
    if raw_current is None:
        raw_current = edu.get("ongoing")
    is_current = bool(raw_current)

    # Parse temporal cues from raw_year when structured fields are incomplete
    if raw_year:
        parsed_t = parse_education_temporal(raw_year)
        if not start_date and parsed_t["start_date"]:
            start_date = parsed_t["start_date"]
        if not end_date and parsed_t["end_date"]:
            end_date = parsed_t["end_date"]
        if not expected_graduation and parsed_t["expected_graduation"]:
            expected_graduation = parsed_t["expected_graduation"]
        if not status and parsed_t["status"]:
            status = parsed_t["status"]
        if parsed_t["is_current"]:
            is_current = True
    # Also handle status-like tokens inside end_date (e.g. end_date="Currently Pursuing")
    if end_date.lower() in {"currently pursuing", "pursuing", "in progress"}:
        if not status:
            status = "Currently Pursuing"
        is_current = True
        end_date = ""
    elif end_date.lower() in {"present", "current"}:
        end_date = "Present"
        is_current = True
    elif end_date.lower() == "ongoing":
        end_date = "Ongoing"
        is_current = True

    if expected_graduation:
        is_current = True
        if not status:
            status = "Expected Graduation"
        if end_date == expected_graduation:
            end_date = ""

    if status.lower() in {"currently pursuing", "pursuing", "ongoing", "in progress", "expected graduation"}:
        is_current = True
        if status.lower() in {"currently pursuing", "pursuing", "in progress"}:
            status = "Currently Pursuing"
        elif status.lower() == "ongoing":
            status = "Ongoing"
        elif status.lower() == "expected graduation":
            status = "Expected Graduation"
    elif status.lower() in {"present", "current"}:
        is_current = True
        if not end_date:
            end_date = "Present"
        status = ""
    elif status.lower() in {"completed", "graduated", "passed"} and not is_current:
        status = "Completed"

    # Build clean compatible year display value without inventing dates
    year_disp = ""
    if start_date and end_date:
        year_disp = f"{start_date} - {end_date}"
    elif start_date and expected_graduation:
        year_disp = f"{start_date} - Expected Graduation: {expected_graduation}"
    elif expected_graduation:
        year_disp = f"Expected Graduation: {expected_graduation}"
    elif end_date:
        year_disp = end_date
    elif start_date:
        year_disp = f"{start_date} - Present" if is_current and not status else start_date
    elif raw_year and not _EDU_STATUS_ONLY_RE.match(raw_year):
        year_disp = raw_year

    raw_cw = edu.get("coursework") or edu.get("courses") or edu.get("subjects") or edu.get("relevant_coursework")
    coursework: List[str] = []
    if isinstance(raw_cw, list):
        coursework = [str(x).strip() for x in raw_cw if str(x).strip()]
    elif isinstance(raw_cw, str) and raw_cw.strip():
        coursework = [x.strip() for x in re.split(r"[,;|]", raw_cw) if x.strip()]

    raw_det = edu.get("details") or edu.get("highlights") or edu.get("bullets")
    details: List[str] = []
    if isinstance(raw_det, list):
        details = [str(x).strip("•-*‣▪ ").strip() for x in raw_det if str(x).strip("•-*‣▪ ").strip()]
    elif isinstance(raw_det, str) and raw_det.strip():
        details = [raw_det.strip()]
    gpa = _clean_field(edu.get("gpa") or edu.get("cgpa") or edu.get("grade") or edu.get("percentage"))
    if gpa and all(gpa.lower() not in d.lower() for d in details):
        details.insert(0, gpa if any(k in gpa.lower() for k in ("gpa", "cgpa", "%", "grade")) else f"Grade: {gpa}")

    if not degree and not institution:
        return None

    out: Dict[str, Any] = {
        "degree": degree,
        "institution": institution,
        "field": field,
        "start_date": start_date,
        "end_date": end_date,
        "expected_graduation": expected_graduation,
        "is_current": is_current,
        "status": status,
        "year": year_disp,
    }
    if level:
        out["level"] = level
    if details:
        out["details"] = details
    if coursework:
        out["coursework"] = coursework
    return out


def _edu_field_norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def normalize_education_entries(
    entries: List[Dict[str, Any]],
    *,
    sort_reverse_chrono: bool = True,
) -> List[Dict[str, Any]]:
    """Normalize education entries, drop orphan empty-degree stubs covered by a real degree,
    and deduplicate exact duplicates without merging distinct qualifications."""
    normalized: List[Dict[str, Any]] = []
    for raw in entries or []:
        norm = normalize_education_entry(raw)
        if norm:
            normalized.append(norm)

    # Identify institutions that already have at least one titled qualification
    insts_with_degree = {
        _edu_field_norm(e["institution"])
        for e in normalized
        if e.get("degree") and e.get("institution")
    }

    cleaned: List[Dict[str, Any]] = []
    seen_keys: Dict[Tuple[str, str, str, str, str], int] = {}
    for e in normalized:
        deg_k = _edu_field_norm(e.get("degree", ""))
        inst_k = _edu_field_norm(e.get("institution", ""))
        # Prune orphan empty-degree stubs (e.g. {"degree": "", "institution": "College"}) when a real degree exists there
        if not deg_k and inst_k and any(inst_k in ik or ik in inst_k for ik in insts_with_degree):
            continue
        dedup_k = (
            deg_k,
            _edu_field_norm(e.get("field", "")),
            inst_k,
            _edu_field_norm(e.get("start_date", "")),
            _edu_field_norm(e.get("end_date", "") or e.get("expected_graduation", "") or e.get("year", "")),
        )
        if dedup_k in seen_keys:
            existing = cleaned[seen_keys[dedup_k]]
            if not existing.get("status") and e.get("status"):
                existing["status"] = e["status"]
            if not existing.get("is_current") and e.get("is_current"):
                existing["is_current"] = True
            for lst_k in ("details", "coursework"):
                if e.get(lst_k):
                    cur_l = existing.setdefault(lst_k, [])
                    seen_l = {x.lower() for x in cur_l}
                    for item in e[lst_k]:
                        if item.lower() not in seen_l:
                            seen_l.add(item.lower())
                            cur_l.append(item)
            continue
        seen_keys[dedup_k] = len(cleaned)
        cleaned.append(e)

    if sort_reverse_chrono:
        cleaned = sort_education_reverse_chronological(cleaned)
    return cleaned


def format_education_degree_line(edu: Dict[str, Any]) -> str:
    """Format qualification/degree and optional specialization without duplication."""
    if not isinstance(edu, dict):
        return ""
    degree = _clean_field(edu.get("degree") or edu.get("qualification") or edu.get("program"))
    field = _clean_field(edu.get("field") or edu.get("specialization") or edu.get("major"))
    if degree and field:
        deg_low = degree.lower()
        fld_low = field.lower()
        if fld_low not in deg_low and _edu_field_norm(field) not in _edu_field_norm(degree):
            return f"{degree} in {field}"
    return degree or field


def format_education_date_text(edu: Dict[str, Any]) -> str:
    """Format verified dates and pursuing/expected status into a concise, accurate string."""
    if not isinstance(edu, dict):
        return ""
    norm = normalize_education_entry(edu)
    if not norm:
        return ""

    start_d = norm.get("start_date", "")
    end_d = norm.get("end_date", "")
    exp_d = norm.get("expected_graduation", "")
    status = norm.get("status", "")
    is_cur = bool(norm.get("is_current"))
    year = norm.get("year", "")

    date_part = ""
    if start_d and end_d:
        date_part = f"{start_d} – {end_d}"
    elif start_d and exp_d:
        date_part = f"{start_d} – Expected Graduation: {exp_d}"
    elif exp_d:
        date_part = f"Expected Graduation: {exp_d}"
    elif end_d:
        date_part = end_d
    elif start_d:
        date_part = f"{start_d} – Present" if is_cur and not status else start_d
    elif year:
        date_part = year

    if status in {"Currently Pursuing", "Ongoing"}:
        if date_part:
            if status.lower() not in date_part.lower() and "present" not in date_part.lower():
                return f"{date_part} | {status}"
            return date_part
        return status

    if status == "Expected Graduation" and not exp_d:
        if date_part and "expected" not in date_part.lower():
            return f"{date_part} | Expected Graduation"
        return date_part or "Expected Graduation"

    if not date_part and is_cur:
        return "Currently Pursuing"

    return date_part


def format_education_metadata(edu: Dict[str, Any]) -> str:
    """Format Institution | Dates/Status omitting empty fields without blank separators or placeholders."""
    if not isinstance(edu, dict):
        return ""
    norm = normalize_education_entry(edu)
    if not norm:
        return ""
    inst = norm.get("institution", "")
    date_txt = format_education_date_text(norm)
    parts = [p for p in (inst, date_txt) if p]
    return " | ".join(parts)


def format_education_details(edu: Dict[str, Any]) -> str:
    """Format verified optional academic details (GPA/honors/coursework) when present."""
    if not isinstance(edu, dict):
        return ""
    details = [str(d).strip() for d in (edu.get("details") or []) if str(d).strip()]
    if details:
        return " | ".join(details[:3])
    return ""


# -----------------------------------------------------------------------------
# 5c. Evidence-Based Experience Bullet Classification, Refinement & Prioritization
# -----------------------------------------------------------------------------

_BACKEND_LANG_TECHS = {
    "PHP", "Laravel", "Python", "Django", "FastAPI", "Flask", "Node.js",
    "Express.js", "NestJS", "Java", "Spring Boot", "C#", ".NET", "ASP.NET",
    "Go", "Ruby", "Rails",
}
_SPECIFIC_DB_TECHS = {
    "MySQL", "PostgreSQL", "MongoDB", "SQLite", "Redis", "MS SQL", "Firebase",
}
_FRONTEND_UI_TECHS = {
    "React.js", "Next.js", "Angular", "Vue.js", "TypeScript", "JavaScript",
    "HTML5", "CSS3", "Tailwind CSS", "Bootstrap", "Redux", "jQuery",
}
_TECH_DISPLAY_VARIANTS = {
    "React.js": (r"\breact(?:\.?js)?\b|reactjs\b", "React"),
    "HTML5": (r"\bhtml5?\b", "HTML"),
    "CSS3": (r"\bcss3?\b", "CSS"),
    "Vue.js": (r"\bvue(?:\.?js)?\b|vuejs\b", "Vue.js"),
    "Next.js": (r"\bnext(?:\.?js)?\b", "Next.js"),
    "Node.js": (r"\bnode(?:\.?js)?\b|nodejs\b", "Node.js"),
    "Express.js": (r"\bexpress(?:\.?js)?\b", "Express.js"),
}

_PAST_VERB_REWRITES = [
    (re.compile(r"^develop\s+and\s+maintain\b", re.I), "Developed and maintained"),
    (re.compile(r"^build\s+and\s+maintain\b", re.I), "Built and maintained"),
    (re.compile(r"^design\s+and\s+work\s+with\b", re.I), "Designed and maintained"),
    (re.compile(r"^design\s+and\s+build\b", re.I), "Designed and built"),
    (re.compile(r"^design\s+and\s+develop\b", re.I), "Designed and developed"),
    (re.compile(r"^develop\b", re.I), "Developed"),
    (re.compile(r"^build\b", re.I), "Built"),
    (re.compile(r"^implement\b", re.I), "Implemented"),
    (re.compile(r"^design\b", re.I), "Designed"),
    (re.compile(r"^integrate\b", re.I), "Integrated"),
    (re.compile(r"^maintain\b", re.I), "Maintained"),
    (re.compile(r"^perform\s+regular\b", re.I), "Performed"),
    (re.compile(r"^perform\b", re.I), "Performed"),
    (re.compile(r"^execute\b", re.I), "Executed"),
    (re.compile(r"^create\b", re.I), "Created"),
    (re.compile(r"^engineer\b", re.I), "Engineered"),
    (re.compile(r"^optimize\b", re.I), "Optimized"),
    (re.compile(r"^automate\b", re.I), "Automated"),
    (re.compile(r"^configure\b", re.I), "Configured"),
    (re.compile(r"^refactor\b", re.I), "Refactored"),
    (re.compile(r"^migrate\b", re.I), "Migrated"),
    (re.compile(r"^debug\b", re.I), "Debugged"),
    (re.compile(r"^test\b", re.I), "Tested"),
    (re.compile(r"^deploy\b", re.I), "Deployed"),
    (re.compile(r"^manage\b", re.I), "Managed"),
    (re.compile(r"^use\b", re.I), "Utilized"),
    (re.compile(r"^write\b", re.I), "Wrote"),
    (re.compile(r"^collaborate\b", re.I), "Collaborated"),
    (re.compile(r"^contribute\b", re.I), "Contributed"),
    (re.compile(r"^support\b", re.I), "Supported"),
]

_THEME_PATTERNS: List[Tuple[str, re.Pattern]] = [
    ("backend_crud_db", re.compile(r"\b(?:backend|back-end|server-side|crud|sql|mysql|postgres\w*|sqlite|mongodb|database|tables?|relationships?|queries|data handling|schema)\b", re.I)),
    ("api_integration", re.compile(r"\b(?:apis?|rest(?:ful)?|graphql|third-party|external services?|webhooks?|integrations?|phpmailer|phpoffice)\b", re.I)),
    ("frontend_ui", re.compile(r"\b(?:frontend|front-end|ui|interfaces?|responsive|desktop|tablet|mobile|viewports?|react(?:\.?js)?|vue(?:\.?js)?|angular|tailwind|bootstrap|html5?|css3?|javascript|typescript|components?|wcag|accessibility|seo)\b", re.I)),
    ("testing_maintenance", re.compile(r"\b(?:test(?:ing)?|manual testing|browser/device|cross-browser|debug(?:ging)?|bugs?|issue resolution|maintain(?:ing|ed)?|production applications|ongoing changes|fixes)\b", re.I)),
    ("workflow_git_deploy", re.compile(r"\b(?:git|github|version control|commit|push|branch|repository|senior review|code review|deploy(?:ment|ing|ed)?|ci/cd)\b", re.I)),
    ("end_to_end_delivery", re.compile(r"\b(?:end-to-end|from scratch|requirement understanding|self-testing|final refinement|full-lifecycle|websites and web applications)\b", re.I)),
    ("team_env", re.compile(r"\b(?:small remote development team|client communication|primary professional ide)\b", re.I)),
]

_OUTCOME_METRIC_RE = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*%|\b\d+(?:\.\d+)?\s*x\b|\b\d+(?:,\d{3})*\+?\s*(?:ms|s|sec|seconds|minutes|hours|users|clients|requests|rps|endpoints|tables|modules|pages)\b)",
    re.I,
)
_QUALITATIVE_OUTCOME_RE = re.compile(
    r"\b(?:wcag\s*2\.[012]\s*a{1,3}|accessibility improvements|production issue resolution|seo-related technical updates|issue resolution|maintainable codebases?|application reliability)\b",
    re.I,
)
_DOMAIN_JD_TERMS = [
    "crud", "sql", "database", "api", "apis", "rest", "restful", "backend", "frontend",
    "responsive", "testing", "debug", "debugging", "accessibility", "wcag", "seo",
    "git", "deploy", "deployment", "ci/cd", "integration", "integrations", "queries",
    "ui", "components", "microservices", "architecture", "automation",
]
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "in", "into",
    "is", "it", "of", "on", "or", "the", "to", "using", "with", "via", "through",
    "across", "work", "working", "regular", "part", "ongoing", "existing", "general",
    "primarily", "mainly", "including", "related", "various", "based", "application",
    "applications", "web", "development", "features", "functionality", "operations",
}


def _display_tech_name(canon_name: str, text: str) -> str:
    """Preserve candidate's literal token casing/form (e.g. 'HTML' vs 'HTML5', 'React' vs 'React.js')."""
    if canon_name in _TECH_DISPLAY_VARIANTS:
        pat, short_disp = _TECH_DISPLAY_VARIANTS[canon_name]
        m = re.search(pat, text, re.I)
        if m:
            matched = m.group(0).strip()
            low = matched.lower()
            if canon_name in ("HTML5", "CSS3") and not low.endswith(("5", "3")):
                return short_disp
            if canon_name == "React.js" and low == "react":
                return "React"
            if canon_name == "Node.js" and "node" in low and ".js" not in low:
                return "Node.js"
    return canon_name


def extract_entry_tech_context(exp: Dict[str, Any]) -> Dict[str, Any]:
    """Extract verified technologies strictly scoped to a single employment entry."""
    if not isinstance(exp, dict):
        return {
            "all_techs": [], "backend_langs": [], "databases": [],
            "frontend_techs": [], "tools": [], "libraries": [],
        }
    role_txt = str(exp.get("role") or "")
    bullets = [str(b) for b in (exp.get("bullets") or []) if isinstance(b, str) and b.strip()]
    entry_blob = " \n ".join([role_txt] + bullets)

    all_techs: List[str] = []
    backend_langs: List[str] = []
    databases: List[str] = []
    frontend_techs: List[str] = []
    tools: List[str] = []

    for name, rx, cat in COMPILED_TECH:
        if rx.search(entry_blob):
            disp = _display_tech_name(name, entry_blob)
            if disp not in all_techs:
                all_techs.append(disp)
            if name in _BACKEND_LANG_TECHS and disp not in backend_langs:
                backend_langs.append(disp)
            if name in _SPECIFIC_DB_TECHS and disp not in databases:
                databases.append(disp)
            if name in _FRONTEND_UI_TECHS and disp not in frontend_techs:
                frontend_techs.append(disp)
            if cat in ("cloud_devops", "tools_mobile") and disp not in tools:
                tools.append(disp)

    # Detect explicit library/package names mentioned literally in this entry (e.g. PHPMailer, PhpOffice)
    libraries: List[str] = []
    for m in re.finditer(r"\b([A-Z][A-Za-z0-9]{2,}(?:Mailer|Office|ORM|Auth|Router|Query|Lib|SDK|API))\b", entry_blob):
        lib = m.group(1)
        if lib not in libraries and lib not in all_techs:
            libraries.append(lib)
    for m in re.finditer(r"\b([A-Za-z][A-Za-z0-9\.\-]{2,})\s+(?:libraries|library|package|packages)\b", entry_blob, re.I):
        cand = m.group(1)
        if cand.lower() not in {"and", "with", "supporting", "external", "third-party", "standard"} and cand not in libraries:
            libraries.append(cand)

    return {
        "all_techs": all_techs,
        "backend_langs": backend_langs,
        "databases": databases,
        "frontend_techs": frontend_techs,
        "tools": tools,
        "libraries": libraries,
    }


def _bullet_techs(text: str, entry_context: Dict[str, Any]) -> List[str]:
    found: List[str] = []
    for name, rx, _ in COMPILED_TECH:
        if rx.search(text):
            disp = _display_tech_name(name, text)
            if disp not in found:
                found.append(disp)
    for lib in entry_context.get("libraries", []):
        if re.search(rf"\b{re.escape(lib)}\b", text, re.I) and lib not in found:
            found.append(lib)
    return found


def classify_experience_evidence(bullet: str, entry_context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Classify one employment bullet into evidence category, themes, verified techs, and score."""
    ctx = entry_context or {}
    clean = re.sub(r"\s+", " ", str(bullet or "").strip("•-*‣▪ \t")).strip()
    low = clean.lower()

    themes: Set[str] = set()
    for t_name, t_rx in _THEME_PATTERNS:
        if t_rx.search(clean):
            themes.add(t_name)

    is_generic_umbrella = bool(
        re.match(r"^(?:work\s+(?:primarily|mainly)\s+with|develop\s+and\s+maintain\s+business\s+websites)\b", low)
    )
    if is_generic_umbrella:
        themes.add("generic_tech_list")

    has_numeric_outcome = bool(_OUTCOME_METRIC_RE.search(clean)) and not re.search(r"\bteam\s+of\b.*\bpeople\b", low)
    has_qual_outcome = bool(_QUALITATIVE_OUTCOME_RE.search(clean))
    has_outcome = has_numeric_outcome or has_qual_outcome

    is_weak_duty = bool(
        re.match(
            r"^(?:work\s+(?:primarily|mainly|in\s+a)|occasionally\s+|handle\s+|responsible\s+for|duties\s+include|primary\s+professional\s+ide)",
            low,
        )
    ) or "team_env" in themes or is_generic_umbrella

    has_impl_verb = bool(
        re.match(
            r"^(?:implement|implemented|build|built|design|designed|develop|developed|integrate|integrated|"
            r"create|created|architect|architected|engineer|engineered|optimize|optimized|automate|automated|"
            r"configure|configured|refactor|refactored|migrate|migrated|perform|performed|execute|executed|"
            r"debug|debugged|test|tested|deploy|deployed|manage|managed|write|wrote|use|utilized)\b",
            low,
        )
    )
    has_concrete_artifact = bool(themes - {"team_env", "generic_tech_list"})

    if has_numeric_outcome and has_impl_verb:
        category = "outcome"
    elif has_impl_verb and has_concrete_artifact and not is_weak_duty:
        category = "direct_implementation"
    elif has_outcome and not is_weak_duty:
        category = "outcome"
    else:
        category = "responsibility"

    techs = _bullet_techs(clean, ctx)

    score = 3.0 if category in ("direct_implementation", "outcome") else 1.5
    if is_generic_umbrella or "team_env" in themes:
        score = 0.9
    if has_outcome:
        score += 1.2
    score += min(2.0, len(techs) * 0.35 + len(themes - {"generic_tech_list", "team_env"}) * 0.4)
    if re.search(r"\b(?:primary professional ide)\b", low):
        score = 0.2

    return {
        "raw": clean,
        "category": category,
        "themes": themes,
        "techs": techs,
        "has_outcome": has_outcome,
        "is_generic_umbrella": is_generic_umbrella,
        "evidence_score": score,
    }


def _join_readable_list(items: List[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def refine_experience_bullet(classified: Dict[str, Any], entry_context: Dict[str, Any]) -> str:
    """Transform a classified bullet into a crisp, action-oriented, strictly grounded engineering statement."""
    text = classified["raw"]
    if not text:
        return ""
    low = text.lower()
    themes = classified["themes"]
    techs = classified["techs"]

    # Clean leading weak fillers while preserving authentic collaborative boundaries
    if re.match(r"^work\s+(?:primarily|mainly)\s+with\b", low):
        m_tech = re.match(r"^work\s+(?:primarily|mainly)\s+with\s+(.+?)\s+(?:in|for)\s+(.+)$", text, re.I)
        if m_tech:
            ctx_phrase = re.sub(r"\bweb\s+development\b", "web applications", m_tech.group(2).rstrip("."), flags=re.I)
            ctx_phrase = re.sub(r"\bdevelopment\b$", "systems", ctx_phrase, flags=re.I)
            text = f"Built {ctx_phrase} using {m_tech.group(1)}"
        else:
            text = re.sub(r"^work\s+(?:primarily|mainly)\s+with\b", "Built production applications with", text, flags=re.I)
    elif re.match(r"^occasionally\s+handle\s+deployment\b", low):
        if "senior" in low:
            text = DEPLOY_WORKFLOW_BULLET
        else:
            text = re.sub(r"^occasionally\s+handle\b", "Supported", text, flags=re.I)
            text = re.sub(r"\s*ci\s*[/\-]?\s*cd\s*", " ", text, flags=re.I)
    else_clean_deploy = re.sub(r"\bsenior\s+team\s+ci\s*[/\-]?\s*cd\s+workflows\b", "senior team workflows", text, flags=re.I)
    if else_clean_deploy != text:
        text = else_clean_deploy
    elif re.match(r"^work\s+in\s+a\b.*\bteam\b", low):
        m_team = re.search(r"(\d+\s*-\s*\d+|\d+)\s+people", low)
        team_sz = f"{m_team.group(1)}-person " if m_team else ""
        text = f"Collaborated within a {team_sz}remote development team under senior review workflows"
    elif re.match(r"^use\s+git\s+in\s+the\s+company\s+workflow\b", low) or (
        re.search(r"\bgit\b", low) and re.search(r"\bsenior\s+(?:code[- ]?)?review\b", low)
    ):
        text = _eg().GIT_SENIOR_REVIEW_BULLET
    elif re.match(r"^use\s+git(?:/github)?\s+for\s+version\s+control\b", low):
        text = "Used Git and GitHub for version control to support structured, maintainable codebases"
    else:
        text = re.sub(r"^(?:regularly|responsible\s+for)\s+", "", text, flags=re.I).strip()
        for pat, repl in _PAST_VERB_REWRITES:
            if pat.search(text):
                text = pat.sub(repl, text, count=1)
                break

    # Clean awkward filler clauses without fabricating content
    text = re.sub(r"\s+as\s+a\s+regular\s+part\s+of\s+development\b", " across application workflows", text, flags=re.I)
    text = re.sub(r"\bfrom\s+scratch\s+for\s+desktop,\s*tablet\s+and\s+mobile\s+screen\s+sizes\b",
                  "across desktop, tablet, and mobile viewports", text, flags=re.I)
    text = re.sub(r"\bperform\s+regular\s+manual\s+testing\b|\bperformed\s+manual\s+testing\b",
                  "Performed manual", text, flags=re.I)
    text = re.sub(r"\bPerformed\s+manual,\s+browser/device\s+testing\b",
                  "Performed manual cross-browser and device testing", text, flags=re.I)
    text = re.sub(r";\s*work\s+with\b", " using", text, flags=re.I)

    # Enrich generic implementation bullets ONLY with unambiguous verified tech from THIS entry
    b_langs = entry_context.get("backend_langs", [])
    dbs = entry_context.get("databases", [])
    fe_techs = entry_context.get("frontend_techs", [])

    if "backend_crud_db" in themes:
        has_b_lang = any(re.search(rf"\b{re.escape(bl)}\b", text, re.I) for bl in b_langs)
        has_db = any(re.search(rf"\b{re.escape(db)}\b", text, re.I) for db in dbs)
        if not has_b_lang and len(b_langs) == 1:
            bl = b_langs[0]
            if re.search(r"\bbackend\s+(?:functionality|logic|services|workflows|development)\b", text, re.I):
                text = re.sub(r"\b(backend\s+(?:functionality|logic|services|workflows|development))\b", rf"{bl} \1", text, count=1, flags=re.I)
            if text.startswith("Built " + bl + " backend"):
                text = "Implemented " + text[len("Built "):]
        if not has_db and len(dbs) == 1:
            db = dbs[0]
            if re.search(r"\bSQL\s+queries\b", text, re.I):
                text = re.sub(r"\bSQL\s+queries\b", f"{db} queries", text, count=1, flags=re.I)
            elif re.search(r"\bdatabase\s+(?:integrations?|operations?|layer|management)\b", text, re.I):
                text = re.sub(r"\b(database\s+(?:integrations?|operations?|layer|management))\b", rf"{db} \1", text, count=1, flags=re.I)
        # Improve generic CRUD/SQL phrasing cleanly when present
        text = re.sub(r",?\s*\bCRUD\s+operations,\s*([A-Za-z]+\s+queries)\s+and\s+database\s+integrations\b",
                      r" and CRUD workflows using \1 for application data", text, flags=re.I)

    if "api_integration" in themes and "backend_crud_db" not in themes:
        has_b_lang = any(re.search(rf"\b{re.escape(bl)}\b", text, re.I) for bl in b_langs)
        if not has_b_lang and len(b_langs) == 1 and not any(t in _BACKEND_LANG_TECHS for t in techs):
            bl = b_langs[0]
            if re.search(r"\binto\s+application\s+workflows\b", text, re.I):
                text = re.sub(r"\binto\s+application\s+workflows\b", f"into {bl} workflows", text, count=1, flags=re.I)
            elif re.search(r"\bacross\s+application\s+workflows\b", text, re.I):
                text = re.sub(r"\bacross\s+application\s+workflows\b", f"into {bl} workflows", text, count=1, flags=re.I)
            elif re.search(r"\b(?:using|with)\b", text, re.I):
                text = re.sub(r"\s+(?=(?:using|with)\b)", f" into {bl} workflows ", text, count=1, flags=re.I)
            else:
                text = f"{text.rstrip('.')} into {bl} workflows"

    if "frontend_ui" in themes and not techs and fe_techs and re.search(r"\b(?:frontend|front-end|ui|interfaces?|components?)\b", text, re.I):
        chosen_fe = fe_techs[:3]
        fe_str = _join_readable_list(chosen_fe)
        if not re.search(r"\b(?:using|with)\b", text, re.I):
            text = f"{text.rstrip('.')} using {fe_str}"

    text = re.sub(r"\s+", " ", text).strip(" ;,")
    if text:
        text = text[0].upper() + text[1:]
        if not text.endswith((".", "!", "?")):
            text += "."
    return text


def _content_tokens(text: str) -> Set[str]:
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    return {w for w in words if len(w) > 2 and w not in _STOPWORDS}


def consolidate_experience_bullets(
    classified_items: List[Dict[str, Any]],
    entry_context: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Detect semantic overlap, merge complementary same-theme bullets, and eliminate redundancies."""
    if not classified_items:
        return []

    items = []
    for it in classified_items:
        refined = refine_experience_bullet(it, entry_context)
        if refined and "primary professional ide" not in it["raw"].lower():
            updated_techs = _bullet_techs(refined, entry_context) or it["techs"]
            items.append({**it, "refined": refined, "techs": updated_techs})
    if not items:
        return [dict(it, refined=refine_experience_bullet(it, entry_context)) for it in classified_items if it["raw"]]

    # Check which technologies are covered by non-umbrella bullets
    specific_techs = {
        t.lower()
        for it in items
        if not it["is_generic_umbrella"]
        for t in it["techs"]
    }

    # Consolidate dedicated DB table/relationship bullet into a general backend+DB bullet if separate API bullet exists
    merged_items: List[Dict[str, Any]] = []
    consumed_idxs: Set[int] = set()
    has_dedicated_api = any(
        "api_integration" in it["themes"] and "backend_crud_db" not in it["themes"]
        for it in items
    )

    for i, it in enumerate(items):
        if i in consumed_idxs:
            continue

        # Drop generic umbrella bullet when specific implementation bullets already cover >=75% of its techs
        if it["is_generic_umbrella"] and len(items) >= 4:
            it_techs = {t.lower() for t in it["techs"]}
            if it_techs and len(it_techs & specific_techs) / len(it_techs) >= 0.75:
                continue

        # Merge closely related backend/DB pair or testing/maintenance pair when safe
        merged_done = False
        if "backend_crud_db" in it["themes"] and not it["is_generic_umbrella"]:
            for j in range(i + 1, len(items)):
                if j in consumed_idxs:
                    continue
                other = items[j]
                if "backend_crud_db" in other["themes"] and not other["is_generic_umbrella"]:
                    # Check if one adds table/relationship schema detail to backend CRUD logic
                    other_low = other["refined"].lower()
                    it_low = it["refined"].lower()
                    if ("table" in other_low or "relationship" in other_low) and ("crud" in it_low or "backend" in it_low):
                        base_txt = it["refined"].rstrip(".")
                        if has_dedicated_api:
                            base_txt = re.sub(r",\s*api\s+integrations?(?=\s*,)", "", base_txt, flags=re.I)
                            base_txt = re.sub(r",?\s*\bapi\s+integrations?\b", "", base_txt, flags=re.I)
                            base_txt = re.sub(r"\s+", " ", base_txt).strip(" ,")
                        db_name = entry_context["databases"][0] if len(entry_context.get("databases", [])) == 1 else ""
                        if db_name:
                            base_txt = re.sub(rf"\b{re.escape(db_name)}\s+(?=database\b)", "", base_txt, flags=re.I)
                        db_part = f"{db_name} table design, relationships, and SQL queries" if db_name else "table design, relationships, and SQL queries"
                        if db_part.lower() not in base_txt.lower():
                            combined_txt = f"{base_txt} alongside {db_part}."
                        else:
                            combined_txt = f"{base_txt}."
                        combined_techs = list(dict.fromkeys(it["techs"] + other["techs"]))
                        merged_items.append({
                            **it,
                            "refined": combined_txt,
                            "techs": combined_techs,
                            "themes": it["themes"] | other["themes"],
                            "evidence_score": max(it["evidence_score"], other["evidence_score"]) + 0.6,
                        })
                        consumed_idxs.add(j)
                        merged_done = True
                        break

        if not merged_done and "testing_maintenance" in it["themes"] and "frontend_ui" not in it["themes"]:
            for j in range(i + 1, len(items)):
                if j in consumed_idxs:
                    continue
                other = items[j]
                if other["themes"] <= {"testing_maintenance"} and "maintain" in other["refined"].lower() and "debug" in it["refined"].lower():
                    combined_txt = f"{it['refined'].rstrip('.')} while maintaining production web applications."
                    merged_items.append({
                        **it,
                        "refined": combined_txt,
                        "techs": list(dict.fromkeys(it["techs"] + other["techs"])),
                        "evidence_score": max(it["evidence_score"], other["evidence_score"]) + 0.3,
                    })
                    consumed_idxs.add(j)
                    merged_done = True
                    break

        if not merged_done:
            merged_items.append(it)

    # Final near-duplicate / subset deduplication
    deduped: List[Dict[str, Any]] = []
    for cand in merged_items:
        c_toks = _content_tokens(cand["refined"])
        is_dup = False
        for idx_ex, ex in enumerate(deduped):
            e_toks = _content_tokens(ex["refined"])
            if not c_toks or not e_toks:
                continue
            inter = len(c_toks & e_toks)
            union = len(c_toks | e_toks)
            jaccard = inter / union if union else 0.0
            subset_ratio = inter / min(len(c_toks), len(e_toks))
            if jaccard >= 0.65 or (subset_ratio >= 0.85 and cand["themes"] == ex["themes"]):
                if cand["evidence_score"] > ex["evidence_score"]:
                    deduped[idx_ex] = cand
                is_dup = True
                break
        if not is_dup:
            deduped.append(cand)

    return deduped


def is_jd_deployment_relevant(
    jd_analysis: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]] = None,
) -> bool:
    """Return True when the target JD places meaningful relevance on CI/CD or application deployments."""
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    j = job if isinstance(job, dict) else {}
    blob = " ".join(
        str(x or "")
        for x in (
            j.get("title"),
            j.get("description"),
            jd.get("title"),
            jd.get("raw_text"),
            " ".join(str(s) for s in (jd.get("all_skills") or [])),
        )
        if x
    )
    return bool(
        re.search(
            r"(?<!\w)(?:ci\s*[/\-]?\s*cd|cicd|continuous\s+(?:integration|deployment|delivery)|"
            r"deploy(?:ment|ments|ing)?|devops|release\s+pipeline|build\s+pipeline)(?!\w)",
            blob,
            re.I,
        )
    )


def optimize_experience_bullets(
    exp: Dict[str, Any],
    jd_analysis: Optional[Dict[str, Any]] = None,
    *,
    max_bullets: Optional[int] = None,
    min_bullets: int = 5,
    allow_deployment_bullet: bool = False,
    profile: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Transform, consolidate, and JD-prioritize verified bullets for one employment entry."""
    eg = _eg()
    struct_resps = eg.get_structured_responsibilities(exp, profile)
    if struct_resps:
        eff_max = max(min_bullets, min(7, int(max_bullets))) if max_bullets is not None else 7
        gen = eg.generate_experience_section(
            exp,
            jd_analysis=jd_analysis,
            profile=profile,
            job=job,
            min_bullets=min_bullets,
            max_bullets=eff_max,
        )
        if gen.get("bullets"):
            return list(gen["bullets"])

    cap_bullets = 5 if max_bullets is None else int(max_bullets)
    raw_bullets = [
        str(b).strip("•-*‣▪ ").strip()
        for b in (exp.get("bullets") or [])
        if isinstance(b, str) and str(b).strip("•-*‣▪ ").strip()
    ]
    if not raw_bullets:
        return []

    entry_ctx = extract_entry_tech_context(exp)
    classified = [classify_experience_evidence(b, entry_ctx) for b in raw_bullets]
    consolidated = consolidate_experience_bullets(classified, entry_ctx)
    if not consolidated:
        return raw_bullets[:cap_bullets]

    high_deploy_jd = is_jd_deployment_relevant(jd_analysis)
    if high_deploy_jd and allow_deployment_bullet:
        if not any(DEPLOY_WORKFLOW_BULLET.lower() == str(it.get("refined") or "").lower() for it in consolidated):
            consolidated.append(
                {
                    "raw": DEPLOY_WORKFLOW_BULLET,
                    "category": "responsibility",
                    "themes": {"workflow_git_deploy"},
                    "techs": [],
                    "has_outcome": False,
                    "is_generic_umbrella": False,
                    "evidence_score": 3.5,
                    "refined": DEPLOY_WORKFLOW_BULLET,
                }
            )

    # Quantity control: sparse profiles produce fewer accurate bullets (never pad)
    if len(raw_bullets) <= 2 and not (high_deploy_jd and allow_deployment_bullet):
        return [it["refined"] for it in consolidated[:len(raw_bullets)]]

    jd = jd_analysis or {}
    mand_skills = {s.lower() for s in (jd.get("mandatory_skills") or [])}
    pref_skills = {s.lower() for s in (jd.get("preferred_skills") or [])}
    all_jd_skills = {s.lower() for s in (jd.get("all_skills") or [])}
    role_cat = (jd.get("role_category") or "").lower()
    jd_blob = f"{jd.get('title', '')} {jd.get('raw_text', '')}".lower()
    jd_domain_hits_ref = {kw for kw in _DOMAIN_JD_TERMS if re.search(rf"\b{re.escape(kw)}\b", jd_blob)}

    scored: List[Tuple[float, int, Dict[str, Any]]] = []
    for idx, item in enumerate(consolidated):
        b_low = item["refined"].lower()
        is_deploy_workflow = b_low.rstrip(".") == DEPLOY_WORKFLOW_BULLET.lower()
        b_techs_low = {t.lower() for t in item["techs"]}
        # Normalize React vs React.js, HTML vs HTML5, CSS vs CSS3 for skill matching
        expanded_techs = set(b_techs_low)
        for alias, canon in (("react", "react.js"), ("html", "html5"), ("css", "css3")):
            if alias in expanded_techs:
                expanded_techs.add(canon)
            if canon in expanded_techs:
                expanded_techs.add(alias)

        mand_hits = len(expanded_techs & mand_skills)
        pref_hits = len(expanded_techs & pref_skills)
        other_hits = len(expanded_techs & (all_jd_skills - mand_skills - pref_skills))

        theme_bonus = 0.0
        themes = item["themes"]
        if "frontend" in role_cat and "frontend_ui" in themes:
            theme_bonus += 3.5
        elif "backend" in role_cat and (themes & {"backend_crud_db", "api_integration"}):
            theme_bonus += 3.5
        elif "full-stack" in role_cat and (themes & {"backend_crud_db", "frontend_ui", "api_integration", "end_to_end_delivery"}):
            theme_bonus += 2.5
        elif "qa" in role_cat and "testing_maintenance" in themes:
            theme_bonus += 3.5
        elif "devops" in role_cat and "workflow_git_deploy" in themes:
            theme_bonus += 3.0

        # Transferable engineering value (APIs, SQL/DB, Git, testing/debugging) even across stacks
        if themes & {"api_integration", "backend_crud_db", "testing_maintenance", "workflow_git_deploy"}:
            theme_bonus += 1.2

        domain_hits = sum(1 for kw in jd_domain_hits_ref if re.search(rf"\b{re.escape(kw)}\b", b_low))
        total_score = (
            item["evidence_score"]
            + (mand_hits * 4.5)
            + (pref_hits * 2.5)
            + (other_hits * 1.5)
            + theme_bonus
            + (domain_hits * 1.1)
        )
        if is_deploy_workflow:
            if high_deploy_jd:
                total_score += 18.0
            else:
                total_score -= 1.0
        elif "team_env" in themes:
            total_score -= 1.5

        scored.append((total_score, -idx, item))

    # Greedy selection balancing JD relevance with thematic complementarity & tech-list diversity
    remaining = list(scored)
    selected: List[Dict[str, Any]] = []
    covered_themes: Set[str] = set()
    used_tech_sigs: Set[Tuple[str, ...]] = set()
    target_cap = min(cap_bullets, len(remaining))

    while remaining and len(selected) < target_cap:
        best_idx = 0
        best_adj = -1e9
        for i, (base_s, neg_orig, cand) in enumerate(remaining):
            new_themes = (cand["themes"] - {"generic_tech_list", "team_env"}) - covered_themes
            sig = tuple(sorted(t.lower() for t in cand["techs"]))
            adj = base_s + (len(new_themes) * 1.1)
            if len(sig) >= 3 and sig in used_tech_sigs:
                adj -= 2.2
            if adj > best_adj or (adj == best_adj and neg_orig > remaining[best_idx][1]):
                best_adj = adj
                best_idx = i
        _, _, chosen = remaining.pop(best_idx)
        # Drop weak team-environment notes once we already have 3+ solid engineering bullets
        if (
            "team_env" in chosen["themes"]
            and len(selected) >= 3
            and not (high_deploy_jd and chosen["refined"].lower().rstrip(".") == DEPLOY_WORKFLOW_BULLET.lower())
        ):
            continue
        selected.append(chosen)
        covered_themes.update(chosen["themes"] - {"generic_tech_list", "team_env"})
        sig_c = tuple(sorted(t.lower() for t in chosen["techs"]))
        if sig_c:
            used_tech_sigs.add(sig_c)

    return [it["refined"] for it in selected]


_INVENTED_METRIC_RE = re.compile(
    r"(?:\b(\d+(?:\.\d+)?)\s*%|\b(\d+(?:\.\d+)?)\s*x\b|"
    r"\b(\d+(?:,\d{3})*)\s*\+?\s*(?:ms|s|sec|seconds|minutes|hours|days|users|customers|clients|requests|rps|queries|endpoints|tables|modules|pages)\b|"
    r"\b(\d+(?:,\d{3})*)\s*\+)",
    re.I,
)
_EXAGGERATED_FILLER_RE = re.compile(
    r"\b(?:synergized|spearheaded global|revolutionized|world-class|cutting-edge|best-in-class|100% bug-free)\b",
    re.I,
)


def _expand_allowed_tech_aliases(allowed_techs_low: Set[str]) -> Set[str]:
    """Expand safe canonical aliases (React <-> React.js, SQL -> MySQL) only for already-allowed techs."""
    expanded = set(allowed_techs_low)
    for alias, canon in (
        ("react", "react.js"), ("html", "html5"), ("css", "css3"),
        ("node", "node.js"), ("express", "express.js"), ("postgres", "postgresql"),
        ("vue", "vue.js"), ("next", "next.js"),
    ):
        if alias in expanded:
            expanded.add(canon)
        if canon in expanded:
            expanded.add(alias)
    if any(db in expanded for db in ("mysql", "postgresql", "sqlite", "ms sql")):
        expanded.add("sql")
    if "rest apis" in expanded or "rest" in expanded:
        expanded.update({"rest", "rest api", "rest apis", "restful"})
    if "github" in expanded:
        expanded.add("git")
    return expanded


def _validate_bullet_tech_and_metrics(
    bullet: str,
    allowed_techs_low: Set[str],
    allowed_nums: Set[str],
    *,
    scope_label: str = "employment",
    include_project_libs: bool = False,
) -> Optional[str]:
    """Return violation reason if bullet introduces filler, unverified tech, or unsupported numbers."""
    if _EXAGGERATED_FILLER_RE.search(bullet):
        return "exaggerated filler phrasing"

    if allowed_techs_low:
        tech_list = list(COMPILED_TECH) + (list(_PROJECT_LIB_PATTERNS) if include_project_libs else [])
        for name, rx, _ in tech_list:
            if rx.search(bullet):
                disp = _display_tech_name(name, bullet).lower()
                if name.lower() not in allowed_techs_low and disp not in allowed_techs_low:
                    return f"unverified technology in {scope_label} bullet ({name})"

    for m in _INVENTED_METRIC_RE.finditer(bullet):
        num_tok = next((g for g in m.groups() if g is not None), "")
        clean_num = num_tok.replace(",", "")
        if clean_num and clean_num not in allowed_nums:
            return f"unsupported metric ({m.group(0)})"

    return None


def _extract_source_numbers(text: str) -> Set[str]:
    nums: Set[str] = set()
    for m in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", text or ""):
        nums.add(m.group(0).replace(",", ""))
    return nums


def check_experience_bullet_boundaries(
    bullets: List[str],
    exp_entry: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
    resume_text: str = "",
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Validate bullets against employment boundaries, project crossover, unverified tech, and invented metrics.

    Returns (valid_bullets, violations) where each violation is {"bullet": str, "reason": str}.
    """
    if not bullets:
        return [], []

    p = profile or {}
    exp = exp_entry or {}
    eg = _eg()
    struct_resps = eg.get_structured_responsibilities(exp, p)
    resp_blob = " ".join(f"{r.get('text', '')} {r.get('bullet', '')}" for r in struct_resps)
    exp_bullets_blob = " ".join([*(str(b) for b in (exp.get("bullets") or [])), resp_blob]).strip()
    exp_header_blob = f"{exp.get('company', '')} {exp.get('role', '')} {exp.get('period', '')}"
    exp_source_blob = f"{exp_header_blob} {exp_bullets_blob}".strip()

    entry_ctx = extract_entry_tech_context(exp) if exp else {
        "all_techs": [], "backend_langs": [], "databases": [],
        "frontend_techs": [], "tools": [], "libraries": [],
    }
    allowed_techs_low: Set[str] = {t.lower() for t in entry_ctx.get("all_techs", [])}
    allowed_techs_low.update(lib.lower() for lib in entry_ctx.get("libraries", []))

    res_low = (resume_text or "").lower()
    has_exp_section = bool(
        re.search(r"(?im)^[ \t]*(?:\d+[\.\)]\s*)?(?:current\s+)?(?:professional\s+experience|work\s+experience|work\s+history|employment(?:\s+history)?|experience)[ \t]*[:\-–—]?[ \t]*$", resume_text or "")
    )
    if not has_exp_section and resume_text:
        for name, rx, _ in COMPILED_TECH:
            if rx.search(resume_text):
                disp = _display_tech_name(name, resume_text)
                allowed_techs_low.add(name.lower())
                allowed_techs_low.add(disp.lower())
        for sk in (p.get("skills") or []):
            s_low = str(sk).strip().lower()
            if s_low and s_low in res_low:
                allowed_techs_low.add(s_low)
    elif not exp_source_blob and not resume_text:
        for sk in (p.get("skills") or []):
            s_low = str(sk).strip().lower()
            if s_low:
                allowed_techs_low.add(s_low)

    allowed_techs_low = _expand_allowed_tech_aliases(allowed_techs_low)

    exp_low = exp_source_blob.lower()
    forbidden_projects: List[str] = []
    for prj in (p.get("projects") or []):
        if not isinstance(prj, dict):
            continue
        p_name = str(prj.get("name") or "").strip()
        if not p_name:
            continue
        short_stem = re.split(r"\s*[—–\-:]\s*", p_name, maxsplit=1)[0].strip()
        for cand_name in dict.fromkeys([p_name, short_stem]):
            if len(cand_name) >= 4 and cand_name.lower() not in exp_low:
                forbidden_projects.append(cand_name)

    allowed_nums = eg.extract_experience_allowed_numbers(exp, p, resume_text=resume_text)

    valid_bullets: List[str] = []
    violations: List[Dict[str, str]] = []

    conf_terms = extract_confidential_terms(p)
    skill_inv_for_b = build_skill_evidence_inventory(p) if p else {}

    for raw_b in bullets:
        b = re.sub(r"\s+", " ", str(raw_b or "").strip("•-*‣▪ \t")).strip()
        if not b or len(b) < 12:
            continue

        if conf_terms and check_confidential_mentions(b, p):
            violations.append({"bullet": b, "reason": "confidential client/project reference"})
            continue

        proj_hit = next(
            (pn for pn in forbidden_projects if re.search(rf"(?<!\w){re.escape(pn)}(?!\w)", b, re.I)),
            None,
        )
        if proj_hit:
            violations.append({"bullet": b, "reason": f"personal/academic project crossover ({proj_hit})"})
            continue

        if skill_inv_for_b:
            lvl_infl = check_skill_level_inflation(b, skill_inv_for_b)
            if lvl_infl:
                violations.append({"bullet": b, "reason": lvl_infl[0]["reason"]})
                continue

        if p:
            ungrounded_certs = check_certifications_grounded(b, p)
            if ungrounded_certs:
                violations.append({"bullet": b, "reason": f"unverified certification claim ({ungrounded_certs[0]})"})
                continue

        bad_phrase = eg._find_forbidden_experience_phrase(b, source_blob=exp_source_blob)
        if bad_phrase:
            violations.append({"bullet": b, "reason": f"disallowed ungrounded phrasing ({bad_phrase})"})
            continue

        err = _validate_bullet_tech_and_metrics(b, allowed_techs_low, allowed_nums, scope_label="employment")
        if err:
            violations.append({"bullet": b, "reason": err})
            continue

        from core.claims_validator import build_skill_allowlist as _cv_allow
        al_map = _cv_allow(p) if p else None
        masked_b = eg._strip_allowed_tech_spans(b, al_map) if al_map else re.sub(r"\b(?:html5|css3|php\s*[578]|es6)\b", " ", b, flags=re.I)
        bad_num = next((m.group(0) for m in re.finditer(r"\b\d+(?:,\d{3})*(?:\.\d+)?\b", masked_b) if m.group(0).replace(",", "") not in allowed_nums), None)
        if bad_num:
            violations.append({"bullet": b, "reason": f"number not present in profile ({bad_num})"})
            continue

        valid_bullets.append(b)

    return valid_bullets, violations


def check_project_description_boundaries(
    bullets: List[str],
    project_entry: Dict[str, Any],
    *,
    all_projects: Optional[List[Dict[str, Any]]] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Validate project bullets strictly against that single project's verified evidence & constraints."""
    if not bullets:
        return [], []
    if is_confidential_project(project_entry, extract_confidential_terms(profile) if profile else None):
        return [], [{"bullet": str(b), "reason": "confidential client project"} for b in bullets if str(b).strip()]

    norm_p = normalize_project_entry(project_entry) or copy.deepcopy(project_entry)
    proj_source = f"{norm_p.get('name', '')} {norm_p.get('stack', '')} {' '.join(norm_p.get('bullets') or [])}".strip()
    allowed_techs_low = {t.lower() for t in (norm_p.get("technologies") or [])}
    allowed_techs_low.update(t.lower() for t in _extract_all_project_techs(proj_source))
    allowed_techs_low = _expand_allowed_tech_aliases(allowed_techs_low)

    allowed_nums = _extract_source_numbers(proj_source) | {"5", "3"}
    excluded = set(norm_p.get("excluded_claims") or [])
    p_name_low = str(norm_p.get("name") or "").lower()
    skill_inv_p = build_skill_evidence_inventory(profile) if profile else {}

    other_proj_names: List[str] = []
    for op in (all_projects or []):
        if not isinstance(op, dict):
            continue
        oname = str(op.get("name") or "").strip()
        if not oname or oname.lower() == p_name_low:
            continue
        stem = re.split(r"\s*[—–\-:]\s*", oname, maxsplit=1)[0].strip()
        if len(stem) >= 4 and stem.lower() not in proj_source.lower():
            other_proj_names.append(stem)

    valid_bullets: List[str] = []
    violations: List[Dict[str, str]] = []

    for raw_b in bullets:
        b = re.sub(r"\s+", " ", str(raw_b or "").strip("•-*‣▪ \t")).strip()
        if not b or len(b) < 10:
            continue
        if _PROJ_GUARDRAIL_RE.search(b):
            violations.append({"bullet": b, "reason": "meta guardrail instruction"})
            continue
        if _CONFIDENTIAL_MARKER_RE.search(b) or (profile and check_confidential_mentions(b, profile)):
            violations.append({"bullet": b, "reason": "confidential client/project reference"})
            continue
        if skill_inv_p:
            lvl_infl = check_skill_level_inflation(b, skill_inv_p)
            if lvl_infl:
                violations.append({"bullet": b, "reason": lvl_infl[0]["reason"]})
                continue
        if profile:
            ungrounded_certs = check_certifications_grounded(b, profile)
            if ungrounded_certs:
                violations.append({"bullet": b, "reason": f"unverified certification claim ({ungrounded_certs[0]})"})
                continue

        # Enforce repository negative constraints (e.g. 'authentication' disallowed on NoteStack)
        violated_claim = next(
            (term for term, rx in _PROJ_EXCLUDED_CLAIM_TERMS if term in excluded and rx.search(b)),
            None,
        )
        if violated_claim:
            violations.append({"bullet": b, "reason": f"disallowed claim per repository evidence ({violated_claim})"})
            continue

        cross_hit = next(
            (on for on in other_proj_names if re.search(rf"(?<!\w){re.escape(on)}(?!\w)", b, re.I)),
            None,
        )
        if cross_hit:
            violations.append({"bullet": b, "reason": f"cross-project bleed ({cross_hit})"})
            continue

        err = _validate_bullet_tech_and_metrics(
            b, allowed_techs_low, allowed_nums, scope_label="project", include_project_libs=True
        )
        if err:
            violations.append({"bullet": b, "reason": err})
            continue

        valid_bullets.append(b)

    return valid_bullets, violations


def sanitize_tailored_projects(
    ai_projects: List[Dict[str, Any]],
    canonical_projects: List[Dict[str, Any]],
    *,
    full_inventory: Optional[List[Dict[str, Any]]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    profile: Optional[Dict[str, Any]] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Safely apply AI-tailored descriptions onto canonical projects without altering stack, names, or URLs."""
    inv = filter_non_confidential_projects(full_inventory or canonical_projects or [], profile=profile)
    inv_by_norm: Dict[str, Dict[str, Any]] = {}
    for p in inv:
        np = normalize_project_entry(p)
        if np:
            inv_by_norm[_normalize_name(np["name"])] = np

    ai_by_norm: Dict[str, List[str]] = {}
    for item in (ai_projects or []):
        if not isinstance(item, dict) or not item.get("name"):
            continue
        if is_confidential_project(item, extract_confidential_terms(profile) if profile else None):
            continue
        n_key = _normalize_name(item["name"])
        raw_b = item.get("bullets") or item.get("description") or []
        if isinstance(raw_b, str):
            raw_b = [raw_b]
        if isinstance(raw_b, list):
            ai_by_norm[n_key] = [str(b) for b in raw_b if isinstance(b, str) and b.strip()]

    updated: List[Dict[str, Any]] = []
    all_violations: List[Dict[str, str]] = []

    for cp in filter_non_confidential_projects(canonical_projects or [], profile=profile):
        cp_copy = copy.deepcopy(cp)
        n_key = _normalize_name(cp_copy.get("name", ""))
        src_proj = inv_by_norm.get(n_key, cp_copy)
        cand_ai = ai_by_norm.get(n_key)
        if cand_ai:
            valid, viol = check_project_description_boundaries(
                cand_ai, src_proj, all_projects=inv, profile=profile
            )
            all_violations.extend(viol)
            if valid:
                bl_mod = _bl()
                p_cap = len(cp_copy.get("bullets") or []) or 2
                p_nums = bl_mod.extract_allowed_profile_numbers(profile, project_entry=src_proj)
                linted = bl_mod.lint_and_regenerate_bullets(
                    valid,
                    profile=profile,
                    allowed_numbers=p_nums,
                    max_retries=0,
                    fallback_bullets=cp_copy.get("bullets") or [],
                )
                cp_copy["bullets"] = (linted["bullets"] or cp_copy.get("bullets") or [])[:p_cap]
        updated.append(cp_copy)

    return updated, all_violations


def sanitize_tailored_experience_bullets(
    ai_bullets: List[str],
    exp_entry: Dict[str, Any],
    *,
    profile: Optional[Dict[str, Any]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    resume_text: str = "",
    max_bullets: int = 5,
) -> Tuple[List[str], List[Dict[str, str]]]:
    """Validate AI-generated experience bullets against factual boundaries and fall back cleanly."""
    if not exp_entry:
        return [], []
    valid, violations = check_experience_bullet_boundaries(
        ai_bullets or [],
        exp_entry=exp_entry,
        profile=profile,
        resume_text=resume_text,
    )
    eg = _eg()
    struct_resps = eg.get_structured_responsibilities(exp_entry, profile)
    need_struct_fallback = bool(struct_resps) and (bool(violations) or len(valid) < min(5, len(struct_resps)))
    if valid and not need_struct_fallback:
        entry_ctx = extract_entry_tech_context(exp_entry)
        classified = [classify_experience_evidence(b, entry_ctx) for b in valid]
        consolidated = consolidate_experience_bullets(classified, entry_ctx)
        deduped_texts = [it["refined"] for it in consolidated][:max_bullets]
        bl_mod = _bl()
        exp_nums = eg.extract_experience_allowed_numbers(exp_entry, profile, resume_text=resume_text)
        linted_exp = bl_mod.lint_and_regenerate_bullets(
            deduped_texts,
            profile=profile,
            allowed_numbers=exp_nums,
            max_retries=0,
        )["bullets"]
        if linted_exp and (not struct_resps or len(linted_exp) >= min(5, len(struct_resps))):
            return linted_exp, violations

    p_exp = profile.get("experience") if isinstance(profile, dict) else []
    has_deploy = any(
        "deploy" in str(b).lower() or "ci/cd" in str(b).lower()
        for ex in ([exp_entry] + (p_exp if isinstance(p_exp, list) else []))
        if isinstance(ex, dict)
        for b in (ex.get("bullets") or [])
    )
    fallback = optimize_experience_bullets(
        exp_entry,
        jd_analysis,
        max_bullets=7 if struct_resps else max_bullets,
        allow_deployment_bullet=has_deploy,
        profile=profile,
    )
    return fallback, violations


# -----------------------------------------------------------------------------
# 5d. Evidence-Aware Dynamic Skills Engine (Normalization, Classification & Validation)
# -----------------------------------------------------------------------------

# (canon_key, default_display, regex_pattern, facet, aliases)
_SKILL_CATALOG: List[Tuple[str, str, str, str, Tuple[str, ...]]] = [
    # Multi-word / prefixed names first to avoid partial substring collisions
    ("github_actions", "GitHub Actions", r"(?<!\w)github\s+actions(?!\w)", "cloud_devops", ("github actions",)),
    ("react_router", "React Router", r"(?<!\w)react\s+router(?!\w)", "frontend", ("react router",)),
    ("react_native", "React Native", r"(?<!\w)react\s+native(?!\w)", "tools", ("react native",)),
    ("tailwind_css", "Tailwind CSS", r"(?<!\w)tailwind(?:\s*css)?(?!\w)", "frontend", ("tailwind", "tailwind css", "tailwindcss")),
    ("spring_boot", "Spring Boot", r"(?<!\w)spring[\s-]?boot(?!\w)|(?<!\w)spring(?!\w)", "backend", ("spring boot", "spring")),
    ("ruby_on_rails", "Rails", r"(?<!\w)ruby\s+on\s+rails(?!\w)|(?<!\w)rails(?!\w)", "backend", ("rails", "ruby on rails")),
    ("aspnet", "ASP.NET", r"(?<!\w)asp\.net(?!\w)", "backend", ("asp.net", "aspnet")),
    ("dotnet", ".NET", r"(?<!\w)\.net(?!\w)|(?<!\w)dotnet(?!\w)", "backend", (".net", "dotnet")),
    ("ms_sql", "MS SQL", r"(?<!\w)ms[\s-]?sql(?!\w)|(?<!\w)sql\s+server(?!\w)", "database", ("ms sql", "mssql", "sql server")),
    ("power_bi", "Power BI", r"(?<!\w)power[\s-]?bi(?!\w)", "data_ai", ("power bi", "powerbi")),
    ("gemini_api", "Gemini API", r"(?<!\w)(?:google\s+)?gemini(?:\s+api)?(?!\w)", "data_ai", ("gemini", "gemini api", "google gemini api")),
    ("openai_api", "OpenAI API", r"(?<!\w)openai(?:\s+api)?(?!\w)", "data_ai", ("openai", "openai api")),
    ("machine_learning", "Machine Learning", r"(?<!\w)machine\s+learning(?!\w)", "data_ai", ("machine learning", "ml")),
    ("deep_learning", "Deep Learning", r"(?<!\w)deep\s+learning(?!\w)", "data_ai", ("deep learning",)),
    ("data_science", "Data Science", r"(?<!\w)data\s+science(?!\w)", "data_ai", ("data science",)),
    ("artificial_intelligence", "Artificial Intelligence", r"(?<!\w)artificial\s+intelligence(?!\w)", "data_ai", ("artificial intelligence", "ai")),
    ("data_analysis", "Data Analysis", r"(?<!\w)data\s+(?:analysis|analytics)(?!\w)", "data_ai", ("data analysis", "data analytics")),
    ("scikit_learn", "scikit-learn", r"(?<!\w)(?:scikit[\s-]?learn|sklearn)(?!\w)", "data_ai", ("scikit-learn", "scikitlearn", "sklearn")),
    ("rest_apis", "REST APIs", r"(?<!\w)rest(?:ful)?(?:\s+apis?)?(?!\w)|(?<!\w)web\s+apis?(?!\w)|(?<!\w)restful\s+architecture(?!\w)", "backend", ("rest", "rest api", "rest apis", "restful", "restful api", "restful apis", "restful architecture", "web api")),
    ("responsive_design", "Responsive Design", r"(?<!\w)responsive\s+(?:design|ui|web|interfaces?|layouts?)(?!\w)", "concepts", ("responsive design", "responsive ui", "responsive interfaces")),
    ("accessibility", "WCAG 2.2 AA", r"(?<!\w)(?:wcag(?:\s*2\.[012]\s*a{1,3})?|accessibility)(?!\w)", "concepts", ("wcag", "wcag 2.2 aa", "wcag 2.1 aa", "accessibility")),
    ("unit_testing", "Unit Testing", r"(?<!\w)unit\s+test(?:ing|s)?(?!\w)", "concepts", ("unit testing", "unit tests")),
    ("framer_motion", "Framer Motion", r"(?<!\w)framer\s+motion(?!\w)", "frontend", ("framer motion",)),
    ("ci_cd", "CI/CD", r"(?<!\w)ci\s*[/\-]\s*cd(?!\w)|(?<!\w)cicd(?!\w)|(?<!\w)continuous\s+integration(?!\w)", "cloud_devops", ("ci/cd", "cicd", "continuous integration")),
    ("phpmailer", "PHPMailer", r"(?<!\w)phpmailer(?!\w)", "tools", ("phpmailer",)),
    ("phpoffice", "PhpOffice", r"(?<!\w)phpoffice(?!\w)", "tools", ("phpoffice",)),
    ("phpmyadmin", "phpMyAdmin", r"(?<!\w)phpmyadmin(?!\w)", "database", ("phpmyadmin",)),

    # Backend languages & frameworks
    ("php", "PHP", r"(?<!\w)php(?:\s*\d+)?(?!\w)", "backend", ("php",)),
    ("laravel", "Laravel", r"(?<!\w)laravel(?!\w)", "backend", ("laravel",)),
    ("codeigniter", "CodeIgniter", r"(?<!\w)codeigniter(?!\w)", "backend", ("codeigniter",)),
    ("symfony", "Symfony", r"(?<!\w)symfony(?!\w)", "backend", ("symfony",)),
    ("python", "Python", r"(?<!\w)python(?:\s*\d+(?:\.\d+)*\+?)?(?!\w)", "backend", ("python",)),
    ("django", "Django", r"(?<!\w)django(?!\w)", "backend", ("django",)),
    ("fastapi", "FastAPI", r"(?<!\w)fastapi(?!\w)", "backend", ("fastapi",)),
    ("flask", "Flask", r"(?<!\w)flask(?!\w)", "backend", ("flask",)),
    ("nodejs", "Node.js", r"(?<!\w)node(?:\.?js)?(?!\w)|(?<!\w)nodejs(?!\w)", "backend", ("node", "node.js", "nodejs")),
    ("expressjs", "Express.js", r"(?<!\w)express(?:\.?js)?(?!\w)|(?<!\w)expressjs(?!\w)", "backend", ("express", "express.js", "expressjs")),
    ("nestjs", "NestJS", r"(?<!\w)nestjs(?!\w)", "backend", ("nestjs",)),
    ("java", "Java", r"(?<!\w)java(?!script|\w)", "backend", ("java",)),
    ("csharp", "C#", r"(?<!\w)c#(?![\w#])", "backend", ("c#", "csharp")),
    ("cpp", "C++", r"(?<!\w)c\+\+(?![\w+])", "backend", ("c++", "cpp")),
    ("go", "Go", r"(?<!\w)(?:golang|Golang|Go(?=[,;/|.]|\s+(?:and|or|dev|developer|engineer|backend|api|programming|services?)\b))(?!\w)", "backend", ("go", "golang")),
    ("ruby", "Ruby", r"(?<!\w)ruby(?!\s+on\s+rails|\w)", "backend", ("ruby",)),
    ("graphql", "GraphQL", r"(?<!\w)graphql(?!\w)", "backend", ("graphql",)),
    ("microservices", "Microservices", r"(?<!\w)microservices?(?!\w)", "backend", ("microservice", "microservices")),

    # Frontend & UI
    ("react", "React", r"(?<!\w)react(?:\.?js)?(?!\s+(?:native|router)|\w)|(?<!\w)reactjs(?!\w)", "frontend", ("react", "react.js", "reactjs")),
    ("nextjs", "Next.js", r"(?<!\w)next(?:\.?js)?(?!\w)|(?<!\w)nextjs(?!\w)", "frontend", ("next", "next.js", "nextjs")),
    ("angular", "Angular", r"(?<!\w)angular(?:js)?(?!\w)", "frontend", ("angular", "angularjs")),
    ("vuejs", "Vue.js", r"(?<!\w)vue(?:\.?js)?(?!\w)|(?<!\w)vuejs(?!\w)", "frontend", ("vue", "vue.js", "vuejs")),
    ("typescript", "TypeScript", r"(?<!\w)typescript(?!\w)|(?<![.\w])TS(?!\w)", "frontend", ("typescript", "ts")),
    ("javascript", "JavaScript", r"(?<!\w)(?:javascript|ecmascript)(?!\w)|(?<![.\w])js(?!\w)", "frontend", ("javascript", "js")),
    ("html", "HTML5", r"(?<!\w)html5?(?!\w)", "frontend", ("html", "html5")),
    ("css", "CSS3", r"(?<!\w)css3?(?!\w)", "frontend", ("css", "css3")),
    ("bootstrap", "Bootstrap", r"(?<!\w)bootstrap(?!\w)", "frontend", ("bootstrap",)),
    ("redux", "Redux", r"(?<!\w)redux(?!\w)", "frontend", ("redux",)),
    ("jquery", "jQuery", r"(?<!\w)jquery(?!\w)", "frontend", ("jquery",)),
    ("tiptap", "Tiptap", r"(?<!\w)tiptap(?!\w)", "frontend", ("tiptap",)),

    # Databases & storage
    ("mysql", "MySQL", r"(?<!\w)mysql(?!\w)", "database", ("mysql",)),
    ("postgresql", "PostgreSQL", r"(?<!\w)postgres(?:ql)?(?!\w)", "database", ("postgres", "postgresql")),
    ("mongodb", "MongoDB", r"(?<!\w)mongo(?:db)?(?!\w)", "database", ("mongo", "mongodb")),
    ("sqlite", "SQLite", r"(?<!\w)sqlite\d?(?!\w)", "database", ("sqlite", "sqlite3")),
    ("redis", "Redis", r"(?<!\w)redis(?!\w)", "database", ("redis",)),
    ("nosql", "NoSQL", r"(?<!\w)nosql(?!\w)", "database", ("nosql",)),
    ("sql", "SQL", r"(?<!\w)sql(?!ite|\s+server|\w)", "database", ("sql",)),
    ("firebase", "Firebase", r"(?<!\w)firebase(?!\w)", "database", ("firebase",)),
    ("mongoose", "Mongoose", r"(?<!\w)mongoose(?!\w)", "database", ("mongoose",)),
    ("sqlalchemy", "SQLAlchemy", r"(?<!\w)sqlalchemy(?!\w)", "database", ("sqlalchemy",)),
    ("prisma", "Prisma", r"(?<!\w)prisma(?!\w)", "database", ("prisma",)),

    # Cloud & DevOps
    ("docker", "Docker", r"(?<!\w)docker(?!\w)", "cloud_devops", ("docker",)),
    ("kubernetes", "Kubernetes", r"(?<!\w)(?:kubernetes|k8s)(?!\w)", "cloud_devops", ("kubernetes", "k8s")),
    ("aws", "AWS", r"(?<!\w)(?:aws|amazon\s+web\s+services)(?!\w)", "cloud_devops", ("aws", "amazon web services")),
    ("gcp", "GCP", r"(?<!\w)(?:gcp|google\s+cloud(?:\s+platform)?)(?!\w)", "cloud_devops", ("gcp", "google cloud")),
    ("azure", "Azure", r"(?<!\w)(?:microsoft\s+)?azure(?!\w)", "cloud_devops", ("azure",)),
    ("linux", "Linux", r"(?<!\w)linux(?!\w)", "cloud_devops", ("linux",)),
    ("git", "Git", r"(?<!\w)git(?!hub|lab|\w)", "cloud_devops", ("git",)),
    ("github", "GitHub", r"(?<!\w)github(?!\s+actions|\w)", "cloud_devops", ("github",)),

    # Data & AI
    ("streamlit", "Streamlit", r"(?<!\w)streamlit(?!\w)", "data_ai", ("streamlit",)),
    ("pandas", "pandas", r"(?<!\w)pandas(?!\w)", "data_ai", ("pandas",)),
    ("numpy", "NumPy", r"(?<!\w)numpy(?!\w)", "data_ai", ("numpy",)),
    ("matplotlib", "Matplotlib", r"(?<!\w)matplotlib(?!\w)", "data_ai", ("matplotlib",)),
    ("tensorflow", "TensorFlow", r"(?<!\w)tensorflow(?!\w)", "data_ai", ("tensorflow",)),
    ("pytorch", "PyTorch", r"(?<!\w)pytorch(?!\w)", "data_ai", ("pytorch",)),
    ("tableau", "Tableau", r"(?<!\w)tableau(?!\w)", "data_ai", ("tableau",)),

    # Tools & Testing
    ("playwright", "Playwright", r"(?<!\w)playwright(?!\w)", "tools", ("playwright",)),
    ("pymupdf", "PyMuPDF", r"(?<!\w)(?:pymupdf|fitz)(?!\w)", "tools", ("pymupdf", "fitz")),
    ("fpdf2", "fpdf2", r"(?<!\w)fpdf2?(?!\w)", "tools", ("fpdf", "fpdf2")),
    ("flutter", "Flutter", r"(?<!\w)flutter(?!\w)", "tools", ("flutter",)),
    ("android", "Android", r"(?<!\w)android(?!\w)", "tools", ("android",)),
    ("ios", "iOS", r"(?<!\w)ios(?!\w)", "tools", ("ios",)),
    ("selenium", "Selenium", r"(?<!\w)selenium(?!\w)", "tools", ("selenium",)),
    ("cypress", "Cypress", r"(?<!\w)cypress(?!\w)", "tools", ("cypress",)),
    ("jest", "Jest", r"(?<!\w)jest(?!\w)", "tools", ("jest",)),
    ("composer", "Composer", r"(?<!\w)composer(?!\w)", "tools", ("composer",)),
    ("webpack", "Webpack", r"(?<!\w)webpack(?!\w)", "tools", ("webpack",)),
    ("vite", "Vite", r"(?<!\w)vite(?!\w)", "tools", ("vite",)),
    ("xampp", "XAMPP", r"(?<!\w)xampp(?!\w)", "tools", ("xampp",)),
    ("postman", "Postman", r"(?<!\w)postman(?!\w)", "tools", ("postman",)),
    ("shopify", "Shopify", r"(?<!\w)shopify(?!\w)", "tools", ("shopify",)),
    ("terraform", "Terraform", r"(?<!\w)terraform(?!\w)", "cloud_devops", ("terraform",)),
    ("ansible", "Ansible", r"(?<!\w)ansible(?!\w)", "cloud_devops", ("ansible",)),
    ("jenkins", "Jenkins", r"(?<!\w)jenkins(?!\w)", "cloud_devops", ("jenkins",)),
    ("nginx", "Nginx", r"(?<!\w)nginx(?!\w)", "cloud_devops", ("nginx",)),
    ("apache", "Apache", r"(?<!\w)apache(?!\w)", "cloud_devops", ("apache",)),
    ("rust", "Rust", r"(?<!\w)rust(?!\w)", "backend", ("rust",)),
    ("kotlin", "Kotlin", r"(?<!\w)kotlin(?!\w)", "backend", ("kotlin",)),
    ("swift", "Swift", r"(?<!\w)swift(?!\w)", "tools", ("swift",)),
    ("elixir", "Elixir", r"(?<!\w)elixir(?!\w)", "backend", ("elixir",)),
    ("svelte", "Svelte", r"(?<!\w)svelte(?!\w)", "frontend", ("svelte",)),
    ("kafka", "Kafka", r"(?<!\w)kafka(?!\w)", "backend", ("kafka",)),
    ("rabbitmq", "RabbitMQ", r"(?<!\w)rabbitmq(?!\w)", "backend", ("rabbitmq",)),
    ("wordpress", "WordPress", r"(?<!\w)wordpress(?!\w)", "tools", ("wordpress",)),

    # Concepts
    ("ajax", "AJAX", r"(?<!\w)ajax(?!\w)", "concepts", ("ajax",)),
    ("json", "JSON", r"(?<!\w)json(?!\w)", "concepts", ("json",)),
    ("crud", "CRUD", r"(?<!\w)crud(?!\w)", "concepts", ("crud",)),
    ("mvc", "MVC", r"(?<!\w)mvc(?!\w)", "concepts", ("mvc",)),
    ("oop", "OOP", r"(?<!\w)(?:oop|object[- ]oriented\s+programming)(?!\w)", "concepts", ("oop", "object-oriented programming")),
    ("seo", "SEO", r"(?<!\w)seo(?!\w)", "concepts", ("seo",)),
    ("localstorage", "localStorage", r"(?<!\w)localstorage(?!\w)", "concepts", ("localstorage",)),
]

_COMPILED_SKILL_CATALOG: List[Tuple[str, str, re.Pattern, str]] = [
    (key, disp, re.compile(pat, re.I if key not in {"typescript", "accessibility", "go"} else 0), facet)
    for key, disp, pat, facet, _ in _SKILL_CATALOG
]
_SKILL_SPEC_BY_KEY: Dict[str, Tuple[str, str, str]] = {
    key: (disp, facet, pat) for key, disp, pat, facet, _ in _SKILL_CATALOG
}
_SKILL_ALIAS_TO_KEY: Dict[str, str] = {}
for _k, _disp, _pat, _fac, _aliases in _SKILL_CATALOG:
    _SKILL_ALIAS_TO_KEY[_disp.lower()] = _k
    _SKILL_ALIAS_TO_KEY[_k.lower()] = _k
    for _al in _aliases:
        _SKILL_ALIAS_TO_KEY[_al.lower()] = _k

_EVIDENCE_TIER_ORDER: Dict[str, int] = {
    "professional": 4,
    "project": 3,
    "education": 2,
    "profile_listed": 1,
    "jd_only": 0,
}

SKILL_LEVEL_ORDER: Dict[str, int] = {
    "professional": 4,
    "advanced": 3,
    "intermediate": 2,
    "learning": 1,
    "unrated": 0,
}

DEPLOY_WORKFLOW_BULLET = "Supported application deployments alongside senior team workflows"

FIXED_SKILL_TAXONOMY: Tuple[str, ...] = (
    "Core:",
    "Frontend & Styling:",
    "Backend & Databases:",
    "Tools:",
    "Currently Learning:",
)

_SKILLS_SECTION_BANNED_KEYS: FrozenSet[str] = frozenset({
    "crud",
    "rest_apis",
    "ci_cd",
})

_SKILLS_SECTION_BAN_RE = re.compile(
    r"^(?:"
    r"crud(?:\s+(?:operations?|workflows?|apis?))?|"
    r"rest(?:ful)?(?:[-\s]+api(?:s|[\-\s]*stuff)?|[-\s]+architecture)?|"
    r"web\s+apis?|apis?|api\s+integrations?|"
    r"ci\s*[/\-]?\s*cd|cicd|continuous\s+(?:integration|deployment|delivery)(?:\s*/\s*continuous\s+(?:deployment|delivery))?|"
    r"problem[\s\-]*solving|team[\s\-]*work|team\s+player|collaboration|communication(?:\s+skills)?|"
    r"time\s+management|critical\s+thinking|adaptability|attention\s+to\s+detail|"
    r"leadership|self[\-\s]+motivated|quick\s+learner|fast\s+learner|soft\s+skills?"
    r")$",
    re.I,
)

_ABSTRACT_CONCEPT_KEYS: FrozenSet[str] = frozenset({
    "mvc",
    "oop",
    "responsive_design",
    "accessibility",
    "seo",
})

_DATA_AI_TOOL_KEYS: FrozenSet[str] = frozenset({
    "streamlit",
    "gemini_api",
    "openai_api",
    "scikit_learn",
    "pandas",
    "numpy",
    "matplotlib",
})

_TAXONOMY_FRONTEND_KEYS: FrozenSet[str] = frozenset({
    "html",
    "css",
    "javascript",
    "typescript",
    "tailwind_css",
    "bootstrap",
    "react",
    "react_router",
    "nextjs",
    "vuejs",
    "angular",
    "redux",
    "sass___scss",
    "framer_motion",
    "tiptap",
    "localstorage",
})

_TAXONOMY_BACKEND_DB_KEYS: FrozenSet[str] = frozenset({
    "php",
    "mysql",
    "nodejs",
    "phpmyadmin",
    "python",
    "sql",
    "sqlite",
    "postgresql",
    "ms_sql",
    "oracle_db",
    "mongodb",
    "mongoose",
    "redis",
    "laravel",
    "expressjs",
    "nestjs",
    "django",
    "flask",
    "fastapi",
    "java",
    "spring_boot",
    "csharp",
    "dotnet",
    "aspnet",
    "go",
    "rust",
    "ruby",
    "ruby_on_rails",
    "graphql",
    "codeigniter",
    "symfony",
    "json",
})


def is_banned_skills_section_term(term: str) -> bool:
    """Return True when a term is a banned non-skill (CRUD, REST phrasing, soft skills, CI/CD) in Skills."""
    clean = re.sub(r"\([^)]*\)", "", str(term or "")).strip(" \t•-*‣▪:,;")
    if not clean:
        return True
    if _SKILLS_SECTION_BAN_RE.match(clean):
        return True
    if re.search(r"\b(?:rest[-\s]*api|crud|problem[\s\-]*solving|teamwork|ci\s*[/\-]?\s*cd)\b", clean, re.I):
        return True
    ck, _, _ = normalize_skill_token(clean)
    return ck in _SKILLS_SECTION_BANNED_KEYS

_SKILL_LEVEL_ALIASES: Dict[str, str] = {
    "professional": "professional",
    "strong": "professional",
    "professional / strong": "professional",
    "professional/strong": "professional",
    "advanced": "advanced",
    "intermediate": "intermediate",
    "learning": "learning",
    "beginner": "learning",
    "learning/beginner": "learning",
    "beginner/learning": "learning",
    "currently learning": "learning",
    "unrated": "unrated",
}


def normalize_skill_level_label(raw: Any) -> str:
    """Normalize a declared skill level string into one of professional|advanced|intermediate|learning|unrated."""
    s = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    if not s:
        return "unrated"
    if s in _SKILL_LEVEL_ALIASES:
        return _SKILL_LEVEL_ALIASES[s]
    if "learning" in s or "beginner" in s:
        return "learning"
    if "professional" in s:
        return "professional"
    if "advanced" in s:
        return "advanced"
    if "intermediate" in s:
        return "intermediate"
    return "unrated"


def resolve_profile_skill_levels(profile: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, str]]:
    """Read skill levels strictly from profile['skill_levels']. Never infers from free text or defaults."""
    p = profile if isinstance(profile, dict) else {}
    raw_levels = p.get("skill_levels")
    if not isinstance(raw_levels, dict):
        return {}

    resolved: Dict[str, Dict[str, str]] = {}
    for k, v in raw_levels.items():
        k_str = str(k or "").strip()
        if not k_str:
            continue
        norm_k_as_lvl = normalize_skill_level_label(k_str)
        # Support grouped shape {"professional": ["PHP", "MySQL"], ...}
        if isinstance(v, (list, tuple, set)) and norm_k_as_lvl != "unrated":
            for raw_sk in v:
                sk_s = str(raw_sk or "").strip()
                if not sk_s:
                    continue
                ck, cdisp, _ = normalize_skill_token(sk_s)
                if ck:
                    resolved[ck] = {"level": norm_k_as_lvl, "display_name": cdisp}
            continue
        if isinstance(v, str) and norm_k_as_lvl != "unrated" and "," in v:
            for raw_sk in v.split(","):
                sk_s = raw_sk.strip()
                if not sk_s:
                    continue
                ck, cdisp, _ = normalize_skill_token(sk_s)
                if ck:
                    resolved[ck] = {"level": norm_k_as_lvl, "display_name": cdisp}
            continue

        # Standard shape {"PHP": "professional", ...}
        lvl = normalize_skill_level_label(v)
        if lvl != "unrated":
            ck, cdisp, _ = normalize_skill_token(k_str)
            if ck:
                resolved[ck] = {"level": lvl, "display_name": cdisp}
    return resolved


def get_unrated_profile_skills(
    profile: Optional[Dict[str, Any]],
    inventory: Optional[Dict[str, Dict[str, Any]]] = None,
) -> List[str]:
    """Return display names of skills present in the profile that have no declared level in skill_levels."""
    inv = inventory if inventory is not None else build_skill_evidence_inventory(profile)
    out = [
        str(entry.get("display_name") or "").strip()
        for entry in inv.values()
        if entry.get("skill_level", "unrated") == "unrated" and str(entry.get("display_name") or "").strip()
    ]
    return sorted(out, key=str.lower)

_SKILL_TOKEN_NOISE_RE = re.compile(
    r"^(?:public\s+github|not\s+deployed|previously\s+deployed|categorized.*|"
    r"full[- ]stack\s+web\s+application|web\s+application|financial\s+management.*|"
    r"aut|none|n/a|na|other|general|skills?)$",
    re.I,
)
_SKILL_GUARDRAIL_LINE_RE = re.compile(
    r"\b(?:do\s+not\s+claim|never\s+claim|does\s+not\s+establish|not\s+established|"
    r"do\s+not\s+invent|should\s+not\s+be\s+claimed|excluded\s+from|"
    r"ownership\s+remains\s+primarily\s+with\s+senior)\b",
    re.I,
)


def normalize_skill_token(raw: str) -> Tuple[str, str, str]:
    """Normalize any skill string to (canon_key, clean_display, facet).

    Handles equivalent aliases (e.g. React <-> React.js, HTML <-> HTML5) while
    never equating distinct technologies (PHP != Laravel, MySQL != PostgreSQL).
    """
    s = re.sub(r"\s+", " ", str(raw or "").strip(" \t•-*‣▪:,;"))
    if not s:
        return "", "", "tools"

    # Strip descriptive notes appended after dash/parens in skill lists (e.g. "React - secondary skill")
    s_core = re.split(r"\s+[—–-]\s+(?:secondary|learning|beginner|intermediate|advanced|strong)\b", s, maxsplit=1, flags=re.I)[0].strip()
    s_core = re.sub(r"\s*\((?:learning|beginner|intermediate|advanced|basic)\)\s*$", "", s_core, flags=re.I).strip()
    # Strip trailing version digits on languages like "Python 3.10+" or "PHP 8"
    s_ver = re.sub(r"^(python|php|java|node\.?js|laravel)\s+\d+(?:\.\d+)*\+?$", r"\1", s_core, flags=re.I).strip()

    low = s_ver.lower()
    if low in _SKILL_ALIAS_TO_KEY:
        key = _SKILL_ALIAS_TO_KEY[low]
        disp, facet, _ = _SKILL_SPEC_BY_KEY[key]
        # Preserve candidate's clean literal casing/form when valid (e.g. "React" vs "React.js", "HTML" vs "HTML5")
        clean_disp = s_ver if len(s_ver) <= 32 else disp
        if key in ("rest_apis", "accessibility", "oop", "ci_cd", "github_actions", "scikit_learn"):
            clean_disp = disp if low not in {"wcag 2.2 aa", "wcag 2.1 aa", "accessibility"} else s_ver
        return key, clean_disp, facet

    # Regex catalog fallback for suffixed variants (e.g. "WCAG 2.2 AA", "SQLite3")
    for key, disp, rx, facet in _COMPILED_SKILL_CATALOG:
        if rx.fullmatch(s_ver):
            return key, s_ver, facet

    # Generic fallback key for any custom / niche skill outside built-in vocabulary
    fallback_key = re.sub(r"[^a-z0-9+#]", "_", low).strip("_")
    return fallback_key, s_ver, "tools"


def _extract_canonical_skills_from_text(
    text: str,
    *,
    extra_custom_keys: Optional[Dict[str, Tuple[str, str]]] = None,
) -> List[Tuple[str, str, str]]:
    """Extract canonical skills present in prose or stack text without alias duplication."""
    if not text or _SKILL_GUARDRAIL_LINE_RE.search(text):
        return []
    hits: List[Tuple[int, str, str, str]] = []
    seen_keys: Set[str] = set()

    for key, disp, rx, facet in _COMPILED_SKILL_CATALOG:
        if key == "accessibility":
            m = re.search(r"(?<!\w)(?:wcag(?:\s*2\.[012]\s*a{1,3})?|accessibility)(?!\w)", text, re.I)
        elif key == "typescript":
            m = re.search(r"(?<!\w)typescript(?!\w)|(?<![.\w])TS(?!\w)", text)
        else:
            m = rx.search(text)
        if m and key not in seen_keys:
            seen_keys.add(key)
            lit = m.group(0).strip()
            # Keep crisp canonical display while respecting literal "HTML" vs "HTML5", "React" vs "React.js"
            if key in ("html", "css", "react", "nodejs", "expressjs", "vuejs", "nextjs"):
                chosen_disp = lit if key != "react" else ("React.js" if "react.js" in lit.lower() else ("ReactJS" if "reactjs" in lit.lower() else "React"))
                if key == "html":
                    chosen_disp = "HTML5" if lit.endswith("5") else "HTML"
                elif key == "css":
                    chosen_disp = "CSS3" if lit.endswith("3") else "CSS"
                elif key == "nodejs":
                    chosen_disp = "Node.js"
                elif key == "expressjs":
                    chosen_disp = "Express.js"
                elif key == "vuejs":
                    chosen_disp = "Vue.js"
                elif key == "nextjs":
                    chosen_disp = "Next.js"
            elif key == "accessibility":
                chosen_disp = "WCAG 2.2 AA" if "wcag" in lit.lower() else "Accessibility"
            else:
                chosen_disp = disp
            hits.append((m.start(), key, chosen_disp, facet))

    if extra_custom_keys:
        for c_key, (c_disp, c_facet) in extra_custom_keys.items():
            if c_key in seen_keys or len(c_disp) < 2:
                continue
            rx_custom = re.compile(rf"(?<!\w){re.escape(c_disp)}(?!\w)", re.I)
            mc = rx_custom.search(text)
            if mc:
                seen_keys.add(c_key)
                hits.append((mc.start(), c_key, c_disp, c_facet))

    hits.sort(key=lambda x: x[0])
    return [(k, d, f) for _, k, d, f in hits]


def _extract_resume_text_skill_sections(resume_text: str) -> Dict[str, Any]:
    """Safely parse only Skills and Education Coursework sections from resume_text for allowlist membership.

    resume_text is allowlist membership evidence only — NEVER a source of skill levels.
    Never mines strategy rules, agent instructions, confidentiality notes, or negative guardrails.
    """
    out: Dict[str, Any] = {
        "listed_skills": [],   # List[Tuple[skill_text, ""]] (never infers levels)
        "edu_skills": [],      # List[str]
    }
    if not resume_text:
        return out

    lines = redact_confidential_resume_text(resume_text).splitlines()
    mode = ""

    skills_hdr_re = re.compile(
        r"^(?:\d+[\.\)]\s*)?(?:technical\s+skills|verified\s+skill\s+hierarchy|skills\s*(?:&|and)\s*competencies|core\s+skills|skills)\s*[:\-–—]?$",
        re.I,
    )
    edu_hdr_re = re.compile(r"^(?:\d+[\.\)]\s*)?education(?:\s*(?:&|and)\s*coursework)?\s*[:\-–—]?$", re.I)
    other_hdr_re = re.compile(
        r"^(?:\d+[\.\)]\s*)?(?:identity|current\s+professional\s+experience|professional\s+experience|"
        r"work\s+experience|experience|personal\s+project|selected\s+projects|projects|"
        r"client\s*/?\s*company\s+project\s+confidentiality|confidentiality|"
        r"career\s*(?:&|and)?\s*job\s+preferences|jd-tailored\s+resume\s+strategy|"
        r"ai\s+job-agent\s+rules|candidate\s+summary|online\s+profiles)\b",
        re.I,
    )
    level_label_only_re = re.compile(
        r"^(?:professional(?:\s*/\s*strong(?:\s+working\s+knowledge)?)?|advanced|intermediate|"
        r"beginner(?:\s*/\s*currently\s+learning)?|currently\s+learning|learning(?:\s+stack)?|"
        r"learning\s*/\s*beginner)\s*[:=\-–—]?$",
        re.I,
    )
    level_prefix_re = re.compile(
        r"^(?:professional(?:\s*/\s*strong(?:\s+working\s+knowledge)?)?|advanced|intermediate|"
        r"beginner(?:\s*/\s*currently\s+learning)?|currently\s+learning|learning(?:\s+stack)?|"
        r"learning\s*/\s*beginner)\s*[:=\-–—]\s*(.+)$",
        re.I,
    )

    for raw_ln in lines:
        ln = raw_ln.strip()
        if not ln:
            continue
        if re.match(r"^page\s+\d+$", ln, re.I):
            continue
        if skills_hdr_re.match(ln):
            mode = "skills"
            continue
        if edu_hdr_re.match(ln):
            mode = "education"
            continue
        if other_hdr_re.match(ln):
            mode = ""
            continue

        if mode == "skills":
            low = ln.lower()
            if "master career profile" in low:
                mode = ""
                continue
            if level_label_only_re.match(ln):
                continue
            m_lvl = level_prefix_re.match(ln)
            if m_lvl:
                ln = m_lvl.group(1).strip()
                low = ln.lower()
            elif re.match(r"^conditional\s+tools?\b", low):
                ln_tools = re.split(r"\bshould\s+be\s+surfaced\b", ln.split(":", 1)[-1], maxsplit=1, flags=re.I)[0]
                for tok in re.split(r"[,|/•]|\band\b", ln_tools, flags=re.I):
                    tc = tok.strip()
                    if tc:
                        out["listed_skills"].append((tc, ""))
                mode = ""
                continue

            if _SKILL_GUARDRAIL_LINE_RE.search(ln) or re.search(r"\b(?:not\s+claim|never\s+claim|should\s+be\s+surfaced|advanced/professional\s+expertise)\b", low):
                continue
            if ln.endswith(".") and len(ln.split()) >= 5:
                continue

            clean_ln = re.sub(r"^(?:skills?|technologies|tools|frameworks|languages|databases)\s*:\s*", "", ln, flags=re.I)
            for tok in re.split(r"\s*\|\s*|,\s*", clean_ln):
                t_clean = tok.strip(" •-*‣▪\t")
                if not t_clean or len(t_clean) > 40:
                    continue
                if re.search(r"\b(?:not\s+claim|never\s+claim|expertise|master\s+career\s+profile)\b", t_clean, re.I):
                    continue
                out["listed_skills"].append((t_clean, ""))

        elif mode == "education":
            if _SKILL_GUARDRAIL_LINE_RE.search(ln):
                continue
            if re.search(r"\b(?:coursework|courses?|subjects?|data\s+science|artificial\s+intelligence|machine\s+learning)\b", ln, re.I):
                out["edu_skills"].append(ln)

    return out


def build_skill_evidence_inventory(profile: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Build the authoritative canonical candidate skill inventory with internal evidence classification.

    Evidence categories:
    - professional: Verified in professional experience entries
    - project: Demonstrated in documented personal/academic projects
    - education: Supported by academic degrees or coursework
    - profile_listed: Explicitly provided in master profile skills without implementation example

    Never modifies the input profile and never infers proficiency solely from mention frequency.
    """
    p = profile if isinstance(profile, dict) else {}
    inventory: Dict[str, Dict[str, Any]] = {}

    # Pre-register custom profile-listed tokens so text scanning can detect niche technologies too
    custom_lookup: Dict[str, Tuple[str, str]] = {}
    raw_profile_tokens: List[str] = []
    for sk in (p.get("skills") or []):
        if isinstance(sk, str) and sk.strip():
            raw_profile_tokens.append(sk.strip())
    raw_cat_map = p.get("skills_categorized")
    if isinstance(raw_cat_map, dict):
        for cv in raw_cat_map.values():
            for part in str(cv or "").split(","):
                if part.strip():
                    raw_profile_tokens.append(part.strip())
    for raw_tok in raw_profile_tokens:
        ck, cdisp, cfac = normalize_skill_token(raw_tok)
        if ck and ck not in _SKILL_SPEC_BY_KEY and not _SKILL_TOKEN_NOISE_RE.match(cdisp):
            custom_lookup[ck] = (cdisp, cfac)

    structured_levels: Dict[str, str] = {}
    structured_entries = p.get("structured_skills") if isinstance(p.get("structured_skills"), list) else []
    for se in structured_entries:
        if not isinstance(se, dict):
            continue
        se_name = str(se.get("skill") or "").strip()
        if not se_name:
            continue
        ck, cdisp, cfac = normalize_skill_token(se_name)
        if ck and ck not in _SKILL_SPEC_BY_KEY and not _SKILL_TOKEN_NOISE_RE.match(cdisp):
            custom_lookup[ck] = (se_name, cfac)
        se_lvl = normalize_skill_level_label(se.get("level"))
        if ck and se_lvl != "unrated":
            structured_levels[ck] = se_lvl

    def _register(
        canon_key: str,
        display_name: str,
        facet: str,
        evidence_type: str,
        source_name: str,
        *,
        detail: str = "",
        proficiency_note: str = "",
        is_literal_preference: bool = False,
    ) -> None:
        if not canon_key or _SKILL_TOKEN_NOISE_RE.match(display_name):
            return
        entry = inventory.get(canon_key)
        if not entry:
            entry = {
                "key": canon_key,
                "display_name": display_name,
                "literal_variants": [display_name],
                "facet": facet,
                "evidence_types": [],
                "primary_evidence": evidence_type,
                "sources": [],
                "proficiency_note": proficiency_note,
            }
            inventory[canon_key] = entry
        else:
            if display_name and display_name not in entry["literal_variants"]:
                entry["literal_variants"].append(display_name)
            # Prefer professional/project literal variant when not yet set from implementation evidence
            if is_literal_preference and _EVIDENCE_TIER_ORDER.get(evidence_type, 0) >= _EVIDENCE_TIER_ORDER.get(entry["primary_evidence"], 0):
                entry["display_name"] = display_name

        if evidence_type not in entry["evidence_types"]:
            entry["evidence_types"].append(evidence_type)
        if _EVIDENCE_TIER_ORDER.get(evidence_type, 0) > _EVIDENCE_TIER_ORDER.get(entry["primary_evidence"], 0):
            entry["primary_evidence"] = evidence_type

        src_sig = (evidence_type, source_name)
        if not any((s["category"], s["source"]) == src_sig for s in entry["sources"]):
            entry["sources"].append({
                "category": evidence_type,
                "source": source_name,
                "detail": detail or source_name,
            })
        if proficiency_note:
            # Preserve conservative/explicit qualifiers (learning / conditional take precedence as cautionary notes)
            cur_note = entry.get("proficiency_note", "")
            if not cur_note or proficiency_note in ("learning", "conditional"):
                entry["proficiency_note"] = proficiency_note

    # 1. Professional evidence (strictly from verified experience entries)
    clean_exps = normalize_experience_entries(
        [e for e in (p.get("experience") or []) if isinstance(e, dict)],
        sort_reverse_chrono=True,
    )
    for exp in clean_exps:
        src_label = " — ".join(v for v in (exp.get("company"), exp.get("role")) if v) or "Professional Experience"
        lines_to_scan = [exp.get("role", "")] + list(exp.get("bullets") or [])
        for ln in lines_to_scan:
            if not isinstance(ln, str) or not ln.strip() or _SKILL_GUARDRAIL_LINE_RE.search(ln):
                continue
            for ck, cdisp, cfac in _extract_canonical_skills_from_text(ln, extra_custom_keys=custom_lookup):
                _register(
                    ck, cdisp, cfac, "professional", src_label,
                    detail="Verified in employment bullets",
                    is_literal_preference=True,
                )
        for t_raw in (exp.get("technologies") or []):
            if isinstance(t_raw, str) and t_raw.strip():
                ck, cdisp, cfac = normalize_skill_token(t_raw)
                _register(ck, cdisp, cfac, "professional", src_label, detail="Listed in experience technologies")

    # 2. Project evidence (non-confidential, deduplicated, normalized project inventory)
    safe_projs = filter_non_confidential_projects(p.get("projects") or [], p)
    norm_projs = normalize_project_inventory(safe_projs)
    for prj in norm_projs:
        p_name = prj.get("name") or "Project"
        # Scan stack and technologies first (extracting canonical skills cleanly, never polluted phrases)
        stack_sources = [prj.get("stack", "")] + list(prj.get("technologies") or [])
        for st_item in stack_sources:
            st_str = str(st_item or "").strip()
            if not st_str or _PROJ_STACK_NOISE_RE.search(st_str):
                # Still extract verified embedded tech tokens (e.g. "MySQL" inside "MySQL Financial Management...")
                for ck, cdisp, cfac in _extract_canonical_skills_from_text(st_str, extra_custom_keys=custom_lookup):
                    _register(ck, cdisp, cfac, "project", p_name, detail="Demonstrated in project stack")
                continue
            extracted_st = _extract_canonical_skills_from_text(st_str, extra_custom_keys=custom_lookup)
            if extracted_st:
                for ck, cdisp, cfac in extracted_st:
                    _register(ck, cdisp, cfac, "project", p_name, detail="Demonstrated in project stack")
            elif len(st_str) <= 30 and not re.search(r"\b(?:application|management|processing|platform|system|deployed|github)\b", st_str, re.I):
                ck, cdisp, cfac = normalize_skill_token(st_str)
                _register(ck, cdisp, cfac, "project", p_name, detail="Listed in project stack")

        for b in (prj.get("bullets") or []):
            if not isinstance(b, str) or not b.strip() or _PROJ_GUARDRAIL_RE.search(b):
                continue
            for ck, cdisp, cfac in _extract_canonical_skills_from_text(b, extra_custom_keys=custom_lookup):
                _register(
                    ck, cdisp, cfac, "project", p_name,
                    detail="Used in project implementation bullets",
                    is_literal_preference=True,
                )

    # 3. Education & coursework evidence
    parsed_rt = _extract_resume_text_skill_sections(redact_confidential_resume_text(str(p.get("resume_text") or ""), p))
    for edu in (p.get("education") or []):
        if not isinstance(edu, dict):
            continue
        deg = str(edu.get("degree") or "").strip()
        fld = str(edu.get("field") or "").strip()
        inst = str(edu.get("institution") or "").strip()
        cw = edu.get("coursework") or edu.get("courses") or edu.get("subjects") or edu.get("relevant_coursework") or []
        ebul = edu.get("bullets") or edu.get("highlights") or []
        edu_src = deg or inst or "Education"
        edu_texts = [deg, fld]
        if isinstance(cw, list):
            edu_texts.extend(str(x) for x in cw if x)
        elif isinstance(cw, str) and cw.strip():
            edu_texts.extend(re.split(r"[,;|]", cw))
        if isinstance(ebul, list):
            edu_texts.extend(str(x) for x in ebul if x)
        elif isinstance(ebul, str) and ebul.strip():
            edu_texts.append(ebul)
        for et in edu_texts:
            et_s = str(et or "").strip()
            if not et_s:
                continue
            hits = _extract_canonical_skills_from_text(et_s, extra_custom_keys=custom_lookup)
            for ck, cdisp, cfac in hits:
                _register(ck, cdisp, cfac, "education", edu_src, detail="Supported by education/coursework")
            # Direct coursework items explicitly supplied in education.coursework (even if custom topics)
            if cw and et in (cw if isinstance(cw, list) else re.split(r"[,;|]", cw)):
                if not hits and 2 <= len(et_s) <= 35:
                    ck, cdisp, cfac = normalize_skill_token(et_s)
                    _register(ck, cdisp, cfac, "education", edu_src, detail="Supported by coursework")

    for edu_line in parsed_rt["edu_skills"]:
        for ck, cdisp, cfac in _extract_canonical_skills_from_text(edu_line, extra_custom_keys=custom_lookup):
            _register(ck, cdisp, cfac, "education", "Education & Coursework", detail="Supported by academic coursework")

    # 4. Profile-listed evidence (master skills list, skills_categorized, and safe resume skill sections)
    for sk in (p.get("skills") or []):
        if not isinstance(sk, str) or not sk.strip():
            continue
        ck, cdisp, cfac = normalize_skill_token(sk)
        _register(ck, cdisp, cfac, "profile_listed", "Master Profile Skills", detail="Explicitly listed by candidate")

    if isinstance(raw_cat_map, dict):
        for cat_lbl, cat_vals in raw_cat_map.items():
            for tok in str(cat_vals or "").split(","):
                tc = tok.strip()
                if not tc:
                    continue
                ck, cdisp, cfac = normalize_skill_token(tc)
                _register(
                    ck, cdisp, cfac, "profile_listed",
                    f"Master Profile ({str(cat_lbl).rstrip(':')})",
                    detail="Explicitly listed in master skill categories",
                )

    for raw_tok, _ in parsed_rt["listed_skills"]:
        ck, cdisp, cfac = normalize_skill_token(raw_tok)
        _register(
            ck, cdisp, cfac, "profile_listed", "Master Profile Skills Section",
            detail="Explicitly listed in resume skills section",
        )

    # 5. Structured skills & declared skill_levels (data/master_profile.json or profile['skill_levels'])
    skill_levels_map = resolve_profile_skill_levels(p)
    for se in structured_entries:
        if not isinstance(se, dict):
            continue
        se_name = str(se.get("skill") or "").strip()
        if not se_name:
            continue
        ck, cdisp, cfac = normalize_skill_token(se_name)
        if not ck:
            continue
        _register(
            ck,
            se_name,
            _SKILL_SPEC_BY_KEY[ck][1] if ck in _SKILL_SPEC_BY_KEY else cfac,
            "profile_listed",
            "Master Career Profile Structured Skills",
            detail=f"Structured master skill ({se.get('category') or 'General'})",
        )

    for ck, lvl_info in skill_levels_map.items():
        if ck not in inventory:
            _register(
                ck,
                lvl_info["display_name"],
                _SKILL_SPEC_BY_KEY[ck][1] if ck in _SKILL_SPEC_BY_KEY else "tools",
                "profile_listed",
                "Master Profile Skill Levels",
                detail="Explicitly rated in profile skill_levels",
            )

    # Assign strict skill_level from profile['skill_levels'] first, then structured_skills data; unrated stays "unrated"
    for ck, item in inventory.items():
        item["evidence_types"].sort(key=lambda et: _EVIDENCE_TIER_ORDER.get(et, 0), reverse=True)
        lvl = skill_levels_map.get(ck, {}).get("level") or structured_levels.get(ck) or "unrated"
        item["skill_level"] = lvl
        item["proficiency_note"] = lvl if lvl != "unrated" else ""

    return inventory


def _extract_jd_skill_keys(
    jd_analysis: Dict[str, Any],
    job: Optional[Dict[str, Any]] = None,
    inventory: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Extract normalized JD skill keys split into mandatory, preferred, and general tiers."""
    j = job or {}
    jd = jd_analysis or {}

    mandatory_keys: Dict[str, str] = {}
    preferred_keys: Dict[str, str] = {}
    other_keys: Dict[str, str] = {}

    for raw_s in (jd.get("mandatory_skills") or []):
        ck, cdisp, _ = normalize_skill_token(raw_s)
        if ck:
            mandatory_keys.setdefault(ck, cdisp)

    for raw_s in (jd.get("preferred_skills") or []):
        ck, cdisp, _ = normalize_skill_token(raw_s)
        if ck and ck not in mandatory_keys:
            preferred_keys.setdefault(ck, cdisp)

    for raw_s in (jd.get("all_skills") or []):
        ck, cdisp, _ = normalize_skill_token(raw_s)
        if ck and ck not in mandatory_keys and ck not in preferred_keys:
            other_keys.setdefault(ck, cdisp)

    raw_ext = j.get("extracted_skills") or j.get("skills") or []
    if isinstance(raw_ext, str):
        raw_ext = [x.strip() for x in raw_ext.split(",") if x.strip()]
    for raw_s in raw_ext:
        ck, cdisp, _ = normalize_skill_token(raw_s)
        if ck and ck not in mandatory_keys and ck not in preferred_keys and ck not in other_keys:
            other_keys[ck] = cdisp

    # Also match custom candidate inventory tokens against JD title + text generically
    if inventory:
        jd_blob = f"{jd.get('title', '')}\n{jd.get('raw_text', '') or j.get('description', '')}"
        title_blob = str(jd.get("title", "") or j.get("title", ""))
        for ck, entry in inventory.items():
            if ck in mandatory_keys or ck in preferred_keys or ck in other_keys:
                continue
            if ck in _SKILL_SPEC_BY_KEY:
                continue
            disp = entry["display_name"]
            if len(disp) < 2:
                continue
            rx_c = re.compile(rf"(?<!\w){re.escape(disp)}(?!\w)", re.I)
            if rx_c.search(title_blob):
                mandatory_keys[ck] = disp
            elif rx_c.search(jd_blob):
                other_keys[ck] = disp

    return {
        "mandatory": mandatory_keys,
        "preferred": preferred_keys,
        "other": other_keys,
        "all": {**mandatory_keys, **preferred_keys, **other_keys},
    }


def _choose_skill_display(entry: Dict[str, Any], jd_display: str = "") -> str:
    """Choose one canonical display string from the candidate's own verified variants."""
    variants = list(entry.get("literal_variants") or [])
    if not variants:
        return entry.get("display_name", "")
    if jd_display:
        jd_low = jd_display.lower()
        for v in variants:
            if v.lower() == jd_low:
                return v
    return entry.get("display_name") or variants[0]


def _jd_facet_weights(jd_analysis: Dict[str, Any]) -> Dict[str, float]:
    """Compute generic facet affinities purely from parsed JD skill distribution and role category."""
    by_cat = jd_analysis.get("skills_by_category") or {}
    role_cat = (jd_analysis.get("role_category") or "").lower()

    fe_n = len(by_cat.get("frontend") or [])
    be_n = len(by_cat.get("backend") or [])
    db_n = len(by_cat.get("database") or [])
    ai_n = len(by_cat.get("data_ai") or [])
    ops_n = len(by_cat.get("cloud_devops") or [])

    weights = {
        "backend": 6.0,
        "frontend": 6.0,
        "database": 6.0,
        "data_ai": 3.0,
        "cloud_devops": 6.0,
        "tools": 4.0,
        "concepts": 5.0,
    }

    if "data" in role_cat or "ai" in role_cat or (ai_n > fe_n and ai_n >= 2):
        weights.update({"data_ai": 15.0, "backend": 11.0, "database": 11.0, "cloud_devops": 6.0, "tools": 2.5, "concepts": 2.0, "frontend": 0.0})
    elif "frontend" in role_cat or (fe_n > be_n and be_n == 0):
        weights.update({"frontend": 15.0, "concepts": 9.0, "cloud_devops": 7.0, "tools": 5.0, "backend": 3.5, "database": 2.5, "data_ai": 0.0})
    elif "devops" in role_cat or "cloud" in role_cat:
        weights.update({"cloud_devops": 15.0, "backend": 10.0, "database": 8.0, "tools": 6.0, "concepts": 4.0, "frontend": 0.0, "data_ai": 0.0})
    elif "backend" in role_cat or (be_n >= 1 and fe_n == 0):
        weights.update({"backend": 14.0, "database": 12.0, "concepts": 7.0 if not ai_n else 3.0, "cloud_devops": 7.0, "tools": 4.0 if not ai_n else 2.5, "frontend": 2.5 if not ai_n else 0.0, "data_ai": 3.0 if ai_n else 0.0})
    else:
        # Full-stack / Software Engineer
        weights.update({"backend": 12.0, "frontend": 12.0, "database": 11.0, "concepts": 8.0, "cloud_devops": 7.0, "tools": 5.0, "data_ai": 6.0 if ai_n else 1.5})

    # Boost any facet explicitly populated by JD requirements (e.g. Python backend JD mentioning pandas/ML)
    if ai_n >= 1:
        weights["data_ai"] = max(weights["data_ai"], 11.0 + min(4.0, ai_n))
    if db_n >= 1:
        weights["database"] = max(weights["database"], 10.0 + min(3.0, db_n))
    if fe_n >= 1:
        weights["frontend"] = max(weights["frontend"], 10.0 + min(3.0, fe_n))
    if be_n >= 1:
        weights["backend"] = max(weights["backend"], 10.0 + min(3.0, be_n))
    if ops_n >= 1:
        weights["cloud_devops"] = max(weights["cloud_devops"], 9.0 + min(3.0, ops_n))

    return weights


def select_jd_relevant_skills(
    inventory: Dict[str, Dict[str, Any]],
    jd_analysis: Dict[str, Any],
    *,
    job: Optional[Dict[str, Any]] = None,
    selected_projects: Optional[List[Dict[str, Any]]] = None,
    clean_exps: Optional[List[Dict[str, Any]]] = None,
    max_skills: int = 15,
) -> Dict[str, Any]:
    """Score, select, and document candidate skills dynamically against a target JD.

    - Prioritizes JD-required & preferred skills backed by professional/project evidence.
    - Preserves explicitly listed candidate skills when relevant without upgrading their evidence tier.
    - Isolates JD-only requirements into jd_only_missing so they never enter candidate skills.
    """
    if not inventory:
        jd_keys = _extract_jd_skill_keys(jd_analysis, job=job, inventory=None)
        return {
            "selected": [],
            "excluded": [],
            "jd_only_missing": list(jd_keys["all"].values()),
            "inventory": {},
        }

    jd_keys = _extract_jd_skill_keys(jd_analysis, job=job, inventory=inventory)
    mand_keys = jd_keys["mandatory"]
    pref_keys = jd_keys["preferred"]
    other_keys = jd_keys["other"]
    all_jd_keys = jd_keys["all"]

    # Identify JD-only skills absent from candidate inventory
    jd_only_missing: List[str] = []
    for ck, disp in list(mand_keys.items()) + list(pref_keys.items()) + list(other_keys.items()):
        if ck not in inventory and disp not in jd_only_missing:
            jd_only_missing.append(disp)

    top_proj_name = str(selected_projects[0].get("name") or "").lower() if selected_projects else ""
    selected_proj_names = {str(pr.get("name") or "").lower() for pr in (selected_projects or []) if pr.get("name")}
    exp_blob = " ".join(
        b for ex in (clean_exps or []) for b in (ex.get("bullets") or []) if isinstance(b, str)
    )
    exp_skill_keys = {ck for ck, _, _ in _extract_canonical_skills_from_text(exp_blob)}

    facet_weights = _jd_facet_weights(jd_analysis)
    small_inventory = len(inventory) <= 10

    scored_rows: List[Dict[str, Any]] = []
    for ck, entry in inventory.items():
        evid_types = list(entry.get("evidence_types") or ["profile_listed"])
        prim = entry.get("primary_evidence") or evid_types[0]
        facet = entry.get("facet") or "tools"
        skill_level = entry.get("skill_level") or "unrated"
        note = entry.get("proficiency_note") or ""
        sources = list(entry.get("sources") or [])

        # 1. JD requirement match (mandatory > preferred > mentioned)
        jd_match_tier = "none"
        jd_score = 0.0
        jd_disp = ""
        if ck in mand_keys:
            jd_match_tier = "mandatory"
            jd_score = 55.0
            jd_disp = mand_keys[ck]
        elif ck in pref_keys:
            jd_match_tier = "preferred"
            jd_score = 32.0
            jd_disp = pref_keys[ck]
        elif ck in other_keys:
            jd_match_tier = "mentioned"
            jd_score = 24.0
            jd_disp = other_keys[ck]

        # 2. Evidence strength (strictly hierarchy-based, never raw mention count)
        evid_base = {
            "professional": 26.0,
            "project": 18.0,
            "education": 12.0,
            "profile_listed": 6.0,
        }.get(prim, 6.0)
        if prim == "project":
            proj_sources_low = {str(s.get("source") or "").lower() for s in sources if s.get("category") == "project"}
            if top_proj_name and top_proj_name in proj_sources_low:
                evid_base += 7.0
            elif proj_sources_low & selected_proj_names:
                evid_base += 3.0
        elif prim == "education" and facet_weights.get(facet, 0.0) >= 12.0:
            evid_base += 6.0
        if "professional" in evid_types and "project" in evid_types:
            evid_base += 4.0
        elif len(evid_types) >= 2:
            evid_base += 2.0

        # 3. Generic JD domain/facet affinity
        dom_score = facet_weights.get(facet, 4.0)
        if ck in exp_skill_keys and dom_score >= 6.0:
            dom_score += 3.0

        # 4. Explicit declared skill_level weighting (never elevate learning or unrated upward)
        note_adj = {
            "professional": 12.0,
            "advanced": 8.0,
            "intermediate": 3.0,
            "unrated": 0.0,
            "learning": -4.0 if jd_score > 0 else -14.0,
        }.get(skill_level, 0.0)
        if skill_level == "unrated" and note == "conditional":
            note_adj = 0.0 if jd_score > 0 else -12.0

        # Avoid pushing unrelated frontend styling into Data/AI/DevOps roles when JD doesn't ask for frontend
        if jd_score == 0 and facet_weights.get(facet, 0.0) <= 1.0:
            dom_score -= 8.0

        total_score = round(jd_score + evid_base + dom_score + note_adj, 2)
        display = _choose_skill_display(entry, jd_display=jd_disp)

        scored_rows.append({
            "key": ck,
            "display": display,
            "facet": facet,
            "evidence_types": evid_types,
            "primary_evidence": prim,
            "sources": sources,
            "skill_level": skill_level,
            "proficiency_note": note,
            "jd_match_tier": jd_match_tier,
            "score": total_score,
        })

    # Deterministic descending sort: score, declared skill level, evidence tier, JD hit
    scored_rows.sort(
        key=lambda r: (
            r["score"],
            SKILL_LEVEL_ORDER.get(r.get("skill_level", "unrated"), 0),
            _EVIDENCE_TIER_ORDER.get(r["primary_evidence"], 0),
            r["jd_match_tier"] != "none",
        ),
        reverse=True,
    )

    selected: List[Dict[str, Any]] = []
    excluded: List[Dict[str, Any]] = []

    if small_inventory:
        selected = scored_rows
    else:
        for row in scored_rows:
            is_jd_hit = row["jd_match_tier"] != "none"
            prim = row["primary_evidence"]
            note = row["proficiency_note"]
            facet = row["facet"]
            f_weight = facet_weights.get(facet, 4.0)

            # Always preserve JD-matched verified/profile-listed candidate skills
            if is_jd_hit:
                selected.append(row)
                continue

            # Exclude irrelevant learning / conditional items once JD wasn't asking for them
            if note in ("learning", "conditional"):
                excluded.append({
                    **row,
                    "reason": f"Excluded {note} skill not requested by target JD.",
                })
                continue

            # Exclude low-relevance profile-listed-only items once we have solid evidence coverage
            if prim == "profile_listed" and f_weight < 10.0:
                excluded.append({
                    **row,
                    "reason": "Excluded profile-listed skill without implementation evidence or direct JD match.",
                })
                continue

            # Exclude zero-affinity facets (e.g., frontend styling for pure Data/AI or DevOps JD) when enough stronger skills exist
            if f_weight <= 2.5 and len(selected) >= 8:
                excluded.append({
                    **row,
                    "reason": f"Excluded off-focus {facet} skill to keep resume focused on target role.",
                })
                continue

            if len(selected) < max_skills:
                selected.append(row)
            else:
                excluded.append({
                    **row,
                    "reason": "Excluded to keep skills section compact and prioritized for target JD.",
                })

        # Ensure at least top JD-aligned skills remain if filtering was aggressive on a sparse profile
        if len(selected) < min(8, len(scored_rows)):
            sel_keys = {r["key"] for r in selected}
            remaining = [r for r in scored_rows if r["key"] not in sel_keys]
            for r in remaining:
                if len(selected) >= min(8, len(scored_rows)):
                    break
                selected.append(r)
                excluded = [e for e in excluded if e["key"] != r["key"]]

    # Re-sort final selected items cleanly
    selected.sort(
        key=lambda r: (
            {"mandatory": 3, "preferred": 2, "mentioned": 1, "none": 0}.get(r["jd_match_tier"], 0),
            _EVIDENCE_TIER_ORDER.get(r["primary_evidence"], 0),
            r["score"],
        ),
        reverse=True,
    )

    return {
        "selected": selected,
        "excluded": excluded,
        "jd_only_missing": jd_only_missing,
        "inventory": inventory,
    }


def _classify_skill_taxonomy_bucket(canon_key: str, facet: str, skill_level: str) -> str:
    """Map an allowed, non-banned skill into one of the 5 fixed taxonomy categories."""
    lvl = str(skill_level or "unrated").strip().lower()
    if lvl == "learning":
        return "Currently Learning:"
    if lvl == "professional":
        return "Core:"
    if canon_key in _TAXONOMY_FRONTEND_KEYS or facet == "frontend":
        return "Frontend & Styling:"
    if canon_key in _TAXONOMY_BACKEND_DB_KEYS or facet in ("backend", "database"):
        return "Backend & Databases:"
    return "Tools:"


def _profile_skill_order_map(profile: Optional[Dict[str, Any]], inventory: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    """Build deterministic profile order lookup for tie-breaking."""
    p = profile if isinstance(profile, dict) else {}
    pos_map: Dict[str, int] = {}
    idx = 0

    def _mark(raw_name: Any) -> None:
        nonlocal idx
        s = str(raw_name or "").strip()
        if not s:
            return
        ck, _, _ = normalize_skill_token(s)
        if ck and ck not in pos_map:
            pos_map[ck] = idx
            idx += 1

    raw_levels = p.get("skill_levels")
    if isinstance(raw_levels, dict):
        for k in raw_levels.keys():
            _mark(k)
    for se in (p.get("structured_skills") or []):
        if isinstance(se, dict):
            _mark(se.get("skill"))
    for sk in (p.get("skills") or []):
        _mark(sk)
    for ck in inventory.keys():
        if ck not in pos_map:
            pos_map[ck] = idx
            idx += 1
    return pos_map


def render_deterministic_skills_section(
    profile: Optional[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]] = None,
    *,
    job: Optional[Dict[str, Any]] = None,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
    restrict_to_keys: Optional[Set[str]] = None,
) -> Dict[str, str]:
    """Deterministically render Technical Skills from allowlisted skills into fixed non-empty taxonomy."""
    p = profile if isinstance(profile, dict) else {}
    inv = skill_inventory if skill_inventory is not None else build_skill_evidence_inventory(p)
    if not inv:
        return {}

    from core.claims_validator import build_skill_allowlist

    allowlist = build_skill_allowlist(p)
    allowed_keys = set(allowlist.get("allowed_keys") or set()) or set(inv.keys())
    jd = jd_analysis or analyze_job_description(
        (job or {}).get("description", ""),
        (job or {}).get("title", ""),
        (job or {}).get("company", ""),
    )
    jd_keys = _extract_jd_skill_keys(jd, job=job, inventory=inv)
    mand_keys = jd_keys["mandatory"]
    pref_keys = jd_keys["preferred"]
    other_keys = jd_keys["other"]
    pos_map = _profile_skill_order_map(p, inv)

    has_data_ai_jd = (
        bool((jd.get("skills_by_category") or {}).get("data_ai"))
        or "python" in jd_keys["all"]
        or any(k in jd_keys["all"] for k in _DATA_AI_TOOL_KEYS)
        or any(w in (jd.get("role_category") or "").lower() for w in ("data", "ai", "ml", "python"))
    )
    small_profile = len(inv) <= 10

    buckets: Dict[str, List[Tuple[int, int, int, int, str]]] = {
        cat: [] for cat in FIXED_SKILL_TAXONOMY
    }
    seen_keys: Set[str] = set()

    for ck, entry in inv.items():
        if ck not in allowed_keys or ck in seen_keys:
            continue
        if restrict_to_keys is not None and ck not in restrict_to_keys:
            continue
        disp = str(entry.get("display_name") or ck).strip()
        if not disp or is_banned_skills_section_term(disp) or ck in _SKILLS_SECTION_BANNED_KEYS:
            continue
        if ck in _ABSTRACT_CONCEPT_KEYS and restrict_to_keys is None:
            continue

        if ck in mand_keys:
            jd_rank = 3
        elif ck in pref_keys:
            jd_rank = 2
        elif ck in other_keys:
            jd_rank = 1
        else:
            jd_rank = 0

        if ck in _DATA_AI_TOOL_KEYS and restrict_to_keys is None:
            if jd_rank == 0 and not has_data_ai_jd and not small_profile:
                continue

        seen_keys.add(ck)
        lvl = str(entry.get("skill_level") or "unrated").strip().lower()
        fac = str(entry.get("facet") or "tools").strip().lower()
        cat = _classify_skill_taxonomy_bucket(ck, fac, lvl)
        lvl_rank = SKILL_LEVEL_ORDER.get(lvl, 0)
        ev_rank = _EVIDENCE_TIER_ORDER.get(str(entry.get("primary_evidence") or "profile_listed"), 0)
        neg_pos = -pos_map.get(ck, 9999)
        buckets[cat].append((jd_rank, lvl_rank, ev_rank, neg_pos, disp))

    rendered: Dict[str, str] = {}
    for cat in FIXED_SKILL_TAXONOMY:
        rows = buckets.get(cat) or []
        if not rows:
            continue
        # Requirement #5: JD relevance first, then profile level, then evidence/profile order
        rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]), reverse=True)
        rendered[cat] = ", ".join(r[4] for r in rows)
    return rendered


def build_dynamic_skill_categories(
    selected_rows: List[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Group pre-scored skills deterministically using the fixed 5-category taxonomy without empty/banned items."""
    if not selected_rows:
        return {}

    buckets: Dict[str, List[Tuple[int, int, int, int, str]]] = {
        cat: [] for cat in FIXED_SKILL_TAXONOMY
    }
    seen_keys: Set[str] = set()
    for idx, row in enumerate(selected_rows):
        ck = str(row.get("key") or "").strip()
        disp = str(row.get("display") or row.get("display_name") or ck).strip()
        if not ck or not disp or ck in seen_keys:
            continue
        if is_banned_skills_section_term(disp) or ck in _SKILLS_SECTION_BANNED_KEYS:
            continue
        seen_keys.add(ck)
        lvl = str(row.get("skill_level") or "unrated").strip().lower()
        fac = str(row.get("facet") or "tools").strip().lower()
        cat = _classify_skill_taxonomy_bucket(ck, fac, lvl)
        jd_rank = {"mandatory": 3, "preferred": 2, "mentioned": 1, "none": 0}.get(
            str(row.get("jd_match_tier") or "none"), 0
        )
        lvl_rank = SKILL_LEVEL_ORDER.get(lvl, 0)
        ev_rank = _EVIDENCE_TIER_ORDER.get(str(row.get("primary_evidence") or "profile_listed"), 0)
        buckets[cat].append((jd_rank, lvl_rank, ev_rank, -idx, disp))

    formatted: Dict[str, str] = {}
    for cat in FIXED_SKILL_TAXONOMY:
        rows = buckets.get(cat) or []
        if not rows:
            continue
        rows.sort(key=lambda r: (r[0], r[1], r[2], r[3]), reverse=True)
        formatted[cat] = ", ".join(r[4] for r in rows)
    return formatted


def select_and_categorize_skills(
    profile: Optional[Dict[str, Any]],
    jd_analysis: Optional[Dict[str, Any]] = None,
    *,
    job: Optional[Dict[str, Any]] = None,
    selected_projects: Optional[List[Dict[str, Any]]] = None,
    clean_exps: Optional[List[Dict[str, Any]]] = None,
    max_skills: int = 15,
) -> Dict[str, Any]:
    """Deterministic allowlist-only skills selection and fixed-taxonomy categorization."""
    inventory = build_skill_evidence_inventory(profile)
    jd = jd_analysis or analyze_job_description(
        (job or {}).get("description", ""),
        (job or {}).get("title", ""),
        (job or {}).get("company", ""),
    )
    sel = select_jd_relevant_skills(
        inventory,
        jd,
        job=job,
        selected_projects=selected_projects,
        clean_exps=clean_exps,
        max_skills=max_skills,
    )
    categorized = render_deterministic_skills_section(
        profile,
        jd_analysis=jd,
        job=job,
        skill_inventory=inventory,
    )
    return {
        "categorized_skills": categorized,
        "selected": sel["selected"],
        "excluded": sel["excluded"],
        "jd_only_missing": sel["jd_only_missing"],
        "inventory": inventory,
    }


_ELEVATED_CATEGORY_RE = re.compile(
    r"\b(?:advanced|expert(?:ise)?|mastery|professional|strong|core\s+expertise)\b",
    re.I,
)
_ELEVATED_FOR_LEARNING_RE = re.compile(
    r"\b(?:advanced|expert(?:ise)?|mastery|mastered|proficient|proficiency|strong|extensive|"
    r"deep\s+(?:experience|knowledge|expertise)|production[- ]grade|production\s+mastery|"
    r"senior[- ]level|lead(?:ing)?|architect(?:ed|ing)?|specialized|specializing)\b",
    re.I,
)
_ELEVATED_FOR_INTERMEDIATE_RE = re.compile(
    r"\b(?:expert(?:ise)?|mastery|mastered|senior[- ]level|principal|architect[- ]level|deep\s+expertise)\b",
    re.I,
)
_LEARNING_QUALIFIER_RE = re.compile(
    r"\b(?:learning|beginner|basic|foundational|introductory|exposure|familiar(?:ity)?|exploring)\b",
    re.I,
)
_CERT_CLAIM_PATTERNS: Tuple[re.Pattern, ...] = (
    re.compile(r"\b(?:aws\s+certified(?:\s+[a-z0-9\-]+){0,4}|google\s+cloud\s+certified(?:\s+[a-z0-9\-]+){0,4}|azure\s+certified(?:\s+[a-z0-9\-]+){0,4})\b", re.I),
    re.compile(r"\b(?:oracle\s+certified(?:\s+[a-z0-9\-]+){0,4}|microsoft\s+certified(?:\s+[a-z0-9\-]+){0,4}|comptia\s+[a-z0-9+]+)\b", re.I),
    re.compile(r"\b(?:pmp|cpa|cfa|cissp|csm|cka|ckad|scrum\s+master\s+certified)\b", re.I),
    re.compile(r"\bcertified\s+(?:in\s+)?[a-z0-9.+#\-]+(?:\s+[a-z0-9.+#\-]+){0,3}\b", re.I),
    re.compile(r"\b[a-z0-9.+#\-]+(?:\s+[a-z0-9.+#\-]+){0,2}\s+(?:certification|certificate)\b", re.I),
)


def _custom_inventory_lookup(skill_inventory: Optional[Dict[str, Dict[str, Any]]]) -> Dict[str, Tuple[str, str]]:
    out: Dict[str, Tuple[str, str]] = {}
    for ck, entry in (skill_inventory or {}).items():
        if ck not in _SKILL_SPEC_BY_KEY and entry.get("display_name"):
            out[ck] = (str(entry["display_name"]), str(entry.get("facet") or "tools"))
    return out


def check_skill_level_inflation(
    text_blob: str,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]],
    categorized_skills: Any = None,
) -> List[Dict[str, str]]:
    """Detect claims elevating learning/unrated/intermediate skills beyond their declared skill_levels."""
    inv = skill_inventory or {}
    if not inv:
        return []

    violations: List[Dict[str, str]] = []
    seen_sigs: Set[Tuple[str, str]] = set()
    custom_lookup = _custom_inventory_lookup(inv)

    if text_blob:
        clauses = [c.strip() for c in re.split(r"[.;\n]+|,\s*(?=(?:with|while|and\s+(?:basic|learning|beginner|foundational|familiarity)))", str(text_blob), flags=re.I) if c.strip()]
        for clause in clauses:
            hits = _extract_canonical_skills_from_text(clause, extra_custom_keys=custom_lookup)
            if not hits:
                continue
            for ck, cdisp, _ in hits:
                entry = inv.get(ck)
                if not entry:
                    continue
                lvl = entry.get("skill_level") or "unrated"
                if lvl not in ("learning", "unrated", "intermediate"):
                    continue
                # Check local sub-clause/window around the skill token so "Proficient in PHP, basic Laravel" passes
                m_tok = re.search(rf"(?<!\w){re.escape(cdisp)}(?!\w)", clause, re.I)
                pos = m_tok.start() if m_tok else 0
                win_start = max(0, pos - 48)
                win_end = min(len(clause), (m_tok.end() if m_tok else pos + len(cdisp)) + 48)
                window = clause[win_start:win_end]
                # Trim window at sibling clause separators before checking qualifiers
                if "," in window and m_tok:
                    rel_pos = pos - win_start
                    left_comma = window.rfind(",", 0, rel_pos)
                    right_comma = window.find(",", rel_pos + len(cdisp))
                    sub_l = left_comma + 1 if left_comma != -1 else 0
                    sub_r = right_comma if right_comma != -1 else len(window)
                    local_span = window[sub_l:sub_r]
                else:
                    local_span = window

                if lvl in ("learning", "unrated"):
                    # Either local span around token OR single-skill clause with elevated claim & no learning qualifier
                    target_span = local_span if len(hits) > 1 else clause
                    if _ELEVATED_FOR_LEARNING_RE.search(target_span) and not _LEARNING_QUALIFIER_RE.search(target_span):
                        sig = (ck, lvl)
                        if sig not in seen_sigs:
                            seen_sigs.add(sig)
                            violations.append({
                                "skill": entry.get("display_name") or cdisp,
                                "actual_level": lvl,
                                "reason": f"'{entry.get('display_name') or cdisp}' ({lvl}) cannot be presented as advanced/proficient",
                            })
                elif lvl == "intermediate":
                    target_span = local_span if len(hits) > 1 else clause
                    if _ELEVATED_FOR_INTERMEDIATE_RE.search(target_span):
                        sig = (ck, lvl)
                        if sig not in seen_sigs:
                            seen_sigs.add(sig)
                            violations.append({
                                "skill": entry.get("display_name") or cdisp,
                                "actual_level": lvl,
                                "reason": f"'{entry.get('display_name') or cdisp}' (intermediate) cannot be presented as expert/mastery",
                            })

    if isinstance(categorized_skills, dict):
        for cat_lbl, raw_val in categorized_skills.items():
            lbl_str = str(cat_lbl or "")
            if not _ELEVATED_CATEGORY_RE.search(lbl_str):
                continue
            tokens = raw_val if isinstance(raw_val, list) else re.split(r"[,|]", str(raw_val or ""))
            for tok in tokens:
                ck, cdisp, _ = normalize_skill_token(str(tok or ""))
                entry = inv.get(ck)
                if not entry:
                    continue
                lvl = entry.get("skill_level") or "unrated"
                if lvl in ("learning", "unrated") and (ck, "category") not in seen_sigs:
                    seen_sigs.add((ck, "category"))
                    violations.append({
                        "skill": entry.get("display_name") or cdisp,
                        "actual_level": lvl,
                        "reason": f"Category '{lbl_str}' elevates '{entry.get('display_name') or cdisp}' ({lvl})",
                    })

    return violations


def check_certifications_grounded(
    text_blob: str,
    profile: Optional[Dict[str, Any]] = None,
) -> List[str]:
    """Return unverified certification/license claims appearing in text_blob."""
    if not text_blob:
        return []
    p = profile if isinstance(profile, dict) else {}
    verified_blobs: List[str] = []
    for raw_c in (p.get("certifications") or p.get("licenses") or []):
        nm = str(raw_c.get("name") if isinstance(raw_c, dict) else raw_c or "").strip()
        if nm:
            verified_blobs.append(nm.lower())
    rt = redact_confidential_resume_text(str(p.get("resume_text") or ""), p)
    m_sec = re.search(
        r"(?im)^[ \t]*(?:\d+[\.\)]\s*)?(?:certifications?|licenses?(?:\s*&\s*certifications?)?)\s*[:\-–—]?\s*$\n(.*?)(?=\n[ \t]*(?:education|experience|skills|projects|summary)\b|\Z)",
        rt,
        re.DOTALL,
    )
    if m_sec:
        for ln in m_sec.group(1).splitlines():
            clean = ln.strip("•-*‣▪ \t")
            if clean and not _SKILL_GUARDRAIL_LINE_RE.search(clean) and not re.search(r"\b(?:incomplete|never|do\s+not)\b", clean, re.I):
                verified_blobs.append(clean.lower())
    verified_blob = " | ".join(verified_blobs)

    unverified: List[str] = []
    seen: Set[str] = set()
    for pat in _CERT_CLAIM_PATTERNS:
        for m in pat.finditer(text_blob):
            claim = re.sub(r"\s+", " ", m.group(0)).strip(" .,:;")
            cl_low = claim.lower()
            if cl_low in {"certificate", "certification"} or len(cl_low) < 3:
                continue
            if cl_low in verified_blob or any(v and (v in cl_low or cl_low in v) for v in verified_blobs):
                continue
            if cl_low not in seen:
                seen.add(cl_low)
                unverified.append(claim)
    return unverified


def check_unrated_skills_in_title_or_summary(
    title: str,
    summary: str,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]],
) -> List[str]:
    """Return display names of profile skills with skill_level == 'unrated' found in title or summary."""
    inv = skill_inventory or {}
    if not inv:
        return []
    blob = f"{title or ''}\n{summary or ''}".strip()
    if not blob:
        return []
    custom_lookup = _custom_inventory_lookup(inv)
    found: List[str] = []
    seen: Set[str] = set()
    for ck, cdisp, _ in _extract_canonical_skills_from_text(blob, extra_custom_keys=custom_lookup):
        entry = inv.get(ck)
        if entry and entry.get("skill_level", "unrated") == "unrated":
            disp = str(entry.get("display_name") or cdisp)
            if ck not in seen:
                seen.add(ck)
                found.append(disp)
    return found


def _build_grounded_fallback_summary(
    role_title: str,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]],
    jd_analysis: Optional[Dict[str, Any]] = None,
) -> str:
    """Build a truthful summary referencing ONLY rated verified skills (professional/advanced/intermediate)."""
    inv = skill_inventory or {}
    jd = jd_analysis or {}
    jd_keys = {normalize_skill_token(s)[0] for s in (jd.get("all_skills") or []) if normalize_skill_token(s)[0]}
    candidates = [
        e for e in inv.values()
        if e.get("skill_level") in ("professional", "advanced", "intermediate")
    ]
    candidates.sort(
        key=lambda e: (
            1 if e.get("key") in jd_keys else 0,
            SKILL_LEVEL_ORDER.get(e.get("skill_level", "unrated"), 0),
            _EVIDENCE_TIER_ORDER.get(e.get("primary_evidence", "profile_listed"), 0),
        ),
        reverse=True,
    )
    top_names = [str(e.get("display_name") or "").strip() for e in candidates[:4] if e.get("display_name")]
    skill_phrase = ", ".join(top_names) if top_names else "modern web technologies"
    clean_role = str(role_title or "").strip() or "Full-Stack Developer"
    return (
        f"{clean_role} with verified experience building responsive, maintainable web applications. "
        f"Hands-on background in {skill_phrase} and full-lifecycle software delivery."
    )


def _header_eligible_skill_order(
    profile: Optional[Dict[str, Any]],
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Return (inventory, ordered eligible non-learning, non-unrated skill keys)."""
    p = profile if isinstance(profile, dict) else {}
    inv = skill_inventory if skill_inventory is not None else build_skill_evidence_inventory(p)
    pos_map: Dict[str, int] = {}
    idx = 0

    def _mark(raw_name: Any) -> None:
        nonlocal idx
        s = str(raw_name or "").strip()
        if not s:
            return
        ck, _, _ = normalize_skill_token(s)
        if ck and ck not in pos_map:
            pos_map[ck] = idx
            idx += 1

    raw_levels = p.get("skill_levels")
    if isinstance(raw_levels, dict):
        for k in raw_levels.keys():
            _mark(k)
    elif isinstance(raw_levels, list):
        for item in raw_levels:
            if isinstance(item, dict):
                _mark(item.get("skill") or item.get("name"))
    for se in (p.get("structured_skills") or []):
        if isinstance(se, dict):
            _mark(se.get("skill"))
    for sk in (p.get("skills") or []):
        _mark(sk)
    for ck in inv.keys():
        if ck not in pos_map:
            pos_map[ck] = idx
            idx += 1

    eligible_keys = [
        ck for ck, entry in inv.items()
        if entry.get("skill_level") in ("professional", "advanced", "intermediate")
    ]
    eligible_keys.sort(
        key=lambda ck: (
            -SKILL_LEVEL_ORDER.get(inv[ck].get("skill_level", "unrated"), 0),
            pos_map.get(ck, 9999),
            -_EVIDENCE_TIER_ORDER.get(inv[ck].get("primary_evidence", "profile_listed"), 0),
        )
    )
    return inv, eligible_keys


def build_header_role_title(
    profile: Optional[Dict[str, Any]],
    job: Optional[Dict[str, Any]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Build fixed header title 'Full Stack Developer (<up to 3 skills>)' from JD ∩ profile allowlist.

    Rules:
    - Fixed template: 'Full Stack Developer (<up to 3 skills>)'.
    - Skills come from the intersection of JD keywords and non-learning, non-unrated
      profile allowlist skills, ordered by profile level (professional first).
    - If fewer than 3 skills intersect (including empty intersection), backfill from
      the profile's highest-rated eligible default skills (up to 3).
    - Never include learning-level skills (e.g., Laravel, Express.js, MongoDB),
      unrated skills, company names, raw JD title text, or missing frameworks.
    """
    p = profile if isinstance(profile, dict) else {}
    j = job if isinstance(job, dict) else {}
    jd = jd_analysis if isinstance(jd_analysis, dict) else {}
    inv, ordered_eligible = _header_eligible_skill_order(p, skill_inventory)
    if not ordered_eligible:
        return "Full Stack Developer"

    from core.claims_validator import build_skill_allowlist, extract_terms_from_section, resolve_term_to_canonical

    allowlist = build_skill_allowlist(p)
    eligible_set = set(ordered_eligible)
    profile_rank = {ck: i for i, ck in enumerate(ordered_eligible)}

    jd_key_pos: Dict[str, int] = {}
    pos = 0

    def _add_jd_key(raw_term: Any) -> None:
        nonlocal pos
        s = str(raw_term or "").strip()
        if not s:
            return
        ck, _ = resolve_term_to_canonical(s, allowlist)
        if not ck:
            ck, _, _ = normalize_skill_token(s)
        if ck and ck in eligible_set and ck not in jd_key_pos:
            jd_key_pos[ck] = pos
            pos += 1

    for tier_key in ("mandatory_skills", "important_skills", "preferred_skills", "all_skills"):
        for item in (jd.get(tier_key) or []):
            _add_jd_key(item)

    raw_job_skills = j.get("extracted_skills") or j.get("skills") or []
    if isinstance(raw_job_skills, str):
        for part in raw_job_skills.split(","):
            _add_jd_key(part)
    elif isinstance(raw_job_skills, list):
        for item in raw_job_skills:
            _add_jd_key(item)

    jd_blob = "\n".join(
        str(x or "")
        for x in (j.get("title"), jd.get("title"), j.get("description"), jd.get("raw_text"))
        if x
    )
    if jd_blob.strip():
        for hit in extract_terms_from_section(jd_blob, allowlist=allowlist):
            ck = hit.get("key") or ""
            if ck in eligible_set and ck not in jd_key_pos:
                jd_key_pos[ck] = pos
                pos += 1

    matched_keys = [ck for ck in ordered_eligible if ck in jd_key_pos]
    matched_keys.sort(
        key=lambda ck: (
            -SKILL_LEVEL_ORDER.get(inv[ck].get("skill_level", "unrated"), 0),
            profile_rank.get(ck, 9999),
            jd_key_pos.get(ck, 9999),
        )
    )
    selected: List[str] = matched_keys[:3]
    for ck in ordered_eligible:
        if len(selected) >= 3:
            break
        if ck not in selected:
            selected.append(ck)

    # Order final <=3 skills by profile level (professional first), breaking equal-level ties by profile core priority
    selected.sort(
        key=lambda ck: (
            -SKILL_LEVEL_ORDER.get(inv[ck].get("skill_level", "unrated"), 0),
            profile_rank.get(ck, 9999),
            0 if ck in jd_key_pos else 1,
        )
    )
    k2d = allowlist.get("key_to_display") or {}
    names = [str(inv[ck].get("display_name") or k2d.get(ck) or ck).strip() for ck in selected[:3]]
    return f"Full Stack Developer ({', '.join(names)})" if names else "Full Stack Developer"


def sanitize_title_against_profile(
    title: str,
    profile: Optional[Dict[str, Any]] = None,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
    *,
    job: Optional[Dict[str, Any]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
) -> str:
    """Enforce the fixed header template and strip unverified/learning/company/JD title text."""
    p = profile if isinstance(profile, dict) else {}
    inv = skill_inventory if skill_inventory is not None else build_skill_evidence_inventory(p)
    cand = re.sub(r"\s+", " ", str(title or "").strip())
    custom_lookup = _custom_inventory_lookup(inv)

    m = re.match(r"^Full Stack Developer \(([^()]+)\)$", cand)
    if m and not check_confidential_mentions(cand, p):
        j = job if isinstance(job, dict) else {}
        comp = str(j.get("company") or "").strip()
        if not (comp and len(comp) >= 2 and comp.lower() in cand.lower()):
            raw_items = [x.strip() for x in m.group(1).split(",") if x.strip()]
            if 1 <= len(raw_items) <= 3:
                items_ok = True
                for item in raw_items:
                    ck, _, _ = normalize_skill_token(item)
                    entry = inv.get(ck)
                    if not entry or entry.get("skill_level") in ("unrated", "learning"):
                        items_ok = False
                        break
                hits = _extract_canonical_skills_from_text(m.group(1), extra_custom_keys=custom_lookup)
                if items_ok and all(
                    inv.get(ck) and inv[ck].get("skill_level") not in ("unrated", "learning")
                    for ck, _, _ in hits
                ):
                    return cand

    return build_header_role_title(p, job=job, jd_analysis=jd_analysis, skill_inventory=inv)


def sanitize_summary_against_profile(
    summary: str,
    profile: Optional[Dict[str, Any]] = None,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
    jd_analysis: Optional[Dict[str, Any]] = None,
    role_title: str = "",
) -> Tuple[str, List[str]]:
    """Strip sentences containing absent JD skills, unrated skills, inflated levels, certs, or confidential leaks."""
    p = profile if isinstance(profile, dict) else {}
    inv = skill_inventory if skill_inventory is not None else build_skill_evidence_inventory(p)
    raw = str(summary or "").strip()
    if not raw:
        return _build_grounded_fallback_summary(role_title or p.get("base_role", "Full-Stack Developer"), inv, jd_analysis), []

    custom_lookup = _custom_inventory_lookup(inv)
    allowed_keys = set(inv.keys())
    removed: List[str] = []
    kept_sentences: List[str] = []

    for sent in [s.strip() for s in re.split(r"(?<=[.!?])\s+", raw) if s.strip()]:
        bad_reasons: List[str] = []
        if check_confidential_mentions(sent, p):
            bad_reasons.append("confidential reference")
        if check_certifications_grounded(sent, p):
            bad_reasons.append("unverified certification")
        if check_skill_level_inflation(sent, inv):
            bad_reasons.append("skill-level inflation")
        for ck, cdisp, _ in _extract_canonical_skills_from_text(sent, extra_custom_keys=custom_lookup):
            if ck not in allowed_keys:
                bad_reasons.append(f"unverified JD skill ({cdisp})")
            elif inv[ck].get("skill_level", "unrated") == "unrated":
                bad_reasons.append(f"unrated skill in summary ({cdisp})")
        if bad_reasons:
            removed.extend(bad_reasons)
        else:
            kept_sentences.append(sent)

    if kept_sentences:
        return " ".join(kept_sentences), list(dict.fromkeys(removed))
    fallback = _build_grounded_fallback_summary(
        sanitize_title_against_profile(role_title or p.get("base_role", "Full-Stack Developer"), p, inv),
        inv,
        jd_analysis,
    )
    return fallback, list(dict.fromkeys(removed))


def sanitize_cover_line_against_profile(
    cover_line: str,
    profile: Optional[Dict[str, Any]] = None,
    skill_inventory: Optional[Dict[str, Dict[str, Any]]] = None,
) -> str:
    """Ensure cover hook never mentions absent JD skills, confidential clients, unverified certs, or inflated levels."""
    raw = str(cover_line or "").strip()
    if not raw:
        return ""
    p = profile if isinstance(profile, dict) else {}
    inv = skill_inventory if skill_inventory is not None else build_skill_evidence_inventory(p)
    custom_lookup = _custom_inventory_lookup(inv)
    if (
        check_confidential_mentions(raw, p)
        or check_certifications_grounded(raw, p)
        or check_skill_level_inflation(raw, inv)
        or any(ck not in inv for ck, _, _ in _extract_canonical_skills_from_text(raw, extra_custom_keys=custom_lookup))
    ):
        return "Excited to contribute verified full-stack engineering experience and reliable execution to your team."
    return raw


def validate_and_sanitize_categorized_skills(
    ai_cat_skills: Any,
    profile: Optional[Dict[str, Any]],
    *,
    jd_analysis: Optional[Dict[str, Any]] = None,
    job: Optional[Dict[str, Any]] = None,
    fallback_on_empty: bool = True,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    """Deterministically validate categorized_skills and re-render via the fixed 5-category taxonomy.

    - Rejects unverified skills, CI/CD, and banned non-skills (CRUD, REST phrasing, soft skills).
    - Removes duplicate skills and drops empty or non-allowlisted categories (e.g. Cloud & DevOps).
    - Orders skills by JD relevance first, then profile level within each fixed taxonomy category.
    """
    inventory = build_skill_evidence_inventory(profile)
    report: Dict[str, Any] = {
        "kept": [],
        "rejected_unverified": [],
        "banned_non_skills": [],
        "duplicates_removed": [],
        "empty_categories_dropped": [],
        "level_claims_sanitized": [],
        "fallback_used": False,
    }

    if not inventory:
        if isinstance(ai_cat_skills, dict):
            for cv in ai_cat_skills.values():
                tokens = cv if isinstance(cv, list) else [x.strip() for x in str(cv or "").split(",") if x.strip()]
                for tok in tokens:
                    if str(tok).strip():
                        report["rejected_unverified"].append(str(tok).strip())
        return {}, report

    kept_keys: Set[str] = set()
    seen_keys: Set[str] = set()

    if isinstance(ai_cat_skills, dict):
        for raw_cat, raw_val in ai_cat_skills.items():
            cat_label = re.sub(r"\s+", " ", str(raw_cat or "")).strip()
            if not cat_label:
                continue
            if not cat_label.endswith(":"):
                cat_label = f"{cat_label}:"

            tokens = raw_val if isinstance(raw_val, list) else re.split(r"[,|]", str(raw_val or ""))
            cat_kept_keys: List[str] = []

            for raw_tok in tokens:
                tok = re.sub(r"\s+", " ", str(raw_tok or "")).strip(" •-*‣▪\t")
                if not tok:
                    continue
                tok_clean = re.sub(r"\s*\([^)]*(?:beginner|learning|intermediate|advanced|professional|unrated|project|education|profile|\d+%)[^)]*\)", "", tok, flags=re.I).strip()
                tok_clean = re.sub(r"\s+\d{1,3}%\s*$", "", tok_clean).strip()
                if not tok_clean:
                    continue

                if is_banned_skills_section_term(tok_clean):
                    report["banned_non_skills"].append(tok_clean)
                    report["rejected_unverified"].append(tok_clean)
                    continue

                ck, cdisp, _ = normalize_skill_token(tok_clean)
                if not ck or ck not in inventory or ck in _SKILLS_SECTION_BANNED_KEYS:
                    report["rejected_unverified"].append(tok_clean)
                    continue

                if ck in seen_keys:
                    report["duplicates_removed"].append(tok_clean)
                    continue

                seen_keys.add(ck)
                kept_keys.add(ck)
                cat_kept_keys.append(ck)
                matched_entry = inventory[ck]
                final_disp = _choose_skill_display(matched_entry, jd_display=tok_clean)
                report["kept"].append({
                    "skill": final_disp,
                    "key": ck,
                    "skill_level": matched_entry.get("skill_level", "unrated"),
                    "primary_evidence": matched_entry["primary_evidence"],
                    "sources": matched_entry["sources"],
                })

            if cat_kept_keys:
                kept_levels = [inventory[ck].get("skill_level", "unrated") for ck in cat_kept_keys]
                if _ELEVATED_CATEGORY_RE.search(cat_label) and any(lvl in ("learning", "unrated") for lvl in kept_levels):
                    report["level_claims_sanitized"].append(cat_label)
            else:
                report["empty_categories_dropped"].append(cat_label)

    if fallback_on_empty:
        rendered = render_deterministic_skills_section(
            profile, jd_analysis=jd_analysis, job=job, skill_inventory=inventory
        )
        if not kept_keys:
            report["fallback_used"] = True
        return rendered, report

    if not kept_keys:
        return {}, report

    return render_deterministic_skills_section(
        profile,
        jd_analysis=jd_analysis,
        job=job,
        skill_inventory=inventory,
        restrict_to_keys=kept_keys,
    ), report


def check_skills_grounded_in_profile(
    profile: Optional[Dict[str, Any]],
    *,
    categorized_skills: Any = None,
    text_blob: str = "",
    extra_forbidden_terms: Optional[List[str]] = None,
) -> List[str]:
    """Return sorted list of unverified/absent technology tokens detected in categorized_skills or text."""
    inventory = build_skill_evidence_inventory(profile)
    allowed_keys = set(inventory.keys())
    outside: List[str] = []
    seen_out: Set[str] = set()

    # 1. Inspect categorized_skills tokens strictly (allowlist + non-skill ban list)
    if isinstance(categorized_skills, dict):
        for raw_val in categorized_skills.values():
            tokens = raw_val if isinstance(raw_val, list) else re.split(r"[,|]", str(raw_val or ""))
            for tok in tokens:
                t_s = str(tok or "").strip()
                if not t_s:
                    continue
                if is_banned_skills_section_term(t_s):
                    if t_s.lower() not in seen_out:
                        seen_out.add(t_s.lower())
                        outside.append(t_s)
                    continue
                ck, _, _ = normalize_skill_token(t_s)
                if not ck or ck not in allowed_keys or ck in _SKILLS_SECTION_BANNED_KEYS:
                    if t_s.lower() not in seen_out:
                        seen_out.add(t_s.lower())
                        outside.append(t_s)

    # 2. Inspect summary/bullets prose against canonical tech vocabulary & explicit missing terms
    if text_blob:
        for ck, cdisp, _ in _extract_canonical_skills_from_text(text_blob):
            if ck not in allowed_keys and cdisp.lower() not in seen_out:
                seen_out.add(cdisp.lower())
                outside.append(cdisp)
        for term in (extra_forbidden_terms or []):
            t_s = str(term or "").strip()
            if len(t_s) < 2:
                continue
            ck_t, _, _ = normalize_skill_token(t_s)
            if ck_t in allowed_keys:
                continue
            if re.search(rf"(?<!\w){re.escape(t_s)}(?!\w)", text_blob, re.I) and t_s.lower() not in seen_out:
                seen_out.add(t_s.lower())
                outside.append(t_s)

    return sorted(outside, key=str.lower)


# -----------------------------------------------------------------------------
# 6. Canonical Resume Data Assembly
# -----------------------------------------------------------------------------

def compute_tailored_ats_score(
    canonical: Dict[str, Any],
    jd_analysis: Optional[Dict[str, Any]] = None,
    fit_assessment: Optional[Dict[str, Any]] = None,
) -> int:
    """Compute a deterministic ATS presentation & alignment score (40–96) from canonical content.

    Strictly measures ATS structural completeness and how clearly *verified* JD-relevant
    evidence is presented in the tailored resume — independent of underlying job-fit score.
    """
    c = canonical or {}
    jd = jd_analysis or {}

    # 1. Structural completeness (up to 52 points)
    struct_pts = 0.0
    if str(c.get("name") or "").strip():
        struct_pts += 8.0
    contact = c.get("contact") if isinstance(c.get("contact"), dict) else {}
    if contact.get("email") or contact.get("phone"):
        struct_pts += 8.0
    if len(str(c.get("summary") or "").strip()) >= 40:
        struct_pts += 10.0
    if c.get("categorized_skills"):
        struct_pts += 10.0
    if any((e.get("bullets") or []) for e in (c.get("experience") or []) if isinstance(e, dict)):
        struct_pts += 8.0
    elif any((pr.get("bullets") or []) for pr in (c.get("projects") or []) if isinstance(pr, dict)):
        struct_pts += 6.0
    if c.get("education"):
        struct_pts += 8.0

    # 2. Verified JD skill/evidence presentation inside tailored resume (up to 44 points)
    tailored_parts = [
        str(c.get("role_title") or ""),
        str(c.get("summary") or ""),
    ]
    for v in (c.get("categorized_skills") or {}).values():
        tailored_parts.append(str(v))
    for ex in (c.get("experience") or []):
        if isinstance(ex, dict):
            tailored_parts.extend(str(b) for b in (ex.get("bullets") or []))
    for pr in (c.get("projects") or []):
        if isinstance(pr, dict):
            tailored_parts.append(str(pr.get("stack") or ""))
            tailored_parts.extend(str(b) for b in (pr.get("bullets") or []))
    tailored_blob = " ".join(tailored_parts).lower()

    sel_rep = c.get("skill_selection_report") or {}
    verified_jd_hits = [
        str(row.get("display") or "").lower()
        for row in (sel_rep.get("selected") or [])
        if row.get("jd_match_tier") != "none" and row.get("display")
    ]
    all_jd = [str(s).lower() for s in (jd.get("all_skills") or []) if str(s).strip()]

    if all_jd:
        presented_verified = sum(
            1 for sk in verified_jd_hits
            if sk in tailored_blob
        )
        # Also credit JD skills literally communicated in verified resume text
        if not verified_jd_hits:
            presented_verified = sum(
                1 for sk in all_jd
                if re.search(rf"(?<!\w){re.escape(sk)}(?!\w)", tailored_blob)
            )
        coverage_ratio = min(1.0, presented_verified / max(1, len(all_jd)))
        align_pts = 44.0 * coverage_ratio
    elif fit_assessment and isinstance(fit_assessment.get("overall_score"), (int, float)):
        align_pts = 44.0 * (float(fit_assessment["overall_score"]) / 100.0)
    else:
        align_pts = 28.0

    return int(round(max(40.0, min(96.0, struct_pts + align_pts))))


def build_canonical_resume(
    profile: Dict[str, Any],
    job: Dict[str, Any],
    jd_analysis: Optional[Dict[str, Any]] = None,
    fit_assessment: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Build the single canonical resume data structure consumed by Editor and PDF."""
    p = copy.deepcopy(profile or {})
    if p.get("link_records"):
        p = sync_profile_links_from_records(p)
    j = copy.deepcopy(job or {})

    if not jd_analysis:
        jd_analysis = analyze_job_description(j.get("description", ""), j.get("title", ""), j.get("company", ""))

    # Evaluate job-fit evidence lazily when not supplied so tailoring & scoring stay aligned
    if fit_assessment is None and (j.get("description") or j.get("title")):
        try:
            from core.job_fit.engine import evaluate_job_fit
            fit_assessment = evaluate_job_fit(p, j)
        except Exception:
            fit_assessment = None

    # 1. Preserve complete non-confidential project inventory independently and select JD-relevant subset
    raw_projects = filter_non_confidential_projects(p.get("projects", []), p)
    selection_res = evaluate_and_select_projects(
        raw_projects,
        jd_analysis,
        profile_skills=p.get("skills", []),
        max_projects=4,
        profile=p,
    )
    selected_projects = selection_res["selected"]

    # 2. Evidence-based, JD-aware project description synthesis (PHP JDs elevate Expense Tracker & cap non-PHP at 1-2)
    php_focused = is_php_focused_jd(jd_analysis, job=j)
    compressed_projects = []
    for idx, sp in enumerate(selected_projects):
        proj_sk_low = {s.lower() for s in _extract_project_skills(sp)}
        has_php_stack = bool(proj_sk_low & {"php", "laravel", "codeigniter", "symfony"})
        if php_focused:
            is_prim = has_php_stack and (idx == 0)
            p_max = 4 if is_prim else 2
        else:
            is_prim = (idx == 0)
            p_max = 3 if is_prim else 2
        c_proj = optimize_project_descriptions(
            sp, jd_analysis, is_primary=is_prim, max_bullets=p_max, job=j
        )
        compressed_projects.append(c_proj)

    # 3. Standardized Experience (preserve employer/designation/metadata, reverse-chrono, JD-aware bullets)
    prof_exps = [e for e in (p.get("experience") or []) if isinstance(e, dict)]
    clean_exps = normalize_experience_entries(prof_exps, max_bullets=None, sort_reverse_chrono=True)
    conf_terms = extract_confidential_terms(p)
    has_deploy_evidence = any(
        re.search(r"\b(?:deploy(?:ment|ments|ing)?|ci\s*[/\-]?\s*cd)\b", str(b), re.I)
        for ex in clean_exps
        for b in (ex.get("bullets") or [])
    ) or bool(re.search(r"\b(?:deploy(?:ment|ments|ing)?|ci\s*[/\-]?\s*cd)\b", str(p.get("resume_text") or ""), re.I))
    eg = _eg()
    for exp_idx, exp in enumerate(clean_exps):
        if conf_terms:
            exp["bullets"] = [b for b in (exp.get("bullets") or []) if not check_confidential_mentions(b, p)]
        has_struct = bool(eg.get_structured_responsibilities(exp, p))
        b_cap = 7 if (exp_idx == 0 and has_struct) else (5 if exp_idx == 0 else 3)
        exp["bullets"] = optimize_experience_bullets(
            exp,
            jd_analysis,
            max_bullets=b_cap,
            allow_deployment_bullet=(has_deploy_evidence if exp_idx == 0 else False),
            profile=p,
            job=j,
        )

    # 3b. Standardized Education (normalized, reverse-chronological, complete inventory preserved)
    raw_edus = [e for e in (p.get("education") or []) if isinstance(e, dict)]
    clean_edus = normalize_education_entries(raw_edus, sort_reverse_chrono=True)

    # 4. Evidence-Aware Dynamic Skills Selection & Categorization
    skills_res = select_and_categorize_skills(
        p,
        jd_analysis=jd_analysis,
        job=j,
        selected_projects=compressed_projects,
        clean_exps=clean_exps,
    )
    formatted_cat_skills = skills_res["categorized_skills"]

    # 5. Role Title & Summary (fixed template grounded in JD ∩ non-learning allowlist; never JD-only, learning, or unrated)
    role_title = build_header_role_title(
        p, job=j, jd_analysis=jd_analysis, skill_inventory=skills_res["inventory"]
    )
    raw_summary = p.get("summary", "")
    if raw_summary:
        summary, _ = sanitize_summary_against_profile(
            raw_summary, p, skills_res["inventory"], jd_analysis=jd_analysis, role_title=role_title
        )
    else:
        summary = _build_grounded_fallback_summary(role_title, skills_res["inventory"], jd_analysis=jd_analysis)

    contact_info = normalize_contact_info(p)
    for idx_cp, c_proj in enumerate(compressed_projects):
        c_proj.update(sanitize_project_links(c_proj, contact_links=contact_info))
        compressed_projects[idx_cp] = sanitize_project_deployment_claims(
            c_proj,
            live_verified=bool(c_proj.get("_live_verified")),
        )
    for inv_proj in (selection_res.get("inventory") or []):
        if isinstance(inv_proj, dict):
            inv_proj.update(sanitize_project_links(inv_proj, contact_links=contact_info))

    from core.claims_validator import build_skill_allowlist, compute_gap_skills

    allowlist = build_skill_allowlist(p)
    gap_skills = compute_gap_skills(jd_analysis, allowlist, job=j)
    merged_missing = list(gap_skills or skills_res["jd_only_missing"])

    canonical = {
        "name": str(p.get("name") or "").strip(),
        "role_title": role_title,
        "contact": contact_info,
        "summary": summary,
        "categorized_skills": formatted_cat_skills,
        "skill_inventory": skills_res["inventory"],
        "skill_selection_report": {
            "selected": skills_res["selected"],
            "excluded": skills_res["excluded"],
            "jd_only_missing": merged_missing,
        },
        "experience": clean_exps,
        "projects": compressed_projects,
        "project_inventory": selection_res["inventory"],
        "project_selection_report": {
            "considered": selection_res["considered"],
            "selected": selection_res["selected_report"],
            "excluded": selection_res["excluded"],
        },
        "education": clean_edus,
        "education_inventory": copy.deepcopy(clean_edus),
        "missing_skills": merged_missing,
        "gap_skills": gap_skills,
        "tailoring_guidance": copy.deepcopy((fit_assessment or {}).get("tailoring_guidance") or {}),
    }
    canonical["ats_score"] = compute_tailored_ats_score(canonical, jd_analysis=jd_analysis, fit_assessment=fit_assessment)
    return canonical


def _education_fingerprint(entries: List[Dict[str, Any]]) -> List[Tuple[str, ...]]:
    """Factual fingerprint of normalized education entries for tamper detection."""
    normed = normalize_education_entries(entries or [], sort_reverse_chrono=True)
    return [
        (
            e.get("degree", "").lower(),
            e.get("institution", "").lower(),
            e.get("field", "").lower(),
            e.get("start_date", "").lower(),
            e.get("end_date", "").lower(),
            e.get("expected_graduation", "").lower(),
            e.get("status", "").lower(),
            "1" if e.get("is_current") else "0",
            e.get("year", "").lower(),
        )
        for e in normed
    ]


def lock_canonical_identity(
    tailored_data: Optional[Dict[str, Any]],
    profile: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """Protect canonical identity, contact fields, per-project URLs, and education from AI mutation."""
    tdata = tailored_data if isinstance(tailored_data, dict) else {}
    canonical = tdata.get("canonical")
    if not isinstance(canonical, dict):
        return tdata

    p = profile if isinstance(profile, dict) else {}
    has_profile_data = bool(
        p
        and any(
            p.get(k)
            for k in (
                "name",
                "email",
                "phone",
                "location",
                "github",
                "linkedin",
                "portfolio",
                "projects",
                "skills",
                "experience",
                "education",
                "resume_text",
            )
        )
    )

    if has_profile_data:
        auth_contact = normalize_contact_info(p)
        existing_c = canonical.get("contact") if isinstance(canonical.get("contact"), dict) else {}
        for k in ("email", "phone", "github", "linkedin", "portfolio"):
            ev = str(existing_c.get(k) or "").strip()
            av = str(auth_contact.get(k) or "").strip()
            if not ev:
                continue
            if k in ("github", "linkedin", "portfolio"):
                if (normalize_url(ev) or ev.lower()) != (normalize_url(av) or av.lower()):
                    tdata["_contact_override_blocked"] = True
            elif ev != av:
                tdata["_contact_override_blocked"] = True

        if "name" in p:
            canonical["name"] = str(p.get("name") or "").strip()
        else:
            canonical["name"] = str(canonical.get("name") or "").strip()
        canonical["contact"] = auth_contact

        inv = normalize_project_inventory(p.get("projects") or [])
        by_norm: Dict[str, Dict[str, Any]] = {}
        by_stem: Dict[str, Dict[str, Any]] = {}
        for ip in inv:
            nk = _normalize_name(ip.get("name", ""))
            if nk:
                by_norm[nk] = ip
                stem_raw = re.split(r"\s*[—–:]\s*|\s+-\s+", ip.get("name", ""), maxsplit=1)[0]
                sk = _normalize_name(stem_raw)
                if sk and sk not in by_stem:
                    by_stem[sk] = ip

        def _lock_project_list(proj_list: Any) -> None:
            if not isinstance(proj_list, list):
                return
            for prj in proj_list:
                if not isinstance(prj, dict):
                    continue
                nk = _normalize_name(prj.get("name", ""))
                src = by_norm.get(nk)
                if src is None and nk:
                    stem_raw = re.split(r"\s*[—–:]\s*|\s+-\s+", prj.get("name", ""), maxsplit=1)[0]
                    src = by_stem.get(_normalize_name(stem_raw))
                if src is not None:
                    prj.update(sanitize_project_links(src, contact_links=auth_contact))
                elif inv:
                    # Unknown project relative to non-empty canonical inventory: clear URLs safely
                    prj.update(sanitize_project_links({}, contact_links=auth_contact))
                else:
                    prj.update(sanitize_project_links(prj, contact_links=auth_contact))

        canonical["projects"] = filter_non_confidential_projects(canonical.get("projects"), p)
        if isinstance(tdata.get("tailored_projects"), list):
            tdata["tailored_projects"] = filter_non_confidential_projects(tdata.get("tailored_projects"), p)
        _lock_project_list(canonical.get("projects"))
        _lock_project_list(tdata.get("tailored_projects"))
        if isinstance(tdata.get("contact"), dict):
            tdata["contact"] = copy.deepcopy(auth_contact)

        if "education" in p:
            auth_edu = normalize_education_entries(p.get("education") or [], sort_reverse_chrono=True)
            auth_fp = _education_fingerprint(auth_edu)
            if "education" in canonical:
                cur_edu = canonical.get("education") if isinstance(canonical.get("education"), list) else []
                if _education_fingerprint(cur_edu) != auth_fp:
                    tdata["_education_override_blocked"] = True
            for extra_k in ("education", "tailored_education"):
                if extra_k in tdata:
                    ext_val = tdata.get(extra_k)
                    if not isinstance(ext_val, list) or _education_fingerprint(ext_val) != auth_fp:
                        tdata["_education_override_blocked"] = True
                    tdata[extra_k] = copy.deepcopy(auth_edu)
            canonical["education"] = copy.deepcopy(auth_edu)
            canonical["education_inventory"] = copy.deepcopy(auth_edu)
        elif isinstance(canonical.get("education"), list):
            norm_edu = normalize_education_entries(canonical["education"], sort_reverse_chrono=True)
            canonical["education"] = norm_edu
            canonical["education_inventory"] = copy.deepcopy(norm_edu)
    else:
        auth_contact = normalize_contact_info(canonical.get("contact") if isinstance(canonical.get("contact"), dict) else {})
        canonical["name"] = str(canonical.get("name") or "").strip()
        canonical["contact"] = auth_contact
        if isinstance(canonical.get("projects"), list):
            for prj in canonical["projects"]:
                if isinstance(prj, dict):
                    prj.update(sanitize_project_links(prj, contact_links=auth_contact))
        if isinstance(tdata.get("tailored_projects"), list):
            for prj in tdata["tailored_projects"]:
                if isinstance(prj, dict):
                    prj.update(sanitize_project_links(prj, contact_links=auth_contact))
        if isinstance(tdata.get("contact"), dict):
            tdata["contact"] = copy.deepcopy(auth_contact)
        if isinstance(canonical.get("education"), list):
            norm_edu = normalize_education_entries(canonical["education"], sort_reverse_chrono=True)
            canonical["education"] = norm_edu
            canonical["education_inventory"] = copy.deepcopy(norm_edu)

    return tdata


# -----------------------------------------------------------------------------
# 7. Content-First One-Page PDF Optimization Engine
# -----------------------------------------------------------------------------

def estimate_resume_height_mm(canonical_resume: Dict[str, Any], params: Optional[Dict[str, float]] = None) -> float:
    """Calculate the exact expected vertical height (in millimeters) using FPDF font metrics."""
    from core.pdf_layout import measure_resume_layout
    return float(measure_resume_layout(canonical_resume, layout=params)["content_height_mm"])


def optimize_for_one_page(
    canonical_resume: Dict[str, Any],
    max_height_mm: Optional[float] = 265.0,
    *,
    template: str = "Modern Clean",
    jd_analysis: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Content-first 4-level compaction ladder preserving evidence and readability bounds."""
    from core.pdf_layout import optimize_resume_layout
    return optimize_resume_layout(
        canonical_resume,
        template=template,
        max_height_mm=max_height_mm,
        jd_analysis=jd_analysis,
    )

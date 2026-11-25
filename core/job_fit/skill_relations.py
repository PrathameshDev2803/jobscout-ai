"""Cross-domain skill normalization, directed skill relations, and activity facets.

Built as an extensible, domain-neutral taxonomy so no profession or stack is
hardcoded as universally required and related skills are never equated blindly.
"""
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from core.resume_optimizer import (
    _COMPILED_SKILL_CATALOG,
    _SKILL_ALIAS_TO_KEY,
    _SKILL_GUARDRAIL_LINE_RE,
    _SKILL_SPEC_BY_KEY,
    normalize_skill_token,
)

# Extra cross-domain & modern engineering tokens extending core.resume_optimizer's catalog.
# Tuple: (canon_key, display_name, regex_pattern, facet, aliases)
_EXTENDED_SKILL_CATALOG: List[Tuple[str, str, str, str, Tuple[str, ...]]] = [
    # Data, BI, Analytics & Finance
    ("excel", "Microsoft Excel", r"(?<!\w)(?:microsoft\s+|ms\s+)?excel(?!\w)", "data_ai", ("excel", "ms excel", "microsoft excel")),
    ("financial_modeling", "Financial Modeling", r"(?<!\w)financial\s+model(?:ing|s)?(?!\w)", "domain", ("financial modeling", "financial models")),
    ("variance_analysis", "Variance Analysis", r"(?<!\w)variance\s+analysis(?!\w)", "domain", ("variance analysis",)),
    ("reconciliation", "Account Reconciliation", r"(?<!\w)(?:account\s+|ledger\s+)?reconcil(?:iation|ing|ed)(?!\w)", "domain", ("reconciliation", "account reconciliation")),
    ("accounting", "Accounting", r"(?<!\w)accounting(?!\w)", "domain", ("accounting",)),
    ("gaap", "GAAP", r"(?<!\w)gaap(?!\w)", "domain", ("gaap",)),
    ("forecasting", "Financial Forecasting", r"(?<!\w)(?:financial\s+)?forecast(?:ing|s)?(?!\w)", "domain", ("forecasting", "financial forecasting")),
    ("budgeting", "Budgeting", r"(?<!\w)budget(?:ing|s)?(?!\w)", "domain", ("budgeting",)),
    ("looker", "Looker", r"(?<!\w)looker(?!\w)", "data_ai", ("looker",)),
    ("dbt", "dbt", r"(?<!\w)dbt(?!\w)", "data_ai", ("dbt",)),
    ("snowflake", "Snowflake", r"(?<!\w)snowflake(?!\w)", "data_ai", ("snowflake",)),
    ("bigquery", "BigQuery", r"(?<!\w)bigquery(?!\w)", "data_ai", ("bigquery",)),
    ("airflow", "Apache Airflow", r"(?<!\w)(?:apache\s+)?airflow(?!\w)", "data_ai", ("airflow", "apache airflow")),
    ("spark", "Apache Spark", r"(?<!\w)(?:apache\s+|py)?spark(?!\w)", "data_ai", ("spark", "pyspark", "apache spark")),
    ("statistics", "Statistics", r"(?<!\w)statistics(?!\w)", "data_ai", ("statistics",)),
    ("etl", "ETL Pipelines", r"(?<!\w)etl(?:\s+pipelines?)?(?!\w)", "data_ai", ("etl", "etl pipelines")),

    # Product, Agile, Design & Operations
    ("agile", "Agile", r"(?<!\w)agile(?!\w)", "concepts", ("agile",)),
    ("scrum", "Scrum", r"(?<!\w)scrum(?!\w)", "concepts", ("scrum",)),
    ("jira", "Jira", r"(?<!\w)jira(?!\w)", "tools", ("jira",)),
    ("confluence", "Confluence", r"(?<!\w)confluence(?!\w)", "tools", ("confluence",)),
    ("product_management", "Product Management", r"(?<!\w)product\s+management(?!\w)", "domain", ("product management",)),
    ("project_management", "Project Management", r"(?<!\w)project\s+management(?!\w)", "domain", ("project management",)),
    ("stakeholder_management", "Stakeholder Management", r"(?<!\w)stakeholder\s+(?:management|communication|alignment)(?!\w)", "concepts", ("stakeholder management",)),
    ("figma", "Figma", r"(?<!\w)figma(?!\w)", "tools", ("figma",)),
    ("ux_research", "UX Research", r"(?<!\w)(?:ux|user)\s+research(?!\w)", "domain", ("ux research", "user research")),
    ("wireframing", "Wireframing", r"(?<!\w)wirefram(?:ing|es?)(?!\w)", "domain", ("wireframing", "wireframes")),
    ("prototyping", "Prototyping", r"(?<!\w)prototyp(?:ing|es?)(?!\w)", "domain", ("prototyping",)),

    # Marketing, Content & CRM
    ("google_analytics", "Google Analytics", r"(?<!\w)google\s+analytics(?:\s*\d+)?(?!\w)|\bga4\b", "domain", ("google analytics", "ga4")),
    ("hubspot", "HubSpot", r"(?<!\w)hubspot(?!\w)", "tools", ("hubspot",)),
    ("salesforce", "Salesforce", r"(?<!\w)salesforce(?!\w)", "tools", ("salesforce",)),
    ("crm", "CRM", r"(?<!\w)crm(?!\w)", "tools", ("crm",)),
    ("copywriting", "Copywriting", r"(?<!\w)copywriting(?!\w)", "domain", ("copywriting",)),
    ("content_strategy", "Content Strategy", r"(?<!\w)content\s+(?:strategy|marketing)(?!\w)", "domain", ("content strategy", "content marketing")),
    ("email_marketing", "Email Marketing", r"(?<!\w)(?:email|lifecycle)\s+(?:marketing|campaigns?)(?!\w)", "domain", ("email marketing", "lifecycle campaigns")),
    ("sem", "SEM / Paid Search", r"(?<!\w)(?:sem|paid\s+search|google\s+ads)(?!\w)", "domain", ("sem", "google ads")),

    # Healthcare, Compliance, HR & General Business
    ("hipaa", "HIPAA", r"(?<!\w)hipaa(?!\w)", "domain", ("hipaa",)),
    ("ehr", "EHR / EMR", r"(?<!\w)(?:ehr|emr)(?!\w)", "tools", ("ehr", "emr")),
    ("patient_care", "Patient Care", r"(?<!\w)patient\s+care(?!\w)", "domain", ("patient care",)),
    ("clinical_documentation", "Clinical Documentation", r"(?<!\w)clinical\s+documentation(?!\w)", "domain", ("clinical documentation",)),
    ("recruitment", "Talent Acquisition", r"(?<!\w)(?:recruitment|recruiting|talent\s+acquisition)(?!\w)", "domain", ("recruitment", "talent acquisition")),
    ("payroll", "Payroll", r"(?<!\w)payroll(?!\w)", "domain", ("payroll",)),
    ("supply_chain", "Supply Chain", r"(?<!\w)supply\s+chain(?!\w)", "domain", ("supply chain",)),

    # Additional Software & Security Tokens
    ("entity_framework", "Entity Framework", r"(?<!\w)(?:entity\s+framework|ef\s+core)(?!\w)", "backend", ("entity framework", "ef core")),
    ("jwt_oauth", "JWT / OAuth", r"(?<!\w)(?:jwt|oauth\s*2?(?:\.0)?)(?!\w)", "backend", ("jwt", "oauth", "oauth2")),
    ("pytest", "PyTest", r"(?<!\w)pytest(?!\w)", "tools", ("pytest",)),
    ("vitest", "Vitest", r"(?<!\w)vitest(?!\w)", "tools", ("vitest",)),
    ("gitlab", "GitLab", r"(?<!\w)gitlab(?!\w)", "cloud_devops", ("gitlab",)),
    ("openapi", "OpenAPI / Swagger", r"(?<!\w)(?:openapi|swagger)(?!\w)", "backend", ("openapi", "swagger")),
    ("websockets", "WebSockets", r"(?<!\w)websockets?(?!\w)", "backend", ("websocket", "websockets")),
    ("elasticsearch", "Elasticsearch", r"(?<!\w)elasticsearch(?!\w)", "database", ("elasticsearch",)),
]

_EXTENDED_COMPILED = [
    (k, disp, re.compile(pat, re.I), fac)
    for k, disp, pat, fac, _ in _EXTENDED_SKILL_CATALOG
]
_EXTENDED_ALIAS_TO_KEY: Dict[str, str] = {}
_EXTENDED_SPEC_BY_KEY: Dict[str, Tuple[str, str, str]] = {}
for _k, _disp, _pat, _fac, _aliases in _EXTENDED_SKILL_CATALOG:
    _EXTENDED_SPEC_BY_KEY[_k] = (_disp, _fac, _pat)
    _EXTENDED_ALIAS_TO_KEY[_k] = _k
    _EXTENDED_ALIAS_TO_KEY[_disp.lower()] = _k
    for _al in _aliases:
        _EXTENDED_ALIAS_TO_KEY[_al.lower()] = _k


def normalize_skill_v2(raw: str) -> Tuple[str, str, str]:
    """Normalize any technical or domain skill into (canon_key, display_name, facet)."""
    s = re.sub(r"\s+", " ", str(raw or "").strip(" \t•-*‣▪:,;"))
    if not s:
        return "", "", "tools"
    low = s.lower()
    if low in _EXTENDED_ALIAS_TO_KEY:
        ek = _EXTENDED_ALIAS_TO_KEY[low]
        disp, fac, _ = _EXTENDED_SPEC_BY_KEY[ek]
        return ek, (s if len(s) <= 36 else disp), fac
    for ek, disp, rx, fac in _EXTENDED_COMPILED:
        if rx.fullmatch(s):
            return ek, s, fac
    ck, cdisp, cfac = normalize_skill_token(s)
    # Prevent "c#" or ".net" or "go" key collisions
    return ck, cdisp, cfac


def extract_skills_from_text_v2(
    text: str,
    *,
    extra_custom_keys: Optional[Dict[str, Tuple[str, str]]] = None,
) -> List[Tuple[str, str, str]]:
    """Extract canonical technical and cross-domain skills without substring false positives."""
    if not text or _SKILL_GUARDRAIL_LINE_RE.search(text):
        return []
    hits: List[Tuple[int, str, str, str]] = []
    seen: Set[str] = set()

    for key, disp, rx, facet in _COMPILED_SKILL_CATALOG + _EXTENDED_COMPILED:
        if key == "accessibility":
            m = re.search(r"(?<!\w)(?:wcag(?:\s*2\.[012]\s*a{1,3})?|accessibility)(?!\w)", text, re.I)
        elif key == "typescript":
            m = re.search(r"(?i)(?<!\w)typescript(?!\w)|(?-i:(?<![.\w])TS(?!\w))", text)
        elif key == "go":
            m = re.search(r"(?<!\w)(?:golang|Golang|Go(?=[,;/|.]|\s+(?:and|or|dev|developer|engineer|backend|api|programming|services?)\b))(?!\w)", text)
        else:
            m = rx.search(text)
        if m and key not in seen:
            seen.add(key)
            hits.append((m.start(), key, disp, facet))

    if extra_custom_keys:
        for c_key, (c_disp, c_facet) in extra_custom_keys.items():
            if c_key in seen or len(c_disp) < 2:
                continue
            rx_custom = re.compile(rf"(?<!\w){re.escape(c_disp)}(?!\w)", re.I)
            mc = rx_custom.search(text)
            if mc:
                seen.add(c_key)
                hits.append((mc.start(), c_key, c_disp, c_facet))

    hits.sort(key=lambda x: x[0])
    return [(k, d, f) for _, k, d, f in hits]


# Directed Skill Relationships:
# candidate_key -> { required_key: (relation_type, credit, rationale) }
#
# Rules enforced:
# - PHP does NOT imply Laravel (only 0.35 transferable foundational credit).
# - SQL does NOT imply MySQL/PostgreSQL/MS SQL specifics (only 0.40 transferable).
# - React does NOT imply Next.js (only 0.35 transferable).
# - JavaScript does NOT imply TypeScript (only 0.35 transferable).
# - Specialization (e.g., Laravel -> PHP, MySQL -> SQL) carries strong closely_related credit (0.80–0.85).
# - Sibling tools in same family (MySQL <-> PostgreSQL, Power BI <-> Tableau) carry moderate partial credit (0.55–0.65).
SKILL_RELATIONS: Dict[str, Dict[str, Tuple[str, float, str]]] = {
    # Framework / superset -> foundational language (strong closely related)
    "laravel": {
        "php": ("closely_related", 0.85, "Laravel experience exercises core PHP programming."),
        "symfony": ("closely_related", 0.55, "Both are PHP MVC web frameworks with transferable patterns."),
        "codeigniter": ("closely_related", 0.55, "Both are PHP web frameworks."),
    },
    "symfony": {
        "php": ("closely_related", 0.85, "Symfony is a PHP framework."),
        "laravel": ("closely_related", 0.55, "Both are PHP MVC frameworks, though Laravel specifics differ."),
    },
    "codeigniter": {
        "php": ("closely_related", 0.80, "CodeIgniter is built on PHP."),
        "laravel": ("closely_related", 0.45, "Both are PHP frameworks, though Laravel architecture differs."),
    },
    "django": {
        "python": ("closely_related", 0.85, "Django is a Python web framework."),
        "fastapi": ("closely_related", 0.60, "Both are Python web frameworks."),
        "flask": ("closely_related", 0.60, "Both are Python web frameworks."),
    },
    "fastapi": {
        "python": ("closely_related", 0.85, "FastAPI is a Python API framework."),
        "django": ("closely_related", 0.55, "Both are Python backend frameworks."),
        "flask": ("closely_related", 0.65, "Both are Python microservice/API frameworks."),
    },
    "flask": {
        "python": ("closely_related", 0.85, "Flask is a Python web framework."),
        "fastapi": ("closely_related", 0.65, "Both are lightweight Python web frameworks."),
        "django": ("closely_related", 0.55, "Both are Python backend frameworks."),
    },
    "nextjs": {
        "react": ("closely_related", 0.85, "Next.js builds directly on React."),
        "javascript": ("closely_related", 0.75, "Next.js uses modern JavaScript/React."),
    },
    "typescript": {
        "javascript": ("closely_related", 0.85, "TypeScript is a typed superset of JavaScript."),
    },
    "expressjs": {
        "nodejs": ("closely_related", 0.85, "Express.js runs on Node.js."),
        "nestjs": ("closely_related", 0.55, "Both are Node.js backend frameworks."),
    },
    "nestjs": {
        "nodejs": ("closely_related", 0.85, "NestJS is built on Node.js."),
        "typescript": ("closely_related", 0.70, "NestJS is TypeScript-first."),
        "expressjs": ("closely_related", 0.65, "NestJS builds atop Node.js/Express concepts."),
    },
    "spring_boot": {
        "java": ("closely_related", 0.85, "Spring Boot is a Java enterprise framework."),
    },
    "aspnet": {
        "csharp": ("closely_related", 0.85, "ASP.NET is built with C#/.NET."),
        "dotnet": ("closely_related", 0.85, "ASP.NET is part of the .NET ecosystem."),
    },
    "dotnet": {
        "csharp": ("closely_related", 0.80, ".NET projects primarily use C#."),
    },
    "ruby_on_rails": {
        "ruby": ("closely_related", 0.85, "Rails is built on Ruby."),
    },

    # Foundational language -> framework/superset (strictly partial transferable, NEVER interchangeable)
    "php": {
        "laravel": ("transferable", 0.35, "Core PHP provides language foundation, but Laravel framework experience is not demonstrated."),
        "symfony": ("transferable", 0.35, "Core PHP provides language foundation, but Symfony experience is not demonstrated."),
        "codeigniter": ("transferable", 0.35, "Core PHP provides language foundation, but CodeIgniter experience is not demonstrated."),
    },
    "python": {
        "django": ("transferable", 0.35, "Python provides language foundation, but Django experience is not demonstrated."),
        "fastapi": ("transferable", 0.35, "Python provides language foundation, but FastAPI experience is not demonstrated."),
        "flask": ("transferable", 0.35, "Python provides language foundation, but Flask experience is not demonstrated."),
        "pandas": ("transferable", 0.30, "Python scripting supports learning pandas, though pandas usage is not established."),
    },
    "javascript": {
        "typescript": ("transferable", 0.35, "JavaScript is foundational, but TypeScript static typing experience is not demonstrated."),
        "react": ("transferable", 0.35, "JavaScript is foundational, but React component architecture is not demonstrated."),
        "nodejs": ("transferable", 0.35, "JavaScript is foundational, but Node.js server-side runtime experience is not demonstrated."),
        "vuejs": ("transferable", 0.35, "JavaScript is foundational, but Vue.js experience is not demonstrated."),
        "angular": ("transferable", 0.30, "JavaScript is foundational, but Angular architecture is not demonstrated."),
    },
    "react": {
        "nextjs": ("transferable", 0.35, "React is foundational to Next.js, but SSR/Next.js routing experience is not demonstrated."),
        "react_native": ("transferable", 0.35, "React paradigms transfer partially, but mobile React Native is distinct."),
        "vuejs": ("closely_related", 0.50, "Component-based SPA UI concepts transfer between React and Vue."),
        "angular": ("closely_related", 0.45, "Modern SPA concepts transfer partially between React and Angular."),
    },
    "vuejs": {
        "react": ("closely_related", 0.50, "Component-based SPA architecture transfers between Vue and React."),
        "angular": ("closely_related", 0.45, "Frontend SPA experience transfers partially."),
    },
    "angular": {
        "react": ("closely_related", 0.45, "Component SPA architecture transfers partially."),
        "typescript": ("closely_related", 0.75, "Angular applications are written in TypeScript."),
    },
    "nodejs": {
        "expressjs": ("transferable", 0.40, "Node.js runtime experience transfers toward Express.js."),
        "nestjs": ("transferable", 0.35, "Node.js runtime experience transfers toward NestJS."),
    },
    "java": {
        "spring_boot": ("transferable", 0.35, "Core Java transfers toward Spring Boot, though framework mastery is unverified."),
    },
    "csharp": {
        "aspnet": ("transferable", 0.35, "C# provides foundation, but ASP.NET framework experience is unverified."),
        "dotnet": ("transferable", 0.40, "C# is the primary .NET language."),
    },
    "ruby": {
        "ruby_on_rails": ("transferable", 0.35, "Ruby transfers toward Rails, though Rails framework experience is unverified."),
    },

    # Databases: specific RDBMS -> generic SQL (strong), generic SQL -> specific RDBMS (transferable only), siblings (moderate)
    "mysql": {
        "sql": ("closely_related", 0.85, "MySQL development directly exercises relational SQL querying."),
        "postgresql": ("closely_related", 0.60, "Relational SQL skills transfer between MySQL and PostgreSQL."),
        "sqlite": ("closely_related", 0.65, "Relational SQL skills transfer cleanly to SQLite."),
        "ms_sql": ("closely_related", 0.55, "Relational SQL concepts transfer, though MS SQL / T-SQL specifics differ."),
    },
    "postgresql": {
        "sql": ("closely_related", 0.85, "PostgreSQL development directly exercises relational SQL querying."),
        "mysql": ("closely_related", 0.60, "Relational SQL skills transfer between PostgreSQL and MySQL."),
        "sqlite": ("closely_related", 0.65, "Relational SQL concepts transfer cleanly."),
        "ms_sql": ("closely_related", 0.55, "Relational SQL skills transfer, though T-SQL specifics differ."),
    },
    "sqlite": {
        "sql": ("closely_related", 0.80, "SQLite usage exercises standard SQL queries."),
        "mysql": ("closely_related", 0.50, "Basic SQL transfers from SQLite to MySQL."),
        "postgresql": ("closely_related", 0.50, "Basic SQL transfers from SQLite to PostgreSQL."),
    },
    "ms_sql": {
        "sql": ("closely_related", 0.85, "MS SQL / T-SQL directly exercises SQL."),
        "postgresql": ("closely_related", 0.55, "Relational database skills transfer between MS SQL and PostgreSQL."),
        "mysql": ("closely_related", 0.55, "Relational database skills transfer between MS SQL and MySQL."),
    },
    "sql": {
        "mysql": ("transferable", 0.40, "General SQL transfers, but MySQL-specific administration/syntax is not demonstrated."),
        "postgresql": ("transferable", 0.40, "General SQL transfers, but PostgreSQL-specific features are not demonstrated."),
        "ms_sql": ("transferable", 0.35, "General SQL transfers, but MS SQL / T-SQL specifics are not demonstrated."),
        "sqlite": ("transferable", 0.45, "General SQL transfers toward SQLite."),
    },
    "mongodb": {
        "nosql": ("closely_related", 0.80, "MongoDB is a document-oriented NoSQL database."),
    },
    "redis": {
        "nosql": ("closely_related", 0.60, "Redis is an in-memory NoSQL key-value store."),
    },

    # BI, Cloud, DevOps & Testing siblings
    "power_bi": {
        "tableau": ("closely_related", 0.60, "BI dashboarding and visual analytics transfer between Power BI and Tableau."),
        "looker": ("closely_related", 0.55, "BI reporting concepts transfer toward Looker."),
        "data_analysis": ("closely_related", 0.70, "Power BI work supports data analysis and reporting."),
    },
    "tableau": {
        "power_bi": ("closely_related", 0.60, "BI dashboarding transfers between Tableau and Power BI."),
        "looker": ("closely_related", 0.55, "BI reporting concepts transfer toward Looker."),
        "data_analysis": ("closely_related", 0.70, "Tableau reporting demonstrates analytical visualization."),
    },
    "looker": {
        "power_bi": ("closely_related", 0.55, "BI analytics transfer between Looker and Power BI."),
        "tableau": ("closely_related", 0.55, "BI analytics transfer between Looker and Tableau."),
    },
    "aws": {
        "gcp": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between AWS and GCP."),
        "azure": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between AWS and Azure."),
    },
    "gcp": {
        "aws": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between GCP and AWS."),
        "azure": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between GCP and Azure."),
    },
    "azure": {
        "aws": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between Azure and AWS."),
        "gcp": ("closely_related", 0.55, "Cloud infrastructure concepts transfer between Azure and GCP."),
    },
    "github": {
        "git": ("closely_related", 0.75, "GitHub usage typically involves Git repository workflows."),
        "gitlab": ("closely_related", 0.65, "Repository collaboration workflows transfer between GitHub and GitLab."),
    },
    "gitlab": {
        "git": ("closely_related", 0.75, "GitLab workflows involve Git."),
        "github": ("closely_related", 0.65, "Repository workflows transfer between GitLab and GitHub."),
    },
    "docker": {
        "kubernetes": ("transferable", 0.40, "Docker containerization provides foundation for Kubernetes orchestration."),
    },
    "kubernetes": {
        "docker": ("closely_related", 0.75, "Kubernetes orchestration builds on container runtime knowledge."),
    },
    "playwright": {
        "cypress": ("closely_related", 0.65, "Browser automation skills transfer between Playwright and Cypress."),
        "selenium": ("closely_related", 0.60, "End-to-end web automation skills transfer."),
        "unit_testing": ("transferable", 0.45, "Automated QA testing experience transfers toward unit testing."),
    },
    "cypress": {
        "playwright": ("closely_related", 0.65, "Browser E2E testing transfers between Cypress and Playwright."),
        "selenium": ("closely_related", 0.60, "Web automation concepts transfer."),
    },
    "jest": {
        "vitest": ("closely_related", 0.75, "Vitest shares Jest-compatible test APIs."),
        "unit_testing": ("closely_related", 0.85, "Jest usage demonstrates unit testing practice."),
    },
    "pytest": {
        "unit_testing": ("closely_related", 0.85, "PyTest usage demonstrates automated unit testing."),
    },
    "hubspot": {
        "crm": ("closely_related", 0.75, "HubSpot experience demonstrates CRM workflow administration."),
        "salesforce": ("closely_related", 0.50, "CRM concepts transfer between HubSpot and Salesforce."),
    },
    "salesforce": {
        "crm": ("closely_related", 0.80, "Salesforce experience demonstrates enterprise CRM usage."),
        "hubspot": ("closely_related", 0.50, "CRM workflows transfer between Salesforce and HubSpot."),
    },
    "accounting": {
        "gaap": ("transferable", 0.40, "General accounting provides foundation, though explicit GAAP compliance is unverified."),
        "reconciliation": ("closely_related", 0.65, "Accounting workflows commonly cover account reconciliation."),
    },
    "financial_modeling": {
        "forecasting": ("closely_related", 0.75, "Financial modeling involves building revenue/cash-flow forecasts."),
        "variance_analysis": ("closely_related", 0.65, "Financial modeling supports budget-vs-actual variance analysis."),
        "excel": ("closely_related", 0.70, "Financial models are commonly built in spreadsheet tools."),
    },
    "excel": {
        "financial_modeling": ("transferable", 0.35, "Excel provides spreadsheet foundation, though financial modeling is unverified."),
    },
    "agile": {
        "scrum": ("transferable", 0.50, "Agile experience transfers toward formal Scrum ceremonies."),
    },
    "scrum": {
        "agile": ("closely_related", 0.85, "Scrum is an Agile delivery framework."),
    },
}


def resolve_skill_relation(
    candidate_keys: Set[str],
    required_key: str,
) -> Tuple[Optional[str], str, float, str]:
    """Find best matching skill key for ``required_key`` in ``candidate_keys``.

    Returns ``(matched_candidate_key, relation_type, credit, rationale)`` where
    ``relation_type`` is one of ``exact``, ``closely_related``, ``transferable``, ``missing``.
    """
    if not required_key or not candidate_keys:
        return None, "missing", 0.0, ""
    if required_key in candidate_keys:
        return required_key, "exact", 1.0, "Direct match."

    best: Tuple[Optional[str], str, float, str] = (None, "missing", 0.0, "")
    for cand_k in sorted(candidate_keys):
        edge = (SKILL_RELATIONS.get(cand_k) or {}).get(required_key)
        if edge:
            rel_type, credit, rationale = edge
            if credit > best[2]:
                best = (cand_k, rel_type, credit, rationale)
    return best


# Cross-domain functional activity / responsibility facets.
# Tuple: (facet_id, display_label, compiled_regex)
ACTIVITY_FACET_SPECS: List[Tuple[str, str, re.Pattern]] = [
    (
        "api_design_development",
        "API Design & Development",
        re.compile(
            r"\b(?:design(?:ing|ed)?|develop(?:ing|ed)?|build(?:ing)?|built|creat(?:e|ing|ed)|"
            r"architect(?:ing|ed)?|expos(?:e|ing|ed)|author(?:ing|ed)?|implement(?:ing|ed)?)\b"
            r"[^.;\n]{0,45}\b(?:rest(?:ful)?\s*apis?|apis?|endpoints?|microservices?|web\s+services?|http\s+services?|graphql)\b"
            r"|\b(?:rest(?:ful)?\s*apis?|api)\s+(?:development|design|architecture|creation|building)\b",
            re.I,
        ),
    ),
    (
        "api_integration",
        "API & Service Integration",
        re.compile(
            r"\b(?:integrat(?:e|ing|ed|ion)|consum(?:e|ing|ed)|connect(?:ing|ed)?|third[- ]party\s+(?:apis?|services?)|"
            r"external\s+(?:apis?|services?)|webhooks?|rest\s*apis?)\b",
            re.I,
        ),
    ),
    (
        "backend_implementation",
        "Backend & Application Logic",
        re.compile(
            r"\b(?:backend|back[- ]end|server[- ]side|crud|business\s+logic|application\s+logic|backend\s+services?|"
            r"web\s+applications?|software\s+components?)\b",
            re.I,
        ),
    ),
    (
        "database_design_optimization",
        "Database Design & Query Optimization",
        re.compile(
            r"\b(?:design(?:ing|ed)?|architect(?:ing|ed)?|model(?:ing|ed)?|optimiz(?:e|ing|ed)|tun(?:e|ing|ed)|"
            r"index(?:ing|ed)?|normaliz(?:e|ing|ed)|complex|performance)\b"
            r"[^.;\n]{0,45}\b(?:database|tables?|schemas?|data\s+models?|sql|queries|ctes?|migrations?|stored\s+procedures?)\b"
            r"|\b(?:database|schema|table)\s+(?:design|modeling|optimization|tuning|architecture)\b"
            r"|\bquery\s+(?:optimization|tuning|performance)\b",
            re.I,
        ),
    ),
    (
        "database_usage",
        "Database & Query Operations",
        re.compile(
            r"\b(?:sql\s+queries|relational\s+queries|database\s+(?:operations?|integrations?|persistence)|"
            r"tables?\s+and\s+queries|crud\s+operations?|mysql|postgresql|sqlite|mongodb|queries)\b",
            re.I,
        ),
    ),
    (
        "frontend_ui_development",
        "Frontend UI & Accessibility",
        re.compile(
            r"\b(?:frontend|front[- ]end|user\s+interfaces?|ui\s+components?|responsive\s+(?:ui|interfaces?|layouts?|design)|"
            r"accessibility|wcag|wireframes?|landing\s+pages?|dashboards?|state\s+management)\b",
            re.I,
        ),
    ),
    (
        "testing_qa",
        "Testing & Quality Assurance",
        re.compile(
            r"\b(?:unit\s+tests?|automated\s+tests?|integration\s+tests?|e2e|test\s+(?:cases?|plans?|suites?)|"
            r"qa|quality\s+assurance|manual\s+testing|cross[- ]browser\s+(?:and\s+device\s+)?testing|validation)\b",
            re.I,
        ),
    ),
    (
        "maintenance_debugging",
        "Debugging & Production Maintenance",
        re.compile(
            r"\b(?:debug(?:ging|ged)?|troubleshoot(?:ing|ed)?|investigat(?:e|ing|ed)\s+(?:anomalies|issues|bugs|discrepancies)|"
            r"root[- ]cause|bug\s+fix(?:es|ing)?|defect|issue\s+resolution|maintain(?:ing|ed)?|production\s+(?:issues?|support|systems?)|refactor(?:ing|ed)?)\b",
            re.I,
        ),
    ),
    (
        "deployment_devops",
        "Deployment & Infrastructure Automation",
        re.compile(
            r"\b(?:deploy(?:ment|ing|ed)?|ci/cd|containers?|containeriz(?:e|ing|ed)|docker|kubernetes|"
            r"cloud\s+(?:infrastructure|pipelines?)|github\s+actions|release\s+management)\b",
            re.I,
        ),
    ),
    (
        "architecture_system_design",
        "System Architecture & Technical Ownership",
        re.compile(
            r"\b(?:system\s+(?:architecture|design)|architect(?:ing|ed)?|scalability|high\s+availability|"
            r"distributed\s+systems?|technical\s+direction|own(?:ing|ed)?\s+production\s+reliability)\b",
            re.I,
        ),
    ),
    (
        "data_analysis_reporting",
        "Data Analysis, Pipelines & BI Reporting",
        re.compile(
            r"\b(?:data\s+(?:analysis|analytics|pipelines?|models?|discrepancies|insights?)|etl|reporting\s+pipelines?|"
            r"business\s+intelligence|bi\s+visualizations?|kpi\s+dashboards?|executive\s+(?:metrics|reports?|dashboards?)|"
            r"data\s+visualization|metric\s+definitions?)\b",
            re.I,
        ),
    ),
    (
        "financial_accounting",
        "Financial Analysis & Reconciliation",
        re.compile(
            r"\b(?:financial\s+(?:models?|modeling|statements?|reports?|analysis)|variance\s+(?:models?|analysis)|"
            r"cash[- ]flow|forecast(?:ing|s)?|reconcil(?:e|ing|ed|iation)|ledgers?|audit(?:ing|s)?|budget(?:ing|s)?)\b",
            re.I,
        ),
    ),
    (
        "marketing_growth",
        "Growth Marketing, SEO & Campaigns",
        re.compile(
            r"\b(?:seo|growth\s+strategy|campaigns?|lifecycle\s+email|email\s+workflows?|conversion\s+funnels?|"
            r"funnel\s+metrics?|copywriting|demand[- ]generation|content\s+strategy|paid\s+acquisition)\b",
            re.I,
        ),
    ),
    (
        "collaboration_stakeholders",
        "Cross-Functional Collaboration & Reviews",
        re.compile(
            r"\b(?:collaborat(?:e|ing|ed)|partner(?:ed|ing)?\s+with|stakeholders?|cross[- ]functional|"
            r"code\s+reviews?|sprint|agile\s+ceremonies|requirement\s+gathering|present(?:ing|ed)?\s+to)\b",
            re.I,
        ),
    ),
    (
        "leadership_mentoring",
        "Technical Leadership & Mentoring",
        re.compile(
            r"\b(?:mentor(?:ing|ed)?|coach(?:ing|ed)?|lead(?:ing)?\s+(?:a\s+team|engineers|initiatives)|"
            r"manage(?:d|ment)?\s+(?:direct\s+reports?|team)|own(?:ing|ed)?\s+(?:roadmap|strategy))\b",
            re.I,
        ),
    ),
    (
        "compliance_documentation",
        "Compliance, Safety & Documentation",
        re.compile(
            r"\b(?:hipaa|gdpr|soc\s*2|compliance|clinical\s+documentation|patient\s+records?|regulatory|"
            r"standard\s+operating\s+procedures?|documentation|audit\s+trail)\b",
            re.I,
        ),
    ),
]

# Directed facet substitution rules: candidate_facet -> {jd_facet: (classification, credit, note)}
FACET_RELATIONS: Dict[str, Dict[str, Tuple[str, float, str]]] = {
    "api_design_development": {
        "api_integration": ("closely_related", 0.85, "Building APIs transfers directly to integrating external APIs."),
        "backend_implementation": ("closely_related", 0.75, "API development demonstrates backend engineering."),
    },
    "api_integration": {
        "api_design_development": ("closely_related", 0.60, "Integrated third-party APIs, though designing/building APIs from scratch is not explicitly shown."),
    },
    "database_design_optimization": {
        "database_usage": ("closely_related", 0.90, "Schema design and query tuning include database querying."),
        "data_analysis_reporting": ("transferable", 0.45, "Complex SQL querying transfers partially to analytical reporting."),
    },
    "database_usage": {
        "database_design_optimization": ("closely_related", 0.55, "Database operations shown, though complex query tuning/schema optimization is less detailed."),
    },
    "backend_implementation": {
        "api_design_development": ("transferable", 0.45, "Backend logic/CRUD shown, though dedicated API design is not explicitly detailed."),
        "architecture_system_design": ("transferable", 0.35, "Backend implementation provides foundation, not full system architecture ownership."),
    },
    "testing_qa": {
        "maintenance_debugging": ("closely_related", 0.60, "Testing & QA workflows relate closely to defect diagnosis."),
    },
    "maintenance_debugging": {
        "testing_qa": ("closely_related", 0.55, "Troubleshooting and fixing issues supports QA readiness."),
    },
    "data_analysis_reporting": {
        "financial_accounting": ("transferable", 0.45, "KPI reporting and variance metrics transfer partially, though formal ledger reconciliation is distinct."),
    },
    "financial_accounting": {
        "data_analysis_reporting": ("closely_related", 0.60, "Financial variance and reporting models exercise analytical skills."),
    },
    "collaboration_stakeholders": {
        "leadership_mentoring": ("transferable", 0.35, "Cross-functional collaboration shown, though formal team leadership/mentoring is not established."),
    },
    "leadership_mentoring": {
        "collaboration_stakeholders": ("closely_related", 0.85, "Leading and mentoring teams entails stakeholder collaboration."),
    },
}


def extract_activity_facets(text: str) -> Set[str]:
    """Identify semantic functional activity facets present in a line/bullet."""
    if not text or _SKILL_GUARDRAIL_LINE_RE.search(text):
        return set()
    facets: Set[str] = set()
    for fid, _, rx in ACTIVITY_FACET_SPECS:
        if rx.search(text):
            facets.add(fid)
    return facets


def facet_display_name(facet_id: str) -> str:
    for fid, lbl, _ in ACTIVITY_FACET_SPECS:
        if fid == facet_id:
            return lbl
    return facet_id.replace("_", " ").title()

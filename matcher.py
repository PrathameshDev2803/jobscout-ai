"""Shared matching backend: DISCOVERY (eligible YES/NO) + MATCH (0-100).

Pipeline: profile -> hard filter (location, experience, core stack)
          -> tiered skill match (must_have > important > nice_to_have) -> score.
Fetching and matching are separate problems; this module is the matching half.
"""
import html
import re

# ---------- skill vocabulary: name -> regex (case-insensitive) ----------
SKILL_PATTERNS = [
    ("C#", r"c#"),
    ("ASP.NET", r"asp\.net"),
    (".NET", r"\.net\b|dotnet"),
    ("Entity Framework", r"entity framework|\bef core\b"),
    ("MS SQL", r"ms[\s-]?sql|sql server|\bt-?sql\b|stored procedures?|\btriggers\b"),
    ("PostgreSQL", r"postgres(ql)?\b"),
    ("MongoDB", r"mongo(db)?\b"),
    ("Redis", r"\bredis\b"),
    ("Cassandra", r"\bcassandra\b"),
    ("NoSQL", r"\bnosql\b"),
    ("SQL", r"\bsql\b"),
    ("React", r"\breact(\.?js)?\b|reactjs\b"),
    ("Next.js", r"next(\.js)?\b"),
    ("Angular", r"angular"),
    ("Vue", r"\bvue(\.?js)?\b|vuejs\b"),
    ("Redux", r"redux"),
    ("TypeScript", r"typescript|\bts\b"),
    ("JavaScript", r"javascript|\bjs\b"),
    ("HTML", r"\bhtml\b"),
    ("CSS", r"\bcss\b"),
    ("Tailwind", r"tailwind"),
    ("Node.js", r"node(\.?js)?\b|nodejs\b"),
    ("Express", r"express"),
    ("NestJS", r"nestjs"),
    ("REST API", r"\brest(ful)?\b|web api"),
    ("GraphQL", r"graphql"),
    ("JWT/OAuth", r"\bjwt\b|oauth"),
    ("Microservices", r"microservices?"),
    ("Python", r"\bpython\b"),
    ("Django", r"django"),
    ("FastAPI", r"fastapi"),
    ("Flask", r"flask"),
    ("PHP", r"\bphp\b"),
    ("Laravel", r"laravel"),
    ("Java", r"\bjava(?!script)\b"),
    ("Spring", r"\bspring\b"),
    ("Ruby", r"\bruby\b"),
    ("Rails", r"\brails\b"),
    ("Go", r"\bgolang\b"),
    ("Docker", r"docker"),
    ("Git", r"\bgit\b"),
    ("AWS", r"\baws\b"),
    ("CI/CD", r"ci/cd|cicd"),
    ("Kubernetes", r"kubernetes|\bk8s\b"),
]
_PATTERNS = [(n, re.compile(p, re.I)) for n, p in SKILL_PATTERNS]

BACKEND_FAMILIES = {
    "dotnet": ["C#", ".NET", "ASP.NET", "Entity Framework"],
    "node": ["Node.js", "Express", "NestJS"],
    "python": ["Python", "Django", "FastAPI", "Flask"],
    "php": ["PHP", "Laravel"],
    "java": ["Java", "Spring"],
    "ruby": ["Ruby", "Rails"],
    "go": ["Go"],
}
FRONTEND_CORE = ["React", "Angular", "Vue", "Next.js"]

TIER_WEIGHTS = {"must_have": 3, "important": 2, "nice_to_have": 1}

OTHER_METROS = ["bangalore", "bengaluru", "delhi", "new delhi", "noida", "gurgaon", "gurugram",
                "hyderabad", "chennai", "pune", "kolkata", "ahmedabad", "kochi",
                "coimbatore", "jaipur", "lucknow", "indore", "surat", "nagpur",
                "chandigarh", "bhubaneswar", "visakhapatnam", "trivandrum", "thiruvananthapuram"]
MUMBAI_MMR = [
    "mumbai", "bombay", "navi mumbai", "thane", "kalyan", "dombivli",
    "mira bhayandar", "navi-mumbai", "airoli", "ghansoli", "rabale",
    "mahape", "vashi", "nerul", "andheri", "bkc", "kurla", "dadar",
    "borivali", "goregaon", "malad", "powai", "kanjurmarg", "bhandup", "mulund"
]
FOREIGN_HINTS = ["usa", "united states", "us", "u.s.", "uk", "united kingdom", "germany",
                 "deutschland", "canada", "singapore", "australia", "berlin",
                 "london", "paris", "europe", "argentina", "mexico", "peru",
                 "brazil", "poland", "netherlands", "switzerland", "ireland",
                 "spain", "france", "austria", "sweden", "japan", "new zealand",
                 "romania", "norway", "denmark", "finland", "italy", "portugal",
                 "czech", "hungary", "dach", "ontario", "colombia", "chile", "philippines"]
# state names: bare "Karnataka" (no city, no India ctx) must still reject
OTHER_STATES = ["karnataka", "tamil nadu", "telangana", "andhra pradesh", "kerala",
                "west bengal", "gujarat", "rajasthan", "punjab", "uttar pradesh",
                "madhya pradesh", "bihar", "odisha", "assam", "haryana",
                "uttarakhand", "chhattisgarh", "jharkhand", "himachal pradesh",
                "goa", "delhi"]
ALL_DBS = ["MS SQL", "MySQL", "PostgreSQL", "MongoDB"]
STATE_CODES = {"ka": "karnataka", "mh": "maharashtra", "tn": "tamil nadu",
               "ap": "andhra pradesh", "ts": "telangana", "kl": "kerala",
               "dl": "delhi", "wb": "west bengal", "gj": "gujarat",
               "rj": "rajasthan", "pb": "punjab", "up": "uttar pradesh",
               "mp": "madhya pradesh", "hr": "haryana", "uk": "uttarakhand",
               "ct": "chhattisgarh", "jh": "jharkhand", "hp": "himachal pradesh",
               "ga": "goa"}
SENIOR_TITLE = re.compile(r"\bsenior\b|\bsr\.?\b|lead|principal|staff|architect|manager|director|\bhead of\b|\bvp\b", re.I)
ROLE_TITLE = re.compile(r"develop|engineer|software|\bsde\b|\bdev\b|web|frontend|front.end|backend|back.end|full.?stack|programmer|technical staff|\bmts\b", re.I)
NON_DEV_TITLE = re.compile(r"\b(sales|account|marketing|recruiter|hr|talent|salesperson|sales engineer|business development|\bbda\b|writer|content writer|designer|graphic design|product designer)\b", re.I)
REMOTE_HINTS = ["remote", "work from home", "wfh", "anywhere", "work-from-home"]


def detect_skills(text):
    t = text or ""
    return [name for name, rx in _PATTERNS if rx.search(t)]


# ---------- profile helpers ----------
def profile_location(p):
    """Backward compat: dict {city,state,country} or legacy 'Bangalore, India' string."""
    loc = p.get("location", {})
    if isinstance(loc, dict):
        city = loc.get("city", "")
        state = loc.get("state", "")
        country = loc.get("country", "India")
    else:
        parts = [x.strip() for x in str(loc).split(",")]
        city, state, country = (parts + ["", "", "India"])[:3]
    prefs = p.get("work_preferences", {})
    if not isinstance(prefs, dict):
        prefs = {}
    prefs = {"remote": prefs.get("remote", True),
             "hybrid": prefs.get("hybrid", True),
             "onsite": prefs.get("onsite", True)}
    return city, state, country, prefs


def get_location_label(p):
    city, state, _, _ = profile_location(p)
    return f"{city}, {state}" if city and state else (city or state or "India")


def profile_families(p):
    """Backend stack families the profile actually works in, derived from skills list."""
    skills = [s.lower() for s in p.get("skills", [])]
    fams = set()
    for fam, members in BACKEND_FAMILIES.items():
        if any(m.lower() in skills for m in members):
            fams.add(fam)
    return fams


def profile_dbs(p):
    skills = [s.lower() for s in p.get("skills", [])]
    return {d for d in ALL_DBS if d.lower() in skills}


def location_match(job_loc, p):
    from core.job_fit.eligibility import check_location_eligibility
    ok, reason, _ = check_location_eligibility(job_loc, p or {})
    return ok, reason


# ---------- hard filter 2: experience ----------
def extract_experience(jd_text):
    t = (jd_text or "").lower()
    mins, maxs = [], []
    for a, b in re.findall(r"(\d+)\s*(?:-|–|to)\s*(\d+)\s*(?:years|yrs)", t):
        mins.append(int(a))
        maxs.append(int(b))
    for a in re.findall(r"(\d+)\s*\+\s*(?:years|yrs)", t):
        mins.append(int(a))
    for a in re.findall(r"minimum\s*(?:of\s*)?(\d+)\s*(?:years|yrs|year)", t):
        mins.append(int(a))
    if not mins:
        # standalone "N years (of) experience" only counts when no range/minimum found,
        # else a range max like "3 to 6 years of experience" double-counts as a min
        for a in re.findall(r"(\d+)\s*(?:years|yrs)\s*(?:of\s*)?experience", t):
            mins.append(int(a))
    if not mins:
        return None
    return max(mins), max(maxs) if maxs else None


def experience_verdict(req_min, profile_yrs):
    if req_min is None:
        return True, 1.0, "not specified"
    gap = req_min - profile_yrs
    if gap <= 0:
        return True, 1.0, "fits"
    if gap == 1:
        return True, 0.85, "1 yr stretch"
    if gap <= 3:
        return True, 0.6, "experience gap"
    return False, 0.3, "senior role"


# ---------- JD skill tiers ----------
def extract_tiers(title, description):
    """must_have (requirements) > important (title/responsibilities) > nice_to_have (preferred)."""
    desc = description or ""
    # Strip HTML tags and entities so section headings & inline requirements are clean
    clean_desc = re.sub(r"<br\s*/?>|</p>|</li>|</div>", "\n", desc, flags=re.I)
    clean_desc = re.sub(r"<[^>]+>", " ", clean_desc)
    clean_desc = html.unescape(clean_desc)

    lines = [ln.strip() for ln in clean_desc.splitlines() if ln.strip()]
    must, imp, nice = [], [], []
    section = "body"

    req_rx = re.compile(r"\b(requirements?|required|must[\s-]have|what you.ll need|qualifications?|essential|mandatory|prerequisites?|key skills?)\b", re.I)
    nice_rx = re.compile(r"\b(preferred|nice[\s-]to[\s-]have|good[\s-]to[\s-]have|\bbonus\b|\bplus\b|optional|desired)\b", re.I)
    resp_rx = re.compile(r"\b(responsib|what you.ll do|role overview|about the role|you will)\b", re.I)

    for ln in lines:
        l = ln.lower()
        new_section = None
        if req_rx.search(l) and (len(l) < 100 or ":" in ln):
            new_section = "must"
        elif nice_rx.search(l) and (len(l) < 100 or ":" in ln):
            new_section = "nice"
        elif resp_rx.search(l) and (len(l) < 100 or ":" in ln):
            new_section = "resp"

        if new_section:
            section = new_section
            if ":" in ln:
                ln = ln.split(":", 1)[1].strip()
                l = ln.lower()
                if not ln:
                    continue
            else:
                continue

        found = detect_skills(ln)
        if not found:
            continue
        if nice_rx.search(l):
            nice.extend(found)
        elif req_rx.search(l):
            must.extend(found)
        elif section == "must":
            must.extend(found)
        elif section == "nice":
            nice.extend(found)
        else:
            imp.extend(found)

    for s in detect_skills(title):
        if s not in must and s not in nice:
            imp.append(s)

    def dedup(seq):
        out = []
        for x in seq:
            if x not in out:
                out.append(x)
        return out

    tiers = {"must_have": dedup(must), "important": dedup(imp), "nice_to_have": dedup(nice)}
    for s in tiers["must_have"]:
        tiers["important"] = [x for x in tiers["important"] if x != s]
        tiers["nice_to_have"] = [x for x in tiers["nice_to_have"] if x != s]
    for s in tiers["important"]:
        tiers["nice_to_have"] = [x for x in tiers["nice_to_have"] if x != s]
    return tiers


def jd_primary_family(tiers):
    """Backend family with most must+important hits. None = frontend-only / unrecognizable JD."""
    scored = {}
    pool = tiers["must_have"] + tiers["important"]
    for fam, members in BACKEND_FAMILIES.items():
        scored[fam] = sum(1 for m in members if m in pool)
    best = max(scored, key=scored.get)
    return best if scored[best] else None


# ---------- unified pipeline: evidence-based 5-dimensional job-fit ----------
def compute_match(profile, job, *, use_ai=False, ai_caller=None, weights=None, reference_date=None, knockout_score_cap=None):
    """Evaluate candidate-job fit via the unified 5-dimensional evidence engine."""
    from core.job_fit.engine import evaluate_job_fit
    return evaluate_job_fit(
        profile,
        job,
        use_ai=use_ai,
        ai_caller=ai_caller,
        weights=weights,
        reference_date=reference_date,
        knockout_score_cap=knockout_score_cap,
    )


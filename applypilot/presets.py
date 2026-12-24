"""Turn a few simple answers (level, focus, skills, locations) into a complete profile.yaml.

Everything here is plain data, so it's easy to tweak: add a skill to SKILLS, a city alias to CITY_ALIASES,
or adjust what a level means in LEVELS.
"""
import re
import zipfile
from pathlib import Path

import yaml

PLACEHOLDER = "CHANGE_ME"

_NUM = r"(engineer|developer|sde|swe)[- ]?"

# What each career level accepts/rejects in a job title, and the lowest "N+ years" a job may ask for.
LEVELS = {
    "fresher": {
        "years": (0, 1),
        "seniority_required": False,
        "include": [r"new grad(uate)?", r"graduate", r"early career", r"university grad(uate)?", r"campus", r"entry[- ]level",
                    r"associate", r"junior", r"jr\.?", r"trainee", r"fresher", _NUM + r"(i|1)"],
        "exclude": [r"senior", r"sr\.?", r"staff", r"principal", r"lead", r"architect", r"distinguished",
                    _NUM + r"(ii|iii|iv|v|2|3|4|5)"],
        "min_years_asked": 0,
    },
    "junior": {
        "years": (1, 3),
        "seniority_required": False,
        "include": [r"associate", r"junior", r"jr\.?", _NUM + r"(i|ii|1|2)"],
        "exclude": [r"senior", r"sr\.?", r"staff", r"principal", r"lead", r"architect", r"distinguished",
                    _NUM + r"(iii|iv|v|3|4|5)"],
        "min_years_asked": 0,
    },
    "mid": {
        "years": (3, 6),
        "seniority_required": False,
        "include": [_NUM + r"(ii|iii|2|3)", r"senior", r"sr\.?"],
        "exclude": [r"staff", r"principal", r"distinguished", r"architect", r"new grad(uate)?", r"graduate",
                    r"entry[- ]level", r"junior", r"jr\.?", r"trainee", _NUM + r"(i|1)"],
        "min_years_asked": 2,
    },
    "senior": {
        "years": (6, 10),
        "seniority_required": True,
        "include": [r"senior", r"sr\.?", r"lead", r"member of technical staff", r"mts", _NUM + r"(iii|iv|3|4)"],
        "exclude": [r"junior", r"jr\.?", r"new grad(uate)?", r"graduate", r"entry[- ]level", r"associate", r"trainee",
                    r"principal", r"distinguished", _NUM + r"(i|ii|1|2)"],
        "min_years_asked": 4,
    },
    "staff": {
        "years": (10, 40),
        "seniority_required": True,
        "include": [r"staff", r"principal", r"lead", r"architect", r"distinguished", r"member of technical staff",
                    _NUM + r"(iv|v|4|5)"],
        "exclude": [r"junior", r"jr\.?", r"new grad(uate)?", r"graduate", r"entry[- ]level", r"associate", r"trainee",
                    _NUM + r"(i|ii|1|2)"],
        "min_years_asked": 7,
    },
}

GENERIC_TITLES = [r"software engineer", r"software developer", r"software development engineer", r"sde", r"swe",
                  r"member of technical staff", r"mts", r"programmer"]

# Job families. `titles` = what to accept, `bonus` = title words that add points, `search` = terms used on
# career sites that need a search query (Google, Amazon, Apple, Workday).
FOCUSES = {
    "backend": {
        "titles": [r"back[- ]?end", r"server[- ]side", r"platform engineer", r"api engineer", r"distributed systems",
                   r"(java|python|go|golang|node(\.?js)?|\.net|c#|c\+\+|ruby|php|scala|kotlin|rust) (engineer|developer)"],
        "bonus": [r"back[- ]?end", r"platform", r"distributed", r"api", r"infrastructure"],
        "search": ["software engineer", "backend engineer"],
    },
    "frontend": {
        "titles": [r"front[- ]?end", r"ui (engineer|developer)", r"web (engineer|developer)",
                   r"(react|angular|vue|javascript|typescript) (engineer|developer)"],
        "bonus": [r"front[- ]?end", r"ui", r"web", r"react", r"angular"],
        "search": ["frontend engineer", "software engineer"],
    },
    "fullstack": {
        "titles": [r"full[- ]?stack"],
        "bonus": [r"full[- ]?stack"],
        "search": ["full stack engineer", "software engineer"],
    },
    "mobile": {
        "titles": [r"ios", r"android", r"mobile", r"react native", r"flutter"],
        "bonus": [r"ios", r"android", r"mobile"],
        "search": ["mobile engineer", "ios engineer", "android engineer"],
    },
    "data": {
        "titles": [r"data engineer", r"(ml|machine learning|ai|applied ai|llm|genai|mlops|deep learning) engineer",
                   r"applied scientist", r"data scientist", r"research engineer", r"analytics engineer"],
        "bonus": [r"data", r"ml", r"machine learning", r"ai", r"llm", r"genai"],
        "search": ["data engineer", "machine learning engineer"],
    },
    "devops": {
        "titles": [r"devops", r"sre", r"site reliability", r"(cloud|infrastructure|platform|build|release) engineer"],
        "bonus": [r"devops", r"sre", r"reliability", r"infrastructure", r"cloud", r"platform"],
        "search": ["devops engineer", "site reliability engineer"],
    },
    "qa": {
        "titles": [r"sdet", r"qa", r"(test|quality|automation) engineer", r"software development engineer in test"],
        "bonus": [r"sdet", r"automation", r"qa"],
        "search": ["sdet", "qa automation engineer"],
        "no_generic": True,
    },
    "embedded": {
        "titles": [r"embedded", r"firmware", r"systems software", r"kernel", r"device driver"],
        "bonus": [r"embedded", r"firmware", r"kernel"],
        "search": ["embedded software engineer"],
    },
}
FOCUSES["any"] = {"titles": [], "bonus": [], "search": ["software engineer"]}

# Titles rejected unless the matching focus was chosen.
OWNED_EXCLUDES = {
    "frontend": [r"front[- ]?end", r"ui engineer"],
    "mobile": [r"ios", r"android", r"mobile"],
    "data": [r"data scientist", r"applied scientist", r"research scientist"],
    "qa": [r"qa", r"sdet", r"test", r"quality"],
    "embedded": [r"embedded", r"firmware", r"hardware", r"silicon", r"asic", r"fpga", r"verification"],
}
COMMON_EXCLUDES = [r"intern(ship)?", r"sales", r"support", r"recruit\w*", r"manager", r"director", r"vp",
                   r"vice president", r"head of", r"analyst", r"designer", r"marketing", r"account executive",
                   r"customer success"]

# (display name, regex for matching in a resume or job description, is_language)
SKILLS = [
    ("Java", r"java(?!\s*script)", True), ("Python", r"python", True), ("C++", r"c\+\+", True), ("C#", r"c#", True),
    ("Go", r"golang|go(?=\s*(?:,|/|\||and\b|or\b|\)))", True), ("JavaScript", r"javascript|js(?=\s*[,/])", True),
    ("TypeScript", r"typescript", True), ("Kotlin", r"kotlin", True), ("Swift", r"swift(?!ui)", True),
    ("Rust", r"rust", True), ("Ruby", r"ruby", True), ("PHP", r"php", True), ("Scala", r"scala", True),
    ("Dart", r"dart", True), ("Objective-C", r"objective[- ]c", True), ("SQL", r"sql", True),
    ("React", r"reactjs|react\.js|react(?=\s*(?:[,/)]|and\b|or\b|hooks\b|redux\b|components?\b|developer|engineer))", False),
    ("Angular", r"angular(js)?", False), ("Vue", r"vue(\.?js)?", False),
    ("Next.js", r"next\.?js", False), ("Node.js", r"node(\.?js)?", False), ("Express", r"express\.?js", False),
    ("Spring Boot", r"spring( boot)?", False), ("Django", r"django", False), ("Flask", r"flask", False),
    ("FastAPI", r"fastapi", False), (".NET", r"\.net( core)?|asp\.net", False), ("Rails", r"rails", False),
    ("Laravel", r"laravel", False), ("GraphQL", r"graphql", False), ("REST APIs", r"restful|rest ?apis?", False),
    ("gRPC", r"grpc", False), ("Microservices", r"micro[- ]?services?", False),
    ("Distributed systems", r"distributed systems?", False), ("System design", r"system design", False),
    ("AWS", r"aws|amazon web services", False), ("Azure", r"azure", False), ("GCP", r"gcp|google cloud", False),
    ("Docker", r"docker", False), ("Kubernetes", r"kubernetes|k8s", False), ("Terraform", r"terraform", False),
    ("Ansible", r"ansible", False), ("CI/CD", r"ci ?/ ?cd", False), ("Jenkins", r"jenkins", False),
    ("GitHub Actions", r"github actions", False), ("Linux", r"linux", False), ("Kafka", r"kafka", False),
    ("RabbitMQ", r"rabbitmq", False), ("Redis", r"redis", False), ("PostgreSQL", r"postgres(ql)?", False),
    ("MySQL", r"mysql", False), ("MongoDB", r"mongo(db)?", False), ("Cassandra", r"cassandra", False),
    ("DynamoDB", r"dynamodb", False), ("Elasticsearch", r"elastic ?search", False), ("Snowflake", r"snowflake", False),
    ("Spark", r"spark", False), ("Hadoop", r"hadoop", False), ("Airflow", r"airflow", False), ("dbt", r"dbt", False),
    ("Pandas", r"pandas", False), ("NumPy", r"numpy", False), ("TensorFlow", r"tensorflow", False),
    ("PyTorch", r"pytorch", False), ("scikit-learn", r"scikit[- ]learn|sklearn", False),
    ("Machine learning", r"machine learning", False), ("Deep learning", r"deep learning", False),
    ("NLP", r"nlp|natural language processing", False), ("Computer vision", r"computer vision", False),
    ("LLMs / GenAI", r"llms?|large language models?|generative ai|genai|gen ai", False),
    ("RAG", r"rag|retrieval[- ]augmented", False), ("AI agents", r"ai agents?|agentic|agent orchestration", False),
    ("MLOps", r"mlops", False), ("ETL", r"etl|elt", False), ("Android", r"android", False), ("iOS", r"ios", False),
    ("React Native", r"react native", False), ("Flutter", r"flutter", False), ("SwiftUI", r"swiftui", False),
    ("Jetpack Compose", r"jetpack compose", False), ("HTML", r"html5?", False), ("CSS", r"css3?|scss|sass", False),
    ("Tailwind", r"tailwind", False), ("Redux", r"redux", False), ("Webpack", r"webpack|vite", False),
    ("Selenium", r"selenium", False), ("Playwright", r"playwright", False), ("Cypress", r"cypress", False),
    ("Appium", r"appium", False), ("Jest", r"jest", False), ("Windows", r"windows", False),
    ("Observability", r"observability|telemetry|prometheus|grafana", False),
    ("Application security", r"appsec|application security|owasp", False),
    ("Multithreading", r"multi[- ]?threading|concurrency", False), ("Embedded", r"embedded|rtos|firmware", False),
]
_SKILL_BY_NAME = {n.lower(): (n, rx, lang) for n, rx, lang in SKILLS}

CITY_ALIASES = [
    ["bengaluru", "bangalore"], ["gurugram", "gurgaon"], ["delhi", "new delhi", "ncr"], ["mumbai", "bombay"],
    ["chennai", "madras"], ["kolkata", "calcutta"], ["new york", "nyc"], ["san francisco", "bay area", "sf"],
    ["united states", "usa", "u\\.s\\."], ["united kingdom", "uk", "england"], ["remote", "work from home", "wfh"],
]


def _hit(rx: str, text: str) -> int:
    return len(re.findall(rf"(?<![a-z0-9])(?:{rx})(?![a-z0-9])", text, re.I))


def resume_text(path: str | Path) -> str:
    """Plain text of a PDF, DOCX or TXT resume ('' if it can't be read)."""
    p = Path(path)
    try:
        if p.suffix.lower() == ".pdf":
            from pypdf import PdfReader

            return "\n".join(page.extract_text() or "" for page in PdfReader(str(p)).pages)
        if p.suffix.lower() == ".docx":
            xml = zipfile.ZipFile(p).read("word/document.xml").decode("utf-8", "ignore")
            return re.sub(r"<[^>]+>", " ", re.sub(r"</w:p>", "\n", xml))
        return p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""


def skills_from_text(text: str) -> list[str]:
    """Known skills found in the text, most-mentioned first."""
    counts = [(n, _hit(rx, text)) for n, rx, _ in SKILLS]
    return [n for n, c in sorted(counts, key=lambda x: -x[1]) if c]


def _skill_regex(name: str) -> tuple[str, bool]:
    known = _SKILL_BY_NAME.get(name.strip().lower())
    if known:
        return known[1], known[2]
    return re.escape(name.strip().lower()), False


def split_skills(names: list[str], resume: str = "") -> dict:
    """languages / core / nice, ordered by how often each appears in the resume."""
    names = [n.strip() for n in names if n.strip()]
    if resume:
        names.sort(key=lambda n: -_hit(_skill_regex(n)[0], resume))
    langs, other = [], []
    for n in dict.fromkeys(names):
        rx, is_lang = _skill_regex(n)
        (langs if is_lang else other).append(rx)
    return {"languages": langs[:6], "core": other[:8], "nice": other[8:20]}


def level_for_years(years: float) -> str:
    if years < 1:
        return "fresher"
    if years < 3:
        return "junior"
    if years < 6:
        return "mid"
    if years < 10:
        return "senior"
    return "senior,staff"


def _names(value: str, valid: dict, what: str) -> list[str]:
    items = [x.strip().lower() for x in re.split(r"[,+/ ]+", value or "") if x.strip()]
    bad = [x for x in items if x not in valid]
    if bad:
        raise ValueError(f"Unknown {what}: {', '.join(bad)}. Choose from: {', '.join(valid)}")
    return items


def roles_for(levels: str, focuses: str) -> dict:
    lv = [LEVELS[x] for x in _names(levels, LEVELS, "level")]
    fs = _names(focuses, FOCUSES, "focus") or ["any"]
    include = [] if all(FOCUSES[f].get("no_generic") for f in fs) else list(GENERIC_TITLES)
    for f in fs:
        include += FOCUSES[f]["titles"]
    exclude = list(COMMON_EXCLUDES)
    if "any" not in fs:
        for owner, words in OWNED_EXCLUDES.items():
            if owner not in fs:
                exclude += words
    if "qa" in fs:
        exclude.remove(r"analyst")
    seniority_exclude = [x for x in lv[0]["exclude"] if all(x in l["exclude"] for l in lv)]
    return {
        "title_include": list(dict.fromkeys(include)),
        "title_exclude": list(dict.fromkeys(exclude)),
        "seniority_required": all(l["seniority_required"] for l in lv),
        "seniority_include": list(dict.fromkeys(x for l in lv for x in l["include"])),
        "seniority_exclude": seniority_exclude,
        "title_bonus": list(dict.fromkeys(b for f in fs for b in FOCUSES[f]["bonus"])),
        "_min_years_asked": min(l["min_years_asked"] for l in lv),
        "_search": list(dict.fromkeys(s for f in fs for s in FOCUSES[f]["search"])),
    }


def location_patterns(places: list[str], country: str, remote: bool) -> list[str]:
    out = []
    for place in places + ([f"remote {country}"] if remote and country else []):
        p = place.strip().lower()
        if not p:
            continue
        if p.startswith("remote") and country:
            out.append(rf"remote[^|]*{re.escape(country.lower())}")
            continue
        group = next((g for g in CITY_ALIASES if re.escape(p) in g or p in g), None)
        out += group if group else [re.escape(p)]
    return list(dict.fromkeys(out))


def _section(comment: str, data: dict) -> str:
    lines = "".join(f"# {c}\n" if c else "#\n" for c in comment.strip().splitlines())
    return lines + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000) + "\n"


def build_profile(a: dict) -> str:
    """a: personal fields + resume, alt_resume, years, level, focus, skills (list), places (list), country,
    remote (bool), sponsorship (bool), notice, current_comp, expected_comp. Returns commented YAML text."""
    roles = roles_for(a["level"], a["focus"])
    min_years = roles.pop("_min_years_asked")
    search = roles.pop("_search")
    skills = split_skills(a.get("skills") or [], a.get("resume_text") or "")
    for lang in skills["languages"]:
        if lang not in roles["title_bonus"]:
            roles["title_bonus"].append(lang)
    personal = {k: a.get(k) or "" for k in ("first_name", "last_name", "email", "phone", "location", "linkedin",
                                             "github", "website", "current_company", "current_title")}
    years = a.get("years")
    if isinstance(years, float) and years.is_integer():
        years = int(years)
    answers = [
        {"match": r"authori[sz]ed to work|legally (eligible|permitted|able) to work|right to work",
         "answer": "No" if a.get("sponsorship") else "Yes"},
        {"match": r"(require|need).{0,40}sponsor|visa sponsorship", "answer": "Yes" if a.get("sponsorship") else "No"},
        {"match": r"(total|years of).{0,30}experience|how many years", "answer": str(years) if years is not None else PLACEHOLDER},
    ]
    for rx, key in ((r"notice period", "notice"), (r"current (ctc|compensation|salary)", "current_comp"),
                    (r"expected (ctc|compensation|salary)|salary expectation", "expected_comp")):
        if a.get(key):  # left out when blank: the agent then leaves that question for you to answer
            answers.append({"match": rx, "answer": str(a[key])})
    answers += [
        {"match": r"(willing|open) to relocate|relocation", "answer": "Yes"},
        {"match": r"how did you (hear|find|learn|get to know|come across)|source of (this )?application", "answer": "Company website"},
        {"match": r"gender|race|ethnicity|hispanic|veteran|disability|sexual orientation|pronoun", "answer": "decline"},
    ]
    resume_rules = []
    if a.get("alt_resume"):
        resume_rules = [{"title_match": a.get("alt_match") or r"forward deployed|\bai\b|\bml\b|machine learning|llm|genai|agent",
                         "path": a["alt_resume"]}]

    out = [
        "# ApplyPilot profile: who you are and what counts as a strong-fit job.\n"
        "# Generated by `python -m applypilot init`. Edit freely; regenerate with `init --force`.\n"
        "# Anything set to CHANGE_ME must be filled in. Patterns are case-insensitive regular expressions\n"
        "# matched as whole words (escape special characters, e.g. 'c\\+\\+').\n\n",
        _section("Your details, used to fill application forms.", {"personal": personal}),
        _section("Resume uploaded to every application (relative paths are from the project folder).\n"
                 "resume_rules: use a different resume when the job title matches.",
                 {"resume_path": a.get("resume") or PLACEHOLDER, "resume_rules": resume_rules, "cover_letter_path": ""}),
        _section(f"Career level: {a['level']}. Jobs asking for more than experience_years + fit.max_years_gap years are skipped.",
                 {"experience_years": years}),
        _section("Country used when searching Google, Amazon, Apple and Workday career sites.\n"
                 "search_terms: what to type into those sites' search boxes.",
                 {"search_country": a.get("country") or PLACEHOLDER, "search_terms": search}),
        _section(f"Which job titles to consider (focus: {a['focus']}, level: {a['level']}).\n"
                 "title_include: the title must match one of these. title_exclude: rejected if it matches any.\n"
                 "seniority_include/exclude: level words. If seniority_required is true, the title must contain one.\n"
                 "title_bonus: +15 points when the title contains one of these.",
                 {"roles": roles}),
        _section("Where you'll work. A job's location must match one of these.\n"
                 "allow_global_remote: also accept jobs listed only as 'Remote' with no country.",
                 {"locations": {"include": location_patterns(a.get("places") or [], a.get("country") or "", a.get("remote", True)),
                                "allow_global_remote": False}}),
        _section("Your skills, matched against each job description (most-used first).\n"
                 "Score = 20 (title/level/location pass) + 10 per language (max 20) + 15 per core skill (max 45)\n"
                 "        + 5 per nice skill (max 15) + 15 if the title matches roles.title_bonus. Capped at 100.\n"
                 "avoid: any match in the description rejects the job (e.g. 'security clearance').",
                 {"skills": {**skills, "avoid": []}}),
        _section("When a job counts as a strong fit. Raise min_score for fewer, closer matches.",
                 {"fit": {"min_score": 70,
                          "min_core_skills": 1 if re.search(r"fresher|junior", a["level"]) or len(skills["core"]) < 4 else 2,
                          "max_years_gap": 2, "min_years_asked": min_years}}),
        _section("Answers to common application questions. First matching 'match' (regex on the question) wins.\n"
                 "Questions with no answer here are left for you to fill in before submitting.",
                 {"answers": answers}),
    ]
    return "".join(out)


TEMPLATE_ANSWERS = {
    "first_name": PLACEHOLDER, "last_name": PLACEHOLDER, "email": PLACEHOLDER, "phone": PLACEHOLDER,
    "location": PLACEHOLDER, "linkedin": "", "resume": PLACEHOLDER, "years": None, "level": "mid",
    "focus": "backend", "skills": ["Java", "Python", "SQL", "Microservices", "Distributed systems", "AWS", "Docker",
                                   "Kubernetes", "REST APIs", "PostgreSQL", "Kafka"],
    "places": [PLACEHOLDER], "country": PLACEHOLDER, "remote": False, "sponsorship": False,
}

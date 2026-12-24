import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DEFAULT_PROFILE = CONFIG_DIR / "profile.yaml"
TEMPLATE_PROFILE = CONFIG_DIR / "profile.example.yaml"
DEFAULT_COMPANIES = CONFIG_DIR / "companies.yaml"

PLACEHOLDER = "CHANGE_ME"


class Paths:
    """Per-profile locations, so several people can share one install without mixing jobs or logins."""

    def __init__(self, profile_path: Path = DEFAULT_PROFILE):
        self.profile = Path(profile_path).resolve()
        if self.profile == DEFAULT_PROFILE.resolve():
            self.data_dir = ROOT / "data"
            self.browser_dir = ROOT / ".browser-profile"
        else:
            name = re.sub(r"[^\w-]+", "_", self.profile.stem)
            self.data_dir = ROOT / "data" / name
            self.browser_dir = ROOT / ".browser-profiles" / name
        self.db = self.data_dir / "jobs.db"
        self.screenshots = self.data_dir / "screenshots"
        self.companies = DEFAULT_COMPANIES


ACTIVE = Paths()


def activate(profile_path) -> Paths:
    global ACTIVE
    ACTIVE = Paths(profile_path)
    return ACTIVE


def load_profile() -> dict:
    with open(ACTIVE.profile, encoding="utf-8") as f:
        profile = yaml.safe_load(f) or {}
    if profile.get("companies_file"):
        ACTIVE.companies = resolve_path(profile["companies_file"])
    return profile


def search_country(profile: dict) -> str:
    """Country used for career-site searches: explicit `search_country`, else the last part of personal.location."""
    if profile.get("search_country"):
        return str(profile["search_country"])
    loc = str((profile.get("personal") or {}).get("location") or "")
    return "" if PLACEHOLDER in loc else loc.split(",")[-1].strip()


def apply_overrides(profile: dict, resume=None, alt_resume=None, linkedin=None, email=None, phone=None) -> dict:
    """Command-line values win over the profile file (for this run only)."""
    personal = profile.setdefault("personal", {})
    for key, value in (("linkedin", linkedin), ("email", email), ("phone", phone)):
        if value:
            personal[key] = value
    if resume:
        profile["resume_path"] = str(Path(resume).resolve())
        if not alt_resume:
            profile["resume_rules"] = []  # one resume given: use it for every job
    if alt_resume:
        rules = profile.get("resume_rules") or [{"title_match": r"forward deployed|\bai\b|\bml\b|llm|genai|agent"}]
        profile["resume_rules"] = [{**r, "path": str(Path(alt_resume).resolve())} for r in rules]
    return profile


def load_companies() -> list[dict]:
    if not ACTIVE.companies.exists():
        return []
    with open(ACTIVE.companies, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return data.get("companies") or []


def save_companies(companies: list[dict]) -> None:
    ACTIVE.companies.parent.mkdir(parents=True, exist_ok=True)
    with open(ACTIVE.companies, "w", encoding="utf-8") as f:
        f.write("# Companies to check. Add more with:  python -m applypilot add \"<company name or careers URL>\"\n")
        f.write("# Set enabled: false to pause a company without deleting it.\n")
        yaml.safe_dump({"companies": companies}, f, sort_keys=False, allow_unicode=True)


def resolve_path(path: str) -> Path:
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def resume_for(profile: dict, title: str) -> str:
    for rule in profile.get("resume_rules") or []:
        if re.search(rule["title_match"], title or "", re.I):
            return str(resolve_path(rule["path"]))
    return str(resolve_path(profile["resume_path"]))


def profile_problems(profile: dict) -> list[str]:
    """Return setup problems that must be fixed before applying."""
    problems = []
    for key, value in (profile.get("personal") or {}).items():
        if isinstance(value, str) and PLACEHOLDER in value:
            problems.append(f"personal.{key} is still '{PLACEHOLDER}'")
    for a in profile.get("answers") or []:
        if PLACEHOLDER in str(a.get("answer", "")):
            problems.append(f"answers: the answer for '{a.get('match')}' is still '{PLACEHOLDER}'")
    paths = [profile.get("resume_path") or ""] + [r.get("path", "") for r in profile.get("resume_rules") or []]
    cover = profile.get("cover_letter_path")
    if cover:
        paths.append(cover)
    for path in paths:
        if not path or PLACEHOLDER in path or not resolve_path(path).is_file():
            problems.append(f"file not found: {path!r}")
    return problems

"""Decide whether a job is a strong fit. Hard gates first (cheap), then a skills score on the description."""
import re


def _any(patterns, text) -> str | None:
    """Return the text matched by the first pattern that hits, else None."""
    for p in patterns or []:
        m = re.search(rf"(?<![a-z0-9])(?:{p})(?![a-z0-9])", text, re.I)
        if m:
            return m.group(0).strip()
    return None


def title_location_gate(job: dict, profile: dict) -> tuple[bool, list[str]]:
    """Cheap checks that don't need the job description."""
    roles = profile.get("roles") or {}
    locs = profile.get("locations") or {}
    title, location = job["title"], job["location"] or ""

    bad = _any(roles.get("title_exclude"), title)
    if bad:
        return False, [f"title excluded ({bad})"]
    if not _any(roles.get("title_include"), title):
        return False, ["title is not a target role"]
    too = _any(roles.get("seniority_exclude"), title)
    if too:
        return False, [f"title is at a different level ({too})"]
    level = _any(roles.get("seniority_include"), title)
    if roles.get("seniority_required", True) and not level:
        return False, ["title is not at the target level"]

    loc_ok = _any(locs.get("include"), location)
    if not loc_ok and locs.get("allow_global_remote") and re.fullmatch(r"\s*(remote|anywhere)\s*", location, re.I):
        loc_ok = "remote"
    if not loc_ok:
        return False, [f"location not targeted ({location or 'unknown'})"]
    return True, [f"level: {level}" if level else "level: unspecified", f"location: {loc_ok}"]


YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:(?:-|to|–)\s*(\d{1,2})\s*)?\+?\s*(?:years|yrs)", re.I)


def score(job: dict, description: str, profile: dict) -> tuple[int, list[str], bool]:
    """Return (score 0-100, reasons, is_match)."""
    ok, reasons = title_location_gate(job, profile)
    if not ok:
        return 0, reasons, False

    skills = profile.get("skills") or {}
    fit = profile.get("fit") or {}
    text = f"{job['title']}\n{description}"

    my_years = profile.get("experience_years")
    if my_years and description:
        asks = [int(a) for a, _ in YEARS.findall(description) if 0 < int(a) <= 25]
        if asks:
            need = max(asks)
            if need > my_years + fit.get("max_years_gap", 2):
                return 0, reasons + [f"asks {need}+ years, you have {my_years}"], False
            if need < fit.get("min_years_asked", 0):
                return 0, reasons + [f"too junior: asks only {need}+ years"], False
            reasons.append(f"asks {need}+ years")

    avoid = [m for a in skills.get("avoid") or [] if (m := _any([a], text))]
    if avoid:
        return 0, reasons + [f"contains dealbreaker: {', '.join(avoid)}"], False

    langs = list(dict.fromkeys(m for s in skills.get("languages") or [] if (m := _any([s], text))))
    core = list(dict.fromkeys(m for s in skills.get("core") or [] if (m := _any([s], text))))
    nice = list(dict.fromkeys(m for s in skills.get("nice") or [] if (m := _any([s], text))))
    bonus = _any((profile.get("roles") or {}).get("title_bonus"), job["title"])
    # 20 for passing title/level/location, languages 10 each (max 20), core 15 each (max 45),
    # nice 5 each (max 15), +15 if the title is in your domain. Capped at 100.
    pts = min(20 + min(len(langs) * 10, 20) + min(len(core) * 15, 45) + min(len(nice) * 5, 15) + (15 if bonus else 0), 100)
    if bonus:
        reasons.append(f"title in your domain: {bonus}")
    if langs:
        reasons.append(f"languages: {', '.join(langs)}")
    if core:
        reasons.append(f"core skills: {', '.join(core)}")
    if nice:
        reasons.append(f"also: {', '.join(nice)}")
    if len(core) < fit.get("min_core_skills", 2):
        return pts, reasons + [f"only {len(core)} core domain skill(s) matched"], False
    min_score = fit.get("min_score", 70)
    return pts, reasons, pts >= min_score

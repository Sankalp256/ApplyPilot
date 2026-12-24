import argparse
import os
import re
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

from . import config, db
from .config import (CONFIG_DIR, DEFAULT_PROFILE, PLACEHOLDER, apply_overrides, load_companies, load_profile, profile_problems,
                     save_companies, search_country)
from .detect import detect
from .fit import score, title_location_gate
from .sources import WORKDAY_LOCK, fetch_jobs

SLOW_ATS = {"workday", "apple", "smartrecruiters"}


class ScanControl:
    """Shared between worker threads: lets discover stop early (match limit or time budget)."""

    def __init__(self, known: set, max_minutes: float | None):
        self.known = known
        self.stop = threading.Event()
        self.deadline = time.monotonic() + max_minutes * 60 if max_minutes else None

    def should_stop(self) -> bool:
        if self.deadline and time.monotonic() > self.deadline:
            self.stop.set()
        return self.stop.is_set()


def _scan_company(company: dict, profile: dict, ctl: ScanControl):
    if company["ats"] == "workday":
        with WORKDAY_LOCK:
            return _scan_company_unlocked(company, profile, ctl)
    return _scan_company_unlocked(company, profile, ctl)


def _scan_company_unlocked(company: dict, profile: dict, ctl: ScanControl):
    """Fetch one company's jobs and score them. Runs in a worker thread (no DB access here)."""
    results, total, gated, seen = [], 0, 0, 0
    partial = False
    for job in fetch_jobs(company):
        if ctl.should_stop():
            partial = True
            break
        total += 1
        if job["id"] in ctl.known:
            seen += 1  # already scored in an earlier run; skip the slow description fetch
            continue
        desc = job["description"]
        hidden_locations = re.fullmatch(r"\s*\d+\s+locations?\s*", job["location"] or "", re.I)
        if hidden_locations:
            # Workday shows "3 Locations" in listings; only look closer if the title already qualifies.
            if not title_location_gate({**job, "location": "india"}, profile)[0]:
                continue
            try:
                desc, full_loc = job["describe"]()
                job["location"] = full_loc or job["location"]
            except Exception:
                continue
        ok, _ = title_location_gate(job, profile)
        if not ok:
            continue
        gated += 1
        if desc is None and job["describe"]:
            try:
                desc, full_loc = job["describe"]()
                job["location"] = full_loc or job["location"]
            except Exception as e:
                # Keep it visible rather than silently dropping a job that passed title/level/location.
                results.append((job, 0, [f"description unavailable ({type(e).__name__}); check manually"], False))
                continue
        pts, reasons, match = score(job, desc or "", profile)
        results.append((job, pts, reasons, match))
    return company, total, gated, seen, results, partial


def cmd_discover(args, profile):
    unset = [k for k, v in (("search_country", search_country(profile)),
                            ("locations.include", " ".join((profile.get("locations") or {}).get("include") or [])))
             if not v or PLACEHOLDER in v]
    if unset:
        sys.exit(f"Your profile still needs {', '.join(unset)}. Run:  python -m applypilot init \"Your Name\"")
    companies = [c for c in load_companies() if c.get("enabled", True)]
    if args.company:
        wanted = {n.lower() for n in args.company}
        companies = [c for c in companies if c["name"].lower() in wanted or c["slug"].lower() in wanted]
    if getattr(args, "skip_slow", False):
        companies = [c for c in companies if c["ats"] not in SLOW_ATS]
    if getattr(args, "max_companies", None):
        companies = companies[: args.max_companies]
    country = search_country(profile)
    terms = profile.get("search_terms")
    companies = [{**c, "search_country": country, "search": c.get("search") or terms} for c in companies]
    if not companies:
        print("No companies to scan. Add some with:  python -m applypilot add \"Company name\"")
        return
    conn = db.connect()
    known = set() if getattr(args, "rescan", False) else {r[0] for r in conn.execute("SELECT id FROM jobs")}
    limit = getattr(args, "discover_limit", None)
    ctl = ScanControl(known, getattr(args, "max_minutes", None))
    new_matches = 0
    limits = [f"stop after {limit} new matches" if limit else "", f"{args.max_minutes:g} min budget" if getattr(args, "max_minutes", None) else ""]
    print(f"Scanning {len(companies)} companies{' (' + ', '.join(l for l in limits if l) + ')' if any(limits) else ''}...\n")
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_scan_company, c, profile, ctl) for c in companies]
        for fut in as_completed(futures):
            if fut.cancelled():
                continue
            try:
                company, total, gated, seen, results, partial = fut.result()
            except Exception as e:
                print(f"  ! {e}")
                continue
            matched = 0
            for job, pts, reasons, match in results:
                if limit and new_matches >= limit:
                    break  # not saved, so the next discover run picks these up again
                if db.upsert(conn, job, pts, reasons, "matched" if match else "rejected"):
                    new_matches += 1
                matched += match
            conn.commit()
            if partial and not total:
                continue  # stopped before it started; counted in the "not scanned" note below
            note = " (stopped early)" if partial else ""
            print(f"  {company['name']:<28} {total:>4} open | {seen:>4} seen before | {gated:>3} new right title+location | {matched:>2} strong fit{note}")
            if limit and new_matches >= limit and not ctl.stop.is_set():
                print(f"\n  Reached --limit {limit}; stopping the remaining scans...")
                ctl.stop.set()
            if ctl.should_stop():
                for f in futures:
                    f.cancel()
    skipped = sum(f.cancelled() for f in futures) + sum(
        1 for f in futures if not f.cancelled() and f.exception() is None and f.result()[5] and not f.result()[1])
    if ctl.deadline and time.monotonic() > ctl.deadline:
        print(f"\n  Time budget of {args.max_minutes:g} min reached.")
    if skipped:
        print(f"  {skipped} companies not scanned this time; run discover again to continue.")
    pending = len(db.by_status(conn, "matched"))
    print(f"\n{new_matches} new strong-fit jobs. {pending} waiting for review. Next:  python -m applypilot review")


def cmd_review(args, profile):
    conn = db.connect()
    jobs = db.by_status(conn, "matched")
    if not jobs:
        print("Nothing to review. Run:  python -m applypilot discover")
        return
    print(f"{len(jobs)} strong-fit jobs to review.\n")
    for i, j in enumerate(jobs, 1):
        print(f"[{i}/{len(jobs)}] score {j['score']}  {j['company']} - {j['title']}")
        print(f"    {j['location']}")
        print(f"    {j['reasons']}")
        print(f"    {j['url']}")
        while True:
            ans = input("    [a]pprove / [s]kip / [o]pen posting / [l]ater / [q]uit: ").strip().lower()
            if ans == "o":
                webbrowser.open(j["url"])
                continue
            if ans in ("a", "s", "l", "q"):
                break
        if ans == "q":
            break
        if ans == "a":
            db.set_status(conn, j["id"], "approved")
        elif ans == "s":
            db.set_status(conn, j["id"], "skipped", "skipped in review")
    print(f"\n{len(db.by_status(conn, 'approved'))} approved. Next:  python -m applypilot apply")


def cmd_apply(args, profile):
    problems = profile_problems(profile)
    if problems:
        print("Fix config\\profile.yaml before applying:")
        for p in problems:
            print(f"  - {p}")
        sys.exit(1)
    conn = db.connect()
    jobs = [dict(r) for r in db.by_status(conn, "approved")][: args.limit or None]
    if not jobs:
        print("No approved jobs. Run:  python -m applypilot review")
        return
    from .apply import apply_jobs

    apply_jobs(conn, profile, jobs, auto_submit=args.auto_submit)
    print(f"\nDone. Applied so far: {len(db.by_status(conn, 'applied'))}")


def cmd_run(args, profile):
    cmd_discover(args, profile)
    print()
    cmd_review(args, profile)
    print()
    cmd_apply(args, profile)


def cmd_add(args, profile):
    companies = load_companies()
    for target in args.targets:
        print(f"Looking up {target!r}...")
        found = detect(target)
        if not found:
            print("  No supported job board found (Greenhouse, Lever, Ashby, SmartRecruiters, Workday).")
            print("  Try passing the careers-page URL instead, e.g.  python -m applypilot add https://company.com/careers")
            continue
        if args.name:
            found["name"] = args.name
        if any(c["ats"] == found["ats"] and c["slug"].lower() == found["slug"].lower() for c in companies):
            print(f"  Already tracked: {found['name']} ({found['ats']}/{found['slug']})")
            continue
        found["enabled"] = True
        companies.append(found)
        note = "  (Workday: listing only, you apply in the browser)" if found["ats"] == "workday" else ""
        print(f"  Added {found['name']}: {found['ats']}/{found['slug']}{note}")
    save_companies(companies)


def cmd_list(args, profile):
    conn = db.connect()
    statuses = [args.status] if args.status else ["matched", "approved", "applied", "manual", "failed"]
    rows = db.by_status(conn, *statuses)
    for r in rows:
        print(f"{r['status']:<9} {r['score']:>3}  {r['company']:<20} {r['title'][:60]:<60} {r['location'][:40]}")
        if args.verbose:
            print(f"               {r['url']}\n               {r['reasons']}  {r['notes'] or ''}")
    print(f"\n{len(rows)} jobs")


def cmd_init(args):
    """Create a profile by asking a few questions (any of them can be passed as flags instead)."""
    from . import presets

    default_name = CONFIG_DIR / f"{re.sub(r'[^\w-]+', '_', args.name.lower())}.yaml"
    # The first profile becomes config/profile.yaml so plain `python -m applypilot run` uses it.
    target = Path(args.output or (DEFAULT_PROFILE if not DEFAULT_PROFILE.exists() else default_name))
    if target.exists() and not args.force:
        sys.exit(f"{target} already exists. Use --force to overwrite.")
    interactive = sys.stdin.isatty()

    def ask(flag_value, prompt, default=None, required=True, is_file=False, check=None):
        value = flag_value
        while True:
            if value is None:
                if not interactive:
                    if default is not None or not required:
                        value = default or ""
                    else:
                        sys.exit(f"Missing --{prompt.split(' (')[0].lower().replace(' ', '-')} (no terminal to ask).")
                else:
                    hint = f" [{default}]" if default not in (None, "") else ""
                    value = input(f"{prompt}{hint}: ").strip().strip('"') or (default or "")
            if not value and not required:
                return ""
            problem = None
            if not value:
                problem = "Required."
            elif is_file and not Path(value).is_file():
                problem = "File not found."
            elif check:
                problem = check(value)
            if not problem:
                return str(Path(value).resolve()) if is_file else value
            print(f"  {problem}")
            if not interactive:
                sys.exit(1)
            value = None

    def years_ok(v):
        try:
            return None if 0 <= float(v) <= 50 else "Enter a number of years, e.g. 4 or 0.5."
        except ValueError:
            return "Enter a number of years, e.g. 4 or 0.5."

    def names_ok(valid):
        def check(v):
            bad = [x for x in re.split(r"[,+/ ]+", v.lower()) if x and x not in valid]
            return f"Unknown: {', '.join(bad)}. Choose from: {', '.join(valid)}" if bad else None
        return check

    print("Let's set up your ApplyPilot profile. Press Enter to accept the [suggested] value.\n")
    first, _, last = args.name.partition(" ")
    a = {
        "first_name": ask(args.first_name or first or None, "First name"),
        "last_name": ask(args.last_name or last or None, "Last name"),
        "email": ask(args.email, "Email"),
        "phone": ask(args.phone, "Phone (with country code)"),
        "location": ask(args.location, "Where you live (City, Country)", check=lambda v: None if "," in v else "Use City, Country, e.g. Pune, India"),
        "linkedin": ask(args.linkedin, "LinkedIn profile URL (optional)", required=False),
        "github": ask(args.github, "GitHub URL (optional)", required=False),
        "current_company": ask(args.current_company, "Current company (optional)", required=False),
        "current_title": ask(args.current_title, "Current job title (optional)", required=False),
    }
    a["resume"] = ask(args.resume, "Path to your resume (PDF or DOCX)", is_file=True)
    a["alt_resume"] = ask(args.alt_resume, "Second resume for AI/ML-type roles (optional)", required=False, is_file=True)
    a["years"] = float(ask(args.years, "Total years of work experience", check=years_ok))

    print(f"\nCareer level decides which job titles you see. Options: {', '.join(presets.LEVELS)} (combine with commas).")
    a["level"] = ask(args.level, "Your level", default=presets.level_for_years(a["years"]), check=names_ok(presets.LEVELS))
    print(f"Focus decides which kind of roles you see. Options: {', '.join(presets.FOCUSES)} (combine with commas).")
    a["focus"] = ask(args.focus, "Your focus", default="backend", check=names_ok(presets.FOCUSES))

    resume_text = "\n".join(presets.resume_text(p) for p in (a["resume"], a["alt_resume"]) if p)
    found = presets.skills_from_text(resume_text)[:15]
    if found:
        print(f"\nSkills found in your resume (most-mentioned first): {', '.join(found)}")
    skills = ask(args.skills, "Your key skills, comma-separated (edit or press Enter)", default=", ".join(found) or None)
    a["skills"] = [s.strip() for s in skills.split(",") if s.strip()]
    a["resume_text"] = resume_text

    home_country = a["location"].split(",")[-1].strip()
    a["country"] = ask(args.country, "Country to search jobs in", default=home_country)
    places = ask(args.places, "Where you'd work: cities and/or countries, comma-separated (a country = anywhere in it)",
                 default=a["country"])
    a["places"] = [p.strip() for p in places.split(",") if p.strip()]
    a["remote"] = ask(args.remote, f"Also accept remote jobs in {a['country']}? (yes/no)", default="yes",
                      check=lambda v: None if v.lower() in ("yes", "no", "y", "n") else "Answer yes or no.").lower().startswith("y")
    a["sponsorship"] = ask(args.sponsorship, f"Do you need visa sponsorship to work in {a['country']}? (yes/no)", default="no",
                           check=lambda v: None if v.lower() in ("yes", "no", "y", "n") else "Answer yes or no.").lower().startswith("y")
    print("\nOptional answers for common form questions (Enter to skip; you'll fill them in on the form instead):")
    a["notice"] = ask(args.notice, "Notice period (e.g. 30 days)", required=False)
    a["current_comp"] = ask(args.current_ctc, "Current compensation (e.g. 25 LPA)", required=False)
    a["expected_comp"] = ask(args.expected_ctc, "Expected compensation (e.g. 35 LPA)", required=False)

    try:
        text = presets.build_profile(a)
        yaml.safe_load(text)  # never write a broken profile
    except Exception as e:
        sys.exit(f"Couldn't build the profile: {e}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    profile = yaml.safe_load(text)
    paths = config.Paths(target)
    flag = "" if target.resolve() == DEFAULT_PROFILE.resolve() else f" --profile {target.name if target.parent == CONFIG_DIR else target}"
    print(f"\nCreated {target}")
    print(f"  Level: {a['level']} | Focus: {a['focus']} | Country: {a['country']} | Places: {', '.join(a['places'])}")
    print(f"  Languages: {len(profile['skills']['languages'])}, core skills: {len(profile['skills']['core'])}, "
          f"nice-to-have: {len(profile['skills']['nice'])}")
    print(f"  Jobs DB: {paths.db}")
    print("Everything is editable in that file (roles, skills, locations, fit score).")
    print(f"\nNext:  python -m applypilot{flag} discover --limit 10")


def _discover_args(p, limit_flag="--limit"):
    p.add_argument("--company", nargs="*", help="only scan these companies")
    p.add_argument(limit_flag, dest="discover_limit", type=int, metavar="N",
                   help="stop once N new strong-fit jobs are found")
    p.add_argument("--max-minutes", type=float, metavar="M", help="stop scanning after about M minutes")
    p.add_argument("--max-companies", type=int, metavar="N", help="scan only the first N companies in companies.yaml")
    p.add_argument("--skip-slow", action="store_true",
                   help=f"skip the slowest sources ({', '.join(sorted(SLOW_ATS))}); they need one request per job")
    p.add_argument("--rescan", action="store_true",
                   help="re-score jobs seen in earlier runs too (use after changing roles/skills in your profile)")


def main():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # job forms use symbols like ✱ that cp1252 can't print
        except (AttributeError, ValueError):
            pass
    common = argparse.ArgumentParser(add_help=False)
    g = common.add_argument_group("profile and per-run overrides")
    g.add_argument("--profile", default=argparse.SUPPRESS,
                   help="profile YAML (default: config/profile.yaml or $APPLYPILOT_PROFILE). Each profile has its own jobs DB and browser logins")
    g.add_argument("--resume", default=argparse.SUPPRESS, help="resume to upload for every job (this run only)")
    g.add_argument("--alt-resume", default=argparse.SUPPRESS, help="resume for AI/ML/agent/FDE titles (this run only)")
    g.add_argument("--linkedin", default=argparse.SUPPRESS, help="LinkedIn URL to use (this run only)")
    g.add_argument("--email", default=argparse.SUPPRESS)
    g.add_argument("--phone", default=argparse.SUPPRESS)

    parser = argparse.ArgumentParser(prog="python -m applypilot", description="ApplyPilot: on-demand job application agent", parents=[common])
    sub = parser.add_subparsers(dest="cmd", required=True)
    add = lambda name, **kw: sub.add_parser(name, parents=[common], **kw)

    p = add("discover", help="scan company job boards for strong-fit jobs")
    _discover_args(p)
    add("review", help="approve or skip strong-fit jobs")
    p = add("apply", help="fill and submit approved applications in Edge")
    p.add_argument("--auto-submit", action="store_true", help="submit without pausing when every required field is filled and there's no CAPTCHA")
    p.add_argument("--limit", type=int, help="max applications this run")
    p = add("run", help="discover + review + apply")
    _discover_args(p, limit_flag="--discover-limit")
    p.add_argument("--auto-submit", action="store_true")
    p.add_argument("--limit", type=int, help="max applications this run")
    p = add("add", help="add companies by name or careers-page URL")
    p.add_argument("targets", nargs="+")
    p.add_argument("--name", help="display name (when adding a single company)")
    p = add("list", help="show tracked jobs")
    p.add_argument("--status", choices=["matched", "approved", "skipped", "applied", "manual", "failed", "duplicate", "rejected"])
    p.add_argument("-v", "--verbose", action="store_true")
    p = add("login", help="optional: sign in once in ApplyPilot's Edge profile (e.g. LinkedIn) in a normal, non-automated window")
    p.add_argument("--site", nargs="*", default=["linkedin"],
                   help="google, linkedin, amazon, apple, microsoft, or any URL (e.g. a company's Workday sign-in page)")
    p = sub.add_parser("init", help="create a profile for a new person (asks for anything not passed as a flag)")
    p.add_argument("name", help='full name, e.g. "Asha Rao"')
    p.add_argument("--output", help="profile file to write (default: config/<name>.yaml)")
    p.add_argument("--force", action="store_true", help="overwrite an existing profile")
    for flag in ("first-name", "last-name", "email", "phone", "location", "linkedin", "github", "current-company",
                 "current-title", "resume", "alt-resume", "years", "notice", "current-ctc", "expected-ctc"):
        p.add_argument(f"--{flag}")
    p.add_argument("--level", help="fresher, junior, mid, senior, staff (comma-separate to combine); default from --years")
    p.add_argument("--focus", help="backend, frontend, fullstack, mobile, data, devops, qa, embedded, any (comma-separate)")
    p.add_argument("--skills", help="comma-separated skills (default: detected from your resume)")
    p.add_argument("--country", help="country to search jobs in (default: from --location)")
    p.add_argument("--places", help="comma-separated cities/countries you'd work in (default: the country)")
    p.add_argument("--remote", help="also accept remote jobs in that country: yes/no (default yes)")
    p.add_argument("--sponsorship", help="need visa sponsorship: yes/no (default no)")

    args = parser.parse_args()
    if args.cmd == "init":
        cmd_init(args)
        return

    profile_path = getattr(args, "profile", None) or os.environ.get("APPLYPILOT_PROFILE") or DEFAULT_PROFILE
    if not Path(profile_path).is_file() and (CONFIG_DIR / profile_path).is_file():
        profile_path = CONFIG_DIR / profile_path
    if not Path(profile_path).is_file():
        sys.exit(f"Profile not found: {profile_path}. Create one with:  python -m applypilot init \"Your Name\"  "
                 f"(or copy config/profile.example.yaml to config/profile.yaml and edit it)")
    config.activate(profile_path)

    if args.cmd == "login":
        from .apply import login

        login(args.site)
        return
    profile = apply_overrides(load_profile(), resume=getattr(args, "resume", None), alt_resume=getattr(args, "alt_resume", None),
                              linkedin=getattr(args, "linkedin", None), email=getattr(args, "email", None),
                              phone=getattr(args, "phone", None))
    for opt in ("resume", "alt_resume"):
        path = getattr(args, opt, None)
        if path and not Path(path).is_file():
            sys.exit(f"--{opt.replace('_', '-')} file not found: {path}")
    if config.ACTIVE.profile != DEFAULT_PROFILE.resolve():
        print(f"[profile: {config.ACTIVE.profile.name}]")
    {"discover": cmd_discover, "review": cmd_review, "apply": cmd_apply, "run": cmd_run,
     "add": cmd_add, "list": cmd_list}[args.cmd](args, profile)

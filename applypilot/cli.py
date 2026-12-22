import argparse
import json
import os
import re
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import yaml

from . import config, db
from .config import CONFIG_DIR, DEFAULT_PROFILE, TEMPLATE_PROFILE, apply_overrides, load_companies, load_profile, profile_problems, save_companies
from .detect import detect
from .fit import score, title_location_gate
from .sources import WORKDAY_LOCK, fetch_jobs


def _scan_company(company: dict, profile: dict):
    if company["ats"] == "workday":
        with WORKDAY_LOCK:
            return _scan_company_unlocked(company, profile)
    return _scan_company_unlocked(company, profile)


def _scan_company_unlocked(company: dict, profile: dict):
    """Fetch one company's jobs and score them. Runs in a worker thread (no DB access here)."""
    results, total, gated = [], 0, 0
    for job in fetch_jobs(company):
        total += 1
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
    return company, total, gated, results


def cmd_discover(args, profile):
    companies = [c for c in load_companies() if c.get("enabled", True)]
    if args.company:
        wanted = {n.lower() for n in args.company}
        companies = [c for c in companies if c["name"].lower() in wanted or c["slug"].lower() in wanted]
    if not companies:
        print("No companies to scan. Add some with:  python -m applypilot add \"Company name\"")
        return
    conn = db.connect()
    new_matches = 0
    print(f"Scanning {len(companies)} companies...\n")
    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_scan_company, c, profile) for c in companies]
        for fut in as_completed(futures):
            try:
                company, total, gated, results = fut.result()
            except Exception as e:
                print(f"  ! {e}")
                continue
            matched = 0
            for job, pts, reasons, match in results:
                if db.upsert(conn, job, pts, reasons, "matched" if match else "rejected"):
                    new_matches += 1
                matched += match
            conn.commit()
            print(f"  {company['name']:<28} {total:>4} open | {gated:>3} right title+location | {matched:>2} strong fit")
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


def _yaml_str(value) -> str:
    return json.dumps(str(value), ensure_ascii=False)  # a JSON string is a valid double-quoted YAML scalar


def cmd_init(args):
    """Create a new profile from config/profile.yaml, asking for anything not given as a flag."""
    default_name = CONFIG_DIR / f"{re.sub(r'[^\w-]+', '_', args.name.lower())}.yaml"
    # The first profile becomes config/profile.yaml so plain `python -m applypilot run` uses it.
    target = Path(args.output or (DEFAULT_PROFILE if not DEFAULT_PROFILE.exists() else default_name))
    if target.exists() and not args.force:
        sys.exit(f"{target} already exists. Use --force to overwrite.")

    def ask(flag_value, prompt, required=True, is_file=False):
        value = flag_value
        while True:
            if value is None:
                if not required and not sys.stdin.isatty():
                    return ""  # scripted run: skip optional prompts
                value = input(f"{prompt}: ").strip().strip('"')
            if not value and not required:
                return ""
            if value and (not is_file or Path(value).is_file()):
                return str(Path(value).resolve()) if is_file else value
            print("  File not found." if value and is_file else "  Required.")
            value = None

    first, _, last = args.name.partition(" ")
    v = {
        "first_name": ask(args.first_name or first or None, "First name"),
        "last_name": ask(args.last_name or last or None, "Last name"),
        "email": ask(args.email, "Email"),
        "phone": ask(args.phone, "Phone (with country code)"),
        "location": ask(args.location, "Current city, country (e.g. Noida, India)"),
        "linkedin": ask(args.linkedin, "LinkedIn profile URL"),
        "current_company": ask(args.current_company, "Current company", required=False),
        "current_title": ask(args.current_title, "Current job title", required=False),
    }
    resume = ask(args.resume, "Path to main resume (PDF)", is_file=True)
    alt = ask(args.alt_resume, "Path to AI/FDE resume (optional, Enter to skip)", required=False, is_file=True)
    years = ask(args.years, "Total years of experience")
    notice = ask(args.notice, "Notice period (e.g. 60 days)")
    cur_ctc = ask(args.current_ctc, "Current CTC (e.g. 45 LPA)")
    exp_ctc = ask(args.expected_ctc, "Expected CTC (e.g. 60 LPA)")

    text = TEMPLATE_PROFILE.read_text(encoding="utf-8")
    sub_line = lambda key, val, t: re.sub(rf"(?m)^(\s*{key}:[ \t]*)[^\n#]*", lambda m: m.group(1) + val + " ", t, count=1)
    for key, val in v.items():
        text = sub_line(key, _yaml_str(val), text)
    text = sub_line("resume_path", _yaml_str(resume), text)
    text = sub_line("experience_years", str(int(float(years))) if years.replace(".", "").isdigit() else "null", text)
    if alt:
        text = re.sub(r"(?m)^(\s*path:[ \t]*)[^\n#]*", lambda m: m.group(1) + _yaml_str(alt) + " ", text, count=1)
    else:
        text = re.sub(r"(?m)^resume_rules:[^\n]*\n(?:[ \t]+[^\n]*\n)+", "resume_rules: []\n", text)
    for match_start, val in (("notice period", notice), (r"\(total\|years of\)", years),
                             (r"current \(ctc", cur_ctc), (r"expected \(ctc", exp_ctc)):
        text = re.sub(rf"(- match: {match_start}[^\n]*\n\s*answer:[ \t]*)[^\n#]*",
                      lambda m: m.group(1) + _yaml_str(val) + " ", text, count=1)

    generated = yaml.safe_load(text)  # fail loudly if the template substitution produced invalid YAML
    lost = set(yaml.safe_load(TEMPLATE_PROFILE.read_text(encoding="utf-8"))) - set(generated)
    if lost:
        sys.exit(f"Internal error: generated profile is missing sections {sorted(lost)}; nothing was written.")
    target.write_text(text, encoding="utf-8")
    paths = config.Paths(target)
    print(f"\nCreated {target}")
    print("Review the roles/skills sections; they start from the template and should match this person's strengths.")
    print(f"Jobs DB: {paths.db}\nBrowser sign-ins: {paths.browser_dir}")
    print(f"Next:  python -m applypilot --profile {target.name if target.parent == CONFIG_DIR else target} login --site linkedin")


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
    p.add_argument("--company", nargs="*", help="only scan these companies")
    add("review", help="approve or skip strong-fit jobs")
    p = add("apply", help="fill and submit approved applications in Edge")
    p.add_argument("--auto-submit", action="store_true", help="submit without pausing when every required field is filled and there's no CAPTCHA")
    p.add_argument("--limit", type=int, help="max applications this run")
    p = add("run", help="discover + review + apply")
    p.add_argument("--company", nargs="*")
    p.add_argument("--auto-submit", action="store_true")
    p.add_argument("--limit", type=int)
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
    for flag in ("first-name", "last-name", "email", "phone", "location", "linkedin", "current-company", "current-title",
                 "resume", "alt-resume", "years", "notice", "current-ctc", "expected-ctc"):
        p.add_argument(f"--{flag}")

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

# ApplyPilot ✈️

**Your co-pilot for job applications. You stay the captain.**

ApplyPilot runs when you trigger it. It scans the career sites of companies you pick, keeps only strong-fit roles, lets you approve each one, and then fills the application in Microsoft Edge. It always waits for your OK before submitting.

- **Finds jobs directly on company career sites:** Greenhouse, Lever, Ashby, SmartRecruiters and Workday, plus built-in readers for Google, Amazon and Apple. It works from a company name or careers-page URL.
- **Works for any level and any country:** fresher to staff, across backend, frontend, full stack, mobile, data/ML, DevOps, QA or embedded work. Set-up takes a few questions, and your skills are read from your resume.
- **No low-fit spam:** hard filters on title, seniority, location and years of experience, then a skills score against the job description. Every rejected job keeps its reason. Matching is simple, transparent rules; no AI model is involved.
- **Picks the right resume:** for example, an AI/ML resume for AI roles and your general resume for everything else.
- **You stay in control:** a review step before applying, and a pause before every submit. It never reads or types your passwords or verification codes, and never bypasses CAPTCHAs.
- **Multi-profile:** each person gets their own profile, job database and browser sign-ins.

## Setup (Windows)

1. Install **Python 3.11+** (tick "Add to PATH"). Microsoft Edge should already be installed.
2. Clone the repo and run the setup script:
   ```powershell
   git clone https://github.com/Sankalp256/ApplyPilot.git; cd ApplyPilot
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
3. Put your resume (PDF or DOCX) in the folder, for example `resumes\`. Then create your profile:
   ```powershell
   .\applypilot.cmd init "Your Name"
   ```
   It asks a few short questions and suggests an answer for most of them, so you can usually just press Enter:
   - Contact details and your resume. You can add a second resume for AI/ML roles.
   - Years of experience. Your **level** is suggested from this.
   - Your **focus**, e.g. backend or frontend.
   - Your **skills**, pre-filled from your resume.
   - The country and cities you'd work in, and whether you need visa sponsorship.
   - Optionally, notice period and compensation.

   It writes `config\profile.yaml`; see [How `init` sets things up](#how-init-sets-things-up). Every question can also be passed as a flag, e.g. `init "Your Name" --years 4 --focus backend --places "Pune, Bengaluru"`.
4. Optional: sign in to LinkedIn once in ApplyPilot's Edge profile. Some forms offer "Apply with LinkedIn". This opens a normal Edge window that ApplyPilot doesn't control; close it when you're done:
   ```powershell
   .\applypilot.cmd login --site linkedin
   ```
   You don't need to sign in to Google here. Google, Amazon, Apple and Workday jobs open in your everyday browser during `apply`.

Run commands with `.\applypilot.cmd` or `python -m applypilot`. The first time, either one sets up the project's own Python environment (`.venv`) automatically.

Your profile, resumes, job database and browser sessions are in `.gitignore` and never get committed.

## How `init` sets things up

**Level** decides which job titles you'll see and the experience range to accept. It's suggested from your years of experience, and you can combine levels, e.g. `senior,staff`.

| Level | Suggested for | Accepts titles like | Rejects titles like | Rejects jobs asking under |
|---|---|---|---|---|
| `fresher` | < 1 year | New Grad, Associate, Engineer I, or no level word | Senior, Staff, Lead, Engineer II+ | (no minimum) |
| `junior` | 1-3 years | Associate, Engineer I/II, or no level word | Senior, Staff, Lead, Engineer III+ | (no minimum) |
| `mid` | 3-6 years | Engineer II/III, Senior, or no level word | Staff, Principal, Architect, New Grad, Engineer I | 2 years |
| `senior` | 6-10 years | Senior, Sr., Lead, MTS, Engineer III/IV (required) | Junior, New Grad, Associate, Principal | 4 years |
| `staff` | 10+ years | Staff, Principal, Lead, Architect (required) | Junior, New Grad, Associate | 7 years |

At every level, jobs asking for more than your years + 2 are skipped.

**Focus** decides which kind of roles you'll see. Combine focuses with commas, e.g. `frontend,fullstack`:
`backend`, `frontend`, `fullstack`, `mobile`, `data` (data engineering and ML), `devops` (SRE, cloud, platform), `qa` (SDET), `embedded`, or `any`. Roles outside your focus are filtered out. For example, a backend profile rejects iOS, front-end, QA and firmware titles.

**Skills** found in your resume are split into languages, core skills (the ones you mention most) and nice-to-haves, and scored against each job description.

**Locations:** list cities and/or countries. A country means anywhere in that country, and common aliases are handled (Bengaluru/Bangalore, Gurugram/Gurgaon, NYC/New York, ...). The country you choose is also used to search the Google, Amazon, Apple and Workday career sites, so ApplyPilot works outside India too.

To change anything later, edit `config\profile.yaml` or re-run `init "Your Name" --force`.

## Daily use

```powershell
.\applypilot.cmd discover     # scan all companies (several minutes)
.\applypilot.cmd review       # approve / skip each strong fit
.\applypilot.cmd apply        # opens Edge, fills forms, pauses for your OK before submitting
.\applypilot.cmd run          # all three in a row
.\applypilot.cmd list -v      # see what's matched / applied
```

Useful options:
- `discover --company Google Okta`: scan only these companies.
- `discover --limit 10`: stop as soon as 10 new strong-fit jobs are found. Run it again later to continue.
- `discover --max-minutes 5`: stop after about 5 minutes. Unscanned companies are picked up next time.
- `discover --skip-slow`: skip Workday, Apple and SmartRecruiters, which need one request per job.
- `discover --max-companies 10`: scan only the first 10 companies in `companies.yaml`.
- Jobs seen in earlier runs are skipped automatically, so repeat runs are much faster. Add `--rescan` after changing `roles` or `skills` in your profile.
- `run --discover-limit 10 --limit 5`: find up to 10 new jobs, then apply to at most 5.
- `apply --limit 5`: apply to at most 5 jobs this run.
- `apply --auto-submit`: submit without pausing when every required field is filled and there's no CAPTCHA. Use it only after you trust the results.

## Parameters: resume, LinkedIn, sign-ins, multiple people

Per-run overrides work on any command and don't change the profile file:
```powershell
.\applypilot.cmd apply --resume C:\path\Resume.pdf                # one resume for every job
.\applypilot.cmd apply --alt-resume C:\path\FDE.pdf              # resume for AI/ML/agent/FDE titles
.\applypilot.cmd apply --linkedin https://www.linkedin.com/in/me --email me@x.com --phone "+91-..."
```

Sign in once in ApplyPilot's Edge profile. This opens a plain Edge window that ApplyPilot doesn't control. You type passwords yourself, and `apply` later reuses the saved session:
```powershell
.\applypilot.cmd login --site linkedin
.\applypilot.cmd login --site https://example.com/login      # any site whose application form needs a sign-in
```
Google blocks sign-in inside browsers that automation tools control ("Couldn't sign you in: this browser or app may not be secure"). That's why ApplyPilot opens Google, Amazon, Apple and Workday jobs in your normal browser instead, where you're already signed in.

Several people on one install. Each profile gets its own jobs database (`data\<name>\`) and its own browser sign-ins (`.browser-profiles\<name>\`):
```powershell
.\applypilot.cmd init "Asha Rao"      # asks a few questions (level, focus, skills, places...)
.\applypilot.cmd init "Asha Rao" --email a@x.com --phone "+91-..." --location "Pune, India" --resume C:\cv.pdf `
    --years 2 --focus frontend --places "Pune, Bengaluru"   # or pass answers as flags; skills are read from the resume
.\applypilot.cmd --profile asha_rao.yaml login --site linkedin
.\applypilot.cmd --profile asha_rao.yaml run
$env:APPLYPILOT_PROFILE = "asha_rao.yaml"                  # or set it once per shell
```
All profiles share `config\companies.yaml` unless a profile sets `companies_file: config/asha_companies.yaml`.

## Adding companies

```powershell
.\applypilot.cmd add "Grafana Labs" "https://careers.somecompany.com"
```

This detects Greenhouse, Lever, Ashby, SmartRecruiters and Workday boards, plus built-in support for Google, Amazon and Apple. The list is in `config\companies.yaml`. Set `enabled: false` to pause a company.

## What gets auto-filled vs. manual

| Platform | Discovery | Apply |
|---|---|---|
| Greenhouse, Lever, Ashby | yes | form auto-filled; you review, then submit |
| Workday (Adobe, Salesforce, Nvidia, ...) | yes | opens in your normal browser; you sign in and apply yourself |
| Google, Amazon, Apple, SmartRecruiters | yes | opens in your normal browser (where you're already signed in); you apply yourself |

## Tuning "strong fit"

Everything is in `config\profile.yaml`, and every section has a comment explaining it:
- `roles`: target titles (`title_include`), excluded titles (`title_exclude`), level words (`seniority_include`, `seniority_exclude`, `seniority_required`), and `title_bonus` for titles in your area.
- `locations`: accepted cities and countries. Set `allow_global_remote: true` to also accept jobs listed only as "Remote".
- `search_country` / `search_terms`: what ApplyPilot types into the Google, Amazon, Apple and Workday career-site searches.
- `skills`: `languages`, `core` and `nice` skills, plus `avoid` (dealbreaker phrases), all scored against the job description.
- `fit`: `min_score` (default 70; raise it for fewer, closer matches), `min_core_skills`, `max_years_gap` and `min_years_asked`.
- `resume_rules`: use a second resume when the job title matches, e.g. AI/ML roles.

How a job is scored: 20 points for passing the title, level and location checks, plus 10 per language (up to 20), 15 per core skill (up to 45) and 5 per nice-to-have (up to 15). A title in your area adds 15. The total is capped at 100.

Low-fit jobs are stored as `rejected` with a reason (`list --status rejected -v`). They're never shown in review. After editing your profile, run `discover --rescan` to re-score jobs that were already seen.

## Privacy and safety

- **Your data stays on your PC.** Your profile, resumes, job database (SQLite, `data\jobs.db`) and browser sessions are local and git-ignored.
- **No credentials are handled.** ApplyPilot never reads, fills or stores password fields, PINs or one-time verification codes. You type them yourself, in Edge or your own browser.
- **Google sign-ins** never happen in the automated window; those jobs open in your normal browser.
- **Network use:** it only fetches public job listings and opens the application pages you approve.

## Notes

- Workday rate-limits aggressively (HTTP 429), so Workday companies are scanned one at a time. If one fails, re-run `discover --company <name>` later.
- The agent never types your passwords and never bypasses CAPTCHAs. Solve them in the browser window when asked.
- Use it responsibly: apply only to roles you genuinely fit, and respect each site's terms of use. ApplyPilot avoids LinkedIn Easy Apply automation for that reason.

# ApplyPilot ✈️

**Your co-pilot for job applications. You stay the captain.**

ApplyPilot runs when you trigger it. It scans the career sites of companies you pick, keeps only strong-fit roles, lets you approve each one, and then fills the application in Microsoft Edge. It always waits for your OK before submitting.

- **Finds jobs directly on company career sites:** Greenhouse, Lever, Ashby, SmartRecruiters and Workday, plus built-in readers for Google, Amazon and Apple. It works from a company name or careers-page URL.
- **No low-fit spam:** hard filters on title, seniority, location and years of experience, then a skills score against the job description. Every rejected job keeps its reason.
- **Picks the right resume:** for example, an AI/FDE resume for AI and agent roles and your general resume for everything else.
- **You stay in control:** a review step before applying, and a pause before every submit. It never types your passwords and never bypasses CAPTCHAs.
- **Multi-profile:** each person gets their own profile, job database and browser sign-ins.

## Setup (Windows)

1. Install **Python 3.11+** (tick "Add to PATH"). Microsoft Edge should already be installed.
2. Clone the repo and run the setup script:
   ```powershell
   git clone https://github.com/Sankalp256/ApplyPilot.git; cd ApplyPilot
   powershell -ExecutionPolicy Bypass -File .\setup.ps1
   ```
3. Put your resume PDF(s) in the folder (for example `resumes\`), then create your profile. It asks for name, email, phone, LinkedIn, resume(s), experience, notice period and CTC:
   ```powershell
   .\applypilot.cmd init "Your Name"
   ```
   This writes `config\profile.yaml`. Review its `roles`, `skills` and `locations` sections so they match your strengths. `apply` refuses to run while any `CHANGE_ME` is left.
4. Optional: sign in to LinkedIn once in ApplyPilot's Edge profile. Some forms offer "Apply with LinkedIn". This opens a normal Edge window that ApplyPilot doesn't control; close it when you're done:
   ```powershell
   .\applypilot.cmd login --site linkedin
   ```
   You don't need to sign in to Google here. Google, Amazon, Apple and Workday jobs open in your everyday browser during `apply`.

Always run ApplyPilot through `.\applypilot.cmd` (or `.venv\Scripts\python -m applypilot`). Plain `python -m applypilot` uses the system Python, which doesn't have the dependencies.

Your profile, resumes, job database and browser sessions are in `.gitignore` and never get committed.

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
.\applypilot.cmd init "Asha Rao"      # asks for email, phone, LinkedIn, resume(s), CTC, notice...
.\applypilot.cmd init "Asha Rao" --email a@x.com --resume C:\cv.pdf --linkedin https://... --years 9 ...   # or all as flags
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

Everything is in `config\profile.yaml`:
- `roles`: target titles, excluded titles, required seniority, and `title_bonus` for domain-relevant titles.
- `locations`: accepted cities. Set `allow_global_remote: true` to also accept jobs listed only as "Remote".
- `skills`: languages, core domain skills, nice-to-haves and dealbreakers, scored against the job description.
- `fit`: `min_score` (default 75), `min_core_skills`, and the accepted range of experience years.
- `resume_rules`: AI, ML, agent and FDE titles use the FDE resume. Everything else uses the general resume.

Low-fit jobs are stored as `rejected` with a reason (`list --status rejected -v`). They're never shown in review.

## Notes

- Workday rate-limits aggressively (HTTP 429), so Workday companies are scanned one at a time. If one fails, re-run `discover --company <name>` later.
- The agent never types your passwords and never bypasses CAPTCHAs. Solve them in the browser window when asked.
- Use it responsibly: apply only to roles you genuinely fit, and respect each site's terms of use. ApplyPilot avoids LinkedIn Easy Apply automation for that reason.

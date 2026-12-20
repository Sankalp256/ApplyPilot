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
   .\.venv\Scripts\python -m applypilot init "Your Name"
   ```
   This writes `config\profile.yaml`. Review its `roles`, `skills` and `locations` sections so they match your strengths. `apply` refuses to run while any `CHANGE_ME` is left.
4. Optional: sign in once in ApplyPilot's own Edge profile:
   ```powershell
   .\.venv\Scripts\python -m applypilot login --site google linkedin
   ```

Your profile, resumes, job database and browser sessions are in `.gitignore` and never get committed.

## Daily use

```powershell
.\.venv\Scripts\python -m applypilot discover     # scan all companies (several minutes)
.\.venv\Scripts\python -m applypilot review       # approve / skip each strong fit
.\.venv\Scripts\python -m applypilot apply        # opens Edge, fills forms, pauses for your OK before submitting
.\.venv\Scripts\python -m applypilot run          # all three in a row
.\.venv\Scripts\python -m applypilot list -v      # see what's matched / applied
```

Useful options:
- `discover --company Google Okta`: scan only these companies.
- `apply --limit 5`: apply to at most 5 jobs this run.
- `apply --auto-submit`: submit without pausing when every required field is filled and there's no CAPTCHA. Use it only after you trust the results.

## Parameters: resume, LinkedIn, sign-ins, multiple people

Per-run overrides work on any command and don't change the profile file:
```powershell
.\.venv\Scripts\python -m applypilot apply --resume C:\path\Resume.pdf                # one resume for every job
.\.venv\Scripts\python -m applypilot apply --alt-resume C:\path\FDE.pdf              # resume for AI/ML/agent/FDE titles
.\.venv\Scripts\python -m applypilot apply --linkedin https://www.linkedin.com/in/me --email me@x.com --phone "+91-..."
```

Sign in once. You type passwords yourself in Edge, and the agent only reuses the saved session:
```powershell
.\.venv\Scripts\python -m applypilot login --site google linkedin amazon apple
.\.venv\Scripts\python -m applypilot login --site https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/login
```

Several people on one install. Each profile gets its own jobs database (`data\<name>\`) and its own browser sign-ins (`.browser-profiles\<name>\`):
```powershell
.\.venv\Scripts\python -m applypilot init "Asha Rao"      # asks for email, phone, LinkedIn, resume(s), CTC, notice...
.\.venv\Scripts\python -m applypilot init "Asha Rao" --email a@x.com --resume C:\cv.pdf --linkedin https://... --years 9 ...   # or all as flags
.\.venv\Scripts\python -m applypilot --profile asha_rao.yaml login --site google linkedin
.\.venv\Scripts\python -m applypilot --profile asha_rao.yaml run
$env:APPLYPILOT_PROFILE = "asha_rao.yaml"                  # or set it once per shell
```
All profiles share `config\companies.yaml` unless a profile sets `companies_file: config/asha_companies.yaml`.

## Adding companies

```powershell
.\.venv\Scripts\python -m applypilot add "Grafana Labs" "https://careers.somecompany.com"
```

This detects Greenhouse, Lever, Ashby, SmartRecruiters and Workday boards, plus built-in support for Google, Amazon and Apple. The list is in `config\companies.yaml`. Set `enabled: false` to pause a company.

## What gets auto-filled vs. manual

| Platform | Discovery | Apply |
|---|---|---|
| Greenhouse, Lever, Ashby | yes | form auto-filled; you review, then submit |
| Workday (Adobe, Salesforce, Nvidia, ...) | yes | opens the page; you sign in and apply yourself |
| Google, Amazon, Apple, SmartRecruiters | yes | opens the page; you apply yourself (uses your saved login) |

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

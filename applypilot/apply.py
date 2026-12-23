"""Fill application forms in a real Edge window using a persistent profile, then submit after your review."""
import re
import subprocess
import sys
import time
import webbrowser
from datetime import datetime
from pathlib import Path

from . import config
from .config import resolve_path, resume_for
from .db import set_status
from .sources import AUTO_APPLY_ATS

COLLECT_FIELDS_JS = """
() => {
  const text = el => (el ? (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim() : '');
  const byIds = ids => (ids || '').split(/\\s+/).map(id => text(document.getElementById(id))).join(' ').trim();
  const questionLabel = el => {
    const group = el.closest('fieldset, [role=radiogroup], [role=group]');
    if (group) {
      const legend = group.querySelector('legend');
      if (legend) return text(legend);
      if (group.getAttribute('aria-labelledby')) return byIds(group.getAttribute('aria-labelledby'));
      if (group.getAttribute('aria-label')) return group.getAttribute('aria-label');
    }
    const wrap = el.closest('.field, .application-question, .form-group, [class*=question], [class*=Field]');
    const lbl = wrap && wrap.querySelector('label, .application-label, .text');
    return lbl ? text(lbl) : '';
  };
  const out = [];
  document.querySelectorAll('input, textarea, select').forEach((el, i) => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(type)) return;
    // Never read or touch credentials: password boxes and one-time codes are left entirely to you.
    const ac = (el.getAttribute('autocomplete') || '').toLowerCase();
    if (type === 'password' || /password|one-time-code/.test(ac)) return;
    if (type !== 'file' && !el.offsetParent) return;
    // react-select renders hidden "required" proxy inputs with no id/name; the combobox itself is what we fill.
    if (!el.id && !el.name && (el.tabIndex < 0 || el.getAttribute('aria-hidden') === 'true' || !el.getAttribute('type'))) return;
    el.setAttribute('data-ja', String(i));
    const own = (el.labels && el.labels.length ? text(el.labels[0]) : '')
      || byIds(el.getAttribute('aria-labelledby')) || el.getAttribute('aria-label') || el.placeholder || '';
    const isChoice = type === 'radio' || type === 'checkbox';
    const role = el.getAttribute('role') || '';
    let value = isChoice ? el.checked : (el.value || '');
    if (role === 'combobox' && !value) {
      const ctl = el.closest('[class*=control], [class*=Control]');
      const chosen = ctl && ctl.querySelector('[class*=single-value], [class*=singleValue], [class*=multi-value], [class*=multiValue]');
      value = chosen ? text(chosen) : '';
    }
    out.push({
      key: String(i), type, tag: el.tagName.toLowerCase(), name: el.name || el.id || '',
      role, listbox: el.getAttribute('aria-controls') || el.getAttribute('aria-owns') || '',
      label: isChoice ? (questionLabel(el) || own) : (own || questionLabel(el) || el.name || ''),
      option: isChoice ? own : '',
      value,
      required: el.required || el.getAttribute('aria-required') === 'true' || /\\*\\s*$/.test(own),
    });
  });
  return out;
}
"""

# Only count a CAPTCHA the user would actually have to solve; invisible reCAPTCHA badges are on most forms.
CAPTCHA_JS = """() => [...document.querySelectorAll('iframe')].some(f => {
  if (!/recaptcha|hcaptcha|challenges\\.cloudflare|turnstile/i.test(f.src)) return false;
  if (/size=invisible/i.test(f.src)) return false;
  const r = f.getBoundingClientRect();
  if (r.width < 10 || r.height < 10 || getComputedStyle(f).visibility === 'hidden') return false;
  if (/recaptcha/i.test(f.src) && /anchor/i.test(f.src)) {
    const p = f.closest('.grecaptcha-badge'); if (p) return false;  // floating badge = invisible mode
  }
  return true;
})"""
CONFIRM_RE = re.compile(r"thank(s| you)|application (was |has been )?(received|submitted)|we('ve| have) received", re.I)


def _answer_rules(profile: dict) -> list[tuple[re.Pattern, str]]:
    p = profile.get("personal") or {}
    full = f"{p.get('first_name', '')} {p.get('last_name', '')}".strip()
    personal = [
        (r"first\s*name|given\s*name", p.get("first_name")),
        (r"last\s*name|surname|family\s*name", p.get("last_name")),
        (r"preferred\s*name", p.get("first_name")),
        (r"^\W*(full\s*|legal\s*|your\s*)?name\W*$", full),
        (r"e-?mail", p.get("email")),
        (r"phone|mobile", p.get("phone")),
        (r"linkedin", p.get("linkedin")),
        (r"github", p.get("github")),
        (r"website|portfolio|personal\s*(site|url)", p.get("website")),
        (r"current\s*(company|employer|organi[sz]ation)|^\W*org\W*$|most recently worked|current(ly)? work(ing)? (at|for)", p.get("current_company")),
        (r"current\s*(job\s*)?(title|role|designation|position)", p.get("current_title")),
        (r"^\W*(current\s*)?(location|city)\b|where\s+are\s+you\s+(located|based)", p.get("location")),
    ]
    rules = [(re.compile(rx, re.I), str(v)) for rx, v in personal if v]
    for a in profile.get("answers") or []:
        rules.append((re.compile(a["match"], re.I), str(a["answer"])))
    return rules


def _lookup(rules, label: str) -> str | None:
    if re.search(r"pass\s*(word|code|phrase)|\bpin\b|\botp\b|one[- ]time|verification code", label or "", re.I):
        return None  # credentials are never auto-filled
    for rx, value in rules:
        if rx.search(label or ""):
            return value
    return None


def _fill_one(page, f: dict, value: str) -> bool:
    loc = page.locator(f'[data-ja="{f["key"]}"]')
    try:
        if f["tag"] == "select":
            options = loc.evaluate("e => [...e.options].map(o => o.label)")
            pick = next((o for o in options if o.strip().lower() == value.lower()), None) or \
                next((o for o in options if value.lower() in o.lower()), None)
            if not pick:
                return False
            loc.select_option(label=pick)
            return True
        if f["role"] == "combobox" or f["name"].startswith("react-select"):
            if str(f["value"]).strip():
                return True  # already chosen (e.g. prefilled from the resume)
            loc.click()
            loc.fill(value.split(",")[0] if "location" in f["name"].lower() else value)
            page.wait_for_timeout(1500 if "location" in f["name"].lower() else 700)
            # Scope to this dropdown's own list: some forms keep other listboxes (e.g. phone country) in the DOM.
            scope = page.locator(f"[id='{f['listbox']}']") if f["listbox"] else page
            options = scope.locator("[role=option]")
            texts = [t.strip() for t in options.all_inner_texts()]
            idx = next((i for i, t in enumerate(texts) if t.lower() == value.lower()), None)
            if idx is None:
                idx = next((i for i, t in enumerate(texts) if t.lower().startswith(value.lower())), None)
            if idx is None and "," in value:
                # e.g. "Noida, India" vs geo-autocomplete "Noida, Uttar Pradesh, India"
                city = value.split(",")[0].strip().lower()
                idx = next((i for i, t in enumerate(texts) if t.lower().startswith(city)), None)
            if idx is None:
                loc.press("Escape")
                loc.fill("")
                return False
            options.nth(idx).click()
            page.wait_for_timeout(300)
            return True
        loc.fill(value)
        return True
    except Exception:
        return False


def fill_form(page, profile: dict, title: str = "") -> list[str]:
    """Fill every field we have an answer for. Returns labels of required fields still empty."""
    try:
        page.wait_for_selector("input[type=file], input[type=email], form input", state="attached", timeout=20000)
        page.wait_for_timeout(1000)
    except Exception:
        return ["(application form did not load; fill it in the browser)"]
    rules = _answer_rules(profile)
    fields = page.evaluate(COLLECT_FIELDS_JS)

    files = [f for f in fields if f["type"] == "file"]
    resume_input = next((f for f in files if re.search(r"resume|cv", f["label"] + f["name"], re.I)), files[0] if files else None)
    if resume_input:
        resume = resume_for(profile, title)
        print(f"  Resume: {Path(resume).name}")
        for attempt in range(3):
            fields = page.evaluate(COLLECT_FIELDS_JS)
            files = [f for f in fields if f["type"] == "file"]
            target = next((f for f in files if re.search(r"resume|cv", f["label"] + f["name"], re.I)), files[0] if files else None)
            if not target:
                break
            page.locator(f'[data-ja="{target["key"]}"]').set_input_files(resume)
            page.wait_for_timeout(3000)  # Lever/Ashby parse the resume and may prefill fields
            if Path(resume).stem in page.inner_text("body"):
                break
            page.wait_for_timeout(1500)  # form re-rendered and dropped the file; try again
        fields = page.evaluate(COLLECT_FIELDS_JS)
    cover = profile.get("cover_letter_path")
    if cover:
        cover_input = next((f for f in fields if f["type"] == "file" and re.search(r"cover", f["label"] + f["name"], re.I)), None)
        if cover_input:
            page.locator(f'[data-ja="{cover_input["key"]}"]').set_input_files(str(resolve_path(cover)))

    for f in fields:
        if f["type"] == "file":
            continue
        value = _lookup(rules, f["label"])
        if value is None:
            continue
        if f["type"] in ("radio", "checkbox"):
            opt = (f["option"] or "").strip().lower()
            if opt and (opt == value.lower() or opt.startswith(value.lower())) and not f["value"]:
                try:
                    page.locator(f'[data-ja="{f["key"]}"]').check(force=True)
                except Exception:
                    pass
            continue
        _fill_one(page, f, value)

    page.wait_for_timeout(500)
    missing, seen = [], set()
    for f in page.evaluate(COLLECT_FIELDS_JS):
        if not f["required"] or f["type"] == "file":
            continue
        group = f["label"] or f["name"]
        if f["type"] in ("radio", "checkbox"):
            if group in seen:
                continue
            seen.add(group)
            peers = [g for g in page.evaluate(COLLECT_FIELDS_JS) if (g["label"] or g["name"]) == group]
            if not any(g["value"] for g in peers):
                missing.append(group)
        elif not str(f["value"]).strip():
            missing.append(group)
    return list(dict.fromkeys(missing))


def _submit(page) -> bool:
    btn = page.locator("#btn-submit, button[type=submit]").filter(has_text=re.compile("submit|apply", re.I))
    if not btn.count():
        btn = page.get_by_role("button", name=re.compile(r"submit", re.I))
    btn.last.click()
    for _ in range(20):
        page.wait_for_timeout(1000)
        try:
            if CONFIRM_RE.search(page.inner_text("body")):
                return True
        except Exception:
            pass
    return False


def _screenshot(page, job) -> str:
    shots = config.ACTIVE.screenshots
    shots.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w-]+", "_", f"{job['company']}_{job['title']}")[:80]
    path = shots / f"{datetime.now():%Y%m%d-%H%M%S}_{safe}.png"
    try:
        page.screenshot(path=str(path), full_page=True)
    except Exception:
        return ""
    return str(path)


def _ask(prompt: str, allowed: str) -> str:
    while True:
        ans = input(prompt).strip().lower()
        if ans == "" and "" in allowed.split(","):
            return ""
        if ans in allowed.split(","):
            return ans
        print("  Please choose one of the listed options.")


def open_browser(p):
    browser_dir = config.ACTIVE.browser_dir
    browser_dir.mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(browser_dir), channel="msedge", headless=False, no_viewport=True,
        chromium_sandbox=True,  # keep Edge's sandbox on (Playwright's default adds --no-sandbox)
        args=["--start-maximized"],
    )


def _edge_exe() -> str | None:
    import os
    import shutil

    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            exe = Path(base) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if exe.is_file():
                return str(exe)
    return shutil.which("msedge")


LOGIN_SITES = {
    "google": "https://accounts.google.com/",
    "linkedin": "https://www.linkedin.com/login",
    "amazon": "https://www.amazon.jobs/en/",
    "apple": "https://jobs.apple.com/en-in/",
    "microsoft": "https://login.live.com/",
}


def login(sites: list[str] | None = None):
    """Open a plain (non-automated) Edge window on ApplyPilot's profile. You type the password; the agent never sees it."""
    urls = [LOGIN_SITES.get(s.lower(), s if s.startswith("http") else f"https://{s}") for s in (sites or ["linkedin"])]
    edge = _edge_exe()
    if not edge:
        sys.exit("Microsoft Edge not found.")
    browser_dir = config.ACTIVE.browser_dir
    browser_dir.mkdir(parents=True, exist_ok=True)
    # A plain Edge window (no automation attached) on ApplyPilot's profile, so sites treat it like any normal browser.
    proc = subprocess.Popen([edge, f"--user-data-dir={browser_dir}", "--no-first-run", "--new-window", *urls])
    print(f"Sign in on the tab(s) that opened in Edge: {', '.join(urls)}")
    print(f"Sessions are saved in {browser_dir} and reused by `apply`.")
    print("Note: Google, Amazon, Apple and Workday jobs open in your normal browser during `apply`, so you don't need to sign in to them here.")
    input("When you're done, CLOSE that Edge window, then press Enter here... ")
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        print("Edge is still open; close it before running `apply` (one profile can't be used by two windows).")


def apply_jobs(conn, profile: dict, jobs, auto_submit: bool = False):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        ctx = open_browser(p)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        for i, job in enumerate(jobs, 1):
            print(f"\n[{i}/{len(jobs)}] {job['company']} - {job['title']} ({job['location']})")
            print(f"  {job['url']}")

            if job["ats"] not in AUTO_APPLY_ATS:
                # These sites need your own account (and Google blocks sign-in in automated browsers),
                # so open them in your everyday browser where you're already signed in.
                webbrowser.open(job["apply_url"])
                print(f"  {job['ats']} needs your account on that site: opened in your normal browser. Apply there.")
                ans = _ask("  [d]one, I applied / [s]kip / [l]ater / [q]uit: ", "d,s,l,q")
                if ans == "q":
                    break
                if ans != "l":
                    set_status(conn, job["id"], {"d": "applied", "s": "skipped"}[ans], "applied manually" if ans == "d" else "")
                continue

            try:
                page.goto(job["apply_url"], wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2500)
            except Exception as e:
                print(f"  Could not open the page: {e}")
                set_status(conn, job["id"], "failed", f"open: {e}")
                continue

            try:
                missing = fill_form(page, profile, job["title"])
            except Exception as e:
                missing = [f"(autofill error: {e})"]
            captcha = page.evaluate(CAPTCHA_JS)
            if missing:
                print("  Required fields still empty (fill them in the browser):")
                for m in missing:
                    print(f"    - {m}")
            if captcha:
                print("  A CAPTCHA is on the page. Solve it in the browser if asked.")

            if auto_submit and not missing and not captcha:
                ans = ""
            else:
                ans = _ask("  Review the form. [Enter] submit / [m] I submitted it myself / [s]kip / [l]ater / [q]uit: ", ",m,s,l,q")
            if ans == "q":
                break
            if ans == "l":
                continue
            if ans == "s":
                set_status(conn, job["id"], "skipped", "skipped at apply time")
                continue
            if ans == "m":
                set_status(conn, job["id"], "applied", f"submitted manually; {_screenshot(page, job)}")
                continue

            try:
                confirmed = _submit(page)
            except Exception as e:
                print(f"  Submit failed: {e}")
                confirmed = False
            shot = _screenshot(page, job)
            if confirmed:
                print("  Submitted. Confirmation detected.")
                set_status(conn, job["id"], "applied", shot)
            else:
                ans = _ask("  No confirmation detected. Did it go through? [y]es / [n]o (retry later) / [f]ailed: ", "y,n,f")
                if ans == "y":
                    set_status(conn, job["id"], "applied", shot)
                elif ans == "f":
                    set_status(conn, job["id"], "failed", f"no confirmation; {shot}")
            time.sleep(1)
        ctx.close()

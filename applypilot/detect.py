"""Work out which job-board platform (ATS) a company uses, from its name or careers-page URL."""
import re
from urllib.parse import urljoin, urlparse

import requests

from .sources import UA, count_jobs

PATTERNS = [
    ("greenhouse", re.compile(r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([\w-]+)", re.I)),
    ("greenhouse", re.compile(r"boards-api\.greenhouse\.io/v1/boards/([\w-]+)", re.I)),
    ("lever", re.compile(r"jobs\.(?:eu\.)?lever\.co/([\w.-]+)", re.I)),
    ("lever", re.compile(r"api\.lever\.co/v0/postings/([\w.-]+)", re.I)),
    ("ashby", re.compile(r"jobs\.ashbyhq\.com/([\w.%-]+)", re.I)),
    ("ashby", re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([\w.%-]+)", re.I)),
    ("smartrecruiters", re.compile(r"(?:careers|jobs)\.smartrecruiters\.com/([\w-]+)", re.I)),
    ("smartrecruiters", re.compile(r"api\.smartrecruiters\.com/v1/companies/([\w-]+)", re.I)),
]
WORKDAY = re.compile(r"([\w-]+)\.(wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[\w-]+/)?(?:[a-z]{2}-[A-Z]{2}/)?([\w-]+)", re.I)
IGNORED_SLUGS = {"embed", "js", "v1", "api", "jobs", "en-us", "wday", "careers"}
JOB_LINK_HINT = re.compile(r"href=[\"']([^\"']*(?:jobs|openings|positions|opportunities|search|careers)[^\"']*)[\"']", re.I)


def _slug_candidates(name: str) -> list[str]:
    base = re.sub(r"\b(inc|llc|ltd|limited|corp|corporation|technologies|technology|labs|software|pvt|private)\b\.?", "", name, flags=re.I)
    words = re.findall(r"[a-z0-9]+", base.lower())
    full = re.findall(r"[a-z0-9]+", name.lower())
    cands = ["".join(words), "-".join(words), "".join(full), "-".join(full)]
    if words:
        cands.append(words[0])
    return list(dict.fromkeys(c for c in cands if c))


def _scan(text: str) -> dict | None:
    m = WORKDAY.search(text)
    if m:
        tenant, wd, site = m.groups()
        if site.lower() not in IGNORED_SLUGS:
            return {"ats": "workday", "slug": tenant.lower(), "workday_host": f"{tenant}.{wd}.myworkdayjobs.com",
                    "workday_tenant": tenant, "workday_site": site}
    for ats, pat in PATTERNS:
        for slug in pat.findall(text):
            if slug.lower() not in IGNORED_SLUGS:
                return {"ats": ats, "slug": slug}
    return None


def _fetch_html(url: str) -> str:
    try:
        r = requests.get(url, headers=UA, timeout=20, allow_redirects=True)
        return r.url + "\n" + r.text
    except requests.RequestException:
        return ""


def _render_with_browser(url: str) -> str:
    """Load a JavaScript-rendered careers page in headless Edge and capture every URL it touches."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return ""
    seen = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            page.on("request", lambda req: seen.append(req.url))
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(6000)
            hrefs = page.eval_on_selector_all("a[href], iframe[src]", "els => els.map(e => e.href || e.src)")
            content = page.content() + "\n".join(f.url for f in page.frames) + "\n" + "\n".join(hrefs)
            browser.close()
    except Exception:
        return "\n".join(seen)
    return content + "\n" + "\n".join(seen)


def detect_from_url(url: str) -> dict | None:
    page = _fetch_html(url)
    found = _scan(page)
    if found:
        return found
    # Follow a few job-listing links one level deep (e.g. "View open roles").
    for href in list(dict.fromkeys(JOB_LINK_HINT.findall(page)))[:8]:
        link = urljoin(url, href)
        found = _scan(link) or _scan(_fetch_html(link))
        if found:
            return found
    return _scan(_render_with_browser(url))


def detect_from_name(name: str) -> dict | None:
    best = None
    for slug in _slug_candidates(name):
        for ats in ("greenhouse", "lever", "ashby", "smartrecruiters"):
            n = count_jobs(ats, slug)
            if n and (best is None or n > best[2]):
                best = (ats, slug, n)
    if best:
        return {"ats": best[0], "slug": best[1]}
    for slug in _slug_candidates(name)[:2]:
        for url in (f"https://www.{slug}.com/careers", f"https://careers.{slug}.com"):
            found = detect_from_url(url)
            if found:
                return {**found, "careers_url": url}
    return None


CUSTOM_SITES = {
    "google": {"name": "Google", "ats": "google", "slug": "google"},
    "alphabet": {"name": "Google", "ats": "google", "slug": "google"},
    "amazon": {"name": "Amazon", "ats": "amazon", "slug": "amazon"},
    "aws": {"name": "Amazon", "ats": "amazon", "slug": "amazon"},
    "apple": {"name": "Apple", "ats": "apple", "slug": "apple"},
}


def detect(name_or_url: str) -> dict | None:
    """Return {'name', 'ats', 'slug', ...} or None if no supported job board was found."""
    key = name_or_url.strip().lower()
    for k, v in CUSTOM_SITES.items():
        if key == k or re.search(rf"(careers\.{k}\.com|{k}\.jobs|jobs\.{k}\.com|{k}\.com/(about/)?careers)", key):
            return dict(v)
    is_url = name_or_url.startswith(("http://", "https://")) or "." in name_or_url.split()[0]
    if is_url:
        url = name_or_url if name_or_url.startswith("http") else f"https://{name_or_url}"
        found = detect_from_url(url)
        if found:
            host = urlparse(url).hostname or found["slug"]
            label = host.removeprefix("www.").removeprefix("careers.").split(".")[0]
            return {"name": label.capitalize(), **found, "careers_url": url}
        return None
    found = detect_from_name(name_or_url)
    return {"name": name_or_url, **found} if found else None

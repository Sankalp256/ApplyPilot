"""Fetch open jobs from public job-board APIs (no login needed for any of these)."""
import html
import re
import threading
import time

import requests

UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36 Edg/131.0",
    "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
TIMEOUT = 30


def _request(method, url, retries=4, **kw):
    """HTTP request that backs off politely on 429/5xx."""
    kw.setdefault("timeout", TIMEOUT)
    kw["headers"] = {**UA, **kw.get("headers", {})}
    for attempt in range(retries + 1):
        r = requests.request(method, url, **kw)
        if r.status_code not in (429, 500, 502, 503, 504) or attempt == retries:
            r.raise_for_status()
            return r
        wait = int(r.headers.get("Retry-After", "0") or 0) or 2 ** (attempt + 1)
        time.sleep(min(wait, 30))
    return r


def html_to_text(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"<(br|/p|/li|/h\d)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _get(url, **kw):
    return _request("GET", url, **kw).json()


def _job(company, ats, job_id, title, location, url, apply_url, description=None, describe=None):
    return {
        "id": f"{ats}:{company['slug']}:{job_id}",
        "company": company["name"],
        "ats": ats,
        "title": (title or "").strip(),
        "location": (location or "").strip(),
        "url": url,
        "apply_url": apply_url,
        "description": description,
        # Some APIs need one extra request per job; describe() returns (description, full_location or None).
        "describe": describe,
    }


def fetch_greenhouse(c):
    data = _get(f"https://boards-api.greenhouse.io/v1/boards/{c['slug']}/jobs", params={"content": "true"})
    for j in data.get("jobs", []):
        locs = [(j.get("location") or {}).get("name", "")] + [o.get("name", "") for o in j.get("offices", [])]
        yield _job(
            c, "greenhouse", j["id"], j.get("title"), " | ".join(dict.fromkeys(l for l in locs if l)),
            j.get("absolute_url"),
            f"https://job-boards.greenhouse.io/embed/job_app?for={c['slug']}&token={j['id']}",
            description=html_to_text(j.get("content", "")),
        )


def fetch_lever(c):
    for j in _get(f"https://api.lever.co/v0/postings/{c['slug']}", params={"mode": "json"}):
        cats = j.get("categories") or {}
        locs = [cats.get("location") or ""] + (cats.get("allLocations") or [])
        desc = "\n".join(
            [j.get("descriptionPlain") or ""]
            + [f"{l.get('text', '')}\n{html_to_text(l.get('content', ''))}" for l in j.get("lists", [])]
            + [j.get("additionalPlain") or ""]
        )
        yield _job(c, "lever", j["id"], j.get("text"), " | ".join(dict.fromkeys(l for l in locs if l)),
                   j.get("hostedUrl"), j.get("applyUrl") or f"{j.get('hostedUrl')}/apply", description=desc)


def fetch_ashby(c):
    data = _get(f"https://api.ashbyhq.com/posting-api/job-board/{c['slug']}")
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        if j.get("isRemote"):
            locs.append("Remote")
        yield _job(c, "ashby", j["id"], j.get("title"), " | ".join(dict.fromkeys(l for l in locs if l)),
                   j.get("jobUrl"), j.get("applyUrl") or f"{j.get('jobUrl')}/application",
                   description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")))


def fetch_smartrecruiters(c):
    base = f"https://api.smartrecruiters.com/v1/companies/{c['slug']}/postings"
    offset = 0
    while True:
        data = _get(base, params={"limit": 100, "offset": offset})
        for j in data.get("content", []):
            loc = j.get("location") or {}
            location = ", ".join(x for x in [loc.get("city"), loc.get("region"), loc.get("country")] if x)
            if loc.get("remote"):
                location += " | Remote"
            url = f"https://jobs.smartrecruiters.com/{c['slug']}/{j['id']}"

            def describe(job_id=j["id"]):
                d = _get(f"{base}/{job_id}")
                sections = (d.get("jobAd") or {}).get("sections") or {}
                return "\n".join(html_to_text(s.get("text", "")) for s in sections.values()), None

            yield _job(c, "smartrecruiters", j["id"], j.get("name"), location, url, url, describe=describe)
        offset += 100
        if offset >= data.get("totalFound", 0):
            break


WORKDAY_LOCK = threading.Lock()  # Workday tenants share an edge that rate-limits per client; scan them one at a time.


def fetch_workday(c):
    """Workday's career-site JSON API. Listing is public; applying needs a per-company Workday account."""
    host, tenant, site = c["workday_host"], c["workday_tenant"], c["workday_site"]
    api = f"https://{host}/wday/cxs/{tenant}/{site}"
    seen = set()
    for search in c.get("workday_search") or [f"{t} {c.get('search_country') or ''}".strip() for t in _search_terms(c)]:
        offset = 0
        while offset < 400:
            r = _request("POST", f"{api}/jobs", json={"appliedFacets": {}, "limit": 20, "offset": offset, "searchText": search},
                         headers={"Content-Type": "application/json"})
            data = r.json()
            postings = data.get("jobPostings", [])
            for j in postings:
                path = j.get("externalPath")
                if not path or path in seen:
                    continue
                seen.add(path)
                url = f"https://{host}/en-US/{site}{path}"

                def describe(path=path):
                    time.sleep(1.5)  # Workday tenants rate-limit detail requests aggressively
                    info = _get(f"{api}{path}").get("jobPostingInfo", {})
                    locs = [info.get("location") or ""] + (info.get("additionalLocations") or [])
                    return html_to_text(info.get("jobDescription", "")), " | ".join(l for l in locs if l)

                yield _job(c, "workday", path.rsplit("_", 1)[-1], j.get("title"), j.get("locationsText"),
                           url, url, describe=describe)
            offset += 20
            time.sleep(0.5)
            if not postings or offset >= data.get("total", 0):
                break


def _search_terms(c):
    return c.get("search") or ["software engineer"]


def fetch_google(c):
    """Google Careers embeds results as JSON in the page (AF_initDataCallback 'ds:1'). Applying needs your Google sign-in."""
    import json

    seen = set()
    for q in _search_terms(c):
        for page in range(1, 16):
            r = _request("GET", "https://www.google.com/about/careers/applications/jobs/results/",
                         params={"location": c.get("search_country") or "", "q": q, "page": page}, headers={"Accept": "text/html"})
            m = re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel", r.text, re.S)
            if not m:
                break
            data = json.loads(m.group(1))
            rows = data[0] or []
            for j in rows:
                if j[0] in seen:
                    continue
                seen.add(j[0])
                html_part = lambda x: html_to_text(x[1]) if isinstance(x, list) and len(x) > 1 and x[1] else ""
                locs = [l[0] for l in (j[9] or []) if l]
                url = f"https://www.google.com/about/careers/applications/jobs/results/{j[0]}"
                yield _job(c, "google", j[0], j[1], " | ".join(locs), url, url,
                           description="\n".join([html_part(j[10]), html_part(j[3]), html_part(j[4])]))
            total = data[2] if len(data) > 2 and isinstance(data[2], int) else 0
            if not rows or page * 20 >= total:
                break
            time.sleep(1)


def fetch_amazon(c):
    """amazon.jobs public search JSON. Applying needs an amazon.jobs account."""
    seen = set()
    for q in c.get("search") or ["software development engineer", "software engineer"]:
        offset = 0
        while offset < 1000:
            d = _get("https://www.amazon.jobs/en/search.json",
                     params={"base_query": q, "loc_query": c.get("search_country") or "", "result_limit": 100, "offset": offset,
                             "sort": "recent"})
            jobs = d.get("jobs", [])
            for j in jobs:
                if j["id_icims"] in seen:
                    continue
                seen.add(j["id_icims"])
                url = f"https://www.amazon.jobs{j['job_path']}"
                desc = "\n".join(html_to_text(j.get(k, "")) for k in ("description", "basic_qualifications", "preferred_qualifications"))
                yield _job(c, "amazon", j["id_icims"], j.get("title"), j.get("normalized_location") or j.get("location"),
                           url, url, description=desc)
            offset += 100
            if not jobs or offset >= d.get("hits", 0):
                break
            time.sleep(1)


def _apple_hydration(text):
    import json

    m = re.search(r'window\.__staticRouterHydrationData\s*=\s*JSON\.parse\("(.*?)"\);', text, re.S)
    return json.loads(json.loads(f'"{m.group(1)}"')).get("loaderData", {}) if m else {}


APPLE_LOCATIONS = {  # jobs.apple.com location filter codes (verified)
    "india": "india-INDC", "united states": "united-states-USA", "usa": "united-states-USA", "us": "united-states-USA",
    "united kingdom": "united-kingdom-GBR", "uk": "united-kingdom-GBR", "canada": "canada-CANC", "germany": "germany-DEU",
    "singapore": "singapore-SGP", "ireland": "ireland-IRL", "australia": "australia-AUSC",
}


def fetch_apple(c):
    """jobs.apple.com: results are embedded in the page. Applying needs an Apple Account."""
    seen = set()
    # Unknown country: search worldwide and let the location filter in your profile do the narrowing.
    loc = c.get("apple_location") or APPLE_LOCATIONS.get((c.get("search_country") or "").strip().lower(), "")
    for q in _search_terms(c):
        for page in range(1, 20):
            r = _request("GET", "https://jobs.apple.com/en-in/search", params={"location": loc, "search": q, "page": page},
                         headers={"Accept": "text/html"})
            s = _apple_hydration(r.text).get("search") or {}
            rows = s.get("searchResults") or []
            for j in rows:
                if j["id"] in seen:
                    continue
                seen.add(j["id"])
                slug = j.get("transformedPostingTitle") or re.sub(r"[^a-z0-9]+", "-", j.get("postingTitle", "").lower())
                url = f"https://jobs.apple.com/en-in/details/{j['id']}/{slug}"

                def describe(url=url, summary=j.get("jobSummary", "")):
                    time.sleep(1)
                    data = _apple_hydration(_request("GET", url, headers={"Accept": "text/html"}).text)
                    data.pop("root", None)
                    texts = []

                    def walk(x):
                        if isinstance(x, dict):
                            for v in x.values():
                                walk(v)
                        elif isinstance(x, list):
                            for v in x:
                                walk(v)
                        elif isinstance(x, str) and len(x) > 40:
                            texts.append(html_to_text(x))

                    walk(data)
                    return "\n".join(dict.fromkeys([summary] + texts)), None

                yield _job(c, "apple", j["id"], j.get("postingTitle"),
                           " | ".join(f"{l.get('name')}, {l.get('countryName')}" for l in j.get("locations") or []),
                           url, url, describe=describe)
            if not rows or page * 20 >= (s.get("totalRecords") or 0):
                break
            time.sleep(1)


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "smartrecruiters": fetch_smartrecruiters,
    "workday": fetch_workday,
    "google": fetch_google,
    "amazon": fetch_amazon,
    "apple": fetch_apple,
}

# ATS platforms whose application form can be filled without creating an account.
AUTO_APPLY_ATS = {"greenhouse", "lever", "ashby"}


def fetch_jobs(company: dict):
    return FETCHERS[company["ats"]](company)


def count_jobs(ats: str, slug: str) -> int | None:
    """Return the number of open jobs on a board, or None if the board doesn't exist."""
    try:
        if ats == "greenhouse":
            return len(_get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")["jobs"])
        if ats == "lever":
            return len(_get(f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json", "limit": 500}))
        if ats == "ashby":
            return len(_get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")["jobs"])
        if ats == "smartrecruiters":
            return _get(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings", params={"limit": 1})["totalFound"]
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return None
    return None

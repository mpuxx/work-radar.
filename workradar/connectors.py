"""Connectors: one function per hiring platform / feed. Each returns a list of raw job dicts:

  source_job_id, title, description, location, employment_type, hours, workplace, pay_text,
  published_at, published_precision ('time'|'date'|None), updated_at, job_url, apply_url,
  employer_name, agency_name

Connectors raise on an invalid structure, so a half-parsed feed never changes listing status.
Preference order (see discovery.py): documented public API > partner feed > RSS/XML > JobPosting JSON-LD.
"""
import base64
import datetime as dt
import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import quote, urlencode, urljoin

from . import http
from .extract import strip_html


class InvalidFeed(Exception):
    pass


def _iso(v, precision="time"):
    if v in (None, ""):
        return None, None
    if isinstance(v, (int, float)):
        return dt.datetime.fromtimestamp(v / 1000, dt.timezone.utc).isoformat(), "time"
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", str(v))
    if m:
        return dt.date(int(m[3]), int(m[2]), int(m[1])).isoformat(), "date"
    try:
        t = dt.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if not t.tzinfo:
            t = t.replace(tzinfo=dt.timezone.utc)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)):
            return str(v), "date"
        return t.isoformat(), precision
    except ValueError:
        try:
            from email.utils import parsedate_to_datetime
            return parsedate_to_datetime(str(v)).isoformat(), "time"
        except Exception:
            return None, None


def _need(cond, msg):
    if not cond:
        raise InvalidFeed(msg)


def _job(**kw):
    base = dict(source_job_id=None, title="", description="", location="", employment_type="", hours="", workplace="",
                pay_text="", published_at=None, published_precision=None, updated_at=None, job_url=None, apply_url=None,
                employer_name=None, agency_name=None)
    base.update(kw)
    _need(base["source_job_id"], "job without id")
    _need(base["title"], "job without title")
    _need(base["job_url"] and str(base["job_url"]).startswith("http"), "job without https link")
    base["apply_url"] = base["apply_url"] or base["job_url"]
    return base


# ---------------- documented public ATS APIs ----------------
def greenhouse(src, get=http.get_json):
    d = get(f"https://boards-api.greenhouse.io/v1/boards/{quote(src['board_id'])}/jobs?content=true")
    _need(isinstance(d.get("jobs"), list), "greenhouse: no jobs list")
    out = []
    for j in d["jobs"]:
        pub, prec = _iso(j.get("first_published"))
        out.append(_job(source_job_id=str(j["id"]), title=j.get("title", "").strip(), description=strip_html(j.get("content")),
                        location=(j.get("location") or {}).get("name", ""), published_at=pub, published_precision=prec,
                        updated_at=_iso(j.get("updated_at"))[0], job_url=j.get("absolute_url"),
                        employer_name=j.get("company_name") or src.get("org_name")))
    return out


def lever(src, get=http.get_json):
    base = "https://api.eu.lever.co" if src.get("region") == "eu" else "https://api.lever.co"
    out, skip = [], 0
    while True:
        batch = get(f"{base}/v0/postings/{quote(src['board_id'])}?mode=json&skip={skip}&limit=100")
        _need(isinstance(batch, list), "lever: response is not a list")
        for j in batch:
            c = j.get("categories") or {}
            text = "\n".join([j.get("descriptionPlain", ""), *[(l.get("text", "") + "\n" + strip_html(l.get("content"))) for l in j.get("lists", [])],
                              j.get("additionalPlain", "")])
            pub, prec = _iso(j.get("createdAt"))
            sal = j.get("salaryRange") or {}
            pay = f"£{sal.get('min')} - £{sal.get('max')} per {str(sal.get('interval', '')).replace('per-', '')}" if sal.get("currency") == "GBP" else ""
            out.append(_job(source_job_id=j["id"], title=j.get("text", "").strip(), description=text,
                            location="; ".join(c.get("allLocations") or [c.get("location", "")]) + (f" ({j['country']})" if j.get("country") else ""),
                            employment_type=c.get("commitment", ""), workplace=j.get("workplaceType", ""), pay_text=pay,
                            published_at=pub, published_precision=prec, job_url=j.get("hostedUrl"), apply_url=j.get("applyUrl"),
                            employer_name=src.get("org_name")))
        if len(batch) < 100:
            return out
        skip += 100
        _need(skip < 5000, "lever: pagination runaway")


def ashby(src, get=http.get_json):
    d = get(f"https://api.ashbyhq.com/posting-api/job-board/{quote(src['board_id'])}?includeCompensation=true")
    _need(isinstance(d.get("jobs"), list), "ashby: no jobs list")
    out = []
    for j in d["jobs"]:
        if j.get("isListed") is False:
            continue
        locs = [j.get("location", "")] + [x.get("location", "") for x in j.get("secondaryLocations") or []]
        comp = (j.get("compensation") or {}).get("scrapeableCompensationSalarySummary") or ""
        pub, prec = _iso(j.get("publishedAt"))
        out.append(_job(source_job_id=j["id"], title=j.get("title", "").strip(), description=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml")),
                        location="; ".join(l for l in locs if l), employment_type=j.get("employmentType", ""),
                        workplace=j.get("workplaceType") or ("Remote" if j.get("isRemote") else ""), pay_text=comp if "£" in comp else "",
                        published_at=pub, published_precision=prec, job_url=j.get("jobUrl"), apply_url=j.get("applyUrl"),
                        employer_name=src.get("org_name")))
    return out


def _sr_detail(company, pid, get):
    d = get(f"https://api.smartrecruiters.com/v1/companies/{quote(company)}/postings/{quote(pid)}")
    secs = ((d.get("jobAd") or {}).get("sections") or {})
    parts = []
    for k, head in (("jobDescription", ""), ("qualifications", "What you'll need"), ("additionalInformation", "More information"),
                    ("companyDescription", "About the company")):
        t = strip_html((secs.get(k) or {}).get("text") or "")
        if t:
            parts.append((head + "\n" if head else "") + t)
    return "\n\n".join(parts)


def smartrecruiters(src, get=http.get_json, detail_cache=None):
    """Public postings API. The list has no advert text, so the full advert is fetched once per relevant posting and cached."""
    from .extract import family_of
    cache = detail_cache if detail_cache is not None else {}
    left = src.get("_details", 60)
    out, offset = [], 0
    while True:
        d = get(f"https://api.smartrecruiters.com/v1/companies/{quote(src['board_id'])}/postings?limit=100&offset={offset}")
        _need(isinstance(d.get("content"), list), "smartrecruiters: no content list")
        for j in d["content"]:
            loc = j.get("location") or {}
            pub, prec = _iso(j.get("releasedDate"))
            country = (loc.get("country") or "").upper()
            key = f"sr:{j['id']}"
            if key not in cache and left > 0 and family_of(j.get("name", "")):
                left -= 1
                try:
                    cache[key] = _sr_detail(src["board_id"], j["id"], get)
                except http.RateLimited:
                    raise
                except Exception:
                    pass
            out.append(_job(source_job_id=j["id"], title=j.get("name", "").strip(), description=cache.get(key, ""),
                            location=", ".join(x for x in [loc.get("city"), "United Kingdom" if country == "GB" else country] if x),
                            employment_type=(j.get("typeOfEmployment") or {}).get("label", ""),
                            workplace="Remote" if loc.get("remote") else ("Hybrid" if loc.get("hybrid") else ""),
                            published_at=pub, published_precision=prec,
                            job_url=f"https://jobs.smartrecruiters.com/{src['board_id']}/{j['id']}",
                            employer_name=(j.get("company") or {}).get("name") or src.get("org_name")))
        offset += 100
        if offset >= d.get("totalFound", 0):
            return out
        _need(offset < 3000, "smartrecruiters: pagination runaway")


def workable(src, get=http.get_json):
    d = get(f"https://apply.workable.com/api/v1/widget/accounts/{quote(src['board_id'])}?details=true")
    _need(isinstance(d.get("jobs"), list), "workable: no jobs list")
    out = []
    for j in d["jobs"]:
        pub, prec = _iso(j.get("published_on"), "date")
        out.append(_job(source_job_id=j.get("shortcode") or j.get("id"), title=j.get("title", "").strip(), description=strip_html(j.get("description")),
                        location=", ".join(x for x in [j.get("city"), j.get("country")] if x), employment_type=j.get("employment_type", ""),
                        workplace="Remote" if j.get("telecommuting") else "", published_at=pub, published_precision=prec,
                        job_url=j.get("url") or j.get("shortlink"), apply_url=j.get("application_url"), employer_name=src.get("org_name")))
    return out


def recruitee(src, get=http.get_json):
    d = get(f"https://{src['board_id']}.recruitee.com/api/offers/")
    _need(isinstance(d.get("offers"), list), "recruitee: no offers list")
    out = []
    for j in d["offers"]:
        pub, prec = _iso(j.get("published_at"))
        sal = j.get("salary") or {}
        pay = f"£{sal.get('min')} - £{sal.get('max')} per {sal.get('period')}" if sal.get("currency") == "GBP" and sal.get("min") else ""
        out.append(_job(source_job_id=str(j["id"]), title=j.get("title", "").strip(),
                        description=strip_html((j.get("description") or "") + "\n" + (j.get("requirements") or "")),
                        location=j.get("location") or ", ".join(x for x in [j.get("city"), j.get("country")] if x),
                        employment_type=j.get("employment_type_code", ""), workplace="Remote" if j.get("remote") else ("Hybrid" if j.get("hybrid") else ""),
                        pay_text=pay, published_at=pub, published_precision=prec, updated_at=_iso(j.get("updated_at"))[0],
                        job_url=j.get("careers_url"), apply_url=j.get("careers_apply_url"), employer_name=j.get("company_name") or src.get("org_name")))
    return out


def personio(src, get=None):
    text, _ = http.get_text(f"https://{src['board_id']}.jobs.personio.de/xml?language=en", accept="application/xml")
    root = ET.fromstring(text)
    _need(root.tag == "workzag-jobs", "personio: unexpected XML root")
    out = []
    for p in root.findall("position"):
        jid = p.findtext("id")
        desc = "\n\n".join(strip_html((d.findtext("name") or "") + "\n" + (d.findtext("value") or "")) for d in p.findall("jobDescriptions/jobDescription"))
        pub, prec = _iso(p.findtext("createdAt"))
        out.append(_job(source_job_id=jid, title=(p.findtext("name") or "").strip(), description=desc, location=p.findtext("office") or "",
                        employment_type=p.findtext("employmentType") or "", hours=p.findtext("schedule") or "",
                        published_at=pub, published_precision=prec,
                        job_url=f"https://{src['board_id']}.jobs.personio.de/job/{jid}", employer_name=src.get("org_name")))
    return out


def _jsonld_postings(html_text):
    for block in re.findall(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html_text, re.S | re.I):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            x = stack.pop()
            if isinstance(x, dict):
                if x.get("@type") == "JobPosting" or (isinstance(x.get("@type"), list) and "JobPosting" in x["@type"]):
                    yield x
                stack.extend(v for k, v in x.items() if k in ("@graph", "itemListElement", "item"))
                if isinstance(x.get("@graph"), list):
                    stack.extend(x["@graph"])
            elif isinstance(x, list):
                stack.extend(x)


def jsonld(src, get=None):
    """Public schema.org JobPosting data on a careers listing page and the detail pages it links to (same site only)."""
    page, _ = http.get_text(src["board_id"])
    found = list(_jsonld_postings(page))
    if not found:
        links = sorted(set(re.findall(r'href="([^"#]+/(?:jobs?|vacanc(?:y|ies)|roles?|careers?)/[^"#?]+)"', page)))[:40]
        for href in links:
            u = urljoin(src["board_id"], href)
            try:
                found.extend(_jsonld_postings(http.get_text(u)[0]))
            except Exception:
                continue
    _need(isinstance(found, list), "jsonld: parse failure")
    return [_posting_job(j, src) for j in found]


def _posting_job(j, src, url=None, sid=None):
    """One schema.org JobPosting -> raw job."""
    loc = j.get("jobLocation") or {}
    loc = loc[0] if isinstance(loc, list) and loc else loc
    addr = (loc or {}).get("address") or {} if isinstance(loc, dict) else {}
    addr = addr[0] if isinstance(addr, list) and addr else addr
    addr = addr if isinstance(addr, dict) else {}
    sal = j.get("baseSalary") or {}
    val = sal.get("value") or {} if isinstance(sal, dict) else {}
    pay = ""
    if isinstance(sal, dict) and sal.get("currency") == "GBP" and isinstance(val, dict) and (val.get("minValue") or val.get("value")):
        pay = f"£{val.get('minValue') or val.get('value')} - £{val.get('maxValue') or val.get('value')} per {str(val.get('unitText', '')).lower()}"
    pub, prec = _iso(j.get("datePosted"), "date")
    url = url or j.get("url") or src["board_id"]
    org = j.get("hiringOrganization") or {}
    org_name = org.get("name") if isinstance(org, dict) else None
    country = addr.get("addressCountry")
    country = country.get("name") if isinstance(country, dict) else country if isinstance(country, str) else ""
    ident = j.get("identifier")
    ident = ident.get("value") if isinstance(ident, dict) else ident
    agency = src.get("org_kind") == "agency"
    return _job(source_job_id=str(sid or ident or url),
                title=strip_html(j.get("title", "")), description=strip_html(j.get("description", "")),
                location=", ".join(x for x in [addr.get("addressLocality"), addr.get("addressRegion"), country] if x),
                employment_type=" ".join(j["employmentType"]) if isinstance(j.get("employmentType"), list) else j.get("employmentType", "") or "",
                workplace="Remote" if j.get("jobLocationType") == "TELECOMMUTE" else "", pay_text=pay,
                published_at=pub, published_precision=prec, job_url=url,
                agency_name=src.get("org_name") if agency else None,
                employer_name=None if agency and (not org_name or (src.get("org_name") or "").lower()[:5] in org_name.lower()) else org_name)


def _page_advert(url):
    """Advert text from a job page's schema.org JobPosting: the structured data sites publish for job search engines."""
    from .discovery import robots_ok
    if not url or not robots_ok(url):
        return ""
    page, _ = http.get_text(url, timeout=20, retries=0)
    for j in _jsonld_postings(page):
        t = strip_html(j.get("description") or "")
        if t:
            return t
    return ""


def rss(src, get=None, detail_cache=None):
    from .extract import family_of
    cache = detail_cache if detail_cache is not None else {}
    left = src.get("_details", 25)
    text, _ = http.get_text(src["board_id"], accept="application/rss+xml, application/xml")
    root = ET.fromstring(text)
    items = root.findall(".//item")
    _need(root.tag in ("rss", "{http://www.w3.org/2005/Atom}feed") or items, "rss: not a feed")
    out = []
    for it in items:
        link = it.findtext("link")
        pub, prec = _iso(it.findtext("pubDate"))
        title = strip_html(it.findtext("title") or "")
        desc = strip_html(it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or it.findtext("description") or "")
        key = f"page:{link}"
        if len(desc) < 600 and link and family_of(title):
            if key not in cache and left > 0:
                left -= 1
                try:
                    cache[key] = _page_advert(link)
                except Exception:
                    cache[key] = ""
            if len(cache.get(key) or "") > len(desc):
                desc = cache[key]
        out.append(_job(source_job_id=it.findtext("guid") or link, title=title,
                        description=desc, published_at=pub, published_precision=prec,
                        job_url=link, agency_name=src.get("org_name") if src.get("org_kind") == "agency" else None,
                        employer_name=src.get("org_name") if src.get("org_kind") == "employer" else None))
    return out


def xmlfeed(src, get=None):
    """Publisher job XML feed in the common job-board syndication format (<source><job>...), as agencies publish for job boards."""
    text, _ = http.get_text(src["board_id"], accept="application/xml, text/xml")
    root = ET.fromstring(text)
    jobs = root.findall(".//job")
    _need(root.tag == "source" or jobs, "xmlfeed: not a job feed")
    out = []
    for it in jobs:
        f = lambda k: (it.findtext(k) or "").strip()
        pub, prec = _iso(f("date") or None)
        place = ", ".join(x for x in [f("city"), f("country")] if x)
        out.append(_job(source_job_id=f("referencenumber") or f("requisitionid") or f("url"), title=strip_html(f("title")),
                        description=strip_html(f("description")), location=place, employment_type=f("jobtype"),
                        pay_text=f("salary"), published_at=pub, published_precision=prec, job_url=re.sub(r"[?&]source=Indeed$", "", f("url")),
                        agency_name=src.get("org_name") if src.get("org_kind") == "agency" else None,
                        employer_name=src.get("org_name") if src.get("org_kind") == "employer" else (f("company") if src.get("org_kind") != "agency" else None)))
    return out


# ---------------- job boards with keys (agencies advertise here) ----------------
from .taxonomy import SEARCH_TERMS as SEARCHES, BA_PRIORITY, BA_PAGES, BA_CORE, DESIGNOPS_PRIORITY, ba_terms, batch as _batch


def _slot(hours):
    import time
    return int(time.time() // (hours * 3600))


def _key(name):
    v = os.environ.get(f"{name.upper()}_API_KEY")
    if v:
        return v.strip()
    p = os.path.expanduser(f"~/.config/plainroles/{name}.key")
    return open(p).read().strip() if os.path.exists(p) else None


def _reed_pay(r):
    """Pay from the search result when the full advert wasn't fetched. Reed gives numbers without a period: day rates are small."""
    lo, hi = r.get("minimumSalary"), r.get("maximumSalary")
    if not lo and not hi:
        return ""
    lo, hi = lo or hi, hi or lo
    return f"£{lo:,.0f} - £{hi:,.0f} " + ("per day" if hi <= 2500 else "per annum")


def reed(src, get=http.get_json, detail_cache=None):
    k = _key("reed")
    _need(k, "reed: REED_API_KEY not set")
    auth = {"Authorization": "Basic " + base64.b64encode(f"{k}:".encode()).decode()}
    found, kind = {}, {}
    # Each term is searched with Reed's contract / temp / permanent filter, so the job type comes from Reed even when the
    # advert text doesn't say.
    from .extract import family_of

    def search(q, flag, pages):
        for p in range(pages):
            d = get("https://www.reed.co.uk/api/1.0/search?" + urlencode({"keywords": q, flag: "true", "resultsToTake": 100,
                                                                          "resultsToSkip": p * 100}), headers=auth)
            _need(isinstance(d.get("results"), list), "reed: no results list")
            hits = 0
            for r in d["results"]:
                found.setdefault(r["jobId"], r)
                kind.setdefault(r["jobId"], flag)
                hits += bool(family_of(r.get("jobTitle")))
            # stop at the last page, or once a page brings no relevant titles (Reed ranks by relevance)
            if len(d["results"]) < 100 or not hits or (d.get("totalResults") or 0) <= (p + 1) * 100:
                break

    # Business analysis first, every run, several pages deep for contract and temporary roles (the owner's priority).
    for q in (BA_PRIORITY if os.environ.get("WORKRADAR_FULL_SWEEP") == "1" else ba_terms(_slot(2))):
        for flag in ("contract", "temp"):
            search(q, flag, BA_PAGES.get(q, 1))
        if q in BA_PAGES:
            search(q, "permanent", 1)
    # Then the rotating batch of all other terms (~219, 45 per 2-hourly run: a full sweep about every 10 h).
    terms = SEARCHES if os.environ.get("WORKRADAR_FULL_SWEEP") == "1" else _batch(SEARCHES, src.get("_batch", 45), _slot(2))
    for q in terms:
        for flag in ("contract", "temp", "permanent"):
            search(q, flag, 1)
    out = []
    cache = detail_cache if detail_cache is not None else {}
    details_left = src.get("_details", 250)  # full advert text, fetched once per job and cached; the search snippet until then
    for i, r in found.items():
        if not family_of(r["jobTitle"]):
            continue
        d = cache.get(str(i))
        if d is None and details_left <= 0:
            d = {}
        elif d is None:
            details_left -= 1
            try:
                d = get(f"https://www.reed.co.uk/api/1.0/jobs/{i}", headers=auth)
                cache[str(i)] = d
            except http.RateLimited:
                raise
            except Exception:
                d = {}
        pub, prec = _iso(r.get("date"))
        out.append(_job(source_job_id=str(i), title=r["jobTitle"].strip(), description=strip_html(d.get("jobDescription") or r.get("jobDescription")),
                        location=f"{r.get('locationName', '')}, UK",
                        employment_type=d.get("contractType") or {"contract": "Contract", "temp": "Temporary", "permanent": "Permanent"}[kind[i]],
                        hours="Part-time" if d.get("partTime") else "Full-time" if d.get("fullTime") else "",
                        pay_text=d.get("salary") or _reed_pay(r), published_at=pub, published_precision=prec,
                        job_url=r.get("jobUrl"), apply_url=d.get("externalUrl") or r.get("jobUrl"),
                        agency_name=(r.get("employerName") or "").strip() or None))
    return out


JOOBLE_BA = [("business analyst contract", 3), ("business analyst", 2), ("digital business analyst", 1), ("AI business analyst", 1),
             ("BA contract", 1)]   # 8 requests a run; the rest of the run's budget rotates through every other term


def jooble(src, get=http.get_json, budget=22):
    k = _key("jooble")
    _need(k, "jooble: JOOBLE_API_KEY not set")
    out, seen = [], set()
    slot = _slot(6)
    queries = [(q, p) for q, n in JOOBLE_BA for p in range(1, n + 1)]
    queries.append((BA_PRIORITY[BA_CORE:][slot % len(BA_PRIORITY[BA_CORE:])], 1))
    queries.append((DESIGNOPS_PRIORITY[slot % len(DESIGNOPS_PRIORITY)], 1))
    queries += [(q, 1) for q in _batch(SEARCHES, 13, slot)]   # 4 runs a day x 22 = 88 of the ~100 daily requests
    big_pages = True
    done, used = set(), 0
    for q, page in queries:
        if q in done:
            continue
        if used >= budget:
            break
        used += 1
        body = {"keywords": q, "location": "United Kingdom", "page": str(page)}
        if big_pages:
            body["ResultOnPage"] = "50"
        try:
            d = get(f"https://jooble.org/api/{k}", data=body)
        except http.RateLimited:
            raise
        except Exception:
            if not big_pages:
                raise
            big_pages = False   # the larger page size isn't accepted: carry on with Jooble's default
            body.pop("ResultOnPage")
            d = get(f"https://jooble.org/api/{k}", data=body)
        _need(isinstance(d.get("jobs"), list), "jooble: no jobs list")
        for j in d["jobs"]:
            if "$" in (j.get("salary") or "") or str(j.get("id")) in seen:
                continue
            seen.add(str(j.get("id")))
            out.append(_job(source_job_id=str(j["id"]), title=strip_html(j.get("title")), description=strip_html(j.get("snippet")),
                            location=j.get("location", ""), employment_type=j.get("type", ""), pay_text=j.get("salary", ""),
                            updated_at=_iso(j.get("updated"))[0], job_url=j.get("link"), agency_name=j.get("company") or None))
        if len(d["jobs"]) < (50 if big_pages else 20):
            done.add(q)   # last page: skip this query's later pages
    return out


def contractsfinder(src, get=http.get_json):
    """UK public-sector tenders (bids, not jobs). Kept in their own source so the app can show them apart."""
    d = get("https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search?stages=tender&limit=100", timeout=90)
    _need(isinstance(d.get("releases"), list), "contractsfinder: no releases list")
    out = []
    for r in d["releases"]:
        t = r.get("tender") or {}
        if not t.get("title") or not r.get("id"):
            continue
        end = (t.get("tenderPeriod") or {}).get("endDate")
        if end and _iso(end)[0] and _iso(end)[0] < dt.datetime.now(dt.timezone.utc).isoformat():
            continue
        pub, prec = _iso(r.get("date"))
        val = (t.get("value") or {}).get("amount")
        out.append(_job(source_job_id=r["id"], title=t["title"].strip(), location="UK",
                        description="Public-sector tender (a bid for a supplier, not a job). "
                                    + (f"Value: £{val:,.0f}. " if isinstance(val, (int, float)) else "")
                                    + (f"Closes {end[:10]}. " if end else "") + strip_html(t.get("description"))[:3000],
                        employment_type="Tender", published_at=pub, published_precision=prec,
                        job_url="https://www.contractsfinder.service.gov.uk/Notice/" + r["id"].rsplit("-", 1)[0],
                        employer_name=(r.get("buyer") or {}).get("name")))
    return out


def pinpoint(src, get=http.get_json):
    d = get(f"https://{src['board_id']}.pinpointhq.com/postings.json")
    _need(isinstance(d.get("data"), list), "pinpoint: no data list")
    out = []
    for j in d["data"]:
        loc = j.get("location") or {}
        pub, prec = _iso(j.get("published_at") or j.get("created_at"))
        out.append(_job(source_job_id=str(j["id"]), title=(j.get("title") or "").strip(),
                        description=strip_html((j.get("description") or "") + "\n" + (j.get("key_responsibilities") or "")),
                        location=", ".join(x for x in [loc.get("city"), loc.get("province"), loc.get("name")] if x),
                        employment_type=j.get("employment_type_text") or j.get("employment_type") or "",
                        workplace=j.get("workplace_type_text") or j.get("workplace_type") or "",
                        pay_text=(j.get("compensation") or "") if "£" in str(j.get("compensation") or "") else "",
                        published_at=pub, published_precision=prec, job_url=j.get("url"), employer_name=src.get("org_name")))
    return out


# ---------------- open job-board APIs (no key; attribution: we always link to the original advert) ----------------
REMOTE_TERMS = ["business analyst", "project manager", "product owner", "delivery manager", "transformation", "service design", "operations"]


def remotive(src, get=http.get_json):
    out, seen = [], set()
    for q in REMOTE_TERMS[:4]:
        d = get("https://remotive.com/api/remote-jobs?" + urlencode({"search": q, "limit": 100}))
        _need(isinstance(d.get("jobs"), list), "remotive: no jobs list")
        for j in d["jobs"]:
            if j["id"] in seen:
                continue
            seen.add(j["id"])
            pub, prec = _iso(j.get("publication_date"))
            out.append(_job(source_job_id=str(j["id"]), title=j.get("title", "").strip(), description=strip_html(j.get("description")),
                            location="Remote, " + (j.get("candidate_required_location") or "location not stated"),
                            employment_type=j.get("job_type", ""), workplace="Remote", pay_text=j.get("salary") or "",
                            published_at=pub, published_precision=prec, job_url=j.get("url"), employer_name=j.get("company_name")))
    return out


def himalayas(src, get=http.get_json):
    out = []
    for offset in (0, 100, 200):
        d = get(f"https://himalayas.app/jobs/api?limit=100&offset={offset}")
        _need(isinstance(d.get("jobs"), list), "himalayas: no jobs list")
        for j in d["jobs"]:
            locs = j.get("locationRestrictions") or []
            pub, prec = _iso((j.get("pubDate") or 0) * 1000 if isinstance(j.get("pubDate"), (int, float)) else j.get("pubDate"))
            out.append(_job(source_job_id=str(j.get("guid") or j.get("applicationLink")), title=(j.get("title") or "").strip(),
                            description=strip_html(j.get("description") or j.get("excerpt")),
                            location="Remote, " + (", ".join(locs) if locs else "worldwide"), employment_type=j.get("employmentType") or "",
                            workplace="Remote", published_at=pub, published_precision=prec,
                            job_url=j.get("applicationLink") or j.get("guid"), employer_name=j.get("companyName")))
    return out


def remoteok(src, get=http.get_json):
    d = get("https://remoteok.com/api")
    _need(isinstance(d, list), "remoteok: not a list")
    out = []
    for j in d[1:]:  # first item is the API's legal notice
        if not isinstance(j, dict) or not j.get("id"):
            continue
        pub, prec = _iso(j.get("date"))
        out.append(_job(source_job_id=str(j["id"]), title=(j.get("position") or "").strip(), description=strip_html(j.get("description")),
                        location="Remote, " + (j.get("location") or "location not stated"), workplace="Remote",
                        published_at=pub, published_precision=prec, job_url=j.get("url"), apply_url=j.get("apply_url"),
                        employer_name=j.get("company")))
    return out


def jobicy(src, get=http.get_json):
    d = get("https://jobicy.com/api/v2/remote-jobs?count=100&geo=uk")
    _need(isinstance(d.get("jobs"), list), "jobicy: no jobs list")
    out = []
    for j in d["jobs"]:
        pub, prec = _iso(j.get("pubDate"))
        typ = j.get("jobType")
        out.append(_job(source_job_id=str(j["id"]), title=strip_html(j.get("jobTitle")), description=strip_html(j.get("jobDescription")),
                        location="Remote, " + (j.get("jobGeo") or "UK"), employment_type=", ".join(typ) if isinstance(typ, list) else (typ or ""),
                        workplace="Remote", published_at=pub, published_precision=prec, job_url=j.get("url"), employer_name=j.get("companyName")))
    return out


def arbeitnow(src, get=http.get_json):
    out = []
    for page in (1, 2, 3):
        d = get(f"https://www.arbeitnow.com/api/job-board-api?page={page}")
        _need(isinstance(d.get("data"), list), "arbeitnow: no data list")
        for j in d["data"]:
            pub, prec = _iso((j.get("created_at") or 0) * 1000 if isinstance(j.get("created_at"), (int, float)) else j.get("created_at"))
            out.append(_job(source_job_id=j.get("slug"), title=(j.get("title") or "").strip(), description=strip_html(j.get("description")),
                            location=j.get("location") or "", employment_type=", ".join(j.get("job_types") or []),
                            workplace="Remote" if j.get("remote") else "", published_at=pub, published_precision=prec,
                            job_url=j.get("url"), employer_name=j.get("company_name")))
    return out


# ---------------- aggregator APIs with free keys ----------------
ADZUNA_BA = [("business analyst", 6), ("digital business analyst", 1), ("AI business analyst", 1), ("technical business analyst", 1),
             ("business systems analyst", 1), ("senior business analyst", 1), ("design operations", 1),
             ("DesignOps", 1)]   # 14 requests a run


ADZUNA_EU = ["fr", "de", "nl", "es", "it", "be", "at", "pl", "ch"]
ADZUNA_NAMES = {"fr": "France", "de": "Germany", "nl": "Netherlands", "es": "Spain", "it": "Italy", "be": "Belgium",
                "at": "Austria", "pl": "Poland", "ch": "Switzerland"}


def adzuna(src, get=http.get_json, budget=20):
    """Adzuna UK (free developer key). Business analyst titles first, several pages, then a rotating batch of other terms.
    The free plan allows roughly 2,500 requests a month, so 20 a run x 4 runs a day stays inside it."""
    app_id, key = os.environ.get("ADZUNA_APP_ID"), _key("adzuna")
    _need(app_id and key, "adzuna: ADZUNA_APP_ID / ADZUNA_API_KEY not set")
    out, seen, used = [], set(), 0
    slot = _slot(6)
    queries = [(q, p, True, "gb") for q, n in ADZUNA_BA for p in range(1, n + 1)]
    # Design ops across Europe: one country a run, any contract type (few design ops roles are contracts)
    eu = ADZUNA_EU[slot % len(ADZUNA_EU)]
    queries += [("design operations", 1, True, eu), ("DesignOps", 1, True, eu)]
    queries += [(q, 1, False, "gb") for q in _batch(SEARCHES, budget, slot)]
    done = set()
    for q, page, title_only, country in queries:
        if used >= budget:
            break
        if (q, country) in done:
            continue
        used += 1
        params = {"app_id": app_id, "app_key": key, "results_per_page": 50, "max_days_old": 30}
        if country == "gb":
            params["contract_type"] = "contract"
        params["title_only" if title_only else "what_phrase"] = q
        d = get(f"https://api.adzuna.com/v1/api/jobs/{country}/search/{page}?" + urlencode(params))
        _need(isinstance(d.get("results"), list), "adzuna: no results list")
        if len(d["results"]) < 50:
            done.add((q, country))
        for j in d["results"]:
            if j["id"] in seen:
                continue
            seen.add(j["id"])
            lo, hi = j.get("salary_min"), j.get("salary_max")
            pay = f"£{lo:.0f} - £{hi:.0f} per year" if lo and hi and j.get("salary_is_predicted") in ("0", 0) else ""
            pub, prec = _iso(j.get("created"))
            out.append(_job(source_job_id=str(j["id"]), title=strip_html(j.get("title")), description=strip_html(j.get("description")),
                            location=(j.get("location") or {}).get("display_name", "") + (", UK" if country == "gb" else ", " + ADZUNA_NAMES[country]),
                            employment_type=j.get("contract_type") or "", hours=j.get("contract_time") or "", pay_text=pay,
                            published_at=pub, published_precision=prec, job_url=j.get("redirect_url"),
                            agency_name=(j.get("company") or {}).get("display_name")))
    return out


def careerjet(src, get=http.get_json):
    aff = _key("careerjet")
    _need(aff, "careerjet: CAREERJET_API_KEY (affiliate id) not set")
    out, seen = [], set()
    for q in SEARCHES[: src.get("_budget", 12)]:
        d = get("https://public.api.careerjet.net/search?" + urlencode(
            {"keywords": q, "location": "United Kingdom", "locale_code": "en_GB", "contracttype": "c", "pagesize": 50, "affid": aff,
             "user_ip": "1.1.1.1", "user_agent": http.UA, "url": "https://mpuxx.github.io/work-radar./"}))
        _need(d.get("type") in ("JOBS", "LOCATIONS") , "careerjet: unexpected response")
        for j in d.get("jobs") or []:
            if j["url"] in seen:
                continue
            seen.add(j["url"])
            pub, _ = _iso(j.get("date"))
            out.append(_job(source_job_id=D_sha(j["url"]), title=strip_html(j.get("title")), description=strip_html(j.get("description")),
                            location=(j.get("locations") or "") + ", UK", pay_text=j.get("salary") or "", updated_at=pub,
                            job_url=j["url"], agency_name=j.get("company") or None))
    return out


def D_sha(x):
    import hashlib
    return hashlib.sha1(x.encode()).hexdigest()[:16]


def themuse(src, get=http.get_json):
    out = []
    for loc in ("London, United Kingdom", "Manchester, United Kingdom", "Edinburgh, United Kingdom", "Flexible / Remote"):
        for page in (0, 1, 2):
            d = get("https://www.themuse.com/api/public/jobs?" + urlencode({"location": loc, "page": page}))
            _need(isinstance(d.get("results"), list), "themuse: no results list")
            for j in d["results"]:
                pub, prec = _iso(j.get("publication_date"))
                out.append(_job(source_job_id=str(j["id"]), title=(j.get("name") or "").strip(), description=strip_html(j.get("contents")),
                                location="; ".join(l.get("name", "") for l in j.get("locations") or []),
                                workplace="Remote" if loc.startswith("Flexible") else "", published_at=pub, published_precision=prec,
                                job_url=(j.get("refs") or {}).get("landing_page"), employer_name=(j.get("company") or {}).get("name")))
            if page + 1 >= d.get("page_count", 0):
                break
    return out


def workingnomads(src, get=http.get_json):
    d = get("https://www.workingnomads.com/api/exposed_jobs/")
    _need(isinstance(d, list), "workingnomads: not a list")
    out = []
    for j in d:
        pub, prec = _iso(j.get("pub_date"))
        out.append(_job(source_job_id=j.get("url"), title=(j.get("title") or "").strip(), description=strip_html(j.get("description")),
                        location="Remote, " + (j.get("location") or "location not stated"), workplace="Remote",
                        published_at=pub, published_precision=prec, job_url=j.get("url"), employer_name=j.get("company_name")))
    return out


def findatender(src, get=http.get_json):
    """UK Find a Tender (above-threshold public contracts). Bids, not jobs, like Contracts Finder."""
    d = get("https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages?stages=tender&limit=100", timeout=90)
    _need(isinstance(d.get("releases"), list), "findatender: no releases list")
    out = []
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    for r in d["releases"]:
        t = r.get("tender") or {}
        end = (t.get("tenderPeriod") or {}).get("endDate")
        if not t.get("title") or not r.get("id") or (end and (_iso(end)[0] or "9") < now):
            continue
        pub, prec = _iso(r.get("date"))
        val = (t.get("value") or {}).get("amount")
        notice = r["id"].split("-")[0] + "-" + r["id"].split("-")[1] if r["id"].count("-") >= 2 else r["id"]
        out.append(_job(source_job_id=r["id"], title=t["title"].strip(), location="UK",
                        description="Public-sector tender (a bid for a supplier, not a job). "
                                    + (f"Value: £{val:,.0f}. " if isinstance(val, (int, float)) else "")
                                    + (f"Closes {end[:10]}. " if end else "") + strip_html(t.get("description"))[:3000],
                        employment_type="Tender", published_at=pub, published_precision=prec,
                        job_url=f"https://www.find-tender.service.gov.uk/Notice/{notice}", employer_name=(r.get("buyer") or {}).get("name")))
    return out



# ---------------- more public ATS / agency platforms (added 2026-11-29) ----------------
def teamtailor(src, get=None):
    """Teamtailor career-site RSS (public, no key; documented by Teamtailor). board_id = company subdomain or full career-site host."""
    host = src["board_id"] if "." in src["board_id"] else f"{src['board_id']}.teamtailor.com"
    out, offset = [], 0
    while True:
        text, _ = http.get_text(f"https://{host}/jobs.rss?per_page=100&offset={offset}", accept="application/rss+xml, application/xml")
        root = ET.fromstring(text)
        _need(root.tag == "rss", "teamtailor: not an RSS feed")
        items = root.findall(".//item")
        for it in items:
            loc, remote, dept = [], "", ""
            for el in it.iter():
                tag = el.tag.split("}")[-1]
                if tag in ("city", "country") and (el.text or "").strip():
                    loc.append(el.text.strip())
                elif tag == "remoteStatus":
                    remote = (el.text or "").strip()
            pub, prec = _iso(it.findtext("pubDate"))
            link = it.findtext("link")
            out.append(_job(source_job_id=it.findtext("guid") or link, title=strip_html(it.findtext("title") or ""),
                            description=strip_html(it.findtext("description") or ""), location=", ".join(dict.fromkeys(loc)),
                            workplace="Remote" if remote in ("fully", "remote") else "Hybrid" if remote == "hybrid" else "",
                            published_at=pub, published_precision=prec, job_url=link,
                            agency_name=src.get("org_name") if src.get("org_kind") == "agency" else None,
                            employer_name=src.get("org_name") if src.get("org_kind") != "agency" else None))
        if len(items) < 100 or offset >= 900:
            return out
        offset += 100


def gem(src, get=http.get_json):
    """Gem public Job Board API (documented, no key): api.gem.com/job_board/v0/{board}/job_posts/."""
    d = get(f"https://api.gem.com/job_board/v0/{quote(src['board_id'])}/job_posts/")
    d = d.get("job_posts", d.get("jobs")) if isinstance(d, dict) else d
    _need(isinstance(d, list), "gem: no job list")
    out = []
    for j in d:
        loc = j.get("location") or {}
        locs = [loc.get("name")] if isinstance(loc, dict) else [str(loc)] if loc else []
        locs += [x.get("name") for x in (j.get("offices") or []) if isinstance(x, dict) and x.get("name")]
        pub, prec = _iso(j.get("first_published_at") or j.get("published_at") or j.get("created_at"))
        upd, _ = _iso(j.get("updated_at"))
        out.append(_job(source_job_id=str(j.get("id")), title=(j.get("title") or "").strip(),
                        description=strip_html(j.get("content") or j.get("content_plain") or j.get("description") or ""),
                        location=", ".join(dict.fromkeys(x for x in locs if x)), employment_type=j.get("employment_type") or "",
                        workplace={"remote": "Remote", "hybrid": "Hybrid"}.get(str(j.get("location_type", "")).lower(), ""),
                        published_at=pub, published_precision=prec, updated_at=upd,
                        job_url=j.get("absolute_url") or j.get("url"), employer_name=src.get("org_name")))
    return out


BULLHORN_FIELDS = ("id,title,address(city,state,countryName),employmentType,dateLastPublished,publicDescription,"
                   "salary,salaryUnit,isOpen,isPublic,isDeleted")


def bullhorn(src, get=http.get_json):
    """Bullhorn Open Source Career Portal public REST search, as agencies' own career portals call it (public jobs only).
    board_id = '<swimlane>:<corpToken>|<career portal URL>'."""
    key, _, portal = src["board_id"].partition("|")
    lane, _, token = key.partition(":")
    _need(lane.isdigit() and re.fullmatch(r"[A-Za-z0-9]+", token or ""), "bullhorn: bad board id")
    base = f"https://public-rest{lane}.bullhornstaffing.com/rest-services/{token}/search/JobOrder"
    out, start = [], 0
    while True:
        q = urlencode({"query": "(isOpen:1) AND (isDeleted:0)", "fields": BULLHORN_FIELDS, "count": 200, "start": start,
                       "sort": "-dateLastPublished"})
        d = get(f"{base}?{q}")
        _need(isinstance(d.get("data"), list), "bullhorn: no data list")
        for j in d["data"]:
            if j.get("isPublic") in (0, False):
                continue
            a = j.get("address") or {}
            pub, prec = _iso(j.get("dateLastPublished"))
            pay = ""
            if j.get("salary"):
                pay = f"£{j['salary']:,.0f} {(j.get('salaryUnit') or '').strip()}".strip() if isinstance(j["salary"], (int, float)) else str(j["salary"])
            link = (portal.rstrip("/") + f"/#/jobs/{j['id']}") if portal else f"{base}/{j['id']}"
            out.append(_job(source_job_id=str(j["id"]), title=(j.get("title") or "").strip(), description=strip_html(j.get("publicDescription") or ""),
                            location=", ".join(x for x in [a.get("city"), a.get("state"), a.get("countryName")] if x),
                            employment_type=j.get("employmentType") or "", pay_text=pay, published_at=pub, published_precision=prec,
                            job_url=link, agency_name=src.get("org_name") if src.get("org_kind") == "agency" else None,
                            employer_name=src.get("org_name") if src.get("org_kind") != "agency" else None))
        start += len(d["data"])
        if not d["data"] or start >= min(d.get("total", 0), 2000):
            return out


JOB_URL_RX = re.compile(r"/(?:jobs?|vacanc(?:y|ies)|roles?|opportunit(?:y|ies)|contract-jobs?|positions?)/[^?#]*[A-Za-z0-9]{3,}", re.I)
SITEMAP_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _sitemap_urls(url, depth=0):
    """(loc, lastmod) pairs from a sitemap or sitemap index; job-like child sitemaps only."""
    text, _ = http.get_text(url, accept="application/xml, text/xml")
    root = ET.fromstring(text.lstrip("\ufeff").strip())
    tag = root.tag.replace(SITEMAP_NS, "")
    _need(tag in ("urlset", "sitemapindex"), "sitemap: not a sitemap")
    if tag == "sitemapindex":
        kids = [(e.findtext(f"{SITEMAP_NS}loc") or "").strip() for e in root.findall(f"{SITEMAP_NS}sitemap")]
        jobish = [k for k in kids if re.search(r"job|vacanc|role|position", k, re.I)] or kids[:6]
        out = []
        for k in jobish[:6]:
            if depth < 2:
                out += _sitemap_urls(k, depth + 1)
        return out
    return [((e.findtext(f"{SITEMAP_NS}loc") or "").strip(), (e.findtext(f"{SITEMAP_NS}lastmod") or "").strip())
            for e in root.findall(f"{SITEMAP_NS}url")]


def sitemap(src, get=None, detail_cache=None):
    """Agency job pages listed in the site's own XML sitemap, read through the schema.org JobPosting each page publishes for job
    search engines. robots.txt is checked for every page. New pages are read a few per run (cached), so a site is never crawled hard.
    board_id = sitemap URL."""
    from .discovery import robots_ok
    cache = detail_cache if detail_cache is not None else {}
    left = src.get("_details", 40)
    locs = [(u, m) for u, m in _sitemap_urls(src["board_id"]) if u.startswith("http") and JOB_URL_RX.search(urlparse_path(u))]
    _need(locs is not None, "sitemap: parse failure")
    locs.sort(key=lambda x: x[1], reverse=True)
    now = dt.datetime.now(dt.timezone.utc).isoformat()
    out = []
    from .extract import family_of
    keep = set()
    for u, mod in locs[:1500]:
        slug = re.sub(r"[-_/]+", " ", urlparse_path(u).rsplit("/", 2)[-2 if urlparse_path(u).endswith("/") else -1])
        slug = re.sub(r"\b(?:job|jobs|vacancy|\d+)\b", " ", slug, flags=re.I).strip()
        if re.search(r"[a-z]{3}", slug, re.I) and not family_of(slug):
            continue  # the page address names the role, and it is not one Work Radar covers: never fetched
        key = f"sm:{u}"
        keep.add(key)
        hit = cache.get(key)
        if (hit is None or (mod and hit.get("m") != mod)) and left > 0 and robots_ok(u):
            left -= 1
            try:
                page, _ = http.get_text(u, timeout=20, retries=0)
                p = next(iter(_jsonld_postings(page)), None)
                if p and isinstance(p.get("description"), str):
                    p["description"] = p["description"][:8000]
                hit = {"m": mod, "p": {k: p.get(k) for k in ("title", "description", "datePosted", "validThrough", "employmentType",
                                                            "jobLocation", "jobLocationType", "baseSalary", "hiringOrganization", "identifier")}
                       if p else None}
            except Exception:
                hit = {"m": mod, "p": None}
            cache[key] = hit
        if not hit or not hit.get("p") or not hit["p"].get("title"):
            continue
        vt = _iso(hit["p"].get("validThrough"))[0]
        if vt and vt < now:
            continue
        try:
            out.append(_posting_job(hit["p"], src, url=u, sid=u))
        except InvalidFeed:
            continue
    host = re.sub(r"^(https?://[^/]+).*", r"\1", src["board_id"])
    for k in [k for k in cache if k.startswith(f"sm:{host}") and k not in keep]:
        del cache[k]  # page left the sitemap: forget it, so the cache never grows without limit
    return out


def urlparse_path(u):
    from urllib.parse import urlparse
    return urlparse(u).path



def nhsjobs(src, get=None):
    """NHS Jobs public search XML (the NHSBSA 'Self-Serve Job Adverts' feed, no key). Searched with a rotating batch of title terms.
    Mostly permanent and fixed-term NHS roles; each advert links back to NHS Jobs."""
    terms = SEARCHES if os.environ.get("WORKRADAR_FULL_SWEEP") == "1" else _batch(SEARCHES, src.get("_batch", 20), _slot(2))
    out, seen = [], set()
    for term in terms:
        text, _ = http.get_text("https://www.jobs.nhs.uk/api/v1/search_xml?" + urlencode({"keyword": term}), accept="application/xml")
        root = ET.fromstring(text)
        _need(root.tag == "nhsJobs", "nhsjobs: unexpected XML root")
        for v in root.findall("vacancyDetails"):
            f = lambda k: (v.findtext(k) or "").strip()
            if not f("id") or f("id") in seen:
                continue
            seen.add(f("id"))
            pub, prec = _iso(f("postDate") or None)
            close = f("closeDate")
            out.append(_job(source_job_id=f("id"), title=f("title"),
                            description=(f"Closes {close}. " if close else "") + strip_html(f("description")),
                            location=", ".join(x.text.strip() for x in v.findall("locations/location") if x.text) or "UK",
                            employment_type=f("type"), pay_text=f("salary"), published_at=pub, published_precision=prec,
                            job_url=f("url") or f"https://www.jobs.nhs.uk/candidate/jobadvert/{f('reference')}", employer_name=f("employer") or None))
    return out


CONNECTORS = {"contractsfinder": contractsfinder, "greenhouse": greenhouse, "lever": lever, "ashby": ashby, "smartrecruiters": smartrecruiters, "workable": workable,
              "recruitee": recruitee, "personio": personio, "pinpoint": pinpoint,
              "remotive": remotive, "himalayas": himalayas, "remoteok": remoteok, "jobicy": jobicy, "arbeitnow": arbeitnow,
              "adzuna": adzuna, "careerjet": careerjet, "themuse": themuse, "workingnomads": workingnomads, "findatender": findatender, "jsonld": jsonld, "rss": rss, "teamtailor": teamtailor, "gem": gem, "bullhorn": bullhorn, "sitemap": sitemap, "nhsjobs": nhsjobs, "xmlfeed": xmlfeed, "reed": reed, "jooble": jooble}

API_HOST = {"greenhouse": "boards-api.greenhouse.io", "lever": "api.lever.co", "ashby": "api.ashbyhq.com",
            "smartrecruiters": "api.smartrecruiters.com", "workable": "apply.workable.com", "reed": "www.reed.co.uk", "jooble": "jooble.org",
            "contractsfinder": "www.contractsfinder.service.gov.uk", "remotive": "remotive.com", "himalayas": "himalayas.app",
            "remoteok": "remoteok.com", "jobicy": "jobicy.com", "arbeitnow": "www.arbeitnow.com", "adzuna": "api.adzuna.com",
            "careerjet": "public.api.careerjet.net", "themuse": "www.themuse.com", "workingnomads": "www.workingnomads.com",
            "findatender": "www.find-tender.service.gov.uk", "gem": "api.gem.com", "nhsjobs": "www.jobs.nhs.uk"}

# Documented limits and conditions, recorded in the registry.
ACCESS = {
    "greenhouse": "Public Job Board API, no key (docs.greenhouse.io/job-board.html)",
    "lever": "Public Postings API, no key (github.com/lever/postings-api)",
    "ashby": "Public Job Posting API, no key (developers.ashbyhq.com)",
    "smartrecruiters": "Public Posting API, no key (developers.smartrecruiters.com)",
    "workable": "Public careers widget API, no key; rate limits often (429) so checked hourly",
    "recruitee": "Public Careers Site API, no key (docs.recruitee.com)",
    "personio": "Public XML job feed, no key",
    "jsonld": "Public schema.org JobPosting on careers pages; robots.txt checked",
    "rss": "Published RSS job feed",
    "xmlfeed": "Published job XML feed that the agency syndicates to job boards",
    "reed": "Reed Jobseeker API, free key, basic auth (reed.co.uk/developers)",
    "jooble": "Jooble REST API, free key, 100 requests/day",
    "pinpoint": "Public Pinpoint postings JSON, no key",
    "remotive": "Remotive public API, no key; terms ask for a link back to the advert (we always link to it)",
    "himalayas": "Himalayas public jobs API, no key; link back required",
    "remoteok": "Remote OK public API, no key; terms require a link back and attribution",
    "jobicy": "Jobicy public API, no key, UK filter; link back required",
    "arbeitnow": "Arbeitnow public job board API, no key",
    "adzuna": "Adzuna API, free key (developer.adzuna.com), contract filter",
    "careerjet": "Careerjet Partner API, affiliate id",
    "themuse": "The Muse public jobs API, no key (500 requests/hour without one)",
    "workingnomads": "Working Nomads public jobs API, no key; link back to the advert",
    "findatender": "UK Find a Tender OCDS API, open data, no key",
    "teamtailor": "Teamtailor public career-site RSS feed, no key",
    "gem": "Gem public Job Board API, no key (help.gem.com job board API)",
    "bullhorn": "Bullhorn career-portal public search (jobs the agency publishes to its own portal), no key",
    "sitemap": "Agency's own XML sitemap + schema.org JobPosting on each job page; robots.txt checked per page; few new pages per run",
    "nhsjobs": "NHS Jobs public search XML feed (NHSBSA Self-Serve Job Adverts API), no key; links back to NHS Jobs",
    "contractsfinder": "UK Government Contracts Finder OCDS API, open data, no key (Open Government Licence)",
}
INTERVAL = {"workable": 60, "reed": 120, "jooble": 360, "jsonld": 60, "rss": 30, "xmlfeed": 60, "contractsfinder": 60, "remotive": 60, "himalayas": 60,
            "remoteok": 60, "jobicy": 60, "arbeitnow": 120, "adzuna": 360, "careerjet": 120, "pinpoint": 30, "themuse": 120, "workingnomads": 60, "findatender": 120,
            "teamtailor": 30, "gem": 30, "bullhorn": 30, "sitemap": 60, "nhsjobs": 120}
DAILY_CAP = {"nhsjobs": 300, "jooble": 95, "reed": 3000, "adzuna": 90, "careerjet": 300, "remoteok": 48}

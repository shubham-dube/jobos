"""Site families: which hiring platform a URL belongs to, and its canonical form (spec 0003 modules 01/04).

Pure functions, no network: used by link intake, the resolver and site playbooks.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# (family, host/path regex). First match wins; checked against "host/path?query#fragment" in lower case.
FAMILIES: list[tuple[str, re.Pattern[str]]] = [
    ("linkedin", re.compile(r"(^|\.)linkedin\.com/(jobs|comm/jobs)/")),
    ("naukri", re.compile(r"(^|\.)naukri\.com/")),
    ("indeed", re.compile(r"(^|\.)indeed\.(com|co\.in)/")),
    ("google_forms", re.compile(r"^docs\.google\.com/forms/|^forms\.gle/")),
    ("greenhouse", re.compile(r"(^|\.)greenhouse\.io/")),
    ("lever", re.compile(r"^jobs\.(eu\.)?lever\.co/")),
    ("ashby", re.compile(r"^jobs\.ashbyhq\.com/")),
    ("workable", re.compile(r"^apply\.workable\.com/")),
    ("smartrecruiters", re.compile(r"(^|\.)smartrecruiters\.com/")),
    ("workday", re.compile(r"\.myworkday(jobs|site)\.com/")),
    ("oracle_hcm", re.compile(r"\.oraclecloud\.com/hcmui/candidateexperience")),
    ("eightfold", re.compile(r"\.eightfold\.ai/|^apply\.careers\.microsoft\.com/")),
    ("successfactors", re.compile(r"\.successfactors\.(com|eu)/|^career\d*\.successfactors|jobs\.sap\.com/")),
    ("icims", re.compile(r"\.icims\.com/")),
    ("taleo", re.compile(r"\.taleo\.net/")),
    ("jobvite", re.compile(r"(^|\.)jobvite\.com/")),
    ("avature", re.compile(r"\.avature\.net/")),
    ("breezy", re.compile(r"\.breezy\.hr/")),
    ("zoho_recruit", re.compile(r"\.zohorecruit\.(com|in|eu)/")),
    ("ripplehire", re.compile(r"\.ripplehire\.com/")),
    ("turbohire", re.compile(r"\.turbohire\.co/")),
    ("google_careers", re.compile(r"^(www\.)?google\.com/about/careers/")),
    ("apple_jobs", re.compile(r"^jobs\.apple\.com/")),
    ("phenom", re.compile(r"^careers\.[\w-]+\.com/(global|[a-z]{2})/[a-z]{2}/job/")),
]

# Families whose job pages live on an aggregator (apply may be native or redirect to the employer).
AGGREGATORS = {"linkedin", "naukri", "indeed"}
# Families with a public JSON API for a single posting (no browser needed to read the job).
API_FAMILIES = {"greenhouse", "lever", "ashby", "workable", "smartrecruiters", "workday"}

_TRACKING = re.compile(r"^(utm_\w+|gclid|fbclid|mc_[ce]id|trk|trkinfo|trackingid|refid|ref|referer|referrer|"
                       r"src|source|lipi|midtoken|midsig|eid|originalsubdomain|currentjobid|hl|"
                       r"_ga|gh_src|lever-origin|lever-source(\[\])?)$", re.I)
_KEEP_FRAGMENT = re.compile(r"job|detail|position|opening", re.I)


def _key(url: str) -> str:
    p = urlsplit(url.strip())
    rest = p.path + (f"?{p.query}" if p.query else "") + (f"#{p.fragment}" if p.fragment else "")
    return (p.hostname or "").lower() + rest.lower()


def site_family(url: str) -> str:
    key = _key(url)
    return next((fam for fam, pat in FAMILIES if pat.search(key)), "unknown")


def linkedin_job_id(url: str) -> str | None:
    p = urlsplit(url)
    m = re.search(r"/jobs/view/(?:[\w-]*?-)?(\d{6,})", p.path)
    if m:
        return m.group(1)
    q = dict(parse_qsl(p.query))
    return q.get("currentJobId") if (q.get("currentJobId") or "").isdigit() else None


def canonical_url(url: str) -> str:
    """Stable form of a job URL for de-duplication: https, lower-case host, no tracking parameters, no trailing
    slash, and no fragment unless the site keeps the job in it (hash-routed apps such as RippleHire)."""
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url
    p = urlsplit(url)
    host = (p.hostname or "").lower()
    if site_family(url) == "linkedin":
        jid = linkedin_job_id(url)
        if jid:
            return f"https://www.linkedin.com/jobs/view/{jid}"
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not _TRACKING.match(k)]
    # RippleHire puts the job in the fragment; its `token` query identifies the company site, keep it
    path = re.sub(r"/+$", "", p.path) or "/"
    fragment = p.fragment if _KEEP_FRAGMENT.search(p.fragment or "") else ""
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    return urlunsplit(("https", host + port, path, urlencode(query), fragment))


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()

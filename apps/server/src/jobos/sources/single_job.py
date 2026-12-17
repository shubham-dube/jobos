"""Read ONE job from a link without a browser (spec 0003 module 02, ladder steps 1-2).

1. Platforms with a public JSON API: Greenhouse, Lever, Ashby (board list filtered to the one job, so the stored job
   is identical to what a board crawl stores), Workable, SmartRecruiters, Workday (single-job endpoints).
2. Any other page: schema.org ``JobPosting`` JSON-LD embedded in the HTML.
Nothing here adds the company's board to the crawl list or touches other jobs.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import httpx

from .ats import SOURCES, SourceError, _get_json, default_client
from .base import NormalizedJob, derive_location_fields, html_to_text, parse_dt
from .sites import canonical_url, host_of, site_family


def fetch_one(url: str, client: httpx.Client | None = None) -> NormalizedJob | None:
    """The job behind a known-platform URL, or None when the URL isn't one we can read by API.
    Raises SourceError(not_found=True) when the platform says the job no longer exists."""
    client = client or default_client()
    family = site_family(url)
    p = urlsplit(url)
    parts = [x for x in p.path.split("/") if x]
    q = dict(parse_qsl(p.query))
    if family == "greenhouse":
        token, jid = q.get("for"), q.get("token")
        if not (token and jid) and "jobs" in parts:
            i = parts.index("jobs")
            token, jid = (parts[i - 1] if i > 0 else None), (parts[i + 1] if i + 1 < len(parts) else None)
        return _from_board("greenhouse", token, jid, client) if token and jid else None
    if family == "lever" and len(parts) >= 2:
        return _from_board("lever", parts[0], parts[1], client)
    if family == "ashby" and len(parts) >= 2:
        return _from_board("ashby", parts[0], parts[1], client)
    if family == "workable" and "j" in parts:
        i = parts.index("j")
        if i > 0 and i + 1 < len(parts):
            return _workable(parts[0], parts[i + 1], client)
    if family == "smartrecruiters" and len(parts) >= 2:
        m = re.match(r"(\d{6,})", parts[1])
        return _smartrecruiters(parts[0], m.group(1), client) if m else None
    if family == "workday":
        return _workday(url, client)
    return None


def _from_board(ats: str, token: str, jid: str, client: httpx.Client) -> NormalizedJob:
    jobs = SOURCES[ats](client).fetch(token, token)  # type: ignore[call-arg]
    for j in jobs:
        if j.source_job_id.split(":")[-1] == jid:
            return j
    raise SourceError(f"{ats}: job {jid} is not on the {token} board any more", not_found=True)


def _workable(account: str, shortcode: str, client: httpx.Client) -> NormalizedJob:
    d = _get_json(client, f"https://apply.workable.com/api/v2/accounts/{account}/jobs/{shortcode}")
    try:
        name = _get_json(client, f"https://apply.workable.com/api/v1/widget/accounts/{account}").get("name")
    except (SourceError, httpx.HTTPError):
        name = None
    loc = d.get("location") or {}
    text = ", ".join(x for x in [loc.get("city"), loc.get("region"), loc.get("country")] if x)
    countries, remote = derive_location_fields([text] if text else [], remote_flag=bool(d.get("remote")))
    if loc.get("countryCode"):
        countries = sorted({*countries, loc["countryCode"]})
    desc = "\n\n".join(html_to_text(x) for x in (d.get("description"), d.get("requirements"), d.get("benefits")) if x)
    base = f"https://apply.workable.com/{account}/j/{shortcode}"
    return NormalizedJob(source="workable", source_job_id=f"{account}:{shortcode}", company_name=name or account,
                         board_token=account, url=f"{base}/", apply_url=f"{base}/apply/", ats="workable",
                         title=(d.get("title") or "").strip(), department=d.get("department", "") or "",
                         locations=[text] if text else [], countries=countries, remote_type=remote,
                         employment_type=d.get("type", "") or "", description_text=desc,
                         posted_at=parse_dt(d.get("published")), raw={"shortcode": shortcode})


def _smartrecruiters(company: str, jid: str, client: httpx.Client) -> NormalizedJob:
    d = _get_json(client, f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{jid}")
    loc = d.get("location") or {}
    text = ", ".join(x for x in [loc.get("city"), loc.get("region"), (loc.get("country") or "").upper()] if x)
    countries, remote = derive_location_fields([text] if text else [], remote_flag=loc.get("remote"))
    if loc.get("country"):
        countries = sorted({*countries, loc["country"].upper()})
    sections = (d.get("jobAd") or {}).get("sections") or {}
    desc = "\n\n".join(f"{s.get('title', '')}\n{html_to_text(s.get('text', ''))}" for s in sections.values()
                       if isinstance(s, dict))
    url = d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{company}/{jid}"
    return NormalizedJob(source="smartrecruiters", source_job_id=f"{company}:{jid}",
                         company_name=(d.get("company") or {}).get("name") or company, board_token=company,
                         url=url, apply_url=d.get("applyUrl") or url, ats="smartrecruiters",
                         title=(d.get("name") or "").strip(), locations=[text] if text else [], countries=countries,
                         remote_type=remote, description_text=desc, posted_at=parse_dt(d.get("releasedDate")),
                         raw={"id": jid})


_WORKDAY = re.compile(r"^https?://(?P<tenant>[\w-]+)\.(?P<wd>wd\d+)\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?"
                      r"(?P<site>[\w-]+)(?P<path>/job/[^?#]+)")


def _workday(url: str, client: httpx.Client) -> NormalizedJob | None:
    m = _WORKDAY.match(url)
    if not m:
        return None
    tenant, site, path = m["tenant"], m["site"], m["path"].rstrip("/")
    host = f"{tenant}.{m['wd']}.myworkdayjobs.com"
    d = _get_json(client, f"https://{host}/wday/cxs/{tenant}/{site}{path}")
    info = d.get("jobPostingInfo") or {}
    if not info:
        raise SourceError(f"workday: no posting at {url}", not_found=True)
    loc = info.get("location") or ""
    locations = [loc] + [x for x in info.get("additionalLocations") or [] if x]
    countries, remote = derive_location_fields([x for x in locations if x])
    country = (info.get("country") or {}).get("descriptor")
    if country:
        from jobos.matching.geo import countries_for

        countries = sorted({*countries, *countries_for(country)})
    if info.get("remoteType") and "remote" in str(info["remoteType"]).lower():
        remote = "remote"
    req = info.get("jobReqId") or path.rsplit("_", 1)[-1]
    company = ((d.get("hiringOrganization") or {}).get("name") or tenant).strip()
    return NormalizedJob(
        source="workday", source_job_id=f"{tenant}:{req}", company_name=company,
        board_token=f"{host}|{tenant}|{site}", url=f"https://{host}/{site}{path}",
        apply_url=f"https://{host}/{site}{path}/apply/autofillWithResume", ats="workday",
        title=(info.get("title") or "").strip(), locations=[x for x in locations if x], countries=countries,
        remote_type=remote, employment_type=str(info.get("timeType") or ""),
        description_text=html_to_text(info.get("jobDescription", "")),
        posted_at=parse_dt(f"{info['startDate']}T00:00:00+00:00") if info.get("startDate") else None,
        raw={"path": path, "closed": not info.get("canApply", True)})


# ------------------------------------------------------------------------------------ JSON-LD --

_LD = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)


def _walk(node: Any):
    if isinstance(node, list):
        for x in node:
            yield from _walk(x)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                yield from _walk(node[key])


def json_ld_postings(html: str) -> list[dict[str, Any]]:
    return postings_from_blocks(_LD.findall(html or ""))


def postings_from_blocks(blocks: list[str]) -> list[dict[str, Any]]:
    """JobPosting objects in raw JSON-LD script contents."""
    out: list[dict[str, Any]] = []
    for block in blocks:
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for node in _walk(data):
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if "JobPosting" in types:
                out.append(node)
    return out


def _text(v: Any) -> str:
    if isinstance(v, dict):
        return str(v.get("name") or v.get("@value") or "")
    if isinstance(v, list):
        return ", ".join(_text(x) for x in v if x)
    return str(v or "")


def job_from_json_ld(node: dict[str, Any], url: str, family: str = "") -> NormalizedJob | None:
    title = html_to_text(_text(node.get("title"))).strip()
    company = _text(node.get("hiringOrganization")).strip()
    if not title:
        return None
    locations: list[str] = []
    raw_locs = node.get("jobLocation") or []
    for loc in raw_locs if isinstance(raw_locs, list) else [raw_locs]:
        addr = (loc or {}).get("address") or {} if isinstance(loc, dict) else loc
        if isinstance(addr, str):
            locations.append(addr)
            continue
        parts = [_text(addr.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry")]
        text = ", ".join(x for x in parts if x)
        if text:
            locations.append(text)
    remote_flag = "TELECOMMUTE" in str(node.get("jobLocationType", "")).upper()
    countries, remote = derive_location_fields(locations, remote_flag=remote_flag)
    valid = parse_dt(node.get("validThrough"))
    if valid and valid.tzinfo is None:
        valid = valid.replace(tzinfo=UTC)
    canon = canonical_url(url)
    family = family or site_family(url)
    return NormalizedJob(
        source="link", source_job_id=canon[:200], company_name=company or host_of(url), board_token="",
        url=url, apply_url=url, ats=family, title=title[:300], locations=locations, countries=countries,
        remote_type=remote, employment_type=_text(node.get("employmentType"))[:30],
        description_text=html_to_text(_text(node.get("description"))), posted_at=parse_dt(node.get("datePosted")),
        raw={"json_ld": True, "closed": bool(valid and valid < datetime.now(UTC))})


def fetch_html(url: str, client: httpx.Client | None = None) -> tuple[str, str, int]:
    """(final_url, html, status). Plain GET, no cookies: only for public pages."""
    client = client or default_client()
    r = client.get(url, headers={"Accept": "text/html,application/xhtml+xml"})
    return str(r.url), r.text if "html" in r.headers.get("content-type", "html") else "", r.status_code

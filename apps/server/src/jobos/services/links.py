"""Link intake (spec 0003 module 01): pasted text → job links → a batch of tracked link items.

Parsing is pure (no network). Pasted text is untrusted data: it is only scanned for URLs, never executed or sent
to an LLM, and it is not stored (only its hash).
"""

from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobos.db.models import Application, Job, LinkBatch, LinkItem
from jobos.sources.sites import canonical_url, site_family

_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'`|]+", re.I)
_TRAILING = ".,;:!?*_~"
_HEADING_CHARS = "#*-–—=:|>•·\t "
MAX_LINKS = 500


@dataclass
class ParsedLink:
    raw_url: str
    canonical_url: str
    link_type: str
    tags: list[str] = field(default_factory=list)


@dataclass
class ParseResult:
    links: list[ParsedLink]
    duplicates_in_text: int = 0


def _clean(url: str) -> str:
    url = url.rstrip(_TRAILING)
    # drop an unmatched closing bracket from markdown "(https://…)" / "[text](url)"
    for open_c, close_c in (("(", ")"), ("[", "]"), ("{", "}")):
        while url.endswith(close_c) and url.count(close_c) > url.count(open_c):
            url = url[:-1].rstrip(_TRAILING)
    if url.lower().startswith("www."):
        url = "https://" + url
    return url


def _heading(line: str) -> str:
    """A short non-URL line ("Internships", "## Full-time / New Grad:") is a tag for the links below it."""
    text = line.strip().strip(_HEADING_CHARS).strip()
    text = re.sub(r"^\d+[.)]\s*", "", text)
    if not text or len(text) > 60 or not re.search(r"[A-Za-z]", text):
        return ""
    return text


def parse_links(text: str) -> ParseResult:
    seen: set[str] = set()
    out: list[ParsedLink] = []
    dups = 0
    tag = ""
    for line in text.splitlines():
        urls = [_clean(u) for u in _URL.findall(line)]
        if not urls:
            tag = _heading(line) or tag
            continue
        for raw in urls:
            canon = canonical_url(raw)
            if canon in seen:
                dups += 1
                continue
            seen.add(canon)
            out.append(ParsedLink(raw_url=raw, canonical_url=canon, link_type=site_family(raw),
                                  tags=[tag] if tag else []))
            if len(out) >= MAX_LINKS:
                return ParseResult(links=out, duplicates_in_text=dups)
    return ParseResult(links=out, duplicates_in_text=dups)


# ------------------------------------------------------------------------------------- batches --

ACTIVE_ITEM_STATES = ("new", "resolving", "resolved", "applying")


def find_existing(s: Session, candidate_id: uuid.UUID, canon: str) -> LinkItem | Job | None:
    """An earlier link item (not failed/skipped) or a known job for the same URL."""
    item = s.scalar(select(LinkItem).where(
        LinkItem.candidate_id == candidate_id, LinkItem.canonical_url == canon,
        LinkItem.state.not_in(["failed", "skipped", "duplicate"])).order_by(LinkItem.created_at).limit(1))
    if item is not None:
        return item
    job = s.scalar(select(Job).where((Job.url == canon) | (Job.apply_url == canon)).limit(1))
    if job is not None and s.scalar(select(Application.id).where(Application.candidate_id == candidate_id,
                                                                 Application.job_id == job.id)):
        return job
    return None


def create_batch(s: Session, candidate_id: uuid.UUID, text: str, options: dict[str, Any]) -> tuple[LinkBatch, ParseResult]:
    parsed = parse_links(text)
    batch = LinkBatch(candidate_id=candidate_id, options=options,
                      raw_text_hash=hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest())
    s.add(batch)
    s.flush()
    force = bool(options.get("force"))
    for i, p in enumerate(parsed.links):
        item = LinkItem(batch_id=batch.id, candidate_id=candidate_id, position=i, raw_url=p.raw_url,
                        canonical_url=p.canonical_url, link_type=p.link_type, tags=p.tags)
        prev = None if force else find_existing(s, candidate_id, p.canonical_url)
        if isinstance(prev, LinkItem):
            item.state, item.duplicate_of = "duplicate", prev.id
            item.job_id, item.application_id = prev.job_id, prev.application_id
            item.reason = "already pasted earlier"
        elif isinstance(prev, Job):
            item.state, item.job_id = "duplicate", prev.id
            item.reason = "you already applied (or started applying) to this job"
        s.add(item)
    s.flush()
    return batch, parsed


def mark(item: LinkItem, state: str, reason: str = "") -> None:
    item.state = state
    item.reason = reason[:2000]
    item.updated_at = datetime.now(UTC)


def resolves_today(s: Session, candidate_id: uuid.UUID, link_type: str) -> int:
    """How many links of this type were resolved in a browser in the last 24 hours (LinkedIn daily cap)."""
    since = datetime.now(UTC) - timedelta(hours=24)
    rows = s.scalars(select(LinkItem.resolved).where(
        LinkItem.candidate_id == candidate_id, LinkItem.link_type == link_type, LinkItem.resolved_at >= since))
    return sum(1 for r in rows if (r or {}).get("via") == "browser")


def _app_state(app: Application) -> str:
    # a finished dry run is stored as "skipped"; show how far it got instead
    return app.outcome if app.outcome in ("dry_run_complete", "dry_run_needs_account") else app.state


def item_view(item: LinkItem, job: Job | None, app: Application | None) -> dict[str, Any]:
    return {
        "id": str(item.id), "position": item.position, "url": item.raw_url, "link_type": item.link_type,
        "tags": item.tags, "state": _app_state(app) if (app and item.state == "applying") else item.state,
        "item_state": item.state, "reason": item.reason or (app.error if app else ""),
        "apply_url": item.apply_url, "apply_family": item.apply_family,
        "job": {"id": str(job.id), "title": job.title, "company": job.company_name,
                "locations": job.locations} if job else None,
        "application": {"id": str(app.id), "state": app.state, "dry_run": app.dry_run,
                        "outcome": app.outcome, "cost_usd": app.cost_usd} if app else None,
        "duplicate_of": str(item.duplicate_of) if item.duplicate_of else None,
        "resolved": {k: v for k, v in (item.resolved or {}).items() if k in ("via", "signals", "note")},
    }


# ---------------------------------------------------------------- health (spec 0003 module 08) ----

REACHED = {"ready_for_review", "submitting", "submitted", "acknowledged", "uncertain", "interviewing", "offer", "rejected"}


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def link_health(s: Session, candidate_id: uuid.UUID, days: int = 30) -> list[dict[str, Any]]:
    """Per site family: how far pasted links got. "Unattended" = reached review (or a dry run's end) with no human
    step other than the final review. Computed from link items, applications, events and interventions."""
    from jobos.db.models import ApplicationEvent, Intervention

    since = datetime.now(UTC) - timedelta(days=days)
    items = s.scalars(select(LinkItem).where(LinkItem.candidate_id == candidate_id, LinkItem.created_at >= since,
                                             LinkItem.state != "duplicate")).all()
    app_ids = [i.application_id for i in items if i.application_id]
    apps = {a.id: a for a in s.scalars(select(Application).where(Application.id.in_(app_ids)))} if app_ids else {}
    reached: set[uuid.UUID] = set()
    human: dict[uuid.UUID, int] = {}
    if app_ids:
        reached = set(s.scalars(select(ApplicationEvent.application_id).where(
            ApplicationEvent.application_id.in_(app_ids), ApplicationEvent.to_state.in_(REACHED))))
        for iv in s.scalars(select(Intervention).where(Intervention.application_id.in_(app_ids),
                                                        Intervention.kind != "review_before_submit")):
            if iv.application_id:
                human[iv.application_id] = human.get(iv.application_id, 0) + 1

    fams: dict[str, dict[str, Any]] = {}
    for it in items:
        fam = it.apply_family or it.link_type or "unknown"
        f = fams.setdefault(fam, {"family": fam, "links": 0, "resolved": 0, "skipped": 0, "attempts": 0,
                                  "reached_review": 0, "unattended": 0, "human_steps": 0, "_cost": [], "_min": [],
                                  "_why": {}})
        f["links"] += 1
        if it.job_id:
            f["resolved"] += 1
        if it.state == "skipped":
            f["skipped"] += 1
        if it.state in ("skipped", "failed"):
            why = (it.reason or "").split(":")[0][:80] or it.state
            f["_why"][why] = f["_why"].get(why, 0) + 1
        app = apps.get(it.application_id) if it.application_id else None
        if app is None:
            continue
        f["attempts"] += 1
        ok = app.id in reached or app.outcome == "dry_run_complete"
        f["reached_review"] += ok
        f["unattended"] += ok and not human.get(app.id)
        f["human_steps"] += human.get(app.id, 0)
        f["_cost"].append(app.cost_usd or 0.0)
        if app.state not in ("queued", "in_progress") and app.updated_at and app.created_at:
            f["_min"].append((app.updated_at - app.created_at).total_seconds() / 60)
        if app.state == "failed":
            why = (app.error or "failed").split(":")[0][:80]
            f["_why"][why] = f["_why"].get(why, 0) + 1

    out = []
    for f in sorted(fams.values(), key=lambda f: -f["links"]):
        n = f["attempts"]
        out.append({
            **{k: v for k, v in f.items() if not k.startswith("_")},
            "unattended_pct": round(100 * f["unattended"] / n) if n else None,
            "human_steps_per_app": round(f["human_steps"] / n, 2) if n else None,
            "cost_per_app": round(sum(f["_cost"]) / n, 4) if n else None,
            "median_minutes": round(m, 1) if (m := _median(f["_min"])) is not None else None,
            "top_failures": [w for w, _ in sorted(f["_why"].items(), key=lambda kv: -kv[1])[:3]],
        })
    return out

"""Link batch workflow (spec 0003 modules 01/02/07): resolve each pasted link, then queue its application.

Order: links readable without a browser first (their applications start right away), then pages that need the
runner, then LinkedIn at human pace (random gap, daily cap). A LinkedIn sign-in/security page pauses LinkedIn work
and asks the founder once; nothing tries to get around it.
"""

from __future__ import annotations

import random
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from dbos import DBOS
from sqlalchemy import func, select

from jobos.db import session_scope
from jobos.db.models import Application, Job, LinkBatch, LinkItem
from jobos.llm import BudgetExceeded, LLMError, get_gateway
from jobos.services import link_resolver as lr
from jobos.services.applications import DuplicateApplication, create_application
from jobos.services.candidates import get_candidate_settings
from jobos.services.links import mark, resolves_today
from jobos.sources.sites import AGGREGATORS, site_family
from jobos_common.runner import ResolveLinkData, TaskType

from .primitives import Counter, ask_human, call_runner, fire_runner

log = structlog.get_logger(__name__)
CAP_WAIT_S = 3600
RATE_LIMIT_WAITS_S = (15 * 60, 45 * 60)  # cool-downs before re-reading links whose site was rate-limiting


@DBOS.step()
def batch_items_step(batch_id: str, only: list[str] | None = None) -> dict[str, Any]:
    with session_scope() as s:
        batch = s.get(LinkBatch, uuid.UUID(batch_id))
        assert batch is not None
        q = select(LinkItem).where(LinkItem.batch_id == batch.id, LinkItem.state.in_(["new", "resolving"]))
        if only:  # a retry of single links: never pick up the links another run of this batch is still working on
            q = q.where(LinkItem.id.in_([uuid.UUID(i) for i in only]))
        items = s.scalars(q.order_by(LinkItem.position)).all()
        rows = [{"id": str(i.id), "url": i.raw_url, "type": i.link_type} for i in items]
        one_at_a_time = get_candidate_settings(s, batch.candidate_id).links.one_at_a_time
        if not one_at_a_time:
            rows.sort(key=lambda r: r["type"] in AGGREGATORS)  # volume: quick links first, LinkedIn last
        # one at a time keeps the order you pasted them in
        return {"candidate_id": str(batch.candidate_id), "options": batch.options or {}, "items": rows,
                "one_at_a_time": one_at_a_time}


@DBOS.step(retries_allowed=True, max_attempts=2, interval_seconds=10)
def http_resolve_step(item_id: str) -> dict[str, Any]:
    with session_scope() as s:
        item = s.get(LinkItem, uuid.UUID(item_id))
        assert item is not None
        mark(item, "resolving")
        url = item.raw_url
    res = lr.resolve_by_http(url)
    return _save(item_id, res)


@DBOS.step(retries_allowed=True, max_attempts=2, interval_seconds=10)
def browser_resolve_step(item_id: str, data: dict[str, Any]) -> dict[str, Any]:
    with session_scope() as s:
        item = s.get(LinkItem, uuid.UUID(item_id))
        assert item is not None
        url = item.raw_url
    try:
        res = lr.resolve_from_browser(url, ResolveLinkData.model_validate(data), get_gateway(), ref=f"link:{item_id}")
    except BudgetExceeded as exc:  # daily budget, or the provider is out of credit: come back to it later
        res = lr.Resolution(outcome="rate_limited", reason=f"AI is paused, will try again later: {exc}"[:300])
    except LLMError as exc:
        res = lr.Resolution(outcome="failed", reason=f"AI could not read the page: {exc}"[:300])
    res.via = res.via or "browser"
    return _save(item_id, res, browser=True)


def _save(item_id: str, res: lr.Resolution, browser: bool = False) -> dict[str, Any]:
    """Store the outcome on the link item (and the job, when there is one)."""
    with session_scope() as s:
        item = s.get(LinkItem, uuid.UUID(item_id))
        assert item is not None
        info = lr.summary(res)
        if browser:
            info["via"] = "browser"  # counts towards the daily browser cap (LinkedIn)
            info["method"] = res.via
        item.resolved = info
        item.resolved_at = datetime.now(UTC)
        if res.job is not None and res.outcome in ("resolved", "easy_apply_only", "closed"):
            job = lr.store_job(s, res.job, item.raw_url)
            item.job_id = job.id
            item.apply_url = job.apply_url
            item.apply_family = site_family(job.apply_url)
        states = {"resolved": "resolved", "needs_browser": "resolving", "closed": "skipped", "not_found": "skipped",
                  "not_a_job": "skipped", "easy_apply_only": "skipped", "checkpoint": "resolving",
                  "rate_limited": "resolving", "email_apply": "skipped", "failed": "failed"}
        reason = res.reason
        if res.outcome == "easy_apply_only":
            reason += " — automatic Easy Apply is coming next (spec 0003 P3); this link will be picked up then"
        mark(item, states.get(res.outcome, "failed"), reason)
        return {"outcome": res.outcome, "reason": res.reason}


@DBOS.step()
def queue_application_step(item_id: str, dry_run: bool) -> dict[str, Any]:
    """Create the application for a resolved link. Returns what to enqueue (or why not)."""
    with session_scope() as s:
        item = s.get(LinkItem, uuid.UUID(item_id))
        assert item is not None and item.job_id is not None
        st = get_candidate_settings(s, item.candidate_id)
        existing = s.scalar(select(Application).where(Application.candidate_id == item.candidate_id,
                                                      Application.job_id == item.job_id))
        try:
            app = create_application(s, item.candidate_id, item.job_id, cooldown_days=st.pacing.reapply_cooldown_days,
                                     actor="links")
        except DuplicateApplication as exc:
            item.application_id = existing.id if existing else None
            mark(item, "duplicate", f"not applying again: {exc}")
            return {}
        app.dry_run = dry_run
        app.workflow_id = f"apply:{app.id}:{uuid.uuid4().hex[:8]}"
        item.application_id = app.id
        mark(item, "applying")
        job = s.get(Job, item.job_id)
        return {"app_id": str(app.id), "company": job.company_name if job else "", "workflow_id": app.workflow_id}


@DBOS.step()
def linkedin_wait_step(candidate_id: str) -> float:
    """Seconds to wait before opening the next LinkedIn page: a human-like gap counted from the last LinkedIn page
    any batch opened (batches run side by side), or until the daily cap frees up."""
    with session_scope() as s:
        st = get_candidate_settings(s, uuid.UUID(candidate_id)).links
        used = resolves_today(s, uuid.UUID(candidate_id), "linkedin")
        last = s.scalar(select(func.max(LinkItem.resolved_at)).where(
            LinkItem.candidate_id == uuid.UUID(candidate_id), LinkItem.link_type == "linkedin",
            LinkItem.resolved["via"].astext == "browser"))
    if used >= st.linkedin_daily_cap:
        return float(CAP_WAIT_S)
    gap = random.uniform(st.linkedin_min_gap_seconds, max(st.linkedin_min_gap_seconds, st.linkedin_max_gap_seconds))
    since = (datetime.now(UTC) - last).total_seconds() if last else gap
    return max(gap - since, 0.0) + random.uniform(0, 5)


@DBOS.step()
def linkedin_cap_reached_step(candidate_id: str) -> bool:
    """True while LinkedIn work must wait: the daily cap is used up, or another batch is waiting for the founder to
    finish a LinkedIn sign-in (one request is enough; nobody gets asked twice)."""
    from jobos.db.models import Intervention

    with session_scope() as s:
        st = get_candidate_settings(s, uuid.UUID(candidate_id)).links
        if resolves_today(s, uuid.UUID(candidate_id), "linkedin") >= st.linkedin_daily_cap:
            return True
        return (s.scalar(select(func.count()).select_from(Intervention).where(
            Intervention.candidate_id == uuid.UUID(candidate_id), Intervention.status == "open",
            Intervention.kind == "login_required", Intervention.workflow_id.like("links:%"),
            Intervention.workflow_id != DBOS.workflow_id)) or 0) > 0


@DBOS.step()
def fail_item_step(item_id: str, state: str, reason: str) -> None:
    with session_scope() as s:
        item = s.get(LinkItem, uuid.UUID(item_id))
        if item is not None:
            mark(item, state, reason)


@DBOS.workflow()
def link_batch_workflow(batch_id: str, only: list[str] | None = None, real: bool = False) -> dict[str, Any]:
    info = batch_items_step(batch_id, only)
    cid = info["candidate_id"]
    options = info["options"]
    dry_run = bool(options.get("dry_run")) and not real  # a retry by the founder always applies for real
    auto_apply = options.get("auto_apply", True)
    ctr = Counter()
    counts: dict[str, int] = {}
    linkedin_blocked = False
    from .application import enqueue_application

    deferred: list[dict[str, Any]] = []  # sites that were rate-limiting: retried after a cool-down
    rows = list(info["items"])
    for round_ in range(len(RATE_LIMIT_WAITS_S) + 1):
        if round_:
            if not deferred:
                break
            DBOS.sleep(RATE_LIMIT_WAITS_S[round_ - 1])
            rows, deferred = deferred, []
        for row in rows:
            out = _process_item(ctr, cid, row, dry_run, auto_apply, linkedin_blocked, counts, enqueue_application,
                                retry_http=round_ == 0, wait_for_app=bool(info.get("one_at_a_time")))
            linkedin_blocked = linkedin_blocked or out == "linkedin_blocked"
            if out == "rate_limited":
                deferred.append(row)
    for row in deferred:
        fail_item_step(row["id"], "failed", "the site kept limiting requests; tap retry later")
    log.info("link_batch.done", batch=batch_id, **counts)
    return counts


def _process_item(ctr: Counter, cid: str, row: dict[str, Any], dry_run: bool, auto_apply: bool,
                  linkedin_blocked: bool, counts: dict[str, int], enqueue_application: Any,
                  retry_http: bool = True, wait_for_app: bool = False) -> str:
    """Resolve one link (HTTP, then browser) and queue its application. Returns the outcome, or
    "linkedin_blocked" when a LinkedIn sign-in/security check was not completed."""
    item_id, url = row["id"], row["url"]
    is_aggregator = row["type"] in AGGREGATORS
    if wait_for_app:  # one at a time across everything: another paste or a running application goes first
        checks = 0
        while active_applications_step(cid) > 0:
            DBOS.sleep(15)  # start within seconds of the running application finishing
            checks += 1
    res = http_resolve_step(item_id) if retry_http else {"outcome": "needs_browser"}
    if res["outcome"] == "needs_browser":
        if is_aggregator and linkedin_blocked:
            fail_item_step(item_id, "failed", "LinkedIn needed a sign-in or security check that wasn't completed")
            counts["failed"] = counts.get("failed", 0) + 1
            return "failed"
        res = _resolve_in_browser(ctr, cid, item_id, url, row["type"])
        if res["outcome"] == "checkpoint":
            ans = ask_human(ctr, cid, None, "login_required",
                            f"{row['type'].title()} needs you in the JobOS Chrome window",
                            {"url": url, "message": "The site showed a sign-in or security check. Complete it in "
                                                    "the JobOS Chrome window, then tap Done. JobOS pauses these "
                                                    "links until then."})
            res = _resolve_in_browser(ctr, cid, item_id, url, row["type"]) if ans else res
            if res["outcome"] == "checkpoint":
                fail_item_step(item_id, "failed", "sign-in / security check not completed")
                counts["failed"] = counts.get("failed", 0) + 1
                return "linkedin_blocked" if is_aggregator else "failed"
    if res["outcome"] == "rate_limited":
        return "rate_limited"  # counted once its retries settle
    counts[res["outcome"]] = counts.get(res["outcome"], 0) + 1
    if res["outcome"] == "resolved" and auto_apply:
        q = queue_application_step(item_id, dry_run)
        if q:
            enqueue_application(q["app_id"], q["company"], q["workflow_id"])
            counts["queued"] = counts.get("queued", 0) + 1
            if wait_for_app:
                _wait_until_finished(q["app_id"])
    return res["outcome"]


FINISHED = {"submitted", "acknowledged", "uncertain", "failed", "skipped", "cancelled", "expired", "rejected",
            "interviewing", "offer", "ghosted"}


@DBOS.step()
def active_applications_step(candidate_id: str) -> int:
    with session_scope() as s:
        return s.scalar(select(func.count()).select_from(Application).where(
            Application.candidate_id == uuid.UUID(candidate_id), Application.state.notin_(FINISHED),
            Application.dry_run.is_(False))) or 0  # test runs never hold up real applications


@DBOS.step()
def application_state_step(app_id: str) -> str:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        return app.state if app else "failed"


def _wait_until_finished(app_id: str) -> None:
    """One job at a time: hold the next link until this application is done (including any time it spends
    waiting for the founder: questions, review, a stuck step)."""
    checks = 0
    while application_state_step(app_id) not in FINISHED:
        DBOS.sleep(20 if checks < 30 else 60)
        checks += 1


def _resolve_in_browser(ctr: Counter, cid: str, item_id: str, url: str, link_type: str) -> dict[str, Any]:
    linkedin = link_type == "linkedin"
    if linkedin:
        while linkedin_cap_reached_step(cid):  # durable: resumes after restarts
            DBOS.sleep(CAP_WAIT_S)
        DBOS.sleep(linkedin_wait_step(cid))
    session = f"resolve:{item_id}"
    payload = {"url": url, "mode": "linkedin" if linkedin else "generic", "follow_external_apply": True}
    result: dict[str, Any] = {}
    for attempt in range(2):
        result = call_runner(ctr, cid, f"resolve-{attempt}", TaskType.resolve_link, session, payload, timeout_s=150)
        if result.get("ok") or result.get("error_kind") != "retryable":
            break
        DBOS.sleep(60)
    fire_runner(ctr, cid, "resolve-close", TaskType.close_session, session, {})
    if not result.get("ok"):
        kind = result.get("error_kind")
        state = "skipped" if kind == "not_found" else "failed"
        reason = result.get("error", "could not open the page")
        fail_item_step(item_id, state, reason if kind != "not_found" else "page not found: the posting was removed")
        return {"outcome": "not_found" if kind == "not_found" else "failed"}
    return browser_resolve_step(item_id, result["data"])


def start_batch(batch_id: str, run: str = "", only: list[str] | None = None, real: bool = False) -> str:
    """Enqueue the batch workflow (API side). A re-run (``run`` set) picks up items reset to "new" — only the
    items in ``only`` when given."""
    from dbos import EnqueueOptions

    from .runtime import LINKS_QUEUE, client

    wf_id = f"links:{batch_id}" + (f":{run}" if run else "")
    opts: EnqueueOptions = {"workflow_name": "link_batch_workflow", "queue_name": LINKS_QUEUE, "workflow_id": wf_id}
    if real:
        client().enqueue(opts, batch_id, only, True)
    elif only:
        client().enqueue(opts, batch_id, only)
    else:
        client().enqueue(opts, batch_id)
    return wf_id

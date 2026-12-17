"""ApplicationWorkflow: open → reach form → (resolve → ask → fill → verify)* → gate → review → submit.

See docs/architecture/agents-and-workflows.md §3-5 and form-filling-engine.md.
"""

from __future__ import annotations

import random
import re
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from dbos import DBOS

from jobos.db import session_scope
from jobos.db.models import Application, ApplicationEvent, Candidate, Document, FormPageRecord
from jobos.domain.states import AppState
from jobos.forms import recipes
from jobos.forms.answer_bank import mark_used, save_answer
from jobos.forms.gate import blocking_errors, evaluate_gate, gate_token
from jobos.forms.resolver import ResolveContext, resolve_page
from jobos.llm import BudgetExceeded, get_gateway
from jobos.services.applications import attempt_context, submitted_counts, transition
from jobos.services.candidates import get_candidate_settings, get_profile
from jobos.services.tailoring import cover_letter_for_job, document_summary, tailor_for_job
from jobos_common.forms import FillPlan, FillResult, FormPage, PageKind, SubmitResult
from jobos_common.runner import TaskType

from .navigator import decide_nav_step
from .primitives import Counter, ask_human, call_runner, fire_runner

log = structlog.get_logger(__name__)
MAX_PAGES = 12
MAX_NAV_STEPS = 8
# a navigator "can't find the form" reason that means the site wants an account first
SIGN_IN_ONLY = re.compile(r"sign[\s-]?in|log[\s-]?in|create an account|register|candidate (login|account)", re.I)


# ------------------------------------------------------------------------------------- steps --

@DBOS.step()
def start_step(app_id: str) -> dict[str, Any]:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        assert app is not None
        if app.state not in (AppState.queued, AppState.in_progress, AppState.needs_input,
                             AppState.ready_for_review):
            return {"skip": True, "state": app.state}
        if app.workflow_id and app.workflow_id != DBOS.workflow_id:
            return {"skip": True, "state": "superseded by a newer run"}
        app.attempt += 1
        app.workflow_id = DBOS.workflow_id or ""
        app.error = ""
        transition(s, app, AppState.in_progress, data={"attempt": app.attempt})
        ctx = attempt_context(s, app.id)
        recipes.note_job_seen(s, ctx["site_key"], ctx["ats"])
        ctx["recipe_nav"] = recipes.recipe_nav(s, ctx["site_key"])
        return ctx


def _note(s: Any, app: Application, event: str, data: dict[str, Any]) -> None:
    """Timeline entry that doesn't change state (e.g. 'tailor.done')."""
    s.add(ApplicationEvent(application_id=app.id, from_state=app.state, to_state=app.state, actor="tailor",
                           data={"event": event, **data}))


@DBOS.step()
def tailor_step(ctx: dict[str, Any]) -> dict[str, Any]:
    """Spec 0002: build (or reuse) this job's grounded resume. Never fatal: errors fall back to the uploaded
    resume. Returns {} when tailoring is off or the job doesn't qualify."""
    with session_scope() as s:
        cand_id = uuid.UUID(ctx["candidate_id"])
        cfg = get_candidate_settings(s, cand_id).tailoring
        score = ctx.get("match_score")
        if not cfg.enabled or (score is not None and score < cfg.min_match_score):
            return {}
        app = s.get(Application, uuid.UUID(ctx["application_id"]))
        assert app is not None
        try:
            with s.begin_nested():
                doc = tailor_for_job(s, get_gateway(), cand_id, uuid.UUID(ctx["job_id"]), settings=cfg,
                                     ref=ctx["application_id"])
        except Exception as exc:
            _note(s, app, "tailor.failed", {"error": str(exc)[:500]})
            return {"error": str(exc)[:300]}
        app.document_id = doc.id
        info = document_summary(doc)
        _note(s, app, "tailor.done", info)
        return {"document_id": info["id"], "filename": doc.filename, "reworded": info["reworded"],
                "rejected": info["rejected"]}


@DBOS.step()
def cover_letter_step(ctx: dict[str, Any]) -> str:
    """Generate (or reuse) a grounded cover letter for this job; '' if it could not be grounded well enough."""
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(ctx["application_id"]))
        assert app is not None
        try:
            with s.begin_nested():
                doc = cover_letter_for_job(s, get_gateway(), uuid.UUID(ctx["candidate_id"]),
                                           uuid.UUID(ctx["job_id"]), ref=ctx["application_id"])
        except Exception as exc:
            _note(s, app, "cover_letter.failed", {"error": str(exc)[:500]})
            return ""
        _note(s, app, "cover_letter.done" if doc else "cover_letter.rejected",
              {"document_id": str(doc.id)} if doc else {})
        return str(doc.id) if doc else ""


@DBOS.step()
def cover_letter_policy_step(candidate_id: str) -> str:
    with session_scope() as s:
        return get_candidate_settings(s, uuid.UUID(candidate_id)).tailoring.cover_letter


@DBOS.step()
def seconds_until_active_step(candidate_id: str) -> float:
    """Human pacing: wait for active hours, plus a small random gap between applications."""
    with session_scope() as s:
        cand = s.get(Candidate, uuid.UUID(candidate_id))
        st = get_candidate_settings(s, uuid.UUID(candidate_id))
        tz = cand.timezone if cand else "Asia/Kolkata"
    now = datetime.now(UTC)
    gap = random.uniform(st.pacing.min_gap_seconds, st.pacing.max_gap_seconds)
    hours = st.pacing.active_hours
    for minutes in range(0, 7 * 24 * 60, 15):
        t = now + timedelta(minutes=minutes)
        if hours.contains(t, tz):
            return minutes * 60 + gap
    return gap


@DBOS.step()
def set_state_step(app_id: str, state: str, data: dict[str, Any] | None = None, error: str = "") -> None:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        assert app is not None
        if app.state == AppState.cancelled:
            return
        if error:
            app.error = error[:2000]
        transition(s, app, AppState(state), data=data)


@DBOS.step(retries_allowed=True, max_attempts=3, interval_seconds=5)
def resolve_step(ctx: dict[str, Any], page: dict[str, Any], extra_answers: dict[str, Any],
                 error_hints: dict[str, str]) -> dict[str, Any]:
    with session_scope() as s:
        cand_id = uuid.UUID(ctx["candidate_id"])
        settings = get_candidate_settings(s, cand_id)
        rc = ResolveContext(
            profile=get_profile(s, cand_id), candidate_id=cand_id, job_title=ctx["title"], company=ctx["company"],
            job_countries=ctx["countries"], job_id=ctx["job_id"], resume_document_id=ctx["resume_document_id"],
            documents=ctx.get("documents") or {},
            site_key=ctx["site_key"], recipe_fields=recipes.recipe_fields(s, ctx["site_key"]),
            extra_answers=extra_answers, min_confidence=settings.thresholds.auto_answer_confidence,
            consent=settings.consent.model_dump())
        try:
            out = resolve_page(s, get_gateway(), FormPage.model_validate(page), rc,
                               ref=ctx["application_id"], error_hints=error_hints)
        except BudgetExceeded:
            return {"budget_exceeded": True}  # the workflow waits for budget instead of failing
        mark_used(s, out.answer_ids_used)
        return out.plan.model_dump(mode="json")


BUDGET_WAIT_S = 1800
BUDGET_MAX_WAITS = 48  # one day


@DBOS.step()
def note_step(app_id: str, event: str, data: dict[str, Any]) -> None:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        if app is not None:
            _note(s, app, event, data)


def _resolve(ctx: dict[str, Any], page: dict[str, Any], extra: dict[str, Any],
             hints: dict[str, str]) -> dict[str, Any]:
    """resolve_step that waits (durably) while the daily LLM budget is used up, then continues."""
    for i in range(BUDGET_MAX_WAITS + 1):
        plan = resolve_step(ctx, page, extra, hints)
        if not plan.get("budget_exceeded"):
            return plan
        if i == 0:
            note_step(ctx["application_id"], "llm.budget_wait",
                      {"message": "daily LLM budget reached; resuming automatically when it frees up"})
        DBOS.sleep(BUDGET_WAIT_S)
    raise RuntimeError("LLM budget unavailable for 24 hours")


@DBOS.step()
def crash_step(app_id: str, error: str) -> str:
    """Last resort for an unexpected workflow error: never leave an application silently 'in progress'.
    After the submit click we can't know whether it was sent, so that case is 'uncertain', never 'failed'."""
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        if app is None:
            return ""
        app.error = f"internal error: {error}"[:2000]
        if app.state == AppState.submitting:
            transition(s, app, AppState.uncertain, data={"error": error[:500]})
        elif app.state in (AppState.needs_input, AppState.ready_for_review):
            transition(s, app, AppState.in_progress, data={"crash": True})
            transition(s, app, AppState.failed, data={"error": error[:500]})
        elif app.state in (AppState.queued, AppState.in_progress):
            transition(s, app, AppState.failed, data={"error": error[:500]})
        return app.state


@DBOS.step()
def save_answers_step(ctx: dict[str, Any], questions: list[dict[str, Any]], answer: dict[str, Any]) -> None:
    remember = answer.get("remember", {})
    with session_scope() as s:
        for q in questions:
            key = q["key"]
            if key not in answer.get("answers", {}) or q.get("type") == "file":
                continue  # uploaded files live in Documents (reused by kind), not in the answer bank
            scope = remember.get(key, "global")
            if scope == "none":
                continue
            scope_ref = {"company": ctx["company"].lower(), "job": ctx["job_id"]}.get(scope, "")
            save_answer(s, uuid.UUID(ctx["candidate_id"]), q["label"], answer["answers"][key],
                        field_type=q.get("type", "text"), options=q.get("options") or [], scope=scope,
                        scope_ref=scope_ref)


@DBOS.step()
def record_page_step(ctx: dict[str, Any], page: dict[str, Any], plan: dict[str, Any] | None,
                     fill: dict[str, Any] | None, artifacts: list[dict[str, Any]]) -> None:
    shots = [a["path"] for a in artifacts if a.get("path")]  # stored by the API when the runner reported
    with session_scope() as s:
        s.add(FormPageRecord(application_id=uuid.UUID(ctx["application_id"]), attempt=ctx["attempt"],
                             page_index=page.get("page_index", 0), url=page.get("url", ""), page=page, plan=plan,
                             fill_result=fill, screenshots=shots))


@DBOS.step()
def gate_step(ctx: dict[str, Any], plans: list[dict[str, Any]], results: list[dict[str, Any]]) -> dict[str, Any]:
    with session_scope() as s:
        cand_id = uuid.UUID(ctx["candidate_id"])
        settings = get_candidate_settings(s, cand_id)
        total, per_company = submitted_counts(s, cand_id, ctx["company"])
        d = evaluate_gate(
            plans=[FillPlan.model_validate(p) for p in plans], results=[FillResult.model_validate(r) for r in results],
            settings=settings, ats=ctx["ats"], company=ctx["company"], countries=ctx["countries"],
            remote=ctx["remote"], match_score=ctx["match_score"], legitimacy=ctx["legitimacy"],
            submitted_today=total, submitted_company_today=per_company,
            platform_native=ctx["ats"] in ("linkedin", "naukri"),
            tailored_resume_id=(ctx.get("tailored") or {}).get("document_id", ""),
            tailored_rephrased=(ctx.get("tailored") or {}).get("reworded", 0),
            generated_cover_letter_id=ctx.get("generated_cover_letter_id", ""))
        app = s.get(Application, uuid.UUID(ctx["application_id"]))
        assert app is not None
        app.gate = d.to_json()
        return d.to_json()


@DBOS.step()
def finish_step(ctx: dict[str, Any], state: str, pages: list[dict[str, Any]], plans: list[dict[str, Any]],
                nav_labels: list[str], detail: dict[str, Any]) -> None:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(ctx["application_id"]))
        assert app is not None
        if app.state == AppState.cancelled:
            return
        if detail.get("error"):
            app.error = str(detail["error"])[:2000]
        transition(s, app, AppState(state), data=detail)
        if state in (AppState.submitted, AppState.uncertain):
            recipes.learn_from_success(s, ctx["site_key"], [FormPage.model_validate(p) for p in pages],
                                       [FillPlan.model_validate(p) for p in plans], nav_labels)
        elif state == AppState.failed:
            recipes.note_failure(s, ctx["site_key"])


@DBOS.step()
def auth_plan_step(ctx: dict[str, Any], page: dict[str, Any], tried: list[str]) -> dict[str, Any]:
    from urllib.parse import urlparse

    from sqlalchemy import select

    from jobos.db.models import SiteAccount

    kinds = {b["kind"] for b in page.get("buttons", [])}
    host = (urlparse(page.get("url", "")).hostname or "").lower()
    site_key = f"account:{host}"
    with session_scope() as s:
        cand_id = uuid.UUID(ctx["candidate_id"])
        st = get_candidate_settings(s, cand_id)
        acc = st.accounts
        # pasted-link applications follow the link setting (spec 0003 Q4: create accounts without asking)
        creation = st.links.account_creation if ctx.get("via_link") else acc.account_creation
        email = acc.account_email or get_profile(s, cand_id).basics.email
        if "sso_google" in kinds and acc.use_google_sso and "google" not in tried:
            return {"method": "google", "google_account": acc.google_account}
        existing = s.scalar(select(SiteAccount).where(SiteAccount.candidate_id == cand_id,
                                                      SiteAccount.site_key == site_key))
        if existing and "login" not in tried:
            return {"method": "login", "email": existing.username, "account_ref": str(existing.id)}
        if not existing and "create" not in tried and (kinds & {"create_account", "email_signin"}) \
                and creation != "never":
            label = "Workday" if "myworkday" in host else host
            return {"method": "create", "email": email, "site_key": site_key, "site_label": label,
                    "needs_consent": creation == "ask"}
    return {"method": "manual"}


@DBOS.step()
def create_account_step(candidate_id: str, site_key: str, email: str) -> str:
    """Create (or reuse) a vault entry with a strong generated password. Returns the account id."""
    import secrets as pysecrets
    import string

    from sqlalchemy import select

    from jobos.db.models import AuditLog, SiteAccount
    from jobos.services.secrets import encrypt

    with session_scope() as s:
        cand_id = uuid.UUID(candidate_id)
        acct = s.scalar(select(SiteAccount).where(SiteAccount.candidate_id == cand_id, SiteAccount.site_key == site_key))
        if acct is None:
            # meets typical ATS rules: upper, lower, digit, special, length >= 8
            alphabet = string.ascii_letters + string.digits
            core = "".join(pysecrets.choice(alphabet) for _ in range(14))
            password = (pysecrets.choice(string.ascii_uppercase) + pysecrets.choice(string.ascii_lowercase)
                        + pysecrets.choice(string.digits) + pysecrets.choice("!@#$%&*") + core)
            acct = SiteAccount(candidate_id=cand_id, site_key=site_key, username=email, secret_enc=encrypt(password))
            s.add(acct)
            s.flush()
            s.add(AuditLog(actor="agent", action="account.create", target=site_key))
        return str(acct.id)


@DBOS.step()
def account_status_step(account_id: str, ok: bool) -> None:
    from jobos.db.models import SiteAccount

    with session_scope() as s:
        acct = s.get(SiteAccount, uuid.UUID(account_id))
        if acct:
            acct.status = "verified" if ok else "failed"
            if ok:
                acct.last_login_at = datetime.now(UTC)


@DBOS.step()
def allow_account_creation_step(candidate_id: str) -> None:
    with session_scope() as s:
        from jobos.services.candidates import save_candidate_settings

        st = get_candidate_settings(s, uuid.UUID(candidate_id))
        st.accounts.account_creation = "always"
        save_candidate_settings(s, uuid.UUID(candidate_id), st)


@DBOS.step()
def verification_since_step() -> str:
    return (datetime.now(UTC) - timedelta(minutes=2)).isoformat()


@DBOS.step()
def find_verification_link_step(ctx: dict[str, Any], page_url: str, since_iso: str) -> str | None:
    from urllib.parse import urlparse

    from jobos.services.verification import find_verification_link

    with session_scope() as s:
        return find_verification_link(s, get_gateway(), uuid.UUID(ctx["candidate_id"]),
                                      host=(urlparse(page_url).hostname or ""), company=ctx["company"],
                                      since=datetime.fromisoformat(since_iso))


@DBOS.step()
def set_outcome_step(app_id: str, outcome: str) -> None:
    with session_scope() as s:
        app = s.get(Application, uuid.UUID(app_id))
        if app is not None:
            app.outcome = outcome


@DBOS.step()
def file_specs_step(ctx: dict[str, Any], refs: list[str]) -> list[dict[str, Any]]:
    """Download specs for the candidate's own documents referenced by a plan (resume, transcript, uploads)."""
    specs: list[dict[str, Any]] = []
    with session_scope() as s:
        for ref in dict.fromkeys(refs):
            try:
                d = s.get(Document, uuid.UUID(ref))
            except ValueError:
                continue
            if d is None or str(d.candidate_id) != ctx["candidate_id"]:
                continue  # never hand another candidate's file to the runner
            specs.append({"ref": str(d.id), "filename": d.filename, "download_path": f"/runner/v1/files/{d.id}"})
    return specs


def _files_for(ctx: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    refs = [v["file_ref"] for v in plan.get("values", []) if v.get("file_ref")]
    return file_specs_step(ctx, refs) if refs else []


# ---------------------------------------------------------------------------------- workflow --

class Stuck(Exception):
    """The application can't go on by itself, but its tab is open: hand it to the founder (takeover)."""

    def __init__(self, reason: str, state: str = AppState.failed.value) -> None:
        super().__init__(reason)
        self.reason, self.state = reason, state


class SessionLost(Exception):
    """The runner's tab for this attempt is gone (runner restarted, Chrome closed) before any submit click."""


MAX_SESSION_RESTARTS = 2


@DBOS.workflow()
def application_workflow(app_id: str) -> str:
    try:
        for restart in range(MAX_SESSION_RESTARTS + 1):
            try:
                return _application(app_id, restart)
            except SessionLost:
                if restart == MAX_SESSION_RESTARTS:
                    raise
                note_step(app_id, "session.restart", {"restart": restart + 1})
                DBOS.sleep(30)  # let a restarting runner come back before opening the page again
        raise SessionLost  # unreachable
    except SessionLost:
        crash_step(app_id, "the browser tab kept closing; tap retry")
        return "failed: browser tab lost"
    except Exception as exc:
        root = (getattr(exc, "errors", None) or [exc])[-1]  # DBOS wraps step failures; show the real cause
        state = crash_step(app_id, f"{type(root).__name__}: {root}")
        log.error("application.crashed", app=app_id, error=str(exc)[:300], state=state)
        return f"{state or 'failed'}: internal error"


def _application(app_id: str, restart: int = 0) -> str:
    ctx = start_step(app_id)
    if ctx.get("skip"):
        return f"skipped: state {ctx.get('state')}"
    DBOS.sleep(seconds_until_active_step(ctx["candidate_id"]))
    tailored = tailor_step(ctx)
    if tailored.get("document_id"):
        ctx["tailored"] = tailored
        ctx["resume_document_id"] = tailored["document_id"]
        ctx["resume_filename"] = tailored["filename"]
    ctr = Counter(prefix=f"r{restart}-" if restart else "")
    cid = ctx["candidate_id"]
    session = f"app:{app_id}:{ctx['attempt']}"

    submit_tried = False

    def runner(label: str, ttype: TaskType, payload: dict[str, Any], timeout_s: int = 180) -> dict[str, Any]:
        nonlocal submit_tried
        submit_tried = submit_tried or ttype == TaskType.submit
        res = call_runner(ctr, cid, label, ttype, session, payload, timeout_s=timeout_s)
        # A lost tab before the submit click: start this attempt over in a fresh tab. Never once a submit was
        # tried (that could send the application twice); that case stays "uncertain".
        if not res.get("ok") and res.get("error_kind") == "session_lost" and not submit_tried:
            raise SessionLost(res.get("error", ""))
        return res

    def fail(reason: str, state: str = AppState.failed.value) -> str:
        finish_step(ctx, state, [], [], [], {"error": reason})
        fire_runner(ctr, cid, "close", TaskType.close_session, session, {})
        return f"{state}: {reason}"

    # 1. open and reach the form ------------------------------------------------------------------
    res: dict[str, Any] = {}
    for attempt in range(3):
        res = runner(f"open-{attempt}", TaskType.open_page, {"url": ctx["apply_url"]})
        if res.get("ok") or res.get("error_kind") != "retryable":
            break
        DBOS.sleep(60 * (attempt + 1))  # durable back-off before retrying a transient failure
    if not res.get("ok"):
        if res.get("error_kind") == "not_found":
            return fail("posting page not available (HTTP 404); the employer may only accept applications on "
                        "its own careers site")
        return fail(f"could not open page: {res.get('error')}")
    record_page_step(ctx, res["data"]["page"], None, None, res.get("artifacts", []))
    page = res["data"]["page"]

    def after_open(page: dict[str, Any]) -> str:
        page, nav_labels, outcome = _reach_form(ctx, ctr, runner, page)
        if outcome:
            if outcome.startswith("dry run stopped"):  # not a failure: a real run would create the account here
                set_outcome_step(app_id, "dry_run_needs_account")
                return fail(outcome, AppState.skipped.value)
            if outcome.startswith("job closed"):
                return fail(outcome, AppState.skipped.value)
            raise Stuck(outcome)

        # 2. page loop ---------------------------------------------------------------------------------
        pages: list[dict[str, Any]] = []
        plans: list[dict[str, Any]] = []
        results: list[dict[str, Any]] = []
        extra: dict[str, Any] = {}
        for _ in range(MAX_PAGES):
            plan, fill, page_after = _complete_page(ctx, ctr, runner, page, extra)
            if plan is None:
                if fill is None:  # nobody answered the questions in time
                    return fail("expired", AppState.expired.value)
                raise Stuck(fill.get("error", "could not complete page"))
            record_page_step(ctx, page, plan, fill, fill.get("_artifacts", []))
            fill.pop("_artifacts", None)
            pages.append(page)
            plans.append(plan)
            results.append(fill)
            buttons = {b["kind"] for b in page_after.get("buttons", [])}
            if "submit" in buttons or "next" not in buttons:
                break
            res = runner("next", TaskType.click, {"button_kind": "next"})
            if not res.get("ok"):
                raise Stuck(f"could not go to next page: {res.get('error')}")
            page = res["data"]["page"]
            page["page_index"] = len(pages)
        else:
            raise Stuck("too many pages")

        # 3. gate + review -----------------------------------------------------------------------------
        gate = gate_step(ctx, plans, results)
        if ctx.get("dry_run"):
            # Dry run (testing / drift canary): everything except the final click.
            finish_step(ctx, AppState.skipped.value, pages, plans, nav_labels,
                        {"dry_run": True, "gate": gate, "outcome": "dry_run_complete"})
            set_outcome_step(app_id, "dry_run_complete")
            fire_runner(ctr, cid, "close", TaskType.close_session, session, {})
            return "dry_run_complete"
        if not gate["ok"]:
            raise Stuck("submit gate blocked: " + "; ".join(gate["problems"][:5]))
        if gate["action"] != "auto_submit":
            set_state_step(app_id, AppState.ready_for_review.value, {"rule": gate["rule"]})
            # keep the filled tab open (and in front) while the founder reviews; they may fix things in it
            fire_runner(ctr, cid, "focus-review", TaskType.focus, session, {})
            decision = ask_human(ctr, cid, app_id, "review_before_submit",
                                 f"Review: {ctx['title']} at {ctx['company']}",
                                 {"job": _job(ctx), "gate": gate, "match_score": ctx["match_score"],
                                  "pages": _review_pages(pages, plans), "documents": _review_documents(ctx)})
            if decision is None:
                return fail("review expired", AppState.expired.value)
            if decision.get("decision") != "approve":
                return fail("skipped by you during review", AppState.skipped.value)
            set_state_step(app_id, AppState.in_progress.value, {"approved_via": "review"})

            # the tab may have been closed while waiting: replay deterministically from stored plans
            check = runner("check-alive", TaskType.extract, {})
            if not check.get("ok") or check["data"]["page"].get("kind") != "form":
                replay = _replay(ctx, runner, pages, plans)
                if replay:
                    raise Stuck(replay)

        # 4. submit ------------------------------------------------------------------------------------
        set_state_step(app_id, AppState.submitting.value)
        res = runner("submit", TaskType.submit, {"gate_token": gate_token(app_id, ctx["attempt"])}, timeout_s=120)
        sub = SubmitResult.model_validate(res["data"]["result"]) if res.get("ok") else None
        if sub and sub.page:
            record_page_step(ctx, sub.page.model_dump(mode="json"), None, None, res.get("artifacts", []))
        if sub is None:
            state, detail = AppState.uncertain.value, {"error": res.get("error", "submit failed")}
        elif sub.confirmed:
            state, detail = AppState.submitted.value, {"confirmation": sub.confirmation_text[:500], "url": sub.final_url}
        elif sub.submitted:
            state, detail = AppState.uncertain.value, {"note": "no confirmation page detected", "url": sub.final_url}
        elif sub.page and sub.page.kind == PageKind.captcha:
            # Real browser rarely sees this; a human solves it, then we check the result.
            ans = ask_human(ctr, cid, app_id, "captcha", f"CAPTCHA on {ctx['company']} application",
                            {"job": _job(ctx), "message": "Solve the CAPTCHA in the JobOS Chrome window (it will submit), then tap Done."})
            after = runner("after-captcha", TaskType.extract, {}) if ans else {"ok": False}
            confirmed = after.get("ok") and after["data"]["page"].get("kind") == "confirmation"
            state = AppState.submitted.value if confirmed else AppState.uncertain.value
            detail = {"note": "captcha solved by user" if ans else "captcha not solved"}
        elif sub.page and sub.page.kind == PageKind.form and sub.page.errors:
            # The site's own validation rejected the click and the form is still on screen: nothing was sent.
            # Hand the tab over so the founder can fix the field and continue (or submit it themselves).
            raise Stuck("the site rejected the form (not sent): " + "; ".join(sub.page.errors[:3]))
        else:
            # The click never happened (no submit button found, or it did nothing): nothing was sent. The founder
            # finishes it in the open tab, then Continue / I submitted it myself.
            errors = sub.page.errors if sub.page else []
            raise Stuck("could not press the final submit button (nothing was sent)"
                        + (": " + "; ".join(errors[:3]) if errors else ""))
        finish_step(ctx, state, pages, plans, nav_labels, detail)
        if state == AppState.submitted.value:
            fire_runner(ctr, cid, "close", TaskType.close_session, session, {})
        else:  # not confirmed: leave the tab open and in front so the founder can see what happened
            fire_runner(ctr, cid, "focus-uncertain", TaskType.focus, session, {})
        return state

    takeover = ctx.get("takeover") or {}
    takeovers = 0
    while True:
        try:
            return after_open(page)
        except Stuck as st:
            if not takeover.get("on_stuck", True) or takeovers >= int(takeover.get("max_per_application", 5)):
                return fail(st.reason, st.state)
            takeovers += 1
            # the tab stays open: the founder finishes the step there, then Continue / Give up / I submitted it
            set_state_step(app_id, AppState.needs_input.value, {"stuck": st.reason[:300]})
            fire_runner(ctr, cid, f"focus-{takeovers}", TaskType.focus, session, {})
            ans = ask_human(ctr, cid, app_id, "takeover", f"Stuck on {ctx['company']}: your turn in the browser",
                            {"job": _job(ctx), "reason": st.reason[:500],
                             "message": "The JobOS Chrome tab is still open on this application. Do the step "
                                        "yourself there (type the code, pick the option, fix the field), then "
                                        "press Continue and JobOS carries on from that page."})
            if ans is None:
                return fail(f"{st.reason} (no reply in time)", AppState.expired.value)
            decision = ans.get("decision") or "continue"
            if decision == "give_up":
                return fail(f"{st.reason} (you gave up)", AppState.skipped.value)
            set_state_step(app_id, AppState.in_progress.value, {"takeover": decision})
            if decision == "submitted":
                set_state_step(app_id, AppState.submitting.value, {"by": "you, in the browser"})
                finish_step(ctx, AppState.submitted.value, [], [], [], {"note": "submitted by you in the browser"})
                fire_runner(ctr, cid, "close", TaskType.close_session, session, {})
                return AppState.submitted.value
            res = runner(f"takeover-read-{takeovers}", TaskType.extract, {"settle": True, "settle_ms": 8000,
                                                                          "stable_s": 2.0})
            if not res.get("ok"):
                return fail(f"could not read the page after your change: {res.get('error')}")
            page = res["data"]["page"]
            record_page_step(ctx, page, None, None, res.get("artifacts", []))


# ---------------------------------------------------------------------------- sub-procedures --

def _job(ctx: dict[str, Any]) -> dict[str, Any]:
    return {"title": ctx["title"], "company": ctx["company"], "url": ctx["apply_url"], "id": ctx["job_id"]}


def _reach_form(ctx, ctr, runner, page) -> tuple[dict[str, Any], list[str], str]:
    """Get from whatever page we landed on to the application form."""
    nav_labels: list[str] = []
    auth_tried: list[str] = []
    recipe_nav = list(ctx.get("recipe_nav") or [])
    late_form_checks = 0
    apply_clicks = 0
    for _step in range(MAX_NAV_STEPS):
        kind = page.get("kind")
        if kind == "form":
            return page, nav_labels, ""
        if kind == "closed":
            return page, nav_labels, "job closed / no longer accepting applications"
        if kind == "login" and len(auth_tried) < 4:
            page, done_note = _authenticate(ctx, ctr, runner, page, auth_tried)
            if done_note == "dry_run_stop":
                return page, nav_labels, "dry run stopped at account creation (no account was created)"
            continue
        if kind in ("login", "captcha"):
            ans = ask_human(ctr, ctx["candidate_id"], ctx["application_id"],
                            "login_required" if kind == "login" else "captcha",
                            f"{'Log in' if kind == 'login' else 'CAPTCHA'} needed for {ctx['company']}",
                            {"job": _job(ctx), "url": page.get("url"),
                             "message": "Complete this in the JobOS Chrome window on your computer, then tap Done."})
            if ans is None:
                return page, nav_labels, "login/captcha not completed"
            res = runner("re-extract", TaskType.extract, {})
            if not res.get("ok"):
                return page, nav_labels, res.get("error", "extract failed")
            page = res["data"]["page"]
            continue
        # Click "Apply" once. If that didn't reach the form, something opened over the page (Workday's "Start your
        # application" dialog: Autofill with Resume / Apply Manually), and the job page's own Apply button is
        # still there: hand over to the navigator instead of clicking Apply again.
        if apply_clicks < 1 and any(b["kind"] == "apply" for b in page.get("buttons", [])):
            apply_clicks += 1
            res = runner("apply-click", TaskType.click, {"button_kind": "apply"})
            if not res.get("ok"):
                return page, nav_labels, f"apply button failed: {res.get('error')}"
            page = res["data"]["page"]
            nav_labels.append("apply")
            continue
        # unknown page: Navigator agent (recipe first, then LLM)
        obs = runner("observe", TaskType.observe, {})
        if not obs.get("ok"):
            return page, nav_labels, obs.get("error", "observe failed")
        action = decide_nav_step(ctx, obs["data"]["observation"], recipe_nav, nav_labels)
        if action["kind"] == "budget":  # daily LLM budget used up: wait, then look at the page again
            DBOS.sleep(BUDGET_WAIT_S)
            continue
        if action["kind"] == "done" and late_form_checks < 2:
            # the navigator sees the form but the extractor found no fields yet: let the page finish building it
            late_form_checks += 1
            res = runner(f"late-form-{late_form_checks}", TaskType.extract,
                         {"settle": True, "settle_ms": 15000, "stable_s": 4.0})
            if res.get("ok"):
                page = res["data"]["page"]
            continue
        if (action["kind"] == "fail" and not auth_tried and page.get("kind") != "login"
                and SIGN_IN_ONLY.search(action.get("reason", ""))):
            # the navigator found only sign-in paths: use the sign-in route (Google, saved account, new account)
            page = {**page, "kind": "login"}
            continue
        if action["kind"] in ("fail", "done"):
            return page, nav_labels, f"could not find the application form ({action.get('reason', '')})"
        label = action.pop("label", "")
        res = runner("act", TaskType.act, {"action": action, "allowed_hosts": _allowed_hosts(ctx, page)})
        if not res.get("ok"):
            return page, nav_labels, f"navigation failed: {res.get('error')}"
        page = res["data"]["page"]
        if label:
            nav_labels.append(label)
    return page, nav_labels, "could not reach the application form"


def _authenticate(ctx, ctr, runner, page, tried: list[str]) -> tuple[dict[str, Any], str]:
    """Sign-in wall: Google SSO → saved vault account → create account (per settings) → manual fallback."""
    plan = auth_plan_step(ctx, page, tried)
    method = plan["method"]
    tried.append(method)
    session = f"app:{ctx['application_id']}:{ctx['attempt']}"
    if method == "manual":
        fire_runner(ctr, ctx["candidate_id"], "focus-login", TaskType.focus, session, {})
        ans = ask_human(ctr, ctx["candidate_id"], ctx["application_id"], "login_required",
                        f"Sign-in needed for {ctx['company']}",
                        {"job": _job(ctx), "url": page.get("url"),
                         "message": "The tab is in front in the JobOS Chrome window. Sign in (or create the account) "
                                    "there, typing any OTP / code straight into the page, then tap Done."})
        tried.extend(["google", "login", "create"])
        if ans is None:
            return page, "login not completed"
        res = runner("re-extract-auth", TaskType.extract, {})
        return (res["data"]["page"] if res.get("ok") else page), ""
    if method == "create":
        if ctx.get("dry_run"):
            return page, "dry_run_stop"
        if plan.get("needs_consent"):
            ans = ask_human(ctr, ctx["candidate_id"], ctx["application_id"], "account_creation_consent",
                            f"Create a {plan['site_label']} account for {ctx['company']}?",
                            {"job": _job(ctx), "url": page.get("url"), "email": plan["email"],
                             "message": f"{ctx['company']} requires an account. JobOS will create one with "
                                        f"{plan['email']} and a strong generated password stored in your vault."})
            if ans is None or ans.get("decision") not in ("approve", "always"):
                tried.extend(["create"])
                return page, "account creation declined"
            if ans.get("decision") == "always":
                allow_account_creation_step(ctx["candidate_id"])
        plan["account_ref"] = create_account_step(ctx["candidate_id"], plan["site_key"], plan["email"])
    res = runner(f"auth-{method}", TaskType.auth, {"method": method, "email": plan.get("email", ""),
                                                   "account_ref": plan.get("account_ref", ""),
                                                   "google_account": plan.get("google_account", "")}, timeout_s=240)
    if not res.get("ok"):
        return page, f"auth failed: {res.get('error')}"
    new_page = res["data"]["page"]
    if res["data"].get("verify_email"):
        # 1) try the inbox: open the employer's verification link in a side tab, then come back
        since = verification_since_step()
        for _ in range(3):  # ~1.5 minutes, then hand the tab to the founder (they may just type the code)
            link = find_verification_link_step(ctx, new_page.get("url", ""), since)
            if link:
                side = runner("verify-open", TaskType.open_page, {"url": link}, timeout_s=120)
                if side.get("ok"):
                    r2 = runner("after-verify", TaskType.open_page, {"url": ctx["apply_url"]})
                    if r2.get("ok"):
                        return r2["data"]["page"], ""
                break
            DBOS.sleep(30)
        # 2) fall back to the human, in the same tab
        fire_runner(ctr, ctx["candidate_id"], "focus-verify", TaskType.focus, session, {})
        ans = ask_human(ctr, ctx["candidate_id"], ctx["application_id"], "verify_email",
                        f"Verify your email for {ctx['company']}",
                        {"job": _job(ctx), "email": plan.get("email", ""), "url": new_page.get("url", ""),
                         "message": "The tab is in front in the JobOS Chrome window. If it asks for a code (OTP), "
                                    "type it there; if it sent a link, click it in the email. Then tap Done."})
        if ans is not None:
            r2 = runner("re-extract-verify", TaskType.extract, {})
            new_page = r2["data"]["page"] if r2.get("ok") else new_page
    if plan.get("account_ref"):
        account_status_step(plan["account_ref"], new_page.get("kind") != "login")
    return new_page, ""


def _allowed_hosts(ctx: dict[str, Any], page: dict[str, Any]) -> list[str]:
    from urllib.parse import urlparse

    hosts = {urlparse(ctx["apply_url"]).hostname or "", urlparse(page.get("url", "")).hostname or ""}
    hosts |= {"greenhouse.io", "lever.co", "ashbyhq.com", "myworkdayjobs.com", "smartrecruiters.com",
              "icims.com", "workable.com", "accounts.google.com"}
    return sorted(h for h in hosts if h)


_COVER_LETTER = re.compile(r"cover ?letter|motivation(al)? letter", re.I)


def _maybe_cover_letter(ctx: dict[str, Any], page: dict[str, Any]) -> None:
    """A cover-letter upload on this page and no letter on file → write a grounded one (per settings)."""
    if ctx.get("cover_letter_checked") or (ctx.get("documents") or {}).get("cover_letter"):
        return
    fields = [f for f in page.get("fields", [])
              if f.get("type") == "file" and _COVER_LETTER.search(f.get("label", ""))]
    if not fields:
        return
    ctx["cover_letter_checked"] = True
    policy = cover_letter_policy_step(ctx["candidate_id"])
    if policy == "never" or (policy == "when_required" and not any(f.get("required") for f in fields)):
        return
    doc_id = cover_letter_step(ctx)
    if doc_id:
        ctx.setdefault("documents", {})["cover_letter"] = doc_id
        ctx["generated_cover_letter_id"] = doc_id


def _complete_page(ctx, ctr, runner, page, extra):
    """Resolve → ask the human for gaps → fill → verify (retry once with site errors)."""
    _maybe_cover_letter(ctx, page)
    error_hints: dict[str, str] = {}
    fill: dict[str, Any] = {}
    plan: dict[str, Any] = {}
    page_after = page
    # Values already filled in earlier passes. Some fields vanish once filled (Greenhouse swaps a file input for a
    # filename chip), so a re-resolve of the re-extracted page no longer sees them; keep them in the evidence.
    filled: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    manual: set[str] = set()  # fields on this page the founder filled in the tab themselves
    for attempt in range(3):
        plan = _without(_resolve(ctx, page, extra, error_hints), manual)
        unresolved = [u for u in plan["unresolved"] if u.get("required", True)]
        if unresolved:
            set_state_step(ctx["application_id"], AppState.needs_input.value)
            questions = [{"key": u["key"], "label": u["label"], "type": u["type"], "options": u.get("options", []),
                          "reason": u.get("reason", ""), "suggestion": u.get("suggestion")} for u in unresolved]
            # the tab is the founder's while they answer: they may type it there instead (e.g. an OTP)
            fire_runner(ctr, ctx["candidate_id"], f"focus-q{page.get('page_index', 0)}-{attempt}", TaskType.focus,
                        f"app:{ctx['application_id']}:{ctx['attempt']}", {})
            ans = ask_human(ctr, ctx["candidate_id"], ctx["application_id"], "missing_answer",
                            f"{len(questions)} question(s) for {ctx['company']}",
                            {"job": _job(ctx), "questions": questions, "can_fill_in_browser": True})
            if ans is None:
                return None, None, page
            if ans.get("in_browser"):
                # "I filled these in the browser": leave those fields alone, remember nothing
                manual.update(q["key"] for q in questions)
            else:
                save_answers_step(ctx, questions, ans)
                extra.update(ans.get("answers", {}))
            set_state_step(ctx["application_id"], AppState.in_progress.value)
            plan = _without(_resolve(ctx, page, extra, error_hints), manual)
            if any(u.get("required", True) for u in plan["unresolved"]):
                continue
        res = runner(f"fill-p{page.get('page_index', 0)}", TaskType.fill, {"plan": plan, "files": _files_for(ctx, plan)},
                     timeout_s=600)
        if not res.get("ok"):
            return None, {"error": f"fill failed: {res.get('error')}"}, page
        fill = res["data"]["result"]
        fill["_artifacts"] = res.get("artifacts", [])
        page_after = fill.get("page") or page
        _carry_forward(plan, fill, filled)
        bad = {r["key"]: r.get("error", "") for r in fill["results"] if not r["ok"]}
        page_errors = blocking_errors((fill.get("page") or {}).get("errors", []))
        if not bad and not page_errors:
            return plan, fill, page_after
        if attempt == 2:
            break
        # re-resolve failing fields with the site's feedback; extra keys force a fresh answer
        error_hints = {k: (v or "; ".join(page_errors)) for k, v in bad.items()} or {
            f["key"]: "; ".join(page_errors) for f in (fill.get("page") or {}).get("fields", [])
            if f.get("required") and not f.get("current_value")}
        page = page_after
    return plan, fill, page_after


def _without(plan: dict[str, Any], manual: set[str]) -> dict[str, Any]:
    """Drop fields the founder filled in the browser: JobOS neither asks about them again nor overwrites them."""
    if manual:
        plan["values"] = [v for v in plan.get("values", []) if v["key"] not in manual]
        plan["unresolved"] = [u for u in plan.get("unresolved", []) if u["key"] not in manual]
    return plan


def _carry_forward(plan: dict[str, Any], fill: dict[str, Any],
                   filled: dict[str, tuple[dict[str, Any], dict[str, Any]]]) -> None:
    """Merge successfully filled values from earlier passes into this pass's plan/results (and remember this
    pass's), so the final evidence and gate facts cover every field we filled on this page."""
    results = {r["key"]: r for r in fill.get("results", [])}
    in_plan = {v["key"] for v in plan.get("values", [])}
    for key, (value, result) in filled.items():
        if key not in in_plan:
            plan["values"].append(value)
            if key not in results:
                fill["results"].append(result)
    for v in plan.get("values", []):
        r = results.get(v["key"])
        if r is not None and r.get("ok"):
            filled[v["key"]] = (v, r)


def _replay(ctx, runner, pages, plans) -> str:
    res = runner("replay-open", TaskType.open_page, {"url": ctx["apply_url"]})
    if not res.get("ok"):
        return f"replay open failed: {res.get('error')}"
    if res["data"]["page"].get("kind") == "job_description":
        res = runner("replay-apply", TaskType.click, {"button_kind": "apply"})
    for i, plan in enumerate(plans):
        r = runner(f"replay-fill-{i}", TaskType.fill, {"plan": plan, "files": _files_for(ctx, plan)},
                   timeout_s=600)
        if not r.get("ok") or any(not x["ok"] for x in r["data"]["result"]["results"]):
            return "replay after review did not reproduce the form; please re-run"
        if i < len(plans) - 1:
            r = runner(f"replay-next-{i}", TaskType.click, {"button_kind": "next"})
            if not r.get("ok"):
                return "replay could not advance pages"
    return ""


def _review_documents(ctx: dict[str, Any]) -> dict[str, Any]:
    t = ctx.get("tailored") or {}
    return {
        "resume": {"document_id": ctx.get("resume_document_id", ""), "filename": ctx.get("resume_filename", ""),
                   "tailored": bool(t), "reworded": t.get("reworded", 0), "rejected": t.get("rejected", 0)},
        "cover_letter_id": ctx.get("generated_cover_letter_id", ""),
    }


def _review_pages(pages: list[dict[str, Any]], plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for page, plan in zip(pages, plans, strict=False):
        labels = {f["key"]: f["label"] for f in page.get("fields", [])}
        out.append({"url": page.get("url"), "fields": [
            {"label": labels.get(v["key"], v["key"]), "value": v.get("value") if v.get("value") is not None else
             ("(file)" if v.get("file_ref") else None), "source": v["source"], "confidence": v.get("confidence")}
            for v in plan["values"]]})
    return out


def enqueue_application(app_id: str, company: str, workflow_id: str) -> None:
    """Enqueue on the apply queue, partitioned per company (one at a time per employer)."""
    from dbos import SetEnqueueOptions, SetWorkflowID

    from .runtime import APPLY_QUEUE

    apply_queue = DBOS.retrieve_queue(APPLY_QUEUE)
    assert apply_queue is not None
    with SetWorkflowID(workflow_id), \
            SetEnqueueOptions(queue_partition_key=company.lower() or "default"):
        apply_queue.enqueue(application_workflow, app_id)


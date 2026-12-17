"""Spec 0003 P0: link intake, site families, single-job reading, LinkedIn resolution, consent rules."""

from __future__ import annotations

import json
import uuid
from collections import Counter
from pathlib import Path

import pytest

from jobos.forms.taxonomy import Ctx, consent_kind, map_field, needs_founder_consent
from jobos.services.link_resolver import resolve_from_browser
from jobos.services.links import parse_links
from jobos.sources.single_job import job_from_json_ld, json_ld_postings
from jobos.sources.sites import canonical_url, site_family
from jobos_common.forms import FieldType, FormField
from jobos_common.profile import MasterProfile
from jobos_common.runner import ApplyCandidate, ResolveLinkData

PASTE = (Path(__file__).parent / "fixtures" / "links_paste_2026-12-03.txt").read_text()


# ----------------------------------------------------------------------------------- intake (AC1)

def test_founders_paste_becomes_62_links_with_types_and_tags():
    parsed = parse_links(PASTE)
    assert len(parsed.links) == 62
    types = Counter(p.link_type for p in parsed.links)
    assert types["linkedin"] == 37
    assert types["workday"] == 4
    assert types["oracle_hcm"] == 3
    assert types["eightfold"] == 3  # Microsoft x2 + PayPal
    assert types["google_careers"] == 2
    assert types["ripplehire"] == 2
    for fam in ("greenhouse", "lever", "workable", "apple_jobs", "jobvite", "turbohire", "avature", "breezy",
                "zoho_recruit"):
        assert types[fam] == 1, fam
    assert parsed.links[0].tags == ["Internships"]
    assert parsed.links[17].tags == ["Full-time / New Grad"]
    assert parsed.links[-1].tags == ["Additional links"]


def test_parse_handles_messy_text_and_repeats():
    text = ("Check these out!! (https://jobs.lever.co/acme/abc-123).\n"
            "Also https://www.linkedin.com/jobs/view/1234567/?refId=xyz&trackingId=abc, and again\n"
            "https://www.linkedin.com/jobs/view/1234567 and www.example.com/careers/job/9?utm_source=wa")
    parsed = parse_links(text)
    assert [p.canonical_url for p in parsed.links] == [
        "https://jobs.lever.co/acme/abc-123",
        "https://www.linkedin.com/jobs/view/1234567",
        "https://www.example.com/careers/job/9",
    ]
    assert parsed.duplicates_in_text == 1
    assert parsed.links[0].raw_url == "https://jobs.lever.co/acme/abc-123"  # closing bracket and dot trimmed


@pytest.mark.parametrize(("url", "canon"), [
    ("https://www.linkedin.com/jobs/view/senior-dev-at-acme-4496027950/?trk=x", "https://www.linkedin.com/jobs/view/4496027950"),
    ("https://www.linkedin.com/jobs/search/?currentJobId=4496027950&keywords=x", "https://www.linkedin.com/jobs/view/4496027950"),
    # RippleHire keeps the job in the fragment and the company in `token`
    ("https://paytm.ripplehire.com/candidate/?token=VI4M&source=CAREERSITE#detail/job/842190",
     "https://paytm.ripplehire.com/candidate?token=VI4M#detail/job/842190"),
    ("https://Jobs.Lever.co/hevodata/21fb/?lever-origin=applied", "https://jobs.lever.co/hevodata/21fb"),
    # Eightfold needs `domain` to know the company; it must survive
    ("https://paypal.eightfold.ai/careers/job/274923420765?hl=en-US&domain=paypal.com",
     "https://paypal.eightfold.ai/careers/job/274923420765?domain=paypal.com"),
])
def test_canonical_url(url, canon):
    assert canonical_url(url) == canon


def test_unknown_sites_are_unknown():
    assert site_family("https://www.infinite-convergence.com/Job-SE_B") == "unknown"
    assert site_family("https://careers.nttdata.com/global/en/job/NTT1GLOBALR147641EXTERNALENGLOBAL/x") == "phenom"


# ------------------------------------------------------------------------------- JSON-LD reading

JSON_LD_PAGE = """<html><head><script type="application/ld+json">
{"@context":"https://schema.org","@graph":[{"@type":"Organization","name":"x"},
 {"@type":"JobPosting","title":"Software Engineer I","hiringOrganization":{"@type":"Organization","name":"Acme Labs"},
  "jobLocation":[{"@type":"Place","address":{"addressLocality":"Bengaluru","addressRegion":"KA","addressCountry":"IN"}}],
  "datePosted":"2026-11-30","validThrough":"2099-01-01T00:00:00Z","description":"<p>Build <b>things</b></p>"}]}
</script></head><body></body></html>"""


def test_job_from_json_ld():
    nodes = json_ld_postings(JSON_LD_PAGE)
    assert len(nodes) == 1
    job = job_from_json_ld(nodes[0], "https://careers.acme.com/job/1?utm_source=x")
    assert job is not None
    assert (job.title, job.company_name, job.countries) == ("Software Engineer I", "Acme Labs", ["IN"])
    assert job.description_text == "Build things"
    assert job.source == "link" and job.source_job_id == "https://careers.acme.com/job/1"
    assert not job.raw["closed"]


def test_expired_json_ld_is_closed():
    node = json_ld_postings(JSON_LD_PAGE)[0] | {"validThrough": "2020-01-01"}
    job = job_from_json_ld(node, "https://careers.acme.com/job/1")
    assert job is not None and job.raw["closed"]


# --------------------------------------------------------------------------- LinkedIn (AC3)

def _li(signals: dict, external: str = "", details: dict | None = None) -> ResolveLinkData:
    return ResolveLinkData(final_url="https://www.linkedin.com/jobs/view/4496027950/", title="x", text="page",
                           external_apply_url=external, signals=signals,
                           details=details or {"title": "SDE Intern", "company": "Acme", "location": "Bengaluru, India",
                                               "description": "About the job ..."},
                           apply_candidates=[ApplyCandidate(text="Apply", kind="apply")])


def test_linkedin_external_apply_resolves_to_employer_site():
    res = resolve_from_browser("https://www.linkedin.com/jobs/view/4496027950/",
                               _li({"external_apply": True}, external="https://acme.wd5.myworkdayjobs.com/Ext/job/X_1"),
                               None)
    assert res.outcome == "resolved" and res.job is not None
    assert res.job.apply_url == "https://acme.wd5.myworkdayjobs.com/Ext/job/X_1"
    assert res.job.ats == "workday"
    assert res.job.url == "https://www.linkedin.com/jobs/view/4496027950"
    assert (res.job.title, res.job.company_name, res.job.countries) == ("SDE Intern", "Acme", ["IN"])


def test_linkedin_easy_apply_only_is_reported():
    res = resolve_from_browser("https://www.linkedin.com/jobs/view/1234567/", _li({"easy_apply": True}), None)
    assert res.outcome == "easy_apply_only" and res.job is not None
    assert "Easy Apply" in res.reason


@pytest.mark.parametrize("signals", [{"checkpoint": True}, {"login_wall": True}])
def test_linkedin_security_check_or_login_pauses(signals):
    res = resolve_from_browser("https://www.linkedin.com/jobs/view/1234567/", _li(signals), None)
    assert res.outcome == "checkpoint" and res.job is None


def test_closed_page_is_skipped():
    res = resolve_from_browser("https://www.linkedin.com/jobs/view/1234567/", _li({"closed": True}), None)
    assert res.outcome == "closed"


# ------------------------------------------------------------------------- consent policy (AC8)

def _ctx(**consent: str) -> Ctx:
    return Ctx(profile=MasterProfile.model_construct(), consent={"site_terms": "agree", "background_check": "ask",
                                                                "arbitration": "ask", "restrictive_covenant": "ask",
                                                                **consent})


def _box(label: str, kind: FieldType = FieldType.checkbox, options: list[str] | None = None) -> FormField:
    return FormField(key="k", label=label, type=kind, required=True, options=options or [])


@pytest.mark.parametrize(("label", "kind"), [
    ("I have read and agree to the Privacy Notice", "privacy"),
    ("I certify that the information provided is true and complete", "truthfulness"),
    ("I agree to the Terms and Conditions of this careers site", "site_terms"),
    ("I agree to the Mutual Arbitration Agreement and waive my right to a jury trial", "arbitration"),
    ("I consent to a background check, including criminal history", "background_check"),
    ("I agree to sign a non-compete agreement", "restrictive_covenant"),
])
def test_consent_kinds(label, kind):
    assert consent_kind(_box(label)) == kind


def test_arbitration_wins_over_site_terms():
    assert consent_kind(_box("I agree to the terms and conditions, including binding arbitration")) == "arbitration"


def test_binding_agreements_are_never_ticked_by_default():
    ctx = _ctx()
    arb = _box("I agree to the Mutual Arbitration Agreement")
    assert needs_founder_consent(ctx, arb) == "arbitration"
    assert map_field(ctx, arb) is None
    privacy = _box("I acknowledge the Privacy Policy")
    assert needs_founder_consent(ctx, privacy) is None
    filled = map_field(ctx, privacy)
    assert filled is not None and filled.value is True and filled.source_ref == "consent:privacy"


def test_founder_can_pre_approve_a_kind():
    ctx = _ctx(arbitration="agree")
    arb = _box("I agree to the Mutual Arbitration Agreement")
    assert needs_founder_consent(ctx, arb) is None
    filled = map_field(ctx, arb)
    assert filled is not None and filled.value is True and filled.source_ref == "consent:arbitration"


def test_background_check_question_with_options_is_asked():
    q = _box("Do you consent to a background check?", FieldType.radio, ["Yes", "No"])
    assert needs_founder_consent(_ctx(), q) == "background_check"


def test_resolver_asks_founder_for_binding_agreement(session):
    from jobos.forms.resolver import ResolveContext, resolve_page
    from jobos_common.forms import FormPage

    page = FormPage(url="https://x.test/apply", fields=[_box("I agree to the Arbitration Agreement")])
    rc = ResolveContext(profile=MasterProfile.model_construct(), candidate_id=uuid.uuid4(), job_title="SDE",
                        company="Acme", job_countries=["IN"], consent=_ctx().consent or {})
    out = resolve_page(session, None, page, rc)
    assert out.plan.values == []
    assert len(out.plan.unresolved) == 1
    assert "arbitration" in out.plan.unresolved[0].reason


def test_store_job_touches_only_that_job(session):
    """Unlike a board crawl, importing one link must not close the company's other jobs."""
    from jobos.db.models import Job
    from jobos.services.link_resolver import store_job
    from jobos.sources.base import NormalizedJob

    token = f"acme{uuid.uuid4().hex[:6]}"
    other = Job(company_name="Acme", source="greenhouse", source_job_id=f"{token}:1", url="u", apply_url="u",
                title="Other", title_norm="other", fingerprint="f")
    session.add(other)
    session.flush()
    nj = NormalizedJob(source="greenhouse", source_job_id=f"{token}:2", company_name="Acme", board_token=token,
                       url="https://job-boards.greenhouse.io/x/jobs/2", apply_url="https://a", ats="greenhouse",
                       title="SDE")
    job = store_job(session, nj, "https://job-boards.greenhouse.io/x/jobs/2")
    again = store_job(session, nj, "https://job-boards.greenhouse.io/x/jobs/2")
    assert job.id == again.id
    assert job.raw["board_token"] == token and job.raw["via_link"]
    session.refresh(other)
    assert other.closed_at is None


def test_batch_marks_links_pasted_before_as_duplicates(session):
    from jobos.services.candidates import get_or_create_default_candidate
    from jobos.services.links import create_batch

    cand = get_or_create_default_candidate(session)
    url = f"https://jobs.lever.co/acme/{uuid.uuid4()}"
    first, _ = create_batch(session, cand.id, f"one: {url}", {})
    second, parsed = create_batch(session, cand.id, f"again {url}?lever-source=x", {})
    session.flush()
    from sqlalchemy import select

    from jobos.db.models import LinkItem

    items = session.scalars(select(LinkItem).where(LinkItem.batch_id == second.id)).all()
    assert len(parsed.links) == 1 and items[0].state == "duplicate"
    forced, _ = create_batch(session, cand.id, url, {"force": True})
    session.flush()
    assert session.scalars(select(LinkItem).where(LinkItem.batch_id == forced.id)).one().state == "new"
    assert first.id != second.id


def test_settings_defaults_round_trip():
    from jobos.domain.settings import CandidateSettings

    st = CandidateSettings.model_validate(json.loads(CandidateSettings().model_dump_json()))
    assert st.consent.arbitration == "ask" and st.consent.site_terms == "agree"
    assert st.links.linkedin_daily_cap == 60 and st.links.account_creation == "always"


def test_link_health_counts_unattended_and_human_steps(session):
    from jobos.db.models import Application, Intervention, Job, LinkItem
    from jobos.services.candidates import get_or_create_default_candidate
    from jobos.services.links import create_batch, link_health

    cand = get_or_create_default_candidate(session)
    fam = f"fam{uuid.uuid4().hex[:6]}"  # unique family, so rows from other tests don't count
    batch, _ = create_batch(session, cand.id, "\n".join(f"https://x{n}.test/job/{uuid.uuid4()}" for n in range(3)),
                            {"force": True})
    session.flush()
    items = session.query(LinkItem).filter(LinkItem.batch_id == batch.id).order_by(LinkItem.position).all()
    for n, it in enumerate(items):
        it.apply_family = fam
        if n == 2:
            it.state, it.reason = "skipped", "closed: the posting says it is no longer accepting applications"
            continue
        job = Job(company_name="Acme", source="link", source_job_id=f"{fam}:{n}", url="u", apply_url="u",
                  title="SDE", title_norm="sde", fingerprint=f"{fam}{n}")
        session.add(job)
        session.flush()
        app = Application(candidate_id=cand.id, job_id=job.id, state="ready_for_review", dry_run=True,
                          outcome="dry_run_complete", cost_usd=0.02)
        session.add(app)
        session.flush()
        it.job_id, it.application_id = job.id, app.id
        if n == 1:  # needed a human answer on the way
            session.add(Intervention(candidate_id=cand.id, application_id=app.id, workflow_id="w", topic="t",
                                     kind="missing_answer", title="q"))
    session.flush()
    row = next(r for r in link_health(session, cand.id) if r["family"] == fam)
    assert row["links"] == 3 and row["resolved"] == 2 and row["skipped"] == 1 and row["attempts"] == 2
    assert row["reached_review"] == 2 and row["unattended"] == 1 and row["unattended_pct"] == 50
    assert row["human_steps_per_app"] == 0.5 and row["cost_per_app"] == 0.02
    assert row["top_failures"] == ["closed"]


def test_rate_limited_spa_is_retried_not_reported_missing():
    """Workday answers 429 from its job API and then renders "page doesn't exist": that is not a missing job."""
    from jobos.services.link_resolver import resolve_from_browser

    url = "https://cisco.wd5.myworkdayjobs.com/Cisco_Careers/job/Bangalore-India/Software-Engineer_2029326-1"
    text = "Careers | Sign In | The page you are looking for doesn't exist. | Search for Jobs"
    busy = ResolveLinkData(final_url=url, title="Careers", text=text,
                           signals={"rate_limited": True, "missing": True, "closed": False})
    assert resolve_from_browser(url, busy, None).outcome == "rate_limited"
    gone = ResolveLinkData(final_url=url, title="Careers", text=text,
                           signals={"rate_limited": False, "missing": True, "closed": False})
    assert resolve_from_browser(url, gone, None).outcome == "not_found"


def test_missing_signal_defers_to_job_data_on_the_page():
    from jobos.services.link_resolver import resolve_from_browser

    url = "https://careers.example.com/job/42"
    ld = ('{"@type": "JobPosting", "title": "SDE", "hiringOrganization": {"name": "Acme"}, '
          '"jobLocation": {"address": {"addressCountry": "IN"}}}')
    data = ResolveLinkData(final_url=url, title="SDE", text="SDE at Acme. Page not found? Never.", json_ld=[ld],
                           signals={"missing": True})
    res = resolve_from_browser(url, data, None)
    assert res.outcome == "resolved" and res.job is not None and res.job.title == "SDE"


def test_google_careers_reads_the_selected_job_not_the_list():
    from jobos.services.link_resolver import resolve_from_browser

    url = ("https://www.google.com/about/careers/applications/jobs/results/"
           "101733892083327686-software-engineer-ii-full-stack")
    text = ("Jobs Search Results\nData Center Metro Electrical Engineer\n\nAmarillo, TX, USA\n\n"
            "Showing 1 to 20 of 2831 rows\nSoftware Engineer II, Full Stack\nshare\n"
            "Share Software Engineer II, Full Stack\ncorporate_fare\nGoogle\nplace\n"
            "Bengaluru, Karnataka, India; Hyderabad, Telangana, India; +1 more\nbar_chart\nEarly\nApply\n"
            "Minimum qualifications:\nBachelor's degree")
    res = resolve_from_browser(url, ResolveLinkData(final_url=url, title="x", text=text), None)
    assert res.outcome == "resolved" and res.job is not None
    assert (res.job.title, res.job.company_name) == ("Software Engineer II, Full Stack", "Google")
    assert res.job.locations == ["Bengaluru, Karnataka, India", "Hyderabad, Telangana, India"]
    assert res.job.countries == ["IN"]


def test_email_only_apply_is_recognised():
    from jobos.services.link_resolver import resolve_from_browser
    from jobos_common.runner import ApplyCandidate

    url = "https://www.infinite-convergence.com/Job-SE_B"
    data = ResolveLinkData(final_url=url, title="Software Engineer", text="Software Engineer ... Apply Contact Us",
                           apply_candidates=[ApplyCandidate(text="Apply", kind="apply",
                                                            href="mailto:jobs@example.com?subject=Application")])
    res = resolve_from_browser(url, data, None)
    assert res.outcome == "email_apply" and "jobs@example.com" in res.reason


def test_restarted_runner_finishes_its_orphaned_tasks(session):
    """A runner that comes back after a restart can't finish what its old process held: fail those fast as
    session_lost (so the application restarts in a fresh tab), and never re-run a submit."""
    from datetime import UTC, datetime

    from jobos.db.models import Runner, RunnerTaskRecord
    from jobos.services import runner_gateway as rg
    from jobos.services.candidates import get_or_create_default_candidate

    cand = get_or_create_default_candidate(session)
    runner = Runner(candidate_id=cand.id, name="t", token_hash=uuid.uuid4().hex)
    session.add(runner)
    session.flush()
    rows = []
    for ttype in ("fill", "submit"):
        t = RunnerTaskRecord(idempotency_key=uuid.uuid4().hex, candidate_id=cand.id, workflow_id="wf", topic="t",
                             type=ttype, session_id="s", payload={}, timeout_s=600, status="leased",
                             runner_id=runner.id, leased_at=datetime.now(UTC))
        session.add(t)
        rows.append(t)
    session.flush()
    woken = rg.orphan_leases(session, runner)
    assert len(woken) == 2
    fill, submit = rows
    assert fill.status == "done" and fill.result["error_kind"] == "session_lost"
    assert submit.status == "expired" and submit.result["error_kind"] == "fatal"


def test_out_of_credit_is_a_pause_not_a_failure():
    from jobos.llm.base import BudgetExceeded
    from jobos.llm.openrouter import _out_of_credit

    assert _out_of_credit({"message": "Key limit exceeded (total limit). Manage it using https://x", "code": 403})
    assert _out_of_credit({"message": "Insufficient credits", "code": 402})
    assert not _out_of_credit({"message": "Provider returned error", "code": 400})
    from jobos.llm.base import CreditExhausted

    assert issubclass(CreditExhausted, BudgetExceeded)  # so every budget wait also covers it


def test_linkedin_facts_from_tab_title_without_ai():
    from jobos.services.link_resolver import resolve_from_browser

    url = "https://www.linkedin.com/jobs/view/4496027950/"
    text = ("Home\nJobs\nBank of America\n\nSoftware Engineer- Apprentice \n\n"
            "Hyderabad, Telangana, India · 4 days ago · Over 100 people clicked apply\n\nAbout the job\n...")
    data = ResolveLinkData(final_url=url, title="Software Engineer- Apprentice | Bank of America | LinkedIn",
                           text=text, details={"title": "", "company": "", "location": "", "description": ""},
                           external_apply_url="https://careers.bankofamerica.com/job/1",
                           signals={"external_apply": True})
    res = resolve_from_browser(url, data, None)  # no gateway: must not need the AI
    assert res.outcome == "resolved" and res.job is not None
    assert (res.job.title, res.job.company_name) == ("Software Engineer- Apprentice", "Bank of America")
    assert res.job.locations == ["Hyderabad, Telangana, India"]

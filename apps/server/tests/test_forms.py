from __future__ import annotations

import json
from pathlib import Path

import pytest

from jobos.domain.settings import CandidateSettings
from jobos.forms.answer_bank import find_candidates, save_answer
from jobos.forms.gate import evaluate_gate, gate_token, verify_gate_token
from jobos.forms.resolver import ResolveContext, resolve_page
from jobos.forms.taxonomy import Ctx, map_field
from jobos.llm import TruncatedOutput
from jobos.llm.fake import FakeProvider
from jobos.llm.gateway import LLMGateway
from jobos.services.candidates import get_or_create_default_candidate
from jobos.services.profile_import import build_profile
from jobos_common.forms import (
    FieldResult,
    FieldType,
    FillPlan,
    FillResult,
    FillValue,
    FormField,
    FormPage,
    ValueSource,
)
from jobos_common.profile import MasterProfile

PROFILE = MasterProfile.model_validate(json.loads((Path(__file__).parent / "fixtures/fake_profile.json").read_text()))


def f(key: str, label: str, type: FieldType = FieldType.text, options: list[str] | None = None, required: bool = True):
    return FormField(key=key, label=label, type=type, options=options or [], required=required)


def test_taxonomy_maps_identity_and_presets() -> None:
    ctx = Ctx(profile=PROFILE, resume_document_id="doc1")
    assert map_field(ctx, f("a", "First Name")).value == "Aarav"
    assert map_field(ctx, f("b", "Email", FieldType.email)).value == "aarav.mehta@example.com"
    assert map_field(ctx, f("c", "LinkedIn Profile")).value.endswith("aarav-mehta-example")
    assert map_field(ctx, f("d", "Country", FieldType.select, ["United States +1", "India +91"])).value == "India +91"
    eeo = map_field(ctx, f("e", "Gender", FieldType.select, ["Male", "Female", "I don't wish to answer"]))
    assert eeo.value == "I don't wish to answer" and eeo.source == ValueSource.preset
    assert map_field(ctx, f("g", "Resume/CV", FieldType.file)).file_ref == "doc1"
    # a single-option select that is not an acknowledgement must NOT be auto-chosen
    assert map_field(ctx, f("h", "Which office?", FieldType.select, ["London"])) is None
    ack = map_field(ctx, f("i", "By submitting I acknowledge the policy", FieldType.select, ["Acknowledge/Confirm"]))
    assert ack.value == "Acknowledge/Confirm"


def _gateway(fake: FakeProvider) -> LLMGateway:
    return LLMGateway({"fake": fake}, default_route="fake:test")


def test_resolver_validates_llm_output(session) -> None:
    cand = get_or_create_default_candidate(session)
    fake = FakeProvider()
    fake.on("form.resolve", lambda req: {"fields": [
        {"key": "q1", "action": "fill", "value": "Maybe", "source": "profile", "confidence": 0.99},  # not an option
        {"key": "q2", "action": "fill", "value": "I love it", "source": "generated", "fact_ids": ["nope"], "confidence": 0.9},
        {"key": "q3", "action": "fill", "value": "Yes", "source": "profile", "fact_ids": ["w1"], "confidence": 0.5},
        {"key": "q4", "action": "fill", "value": "3-5 years", "source": "profile", "fact_ids": ["w1"], "confidence": 0.9},
    ]})
    page = FormPage(url="https://x", fields=[
        f("q1", "Will you relocate?", FieldType.radio, ["Yes", "No"]),
        f("q2", "Why us?", FieldType.textarea),
        f("q3", "Do you know Go?", FieldType.radio, ["Yes", "No"]),
        f("q4", "Python experience", FieldType.select, ["0-1 years", "3-5 years"]),
    ])
    rc = ResolveContext(profile=PROFILE, candidate_id=cand.id, job_title="SWE", company="Acme", job_countries=["IN"])
    out = resolve_page(session, _gateway(fake), page, rc)
    assert [v.key for v in out.plan.values] == ["q4"]
    reasons = {u.key: u.reason for u in out.plan.unresolved}
    assert "not one of the options" in reasons["q1"]
    assert "citations" in reasons["q2"]
    assert "low confidence" in reasons["q3"]


def test_answer_bank_reuse_without_llm(session) -> None:
    cand = get_or_create_default_candidate(session)
    save_answer(session, cand.id, "What is your notice period?", "30 days")
    assert find_candidates(session, cand.id, "What is your notice period? *")[0].value == "30 days"
    fake = FakeProvider()
    page = FormPage(url="https://x", fields=[f("n", "What is your notice period?")])
    rc = ResolveContext(profile=PROFILE, candidate_id=cand.id, job_title="SWE", company="Acme", job_countries=["IN"])
    out = resolve_page(session, _gateway(fake), page, rc)
    assert out.plan.values[0].value == "30 days" and out.plan.values[0].source == ValueSource.answer_bank
    assert fake.calls == []  # no LLM call needed


@pytest.mark.parametrize(("saved", "label"), [
    ("How many LeetCode problems have you solved?", "LeetCode"),  # short label inside a longer question
    ("Expected salary", "Expected salary (USD)"),  # saved question inside a longer label
    ("What was your Class 12th percentage?", "What was your Class 10th percentage?"),  # one character apart
    ("Years of experience with C++", "Years of experience with C#"),
    ("Expected CTC (\u20b9)", "Expected CTC ($)"),
])
def test_looser_answer_matches_are_judged_not_auto_filled(session, saved: str, label: str) -> None:
    cand = get_or_create_default_candidate(session)
    save_answer(session, cand.id, saved, "saved-value")
    page = FormPage(url="https://x", fields=[f("q", label)])
    rc = ResolveContext(profile=PROFILE, candidate_id=cand.id, job_title="SWE", company="Acme", job_countries=["IN"])
    fake = FakeProvider()
    fake.on("form.resolve", lambda req: {"fields": [{"key": "q", "action": "ask", "confidence": 0.0}]})
    out = resolve_page(session, _gateway(fake), page, rc)
    assert out.plan.values == [] and fake.calls  # the model decides; nothing is filled behind its back
    session.rollback()


def test_same_question_wins_over_looser_matches(session) -> None:
    cand = get_or_create_default_candidate(session)
    for i in range(4):
        save_answer(session, cand.id, f"Preferred shift timing option {i}", "other", scope="company", scope_ref="acme")
    save_answer(session, cand.id, "Preferred shift", "Day")
    best = find_candidates(session, cand.id, "preferred  shift: *", company="Acme")[0]
    assert best.exact and best.value == "Day"
    session.rollback()


@pytest.mark.parametrize("cut_off", [{"finish_reason": "length"}, {"output_tokens": 48_000}])
def test_profile_import_rejects_cut_off_output(cut_off: dict) -> None:
    class CutOff(FakeProvider):
        def complete(self, request, model):
            resp = super().complete(request, model)  # parses fine, as when the provider closes the JSON
            if "finish_reason" in cut_off:
                resp.raw["finish_reason"] = cut_off["finish_reason"]
            else:
                resp.output_tokens = cut_off["output_tokens"]
            return resp

    fake = CutOff()
    with pytest.raises(TruncatedOutput):
        build_profile(_gateway(fake), "career document " * 20)
    assert len(fake.calls) == 1  # no paid retry that would hit the same limit


def test_form_prompt_sends_each_fact_once_and_keeps_every_citable_id() -> None:
    import json as _json

    from jobos.forms.resolver import _compact_profile

    data = _compact_profile(PROFILE)
    blob = _json.dumps(data, ensure_ascii=False)
    for item in [*PROFILE.work, *PROFILE.projects]:
        for h in item.highlights:
            assert blob.count(_json.dumps(h.text, ensure_ascii=False)) == 1
    assert all(f'"{fid}"' in blob for fid in PROFILE.fact_index())
    assert data["work_authorization"] and "needs_sponsorship" in data["work_authorization"][0]
    assert "willing_to_relocate" in data["preferences"]
    assert sorted(n.removesuffix(" (stretch)") for ns in data["skills"].values() for n in ns) == sorted(
        s.name for s in PROFILE.skills)


def test_anthropic_provider_builds_requests_and_prices_usage() -> None:
    from contextlib import nullcontext
    from types import SimpleNamespace as NS

    from jobos.llm.anthropic_provider import AnthropicProvider
    from jobos.llm.base import LLMMessage, LLMRequest

    sent: list[dict] = []

    def stream(**params):
        sent.append(params)
        usage = NS(input_tokens=1_000, output_tokens=100, cache_creation_input_tokens=0,
                   cache_read_input_tokens=10_000)
        msg = NS(id="m", model=params["model"], stop_reason="max_tokens", usage=usage,
                 content=[NS(type="thinking"), NS(type="text", text="{}")])
        return nullcontext(NS(get_final_message=lambda: msg))

    provider = AnthropicProvider("k", client=NS(beta=NS(messages=NS(stream=stream))))
    request = LLMRequest(task="job.match", max_tokens=700, temperature=0.1, messages=[
        LLMMessage(role="system", content="rules"),
        LLMMessage(role="user", content="fields", cached_prefix="P" * 5000)])
    out = provider.complete(request, "anthropic/claude-haiku-5.5")
    body = sent[0]
    assert body["model"] == "claude-haiku-5-5" and body["max_tokens"] == 4000 and "temperature" not in body
    assert body["system"][0]["text"] == "rules" and "fallbacks" not in body
    assert body["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert out.text == "{}" and out.raw["finish_reason"] == "length" and out.input_tokens == 11_000
    assert out.cost_usd == pytest.approx((1_000 * 0.10 + 100 * 0.50 + 10_000 * 0.01) / 1e6)
    provider.complete(request, "claude-sonnet-5-5")
    assert sent[1]["fallbacks"] == "default"


def test_gate_blocks_on_problems_and_signs_tokens() -> None:
    plan = FillPlan(values=[FillValue(key="a", value="x", source=ValueSource.profile)])
    ok = evaluate_gate(plans=[plan], results=[FillResult(results=[FieldResult(key="a", ok=True)])],
                       settings=CandidateSettings(), ats="greenhouse", company="A", countries=[], remote=False,
                       match_score=80, legitimacy=90, submitted_today=0, submitted_company_today=0)
    assert ok.ok and ok.action == "review"
    bad = evaluate_gate(plans=[plan], results=[FillResult(results=[FieldResult(key="a", ok=False, error="x")])],
                        settings=CandidateSettings(), ats="greenhouse", company="A", countries=[], remote=False,
                        match_score=80, legitimacy=90, submitted_today=500, submitted_company_today=0)
    assert not bad.ok and len(bad.problems) == 2
    tok = gate_token("app", 1)
    assert verify_gate_token(tok, "app", 1) and not verify_gate_token(tok, "app", 2)


def test_llm_routing_precedence() -> None:
    fake = FakeProvider()
    g = LLMGateway({"openrouter": fake}, routes={"form": "openrouter:cheap", "form.generate": "openrouter:best"})
    assert g.route("form.resolve")[1] == "cheap"
    assert g.route("form.generate")[1] == "best"
    assert g.route("job.match")[1] == "anthropic/claude-haiku-5.5"


def test_name_variants() -> None:
    p = PROFILE.model_copy(deep=True)
    p.basics.middle_name, p.basics.preferred_name = "Kumar", "Aarav Mehta"
    ctx = Ctx(profile=p)
    assert map_field(ctx, f("a", "Legal First and Last Name")).value == "Aarav Kumar Mehta"
    assert map_field(ctx, f("b", "Preferred First Name")).value == "Aarav"
    assert map_field(ctx, f("c", "Preferred Last Name")).value == "Mehta"


def test_truncated_searchable_list_accepts_profile_value() -> None:
    ctx = Ctx(profile=PROFILE)
    field = f("s", "School", FieldType.select, [f"University {i}" for i in range(300)])
    field.locator["truncated"] = True
    assert map_field(ctx, field).value == "Example Institute of Technology"


def test_required_upload_uses_stored_document_or_asks(session) -> None:
    """A required transcript upload is filled from Documents (by kind), else becomes a question; a user's
    upload answer (doc:<id>) is attached as a file, never typed as text."""
    cand = get_or_create_default_candidate(session)
    fake = FakeProvider()
    page = FormPage(url="https://x", fields=[
        f("t", "Please provide a recent transcript", FieldType.file),
        f("c", "Cover Letter", FieldType.file, required=False),
    ])
    base = dict(profile=PROFILE, candidate_id=cand.id, job_title="SWE", company="Acme", job_countries=["GB"])

    out = resolve_page(session, _gateway(fake), page, ResolveContext(**base))
    assert [u.key for u in out.plan.unresolved] == ["t"] and out.plan.values == []

    out = resolve_page(session, _gateway(fake), page, ResolveContext(**base, documents={"transcript": "doc-1"}))
    assert [(v.key, v.file_ref, v.source) for v in out.plan.values] == [("t", "doc-1", ValueSource.document)]
    assert out.plan.unresolved == []

    out = resolve_page(session, _gateway(fake), page, ResolveContext(**base, extra_answers={"t": "doc:abc"}))
    v = out.plan.values[0]
    assert (v.key, v.value, v.file_ref, v.source_ref) == ("t", None, "abc", "document:user_upload")
    assert fake.calls == []


def test_notices_that_allow_submitting_do_not_block() -> None:
    from jobos.forms.gate import blocking_errors

    notice = "Our location service is temporarily unavailable. You can submit your application without a location."
    assert blocking_errors([notice, "This field is required."]) == ["This field is required."]


def test_openrouter_marks_stable_prefix_cacheable_for_anthropic_only() -> None:
    from jobos.llm.base import LLMMessage
    from jobos.llm.openrouter import _message

    profile = "PROFILE " * 1000
    m = LLMMessage(role="user", content="fields...", cached_prefix=profile)
    a = _message(m, "anthropic/claude-haiku-5.5")
    assert a["content"][0]["cache_control"] == {"type": "ephemeral"} and a["content"][1]["text"] == "fields..."
    o = _message(m, "openai/gpt-5")  # automatic prefix caching: plain text, stable part first
    assert o["content"] == profile + "fields..."
    small = _message(LLMMessage(role="user", content="x", cached_prefix="short"), "anthropic/claude-haiku-5.5")
    assert "cache_control" not in small["content"][0]


def test_cheap_model_failures_escalate_to_the_strong_route_once(session) -> None:
    cand = get_or_create_default_candidate(session)
    cheap, strong = FakeProvider(), FakeProvider()
    cheap.on("form.resolve", lambda req: {"fields": [
        {"key": "q1", "action": "fill", "value": "Maybe", "source": "profile", "confidence": 0.99},  # invalid
        {"key": "q2", "action": "ask", "confidence": 0.0, "question_for_user": "Tea?"},  # needs the human
    ]})
    strong.on("form.resolve.strong", lambda req: {"fields": [
        {"key": "q1", "action": "fill", "value": "Yes", "source": "profile", "fact_ids": ["w1"], "confidence": 0.95},
    ]})
    gw = LLMGateway({"cheap": cheap, "strong": strong}, default_route="strong:big",
                    routes={"form.resolve": "cheap:small"})
    page = FormPage(url="https://x", fields=[f("q1", "Will you relocate?", FieldType.radio, ["Yes", "No"]),
                                              f("q2", "Escalation test: what is your favourite tea?")])
    rc = ResolveContext(profile=PROFILE, candidate_id=cand.id, job_title="SWE", company="Acme", job_countries=["IN"])
    out = resolve_page(session, gw, page, rc)
    assert [(v.key, v.value) for v in out.plan.values] == [("q1", "Yes")]
    assert [u.key for u in out.plan.unresolved] == ["q2"]  # the strong model couldn't answer it either → you
    assert len(cheap.calls) == 1 and len(strong.calls) == 1  # one escalation call covering both fields
    assert "favourite tea" in strong.calls[0].messages[-1].content


def test_prior_employment_answered_from_work_history() -> None:
    ctx = Ctx(profile=PROFILE, company="Acme Labs")
    yes = map_field(ctx, f("q", "Have you ever worked for Acme Labs before?", FieldType.select, ["Yes", "No"]))
    assert yes is not None and yes.value == "Yes"
    ctx = Ctx(profile=PROFILE, company="Figma")
    no = map_field(ctx, f("q", "Have you ever worked for Figma before, as an employee or a contractor/consultant?",
                          FieldType.select, ["Yes", "No"]))
    assert no is not None and no.value == "No"
    assert map_field(ctx, f("q", "Do you have a relative who has worked at Figma?", FieldType.select,
                            ["Yes", "No"])) is None


def test_question_style_labels_map_deterministically() -> None:
    from jobos.forms.taxonomy import plain_label

    assert plain_label("What is your First Name?") == "First Name"
    assert plain_label("What is the best Email to reach you with?") == "Email"
    ctx = Ctx(profile=PROFILE)
    v = map_field(ctx, f("q", "What is your Last Name?"))
    assert v is not None and v.value == PROFILE.basics.last_name
    v = map_field(ctx, f("q", "What is the best Phone Number to reach you with?", FieldType.text))
    assert v is not None and v.source == ValueSource.profile

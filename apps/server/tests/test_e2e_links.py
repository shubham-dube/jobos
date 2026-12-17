"""Spec 0003 P0 end-to-end: paste text with links → each link resolved to one job → dry-run application.

Real API + DBOS + runner + headless browser against the fake site; the LLM is faked.
"""

from __future__ import annotations

import time

import pytest

from .test_e2e_apply import resolve_handler

pytestmark = pytest.mark.browser


def _wait_batch(st, batch_id: str, done, timeout: float = 240):
    end = time.time() + timeout
    data = {}
    while time.time() < end:
        data = st.api.get(f"/api/v1/links/batches/{batch_id}").json()
        if done(data):
            return data
        time.sleep(1)
    raise AssertionError(f"batch not done: {data}")


def test_paste_links_resolves_each_and_applies(e2e_stack) -> None:
    st = e2e_stack
    st.fake.on("form.resolve", resolve_handler)
    st.fake.on("job.extract", lambda req: {"is_job_posting": True, "is_closed": False, "title": "ML Engineer",
                                           "company": "Plain Corp", "locations": ["Remote, US"]})
    text = (f"Jobs from the group chat:\n"
            f"1. {st.site}/link_job.html?utm_source=whatsapp\n"
            f"2. {st.site}/link_plain.html\n"
            f"again: {st.site}/link_job.html\n")
    r = st.api.post("/api/v1/links/batches", json={"text": text, "dry_run": True})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["links"] == 2 and out["repeated_in_text"] == 1

    def answer_questions(app_id: str) -> None:
        # stand-alone: answer what the fake site asks (salary, transcript) as the founder would
        iv = st.open_iv("missing_answer", app_id)
        if not iv:
            return
        answers = {}
        for q in iv["payload"]["questions"]:
            if q["type"] == "file":
                doc = st.api.post("/api/v1/documents", files={"file": ("t.pdf", b"%PDF-1.4 t", "application/pdf")},
                                  data={"kind": "transcript", "label": q["label"]}).json()
                answers[q["key"]] = f"doc:{doc['id']}"
            else:
                answers[q["key"]] = "80000"
        st.api.post(f"/api/v1/interventions/{iv['id']}/answer", json={"answers": answers}).raise_for_status()

    def finished(d):
        apps = [i["application"] for i in d["items"]]
        for a in apps:
            if a and a["state"] == "needs_input":
                answer_questions(a["id"])
        return all(a and a["outcome"] == "dry_run_complete" for a in apps)

    d = _wait_batch(st, out["batch_id"], finished)
    by_title = {i["job"]["title"]: i for i in d["items"]}
    data_eng = by_title["Data Engineer"]  # read from JSON-LD without a browser
    assert data_eng["job"]["company"] == "Linked Corp"
    assert data_eng["resolved"]["via"] == "json_ld"
    assert data_eng["tags"] == ["Jobs from the group chat"]
    ml = by_title["ML Engineer"]  # client-rendered: the runner read it, the (fake) AI extracted the facts
    assert ml["job"]["company"] == "Plain Corp"
    assert ml["resolved"]["via"] == "browser"
    for item in d["items"]:
        assert item["application"]["dry_run"] is True

    # pasting the same link again is recognised as a duplicate (no second application)
    again = st.api.post("/api/v1/links/batches", json={"text": f"{st.site}/link_job.html", "dry_run": True}).json()
    d2 = st.api.get(f"/api/v1/links/batches/{again['batch_id']}").json()
    assert d2["items"][0]["state"] == "duplicate"


def test_single_link_import_is_a_batch_not_a_board_crawl(e2e_stack) -> None:
    st = e2e_stack
    r = st.api.post("/api/v1/jobs/import-url", json={"url": "https://example.invalid/careers/job/42"})
    assert r.status_code == 200, r.text
    assert "batch_id" in r.json()


def test_no_links_is_a_clear_error(e2e_stack) -> None:
    r = e2e_stack.api.post("/api/v1/links/batches", json={"text": "nothing to see here"})
    assert r.status_code == 400

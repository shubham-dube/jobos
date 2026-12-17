# Tasks 0003: Apply to any job link

Each task is small, leaves `main` green, and maps to acceptance criteria. The founder approved the spec and answered
Q1–Q6 on 2026-12-03 (see spec §10).

## P0 Foundations
- [x] T1 — Fix: legal agreements never auto-ticked; classify consent checkboxes (AC8)
- [x] T2 — Fix: duplicate discovery runs (run lock + workflow-id dedupe)
- [x] T3 — Link parser/normaliser/classifier + tests on the founder's 62-link paste (AC1)
- [x] T4 — `link_batches` / `link_items` migration, API, import-url wrapper (AC1)
- [x] T5 — Resolver ladder: `fetch_one` for Greenhouse/Lever/Ashby/Workable/SmartRecruiters/Workday; JSON-LD (AC2)
- [x] T6 — Runner `resolve_link` + Haiku extraction fallback (AC2)
- [x] T7 — LinkedIn resolution with caps, pacing, auto-pause (AC3) — per Q1
- [x] T8 — Dashboard "Apply to links" page + batch table (AC1, AC2)
- [x] T9 — Health panel per site family on /links + CSV (`GET /links/health`), computed from link items,
  applications, events and interventions (no new columns yet; vision steps and runner minutes arrive with P1)
- [ ] T10 — Dry run of the 62 links; report to founder (AC4)
- [x] T10a — Founder feedback 2026-12-03 ("too many links at once; let me finish hard steps myself"):
  - `links.one_at_a_time` (default on): a batch starts the next link only after the current application is
    finished (submitted, failed, skipped, waiting at review, or dry-run done), and never while another application
    is still active.
  - Takeover on stuck (`takeover.on_stuck`, `takeover.max_per_application`): instead of failing and closing the tab,
    the workflow brings the tab to the front, keeps it open (runner `focus` task; held tabs are never closed as idle)
    and opens a `takeover` inbox item. The founder can choose Continue (JobOS re-reads the page and carries on),
    "I submitted it myself", or Give up.
  - Missing answers: "I filled these in the browser — continue". JobOS skips those fields and saves nothing to the
    answer bank.
  - Login and email verification: the tab is brought to the front and the founder types OTP codes straight into the
    page, then taps Done. JobOS never asks for the code itself.

## P1 Engine
- [ ] T11 — Extractor: shadow DOM, popup listboxes, split dates, contenteditable, filechooser uploads
- [ ] T12 — `FormSection` repeaters (work/education/languages) in resolver + filler
- [ ] T13 — Resume-prefill verification
- [ ] T14 — Progress tracker, new page kinds (`review`, `assessment`), step limits
- [ ] T15 — Popup/new-tab adoption in runner sessions
- [ ] T16 — Gateway image parts; `form.vision` routes
- [ ] T17 — `snapshot` + `act_marked` + submit guard; vision step in workflow (AC6)
- [ ] T18 — Takeover state, `focus_tab`, Continue endpoint, needs-you cards (AC7)

## P2 Platforms
- [ ] T19 — Playbook schema + loader + family detection
- [ ] T20 — Workday playbook (AC5)
- [ ] T21 — Gmail API (OAuth) for codes and links (Q5) + `otp` page kind + `fill_code`; email-first sign-in (Oracle)
- [ ] T22 — Oracle HCM playbook (AC5)
- [ ] T23 — Eightfold playbook (AC5)
- [ ] T24 — Google careers playbook; Phenom/SuccessFactors hand-off
- [ ] T25 — Up-front session check before a batch

## P3 Assist
- [ ] T26 — JobOS MCP server (localhost, token, audit) + contract tests
- [ ] T27 — Claude assist in the runner's Chrome profile (Q6): spike report
- [ ] T28 — ORVYN Magic fill uses JobOS answers
- [ ] T29 — Easy-Apply-only jobs automated under ADR-0006 limits (Q2)

## Always
- [ ] T30 — Docs updated (form-filling-engine.md, browser-execution.md, ADR-0019 status, .env.example routes)
- [ ] T31 — Demo evidence per phase (dry-run report, screenshots)

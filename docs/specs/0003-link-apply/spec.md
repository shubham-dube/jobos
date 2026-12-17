# Spec 0003: Apply to any job link (bulk paste → applied)

Status: Approved (2026-12-03) · In progress (P0)
Owner: founder · Workstream: WS-apply · Phase: P2 · PRD: FR-APP-*, FR-ACC-1..3, FR-DISC-3
Related ADRs: 0004 (local runner), 0005 (deterministic-first form engine, submit gate), 0006 (employer ATS first),
0008 (never fabricate), 0014 (learned site recipes), 0016 (sign-in walls), 0017 (no aggregator scraping),
0019 (proposed: universal link apply)

Module docs (the "how", one per part): [modules/](modules/)

| # | Module | One line |
|---|---|---|
| 01 | [Link intake](modules/01-link-intake.md) | Paste any text; every link becomes a tracked item in a batch |
| 02 | [Link resolver](modules/02-link-resolver.md) | Turn each link into one job + the real place to apply (LinkedIn → employer site) |
| 03 | [Universal apply engine](modules/03-universal-apply-engine.md) | Fill any site: better page reading, screenshot-based AI fallback, progress tracking |
| 04 | [Site playbooks](modules/04-site-playbooks.md) | Tuned flows for big platforms: Workday, Oracle, Eightfold, SuccessFactors, Google, … |
| 05 | [Accounts, codes and email](modules/05-accounts-and-verification.md) | Sign-in, account creation, one-time codes and verification links from the inbox |
| 06 | [Human takeover and Claude assist](modules/06-takeover-and-claude-assist.md) | When stuck: the tab waits for you, or Claude in Chrome finishes it using JobOS's answers |
| 07 | [Batch orchestration](modules/07-batch-orchestration.md) | Order, parallelism, pacing, caps, review in bulk |
| 08 | [Measurement and learning](modules/08-measurement-and-learning.md) | Per-site success rate, cost, human touches; recipes learned from every run |

## 1. Problem
The founder finds jobs on LinkedIn, company career sites, referrals and WhatsApp groups, and wants to paste
them into JobOS and have them **applied to automatically**, at volume (target 100+/day), as accurately as possible.
Today JobOS takes one link at a time, accepts only Greenhouse/Lever/Ashby/SmartRecruiters/Workable/Workday and
Google Forms, imports the **whole company board** instead of the one job, and rejects everything else.

The founder's first real batch (2026-12-03, 62 links) shows the gap:

| Where the link points | Links | Today |
|---|---|---|
| LinkedIn job pages | 37 | rejected |
| Workday (Cisco, Visa ×2, Lumine) | 4 | imported (whole board); sign-in path proven, full flow not |
| Oracle Recruiting Cloud (Oracle, ICF ×2) | 3 | rejected |
| Eightfold (Microsoft ×2, PayPal) | 3 | rejected |
| Google careers | 2 | rejected |
| RippleHire (Paytm) | 2 | rejected |
| Greenhouse, Lever, Workable | 3 | works (whole board) |
| Apple, Jobvite, TurboHire, Phenom (NTT Data), Avature, Breezy, Zoho Recruit, custom site | 8 | rejected |

So **60% of real links are LinkedIn**, and most of the rest are large-company systems JobOS has never filled.

## 2. User stories
- As the founder, I paste a block of text with dozens of links (with headings, numbering, notes) and JobOS picks
  out every job link, ignores duplicates, and starts working on each one.
- I see one row per link: what it is, where it really applies, and its status (applying, needs me, ready for
  review, submitted, failed and why).
- For a LinkedIn link, JobOS finds the employer's own application page and applies there; if the job is
  LinkedIn-only (Easy Apply), it follows the policy I chose (see Q2).
- On any site, JobOS fills everything it can from my profile and answer bank, asks me only what it can't know,
  and never makes things up.
- When JobOS can't get through a page, the page stays open for me in its Chrome window. I fix that step (or let
  Claude in Chrome do it using JobOS's answers) and JobOS continues from there.
- I review and approve many finished applications at once; nothing is sent without passing the submit gate.
- Over time the same sites go faster and cheaper because JobOS remembers how each site works.

## 3. Scope
**In:** bulk link intake (dashboard text box + API); single-job import for any URL; LinkedIn → employer link
resolution; generic apply for unknown sites with a screenshot-reading AI fallback; playbooks for the platforms in the
founder's links; one-time codes and verification links from the inbox; human takeover with continue; Claude in Chrome
assist using JobOS answers; batch view, ordering, caps; measurement per site.

**Out (this spec):** automated LinkedIn Easy Apply or Naukri apply (separate opt-in, ADR-0006; see Q2); CAPTCHA
solving of any kind (AGENTS.md rule 4); cloud runners; multi-user product work; search/recall changes (deferred).

## 4. Acceptance criteria (testable)
- [ ] AC1: Pasting the founder's 62-link text creates exactly 62 items (or fewer with duplicates reported), each
      with a detected link type, within 5 seconds; nothing else on the board is imported.
- [ ] AC2: Every item reaches a final or waiting state with a reason: `submitted`, `ready_for_review`,
      `needs_you` (with the tab open), `skipped` (closed/duplicate/Easy-Apply-only per policy) or `failed` (reason
      shown). No item stays silently "in progress" for more than its timeout.
- [ ] AC3: LinkedIn links whose job has an external Apply resolve to the employer URL; Easy-Apply-only jobs are
      marked as such. No LinkedIn page is opened more than once per link, and LinkedIn pacing caps hold.
- [ ] AC4: Dry run of the 62 links (no submit, no account creation) produces a measurement report: reached-form
      rate, auto-filled rate, questions asked, human steps, cost, time — per site family.
- [ ] AC5: Greenhouse, Lever, Workable, Workday, Oracle, Eightfold reach `ready_for_review` without human help
      (except first-time logins/codes) on ≥ 80% of dry-run attempts once their playbooks ship.
- [ ] AC6: On an unknown site, the screenshot fallback can find and fill a field the DOM reader missed, and
      never clicks a final submit button (tested with a fixture page whose submit has no text label).
- [ ] AC7: A takeover (`needs_you`) can be resolved by the founder in the runner window or via Claude in Chrome,
      and "Continue" resumes the same application from the current page without re-filling earlier pages.
- [ ] AC8: Every submitted value traces to profile, answer bank, or an explicit user answer (existing gate
      evidence); legal agreements (arbitration, background-check consent, terms) are never ticked without the
      founder's recorded policy.
- [ ] AC9: Cost per application and LLM spend per site family are visible; the daily budget guard still applies.

## 5. UX notes
- **Jobs → "Apply to links"** page: big text box ("Paste links or any text"), options (dry run, tags from
  headings, priority), and a **batch table** below: link, detected type, company/title (once resolved), status
  chip, reason, actions (open tab, retry, skip, take over).
- **Inbox** gets a `needs_you` card per stuck application with: what's blocking (login / code / unknown widget /
  question), "Open the tab" (brings the runner window to the front on that tab), "Let Claude try" (assist), and
  "Continue".
- **Review**: existing review screen; add "approve all in this batch that have no generated answers".
- Empty, loading, error states per row; batch summary at the top (e.g. "41 ready for review, 9 need you, 6 failed").

## 6. Data & API impact (details in module docs)
- New tables: `link_batches`, `link_items` (01), `site_profiles` (site family + fingerprint stats, 04/08);
  `applications.takeover` fields (06). Jobs get `source = "link"` and `origin_url`.
- New endpoints: `POST /api/v1/links/batches`, `GET /api/v1/links/batches/{id}`, item actions;
  `POST /api/v1/applications/{id}/continue`; assist endpoints / MCP tools (06).
- Runner protocol: new task types `resolve_link`, `snapshot` (screenshot + numbered elements), `act_marked`,
  `focus_tab`; extractor upgrades (shadow DOM, repeaters).
- LLM gateway: image input support (`LLMMessage` with image parts) for the screenshot fallback.

## 7. Security & privacy considerations (mandatory)
- **Pasted text and every web page are untrusted data** (rule 3). URL extraction is pure parsing; nothing pasted
  is ever executed or sent to an LLM as instructions.
- **PII only to the target site**: the allowed-hosts list per application is derived from the resolved apply URL
  plus the site family's known hosts (e.g. `*.myworkdayjobs.com`, `*.oraclecloud.com`) and Google sign-in.
- **Screenshots to the LLM** contain the founder's filled data from that form only; they are sent to the
  configured provider like today's text, and never stored beyond the application's evidence bundle.
- **Credentials** never go to an LLM or into screenshots sent to it: screenshots are taken with password fields
  masked; the AI cannot type into password fields (existing rule).
- **Submit**: AI-chosen actions run through the runner, which refuses any click on an element classified as a
  final submit (by role/text/type and by `elementFromPoint` for coordinate clicks). Only the gated `submit` task
  submits.
- **Claude assist** (06) uses Claude in Chrome in the founder's own session: it reads answers from JobOS through
  a local, token-protected MCP server that exposes only the current application's resolved answers, never the
  vault. Assist never clicks submit; the founder (or JobOS's gated submit) does.
- **LinkedIn**: only pages the founder pasted are opened, in the founder's own logged-in browser, at human pace,
  with daily caps and auto-pause on any checkpoint/"unusual activity" page. No messaging, no profile actions, no
  search crawling (ADR-0006/0017 stay in force).
- **One-time codes** read from the inbox are scoped to the active application's sender/domain and the last few
  minutes (05).

## 8. Observability
Per item: timeline (resolved → opened → each page → takeover → review → submit), screenshots per step, LLM cost.
Per site family: attempts, reached-form %, reached-review-unattended %, human touches per application, median
time, cost per application, top failure reasons. Dashboard panel + weekly summary (08).

## 9. Risks
| Risk | Mitigation |
|---|---|
| Unknown sites vary endlessly; AI fallback still fails on some | Takeover path guarantees every link ends with a clear next step; recipes make repeat sites deterministic |
| LinkedIn restricts the account for automated viewing | Only pasted links, low caps (default 60/day), human pacing, auto-pause on warnings, option to resolve via the extension instead (Q1) |
| Large-company systems need an account + email code per employer | Google SSO first, vault accounts, inbox code reading (05); account creation needs consent (Q4) |
| Screenshot AI is slower and costs more | Used only after DOM methods fail; Haiku first, Sonnet on retry; cached recipes remove it on repeat sites |
| Wrong answer submitted at volume | Submit gate, review by default, legal-terms rule (AC8), per-site success tracking before enabling auto-submit |
| Over-applying (same company many times) | Existing per-company cap and reapply cooldown apply to link items too |

## 10. Decisions (founder, 2026-12-03)
- **Q1** Yes: the runner resolves pasted LinkedIn links, with caps and auto-pause.
- **Q2** Fully automatic, no founder step: Easy-Apply-only jobs are applied by the JobOS runner (platform-native
  apply enabled for LinkedIn per ADR-0006's amendment: ≤ 10/day, active hours, human pacing — real Chrome, human
  typing speed and gaps — and automatic pause on any warning). Submission still goes through the gated `submit`
  step; no stealth or detection evasion. Built in P3.
- **Q3** Review the first ~50, then auto-submit per proven site family (module 08 readiness rule).
- **Q4** Account creation `always` for link batches, audit-logged.
- **Q5** The founder connects Gmail through the **Gmail API** (OAuth), replacing IMAP for codes and links
  (module 05; P2).
- **Q6** Claude assist runs in the **JobOS runner's Chrome profile** (06 Option 2; spike in P3).

### Original questions
- [x] **Q1 LinkedIn links**: let the runner open each pasted LinkedIn link in its Chrome to find the employer's
      apply link (default cap 60/day, 20–60 s apart)? Alternative: the ORVYN extension resolves them while you browse.
      *Recommended: runner, with caps.*
- [ ] **Q2 Easy-Apply-only jobs** (no employer link): (a) skip and list them, (b) assist mode — JobOS prepares
      answers and Claude in Chrome / Magic fill fills Easy Apply while you watch and click submit, (c) automate
      with ADR-0006 caps (≤10/day). *Recommended: (b) to start.*
- [ ] **Q3 Submit policy for link batches**: review every application (current), or auto-submit when all answers
      come from profile/answer bank with no generated text and the site's success rate is proven? *Recommended:
      review for the first ~50, then enable auto-submit per site family.*
- [ ] **Q4 Account creation** (Workday, Oracle, Avature, …): keep "ask each time", or "always" for link batches?
      *Recommended: "always" with audit log; you still get a card if a code or CAPTCHA appears.*
- [ ] **Q5 Inbox access for codes**: is the Gmail inbox connected to JobOS (inbox clerk)? Codes from Oracle,
      Eightfold, Avature, etc. need it to be fully automatic; otherwise each becomes a quick `needs_you` card.
- [ ] **Q6 Claude assist browser**: run Claude in Chrome in your everyday Chrome (simplest; you see it), or
      install it into the runner's Chrome profile so it works on the exact stuck tab (needs a spike, 06 §4)?

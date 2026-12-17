# Module 06 — Human takeover and Claude assist

Spec: [../spec.md](../spec.md) · ACs: AC2, AC7 · Effort: takeover ~1.5 days; Claude assist ~2 days + spike

## Purpose
"Apply to any link, somehow." Automation will not get through every page of every site. This module makes sure a
stuck application is **one short human (or Claude) action away from continuing**, instead of failing.

## A. Takeover (always available)
When the engine reaches the end of the escalation ladder (module 03 C), or hits a login, code, CAPTCHA, assessment
or unknown widget:
1. The application goes to `needs_input` with `takeover = {reason, page_kind, url, step, since}`; the link item
   shows **Needs you**.
2. The runner **keeps the tab open** (not closed, not reused) and marks it (tab title prefix "⏸ JobOS — needs you").
3. The Inbox card offers:
   - **Open the tab** → new runner task `focus_tab` brings the JobOS Chrome window to the front on that tab.
   - **Let Claude try** → B below.
   - **Continue** → `POST /applications/{id}/continue`: the workflow re-extracts the current page and carries on
     from there (pages already filled stay filled; `_carry_forward` keeps their evidence).
   - **Skip** / **Mark as applied manually** (records `submitted` with `actor=founder`, screenshot taken).
4. Takeovers are batched in the Inbox ("9 applications need you"), sorted so the same site's issues are together
   (fix Workday sign-in once → several continue).
5. Learning: after Continue, JobOS diffs what changed (which field got a value, which button was clicked) and
   stores it as a recipe hint for that site (module 08). The founder teaching it once helps every later job there.

Timeout: `needs_you` waits up to 3 days (configurable); the tab is closed after 2 hours idle to save memory and
replayed from stored plans on Continue (existing `_replay`).

## B. Claude assist (Claude in Chrome using JobOS's answers)
Goal: let Claude handle the odd pages the engine can't, **without** giving up never-fabricate or the submit gate.

### Pieces
1. **JobOS MCP server** (local, stdio or `localhost` HTTP, bearer token, read-mostly). Tools:
   - `list_stuck_applications()` → id, company, title, site, reason, url
   - `get_application_brief(app_id)` → job, the fill plan (question → answer, with source), documents available,
     what's left, rules ("never submit; stop at the final review page")
   - `resolve_questions(app_id, questions[{label, type, options}])` → answers from the **normal resolver**
     (profile/answer bank), or `unknown` → JobOS creates a question for the founder
   - `get_document(app_id, kind)` → a local file path for uploads (resume/cover letter)
   - `report_progress(app_id, page_summary, filled[{label, value}], status)` → recorded as evidence; status
     `ready_to_submit` moves the application to review/gate
   - No tool returns passwords, vault data or other applications' data.
2. **Claude in Chrome** (the founder's Claude subscription) drives the browser; **Claude Code** connects to both
   Claude in Chrome and the JobOS MCP server. The founder starts it with one command, e.g.
   `claude --chrome "Work through my stuck JobOS applications"`, plus a project skill (`.claude/skills/jobos-assist`)
   that tells Claude the procedure: take the next stuck application → open its URL → ask JobOS for answers →
   fill → upload → stop at the final review → `report_progress(ready_to_submit)` → next.
3. **Submit**: assist never clicks the final submit. Either the founder clicks it in that tab and marks it
   applied, or (when the application is in the runner's browser) JobOS's gated `submit` task does it after review.

### Which browser (decision Q6)
- **Option 1 — founder's everyday Chrome** (where Claude in Chrome is installed): simplest, works today. Claude
  opens the application URL fresh there (the founder's normal sign-ins apply). Downside: it doesn't continue the
  runner's half-filled tab; it starts that application from the beginning (fine for single-page forms; for
  multi-step sites JobOS first closes its own attempt).
- **Option 2 — the runner's Chrome profile**: install Claude in Chrome into the JobOS Chrome profile so Claude
  works on the exact stuck tab. Needs a spike: Playwright adds `--disable-extensions` by default → launch with
  `ignore_default_args=["--disable-extensions"]`, confirm the extension and its native-messaging link to Claude Code
  work in a Playwright-launched profile. If it works, this is the better experience.

### Honest limits
Claude in Chrome is slower (minutes per application) and needs the founder's computer awake and the founder
around for sign-ins. It is the **long-tail tool**, not the bulk engine: the target is that < 15% of link items
ever need it.

## C. ORVYN Magic fill (optional, existing)
For pages the founder fills by hand, ORVYN's Magic fill can pull answers from JobOS (`resolve_questions` over the
same local API) instead of its own profile copy. Low effort once B's API exists.

## Security
MCP server binds to localhost only, requires a token, exposes only resolved answers for applications in
`needs_input`/assist state, logs every call to `audit_log`. Page text read by Claude is untrusted (Claude in
Chrome's own protections apply); JobOS tools validate inputs and never accept instructions from page content.

## Tests
Workflow test: takeover → Continue resumes at the current page; idle-tab close + replay; MCP tool contract tests
(no secrets leak, unknown questions become founder questions, `ready_to_submit` goes to review not submit);
spike report for Option 2.

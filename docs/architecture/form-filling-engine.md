# Form-filling engine

Status: In review — ADR-0005. This is the heart of the product and the main IP.

## 1. Goal
Turn "here is an application URL" into a correct, complete, verified submission — or a precise question for the human — with every value traceable to a source.

## 2. Pipeline

```mermaid
flowchart TD
  N[Navigate to apply URL] --> D[Detect ATS / form type]
  D -->|known| AX[Adapter: extract FormSchema]
  D -->|unknown| GX[Generic extractor:<br/>DOM + a11y tree → FormSchema<br/>LLM normalizes labels]
  AX --> R[Resolve: build Fill Plan]
  GX --> R
  R --> G1{All required fields<br/>resolved with<br/>confidence ≥ threshold?}
  G1 -- no --> I[Intervention:<br/>batched questions] --> R
  G1 -- yes --> F[Fill page]
  F --> V[Verify: read back values,<br/>validation errors, screenshot]
  V -- errors --> R
  V -- ok --> P{More pages?}
  P -- yes --> NX[Next page] --> D
  P -- no --> SG[Submit gate]
  SG -- review mode --> RV[REVIEW_BEFORE_SUBMIT] --> SG
  SG -- pass --> S[Submit] --> C[Detect confirmation<br/>+ evidence bundle]
```

## 3. Detection
Fingerprints by URL patterns and DOM markers, e.g. `boards.greenhouse.io` / `job-boards.greenhouse.io`, `jobs.lever.co`, `jobs.ashbyhq.com`, `*.myworkdayjobs.com`, `*.icims.com`, `jobs.smartrecruiters.com`, `apply.workable.com`, `docs.google.com/forms`, `forms.office.com`, plus embedded iframes on company career pages (Greenhouse/Lever embeds are common).

## 4. FormSchema (normalized)
```jsonc
{
  "page": {"index": 0, "title": "Apply", "url": "..."},
  "fields": [
    {
      "key": "q_123",                // stable id from adapter or hashed locator
      "label": "Are you legally authorized to work in India?",
      "type": "single_select",        // text|textarea|email|phone|number|date|single_select|multi_select|checkbox|file|url|location|consent
      "required": true,
      "options": ["Yes", "No"],
      "constraints": {"max_length": null, "accept": null},
      "section": "Screening",
      "locator": {"strategy": "role", "value": "..."}  // never shown to the LLM as instructions
    }
  ],
  "submit": {"locator": "..."},       // only the submit step may use it
  "next": {"locator": "..."}
}
```

## 5. Resolver chain (Fill Plan)
For each field, try in order; stop at first confident answer:
1. **Deterministic profile mapping** — name, email, phone, address, links, education, current company, etc. (canonical field taxonomy; adapters map known keys directly).
2. **Policy presets** — work authorization, sponsorship, EEO (default decline), salary, notice period, relocation.
3. **Answer bank match** (current code: filled directly only when the question is the same apart from case, spacing and punctuation; looser fuzzy matches go to the resolver LLM as previous answers to judge). Target design: — embedding search over canonical questions + LLM confirmation that the stored answer fits *this* question and option list. Respect scope (global/company/job).
4. **Grounded generation** — only for open-text questions that legitimately need composition (e.g. "Why do you want to join?"). Inputs restricted to profile facts, job description, company facts. Output flagged `generated` and always shown in review until the user enables auto-approve for generated text.
5. **Unresolved** → intervention.

Fill Plan entry:
```jsonc
{"key": "q_123", "value": "Yes", "source": "preset:work_auth.IN", "confidence": 0.99,
 "evidence": ["profile.work_authorization[IN]=citizen"], "generated": false}
```

**Legal agreements (spec 0003, AC8).** Before step 1, every checkbox or choice field that is a legal agreement is sorted into a
consent kind (`forms/taxonomy.py: consent_kind`): `arbitration`, `background_check`, `restrictive_covenant` (non-compete and
similar), `site_terms`, `privacy`, `truthfulness`. The binding kinds are checked first, so "I agree to the Terms and the
Arbitration Agreement" counts as arbitration. `privacy` and `truthfulness` are always accepted. The rest follow
`settings.consent` (defaults: `site_terms` = agree; arbitration, background check and restrictive covenant = ask).
When the setting is "ask", the field is filled only from an exact answer-bank match (the founder's earlier decision).
Otherwise it becomes a required unresolved item for the founder. The LLM is never asked to decide a legal agreement.

Confidence thresholds per submit mode (configurable): `auto` ≥ 0.85; `auto_if_confident` ≥ 0.95 for all required fields else review.

## 6. Filling
- Adapter-specific actions where known (Workday's custom dropdowns, date widgets, multi-step "My Experience" sections).
- Generic action executor: Playwright role/label locators; handles native selects, ARIA comboboxes (type + choose), radios, checkboxes, file uploads, contenteditable, date pickers (type ISO → fallback to picker), location autocompletes.
- Uploads: resume variant PDF and cover letter from object storage, cached locally on runner.
- After each page: read back every field value; collect inline validation errors; screenshot.

## 7. Fallback navigation (unknown flows)
When the page is not a form we understand (interstitial, "Apply with…" chooser, account wall):
- **Navigator** agent (browser-use, or Claude computer use for canvas-like pages) gets a goal ("reach the application form for job X") and a **restricted tool set**: click, type into non-sensitive fields, scroll, go back, wait. It **cannot** submit, cannot enter credentials, cannot navigate off allowed domains (job's ATS + company domain + identity providers).
- Step and token budgets per attempt (e.g. 25 steps). On exhaustion → `UNKNOWN_PAGE` intervention.
- Successful navigation paths are cached per domain (idea borrowed from Stagehand's action caching) so the next run is deterministic.

### 7a. Takeover (the founder finishes a hard step)
When an attempt gets stuck, it does not fail and close the tab. Stuck means one of these:
- the form cannot be reached
- a fill error
- the Next click fails
- too many pages
- the gate is blocked
- the site rejects the values

Instead, with `takeover.on_stuck` on (the default), the workflow:
1. runs a runner `focus` task, which brings the tab to the front and holds it so it is never closed as idle;
2. opens a `takeover` intervention.

The founder works in that tab (OTP codes, logins, awkward widgets, a CAPTCHA) and then answers with one of:
- `continue`: re-extract the page after it settles and resume the normal page loop. The gate still applies to the final submit.
- `submitted`: the founder clicked submit themselves; the application is recorded as submitted.
- `give_up`: the application is marked skipped.

The limit is `takeover.max_per_application` per application. A `missing_answer` item can also be answered with `in_browser`. Those fields then count as founder-filled: they are left out of later fill plans and nothing is stored in the answer bank.

## 8. Submit gate (the only path to a final click)
Checks, all must pass:
1. Every required field filled; no validation errors on read-back.
2. Every value has a source; no `generated` values unapproved under current policy.
3. Confidence thresholds met.
4. Duplicate check (canonical job, company+role window).
5. Policy: caps, active hours, legitimacy ≥ min, match ≥ min, company not excluded.
6. Liveness: job still open.
7. Submit mode: `always_review` → human approval recorded.
Gate result and inputs are stored in the evidence bundle.

## 9. Confirmation & evidence
- Confirmation detection: ATS-specific success markers / URL changes / "thank you" text; else `UNCERTAIN` (state machine).
- Evidence bundle: Fill Plan (final), FormSchema per page, screenshots per page (pre-submit and post-submit), uploaded file hashes, gate result, timestamps, runner id, profile version.

## 10. Adapter interface (sketch)
```python
class AtsAdapter(Protocol):
    ats: AtsType
    def matches(self, url: str, page: Page) -> bool: ...
    async def open(self, page: Page, job: Job) -> None: ...              # reach the form (incl. login/account flow)
    async def extract(self, page: Page) -> FormSchema: ...
    async def fill(self, page: Page, plan: FillPlan) -> FillResult: ...
    async def next_page(self, page: Page) -> bool: ...
    async def submit(self, page: Page, gate_token: GateToken) -> SubmitResult: ...  # requires a token only the gate issues
    async def confirmation(self, page: Page) -> Confirmation | None: ...
```
`GateToken` is an unforgeable object issued by the submit gate for this attempt; adapters cannot submit without it.

## 11. Testing
Each adapter ships with recorded HTML fixtures and golden FormSchema/FillPlan files; a fake-ATS test server replays multi-page flows; nightly canaries dry-run on live postings (testing-strategy.md).

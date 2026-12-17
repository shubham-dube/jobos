# Module 02 — Link resolver (one link → one job + where to apply)

Spec: [../spec.md](../spec.md) · ACs: AC1–AC3 · Effort: ~2 days (LinkedIn included)

## Purpose
For each link item, produce: a `Job` row (title, company, location, description, posted date if visible), the
**apply URL** (where the application form really lives), the **site family** (module 04), and early exits
(closed, not a job, Easy-Apply-only). Then hand the job to the apply queue (module 07).

## Resolution ladder (cheapest first)
1. **Official public API for that one job** — no browser, no LLM:
   - Greenhouse `boards-api…/jobs/{id}?questions=true`, Lever `api.lever.co/v0/postings/{site}/{id}`,
     Ashby posting API, Workable `apply.workable.com/api/v3/accounts/{acct}/jobs/{shortcode}`,
     SmartRecruiters `api.smartrecruiters.com/v1/companies/{c}/postings/{id}`,
     Workday `…/wday/cxs/{tenant}/{site}/job/{path}`.
   - Reuses `sources/ats.py` parsers, but **fetches only the one job** (new `fetch_one(url)` per source).
     The company board is *not* added unless the founder asks (option on the batch).
2. **Plain HTTP fetch + structured data** for other employer pages: many career sites embed
   `schema.org/JobPosting` JSON-LD (title, hiringOrganization, jobLocation, datePosted, validThrough,
   description). If present and complete → done, no browser.
3. **Runner `resolve_link` task** (real Chrome, founder's profile) for SPAs, sign-in-gated pages and LinkedIn:
   open the page, settle, return `{final_url, title, text (≤20k), json_ld, apply_candidates[], signals}` where
   `apply_candidates` are links/buttons whose text matches apply patterns, with their `href`s.
4. **LLM extraction (Haiku)** only when 2–3 did not give title + company: page text → `{title, company,
   location, is_job_page, is_closed, apply_hint}` (structured output, page text wrapped as untrusted).

## LinkedIn (`linkedin.com/jobs/view/<id>`) — needs decision Q1
LinkedIn job pages show either **"Apply"** (external: opens the employer's site) or **"Easy Apply"** (in LinkedIn).
- The runner opens the job page in its logged-in Chrome profile (the founder logs into LinkedIn there once).
- Reads title, company, location, description from the page.
- If the button is **Apply (external)**: get the target without applying on LinkedIn — read the button's
  destination (LinkedIn exposes it as the off-site apply URL, often wrapped in a redirect
  `linkedin.com/redir/redirect?url=…` or opened in a new tab). If it is not readable from the DOM, click it and
  capture the new tab's first URL, then close that tab. Strip LinkedIn tracking from the result.
- If **Easy Apply** only: mark `easy_apply_only`; behaviour per Q2 (skip / assist / opt-in automation).
- If "No longer accepting applications": `skipped: closed`.
- **Safety rules** (ADR-0006/0017 respected; new ADR-0019 records this exception):
  only links the founder pasted; one page view per link (results cached by job id); daily cap (default 60),
  20–60 s random gap, active hours; **auto-pause for 24 h** on any checkpoint, "unusual activity", login wall or
  CAPTCHA, with a `needs_you` card; never message, connect, follow, save, or search.
- **Alternative (no runner on LinkedIn)**: the ORVYN extension resolves LinkedIn links passively while the
  founder browses them in their everyday Chrome ("Send to JobOS" already exists; extend it to send the resolved
  external URL). Slower, zero automation on LinkedIn.

Naukri / Indeed / Wellfound / Instahyre links follow the same pattern (external apply → follow; native apply →
same policy as Easy Apply). Google Jobs / aggregator redirects → follow to the employer.

## After resolution
- Re-run dedupe on the **resolved apply URL** (two links → same employer job).
- Run the existing eligibility/legitimacy checks (location, work authorisation) and **warn**, not block — the
  founder chose these links by hand. Exception: closed jobs and the reapply cooldown block.
- Scoring with `job.match` is optional for links (off by default: the founder already chose them).
- Create the application (state `queued`) unless the batch is "resolve only".

## Runner task
```
resolve_link {url, mode: "generic"|"linkedin", capture_new_tab: bool}
→ {final_url, http_status, title, text, json_ld[], apply_candidates[{text, href, kind}],
   signals: {easy_apply, external_apply, closed, login_wall, checkpoint}}
```
Runs in its own short-lived tab with its own session id; never in an application's tab.

## Failure handling
Network error → retry ×3 with back-off; 404/410 → `skipped: posting removed`; login wall on a non-LinkedIn
site → resolved anyway with apply URL = the link (sign-in happens in the apply flow, module 05).

## Tests
Fixture pages: LinkedIn external / Easy Apply / closed / checkpoint (saved HTML), JSON-LD career page, Workday
cxs JSON, RippleHire hash route; unit tests for redirect unwrapping and tracking stripping; pacing/cap tests
for LinkedIn with a fake clock.

# Module 01 — Link intake (bulk paste)

Spec: [../spec.md](../spec.md) · ACs: AC1, AC2 · Effort: ~1 day

## Purpose
Accept any pasted text (numbered lists, headings, notes, WhatsApp forwards), pull out every job link, remove
duplicates, and create one tracked **link item** per job inside a **batch**. Nothing is crawled at this stage.

## How it works
1. **Extract URLs** with a strict parser (regex for `http(s)://…` plus bare `www.` hosts), trimming trailing
   punctuation and markdown brackets. Never follows or fetches anything here.
2. **Normalise** each URL:
   - lower-case host, drop fragments *except* where the site keeps the job in the fragment (RippleHire
     `#detail/job/…`, other hash-routed SPAs: keep fragment when it contains `job`);
   - drop tracking parameters (`utm_*`, `gclid`, `refId`, `trackingId`, `trk`, `source=…` for LinkedIn), keep
     parameters that identify the job (`jobId`, `token`, `gh_jid`, `id`);
   - canonical forms for known sites: `linkedin.com/jobs/view/<id>`, Greenhouse `…/jobs/<id>`, Workday path, etc.
3. **Classify** the link type cheaply from the URL only (host patterns table shared with module 04):
   `linkedin`, `naukri`, `indeed`, `greenhouse`, `lever`, `ashby`, `workable`, `smartrecruiters`, `workday`,
   `oracle_hcm`, `eightfold`, `successfactors`, `phenom`, `icims`, `taleo`, `jobvite`, `avature`, `breezy`,
   `zoho_recruit`, `ripplehire`, `turbohire`, `google_careers`, `apple_jobs`, `google_forms`, `unknown`.
4. **Deduplicate** within the paste (same canonical URL) and against history: an existing link item, job
   (`origin_url` / `apply_url`) or application for the same canonical URL → item created as `duplicate` with a
   link to the existing one (the founder can force a re-apply).
5. **Tags from headings**: a non-URL line followed by URLs ("Internships", "Full-time / New Grad") becomes a tag on
   the following items. Used for filtering and for the review screen.
6. Create `link_batch` + `link_item`s and enqueue each item on the **resolve queue** (module 02).

## Data
```
link_batches(id, candidate_id, created_at, raw_text_hash, options jsonb, counts jsonb)
  options: {dry_run: bool, priority: int, auto_apply: bool (default true), submit_policy: "review"|"rules"}
link_items(id, batch_id, candidate_id, position, raw_url, canonical_url, link_type, tags text[],
           state, reason, job_id NULL, application_id NULL, resolved jsonb, created_at, updated_at)
  unique (candidate_id, canonical_url) where state not in ('failed','skipped')  -- prevents double work
```
`state`: `new → resolving → resolved → applying → (needs_you | ready_for_review | submitted | uncertain)`,
plus `duplicate`, `skipped` (closed / Easy-Apply-only per policy / filtered), `failed`. `applying` and later mirror
the linked application's state (one source of truth: the application; the item shows it).

Raw pasted text is not stored (only its hash), because it may contain notes or other people's details.

## API
- `POST /api/v1/links/batches` `{text, options}` → `{batch_id, items:[{id, canonical_url, link_type, state}], duplicates, ignored}`
- `GET /api/v1/links/batches` / `GET /api/v1/links/batches/{id}` (items with live state, job title/company, reason)
- `POST /api/v1/links/items/{id}/{retry|skip|force}`
- Existing `POST /api/v1/jobs/import-url` becomes a thin wrapper that creates a one-item batch (keeps the old
  "add whole board" behaviour only behind `?add_board=true`).

## Dashboard
"Apply to links" page under Jobs: text box, options, batch table with filters by state/tag/type, per-row actions.
Polls the batch endpoint every few seconds while any item is active.

## Edge cases
- Same job posted on LinkedIn and on its employer site in one paste → both resolve to the same employer URL; the
  second becomes `duplicate` after resolution (module 02 re-checks dedupe on the resolved URL).
- Shortened links (`lnkd.in`, `bit.ly`): classified `unknown` → resolver follows redirects (HEAD/GET, no cookies)
  before classifying again.
- Non-job links (company home page, a PDF): resolver marks `skipped: not a job page`.
- Hundreds of links at once: insertion is one transaction; resolve queue concurrency limits the rest.

## Tests
Parser fixtures from the founder's real paste (62 links → 62 items, correct types), tracking-param stripping,
fragment rules, heading tags, duplicate detection (in-paste and historical), wrapper compatibility for import-url.

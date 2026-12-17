# Module 07 — Batch orchestration (order, speed, caps, review)

Spec: [../spec.md](../spec.md) · ACs: AC2, AC9 · Effort: ~1 day

## Queues
| Queue | What | Concurrency | Notes |
|---|---|---|---|
| `resolve` | module 02 per link item | 4 (HTTP/API), 1 runner tab for browser resolves | LinkedIn sub-limit: 1 at a time, 20–60 s gaps, daily cap |
| `apply` (existing) | `application_workflow` | runner tabs (`max_sessions`) | partitioned per company (one at a time per employer, existing) |

Applications run **in parallel across companies** — one Chrome tab each, `max_sessions` at a time (default 2;
raise to 3–4 on a fast PC once stable). Within one company they run one after another.

## Ordering inside a batch
1. Sessions first: before applying, check sign-ins the batch needs (LinkedIn, Google, Apple, Microsoft) and ask the
   founder once, up-front (module 05 §5).
2. Then by expected effort: known families with playbooks → generic → families that need accounts/codes.
   Quick wins land in review early; slower ones fill the waiting time.
3. Priority from the batch (e.g. internships first) and the founder's per-item "do now".

## Throughput (planning numbers, to be measured)
A known-ATS application takes ~3–6 minutes of runner time (human-paced typing, uploads, page loads); a Workday
or Oracle one ~6–12 minutes. With 2 tabs and active hours 08:00–23:00, that is roughly **80–150 applications/day**
if the founder clears `needs_you` cards a few times a day. 3–4 tabs push past that; the real limit becomes the
founder's review time → module 08 decides when auto-submit can be switched on per site family (Q3).

## Caps and pacing (existing settings, applied to links too)
`daily_cap`, `per_company_daily_cap`, reapply cooldown, active hours, random gaps; LinkedIn resolve cap; per-family
caps where platforms throttle (Google careers, Microsoft). Hitting a cap pauses the queue item, never drops it.

## Review in bulk
Review screen grouped by batch with filters (site family, has generated answers, has warnings).
"Approve all without generated answers or warnings" → each still passes the gate individually.
Optional approval rule per batch (Q3): `answer_sources_subset_of: [profile, preset, answer_bank, document]` →
auto-submit.

## Failure policy
Retry transient failures ×2 with back-off (existing); after that, `failed` with reason + "Retry" and "Take over"
buttons. A family failing ≥ 3 times in a row in one batch pauses that family and raises one card (prevents
burning through 20 Workday links with the same bug).

## Known issue to fix first
Duplicate discovery runs (a tick starting a second run while one is active) — same root cause class as the queue
here; fix with a run lock + workflow-id dedupe before batches go live.

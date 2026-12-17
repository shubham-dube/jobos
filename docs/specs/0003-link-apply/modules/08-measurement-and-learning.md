# Module 08 — Measurement and learning

Spec: [../spec.md](../spec.md) · ACs: AC4, AC9 · Effort: ~1 day (+ ongoing)

## Why
"Most accuracy possible" has to be measured, per site family, before volume or auto-submit is turned up.

## Metrics per application (from existing events + new fields)
- `reached_form`, `reached_review_unattended` (no human step), `human_steps` (count + kinds: login, code, question,
  takeover), `pages`, `fields`, `fields_by_source`, `vision_steps`, `llm_cost_usd`, `runner_minutes`,
  `outcome` (submitted / uncertain / failed + reason), `site_family`, `site_key`.
- Per site family and per site key: rates and medians of the above, top failure reasons (clustered by message).

## Dashboard
"Link apply health" panel: table per family (attempts, unattended %, human steps/app, cost/app, minutes/app,
failure top-3), and a per-batch summary. CSV export.

## Phase-0 dry run on the founder's 62 links (AC4)
Dry run = everything except the final submit and account creation. Output report:
what resolved where (LinkedIn → employer split), which families reached review unattended, where each stopped,
cost and time. This report decides the build order in module 04 and whether the vision fallback is worth it
before the generic upgrades.

## Learning (ADR-0014, extended)
- Recipes from every successful run, **and** from takeovers (what the founder or Claude did to get past a step).
- Recipe activation stays at ≥ 2 distinct jobs per site key or a known family; demotion after 2 failures.
- Answer bank grows from founder answers (existing), with the exact-match rule.
- Playbook candidates: a family with ≥ 3 failures of the same cause → task to update its playbook.

## Auto-submit readiness (input to Q3)
A family is "proven" when ≥ 20 attempts, ≥ 90% reached review unattended, 0 founder corrections in review on the
last 10. Only then is an auto-submit rule for that family suggested to the founder (never switched on by itself).

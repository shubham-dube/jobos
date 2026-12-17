# Plan 0003: Apply to any job link

Status: In review · Spec: ./spec.md · Module docs: ./modules/

## 1. Approach
```
 paste text ─► 01 Intake ─► link_items ─► 02 Resolver ─────────────► Job + apply URL + site family
                                          (API → JSON-LD → runner page read → Haiku;     │
                                           LinkedIn: external Apply → employer URL)      │
                                                                                         ▼
                                                    07 Batch orchestration (order, caps, tabs, per-company)
                                                                                         │
                                                                                         ▼
   application_workflow (existing, extended by 03/04/05)
     open ─► reach form ─► sign-in (05) ─► per page:  recipe → playbook (04) → DOM engine → text navigator
                                                       → screenshot fallback (03 D) → takeover (06)
                                          resolve answers (profile / answer bank / ask founder — never invent)
                                          fill → verify → progress check → next
     ─► gate ─► review (bulk) ─► gated submit ─► confirmation
                                                                                         │
                         08 Measurement & learning ◄── every step's events, cost, takeovers
```
Principles kept: deterministic first, AI only where needed, cheapest model first; answers only from traceable
sources; one gated submit; humans do CAPTCHAs, passwords on third-party ID providers, phone OTPs.

## 2. Alternatives considered
| Alternative | Why not (as the primary path) |
|---|---|
| Claude in Chrome / computer use does every application | Minutes per application, needs the founder present, costs more, bypasses JobOS's answer bank and gate → kept as the long-tail assist (06) |
| Pure computer-use (screen coordinates) agent in the runner | Harder to guard against submit clicks, more tokens per step; badge-numbered DOM elements give the same "sees the page" benefit with real locators |
| Third-party auto-apply services / scraping libraries | Detection evasion and ToS risk (ADR-0017); no control over answers |
| Automating LinkedIn Easy Apply by default | Account restriction risk (ADR-0006); opt-in only (Q2) |
| Hand-written adapter per employer | Does not scale; playbooks per *platform* + learned recipes per *site* cover it |

## 3. Changes by component
| Component | Change | Module |
|---|---|---|
| `apps/server` db | `link_batches`, `link_items`, `applications.takeover`, `site_profiles`; Alembic migration | 01, 06, 08 |
| `apps/server` services | `links.py` (parse/normalise/dedupe), `resolver.py` (ladder), `sources/*.fetch_one`, inbox code extraction | 01, 02, 05 |
| `apps/server` workflows | `link_resolve_workflow`; application workflow: progress tracker, escalation ladder, vision step, OTP/email-code auth, takeover/continue | 02, 03, 05, 06 |
| `apps/server` forms | `FormSection` planning, legal-agreement classes, playbook loader + YAML files | 03, 04 |
| `apps/server` llm | image parts in messages; `form.vision` routes; Anthropic/OpenRouter mapping | 03 |
| `apps/server` api | links endpoints, continue, assist (MCP) server | 01, 06 |
| `packages/common` | `FormSection`, new page kinds (`review`, `otp`, `assessment`), runner payloads | 03, 05 |
| `apps/runner` | `resolve_link`, `snapshot`, `act_marked`, `fill_code`, `focus_tab`; extractor upgrades; popup adoption; submit guard | 02, 03, 05, 06 |
| `apps/web` | "Apply to links" page + batch table; needs-you cards; bulk review filters; health panel | 01, 06, 07, 08 |
| docs | ADR-0019; form-filling-engine.md, browser-execution.md updates | all |

## 4. Data migrations
Additive only (new tables, nullable columns). Down migration drops them. No backfill.

## 5. Test plan
Per module (see each doc). End-to-end: the founder's 62 links in dry-run mode → measurement report (AC4); then
10 real submissions on proven families with review on (AC5/AC8).

## 6. Rollout (phases)
| Phase | Contents | Outcome | Estimate |
|---|---|---|---|
| **P0 Foundations** | 01 intake; 02 resolver (APIs, JSON-LD, runner read, LinkedIn); 07 basics; fixes: legal terms (AC8), duplicate runs; 08 metrics; **dry run of the 62 links** | Bulk paste works; every link resolved; real data on where things break | 3–4 days |
| **P1 Engine** | 03 reader upgrades, progress tracker, popup adoption, screenshot fallback + guard; 06A takeover/continue | Unknown sites mostly get through; anything stuck is one click away | 5–7 days |
| **P2 Platforms** | 04 playbooks in order Workday → Oracle → Eightfold → Google → Phenom/SF; 05 codes + email-first sign-in | Big-company links apply unattended after first sign-in | 6–8 days |
| **P3 Assist** | 06B JobOS MCP + Claude in Chrome skill (+ Option 2 spike); 06C ORVYN; Easy Apply per Q2 | Long tail finished with Claude's help | 3–4 days |

Each phase ends with a dry-run report on fresh links from the founder and a decision to continue.
Feature flag `links.enabled`; the old single-link import keeps working throughout.

## 7. New decisions
[ADR-0019](../../adr/0019-universal-link-apply.md) (proposed): single-job link import for any URL, runner
resolution of founder-pasted LinkedIn links with caps, screenshot fallback with badge-numbered elements, Claude
assist via a local JobOS MCP server.

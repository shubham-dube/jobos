# Module 03 — Universal apply engine (fill any site)

Spec: [../spec.md](../spec.md) · ACs: AC2, AC5, AC6, AC8 · Effort: ~5–7 days

## Purpose
Make `application_workflow` work on sites JobOS has never seen, without giving up its rules: answers come only
from profile / answer bank / the founder (ADR-0008), and only the gated `submit` step submits (ADR-0005).

The current engine already does: open → reach form (apply button, recipe, text Navigator) → sign-in → per page:
resolve → ask → fill → verify → next → gate → review → submit. It fails on unknown sites mainly because:
1. the **page reader** misses fields (shadow DOM, custom dropdowns built from buttons/divs, split date pickers,
   "Add another" sections, drag-and-drop uploads);
2. the **Navigator** sees only a text list of clickable elements, so icon-only or visually-obvious steps confuse it;
3. the **page loop** assumes a clean next/submit pattern, and has no idea whether it is making progress;
4. popups/new tabs and "review your application" pages are not modelled.

## A. Page reader upgrades (runner `js/extract.js`, `page_ops.py`)
| Gap | Change |
|---|---|
| Shadow DOM (Phenom, SuccessFactors UI5, some Oracle JET parts) | Walk open shadow roots recursively; keys carry a shadow path so `_loc` can pierce (`>>` / `locator()` pierces open shadow by default) |
| Custom single-selects (`button[aria-haspopup=listbox]`, Workday `data-automation-id` prompts, Oracle `oj-select`) | Detect as `select` with `widget=popup-listbox`; options harvested by opening; fill by open → type-to-filter → click → read back |
| Split dates (month/day/year selects, calendar widgets) | `date` field with `widget=split-date` or `calendar`; fill parts / type into the input in the site's format (format read from placeholder) |
| Repeating sections ("Add work experience", "Add education") | New `FormSection` model: `{key, label, add_button, items[]}`; resolver plans N entries from profile (work/education/languages) and the filler clicks "Add" per entry, then fills that entry's fields |
| Resume-parse prefill (Workday, Oracle, Eightfold, SuccessFactors parse the CV and pre-fill) | Upload resume first when the page offers "autofill from resume"; then treat prefilled `current_value`s as **claims to verify**: keep if equal to profile, correct if different, never leave a wrong prefill |
| Hidden file inputs / drop zones | Use Playwright `filechooser` event on clicking the visible "Upload" control when no visible `input[type=file]` |
| Rich text / contenteditable | Fill by focus + type, read back `innerText` |
| Consent / legal checkboxes | Classified by text into `privacy_ack`, `truthfulness_ack`, `legal_agreement` (arbitration, background check, non-compete, terms) — only the first two auto-tick per profile policy; `legal_agreement` → founder policy (AC8) |

## B. Progress tracker and the page loop
- **Page fingerprint** = host + path + sorted field signatures + step indicator text ("Step 3 of 6").
- After each action, compare fingerprints: *advanced*, *same page with errors*, *same page no change*,
  *went backwards*, *left the site*. Two "no change" in a row → escalate one level (C). Max steps per application
  (default 40) and per page (default 8) → takeover.
- New page kinds: `review` (summary before final submit; the final submit lives here), `assessment` (coding test /
  questionnaire link → never auto-take; `needs_you` with the link), `account_home` (dashboard after login → find
  the job again via the saved apply URL).
- **New tabs / popups**: the runner adopts a popup opened by an Apply click as the session's page (closes the
  old tab only after the new one loads). Same for `window.open` sign-in popups (Google SSO).

## C. Escalation ladder (per step, cheapest first)
1. **Learned recipe** for this site key (ADR-0014): replay the known clicks/field map.
2. **Playbook** for the site family (module 04).
3. **Generic DOM engine** (today's resolve → fill).
4. **Text Navigator** (today, `form.navigate`, Haiku).
5. **Screenshot fallback** (new, D) — Haiku first, Sonnet on retry.
6. **Takeover** (module 06): page left open, `needs_you` card.

## D. Screenshot fallback ("look at the page")
**Runner task `snapshot`** → draws small numbered badges over every visible interactive element (including inside
frames and open shadow roots), takes a 1280-px-wide JPEG of the viewport, then removes the badges. Returns the
image plus a list `[{n, role, name, tag, type, bbox, frame, required?, value?}]`. Password fields are blurred in
the image and never listed with values.

**LLM call `form.vision`** (image + numbered list + the resolved plan's open questions). The model does **two
things only**:
- **Map** — "which numbered element is the input for question X", "these questions exist on screen that the
  DOM reader missed: label/type/options". New questions go back through the **normal resolver** (profile /
  answer bank / ask the founder). The vision model never invents values.
- **Navigate** — pick one action from a fixed vocabulary:
  `fill(n, answer_key)`, `select(n, option_text_from_plan)`, `check(n, answer_key)`, `upload(n, doc_kind)`,
  `click(n)`, `scroll(dir)`, `wait`, `done`, `stuck(reason)`.
  `answer_key` must reference a value already in the fill plan; anything else is rejected by the workflow.

**Runner task `act_marked`** executes the action through Playwright on the element behind badge `n`
(locator, not raw coordinates). If an element has no reliable locator, a coordinate click is allowed only after
`document.elementFromPoint` confirms the same element. The runner **refuses** clicks on anything classified as a
final submit (type=submit inside the application form, or text matching submit/send/apply-final patterns, or the
known submit locator from the extractor) — the gated `submit` task is the only way to submit (AC6).

Why not Claude's built-in computer-use toolset as the primary path: it acts by screen coordinates and would need a
separate submit guard on raw clicks; the badge approach works with any vision model, keeps actions on real DOM
elements, and is cheaper (one screenshot + list per step). Computer use stays an option for canvas-like widgets
(spike, not in scope).

**Cost (estimate, to be measured in module 08):** one step ≈ 1.2k image tokens + 2–4k list/prompt tokens.
Haiku 5.5 ≈ $0.0005/step; Sonnet 5.5 ≈ $0.01–0.015/step. A hard unknown site with ~15 fallback steps on Sonnet ≈
$0.20; most steps stay on the DOM path (≈ $0.02–0.05 per application, as measured on Greenhouse).

## E. LLM gateway change
`LLMMessage` gains image parts (`images: list[ImageRef]`, base64 JPEG). Anthropic provider maps to `image`
blocks; OpenRouter to `image_url`; Fake provider records them for tests. Images are never logged; ledger stores
token counts only. Routes: `form.vision` (default `anthropic:claude-haiku-5-5`) and `form.vision.strong`
(`anthropic:claude-sonnet-5-5`). Capability check at startup (model list) so a non-vision route fails loudly.

## F. Resolver additions
- Plans for `FormSection` entries (work, education, languages) from the profile, in profile order, capped by what
  the site allows.
- Site-family answer conventions (module 04), e.g. Workday "How did you hear about us" option lists, Oracle
  country-specific phone formats.
- Legal-agreement classification (AC8) and the existing exact-match answer-bank rule.

## Tests
- Fixture pages (saved HTML + small local test server) for each new widget kind; Playwright tests with real
  Chrome (`JOBOS_TEST_CHROME`) for shadow DOM, popup listbox, split date, repeaters, filechooser upload.
- Vision fallback tests with the Fake provider returning scripted actions; guard tests: submit-like elements are
  refused, `answer_key` not in plan is rejected, password field never appears in the element list.
- Progress tracker unit tests (fingerprint transitions, loop limits).

# ADR-0019: Apply to any founder-supplied job link

- Status: Proposed (awaiting founder approval with spec 0003)
- Date: 2026-12-03
- Related: ADR-0004, 0005, 0006, 0008, 0014, 0016, 0017; spec 0003

## Context
The founder collects job links by hand (LinkedIn, company career sites, referrals) and wants JobOS to apply to all
of them. In the first real batch, 37 of 62 links were LinkedIn and most others were platforms JobOS had never
filled (Oracle, Eightfold, Google, RippleHire, …). JobOS only accepted six ATS platforms and imported whole boards.

## Decision
1. **Any URL can be imported as a single job** (no board crawl by default) via a bulk link intake.
2. **Founder-pasted LinkedIn links may be opened by the runner** in the founder's logged-in Chrome to read the job
   and its external apply link — only those links, once each, with daily caps, human pacing and auto-pause on any
   warning. This is a narrow exception to "no automated aggregator use"; it is not discovery, search or scraping,
   and no actions are taken on LinkedIn. Easy Apply stays opt-in under ADR-0006.
3. **Screenshot fallback**: when DOM methods fail, the runner sends a screenshot with numbered badges on real DOM
   elements to a vision model, which may only map questions to elements and choose one action from a fixed list;
   values come from the fill plan; the runner refuses final-submit clicks. Pure coordinate computer use is not the
   primary mechanism.
4. **Human takeover** is a first-class outcome: a stuck application keeps its tab and resumes with Continue.
5. **Claude assist** runs through Claude in Chrome with a local, token-protected JobOS MCP server that exposes only
   resolved answers for stuck applications; assist never submits.

## Consequences
+ Every link ends in a clear state; the long tail is handled with the founder's help rather than dropped.
+ Never-fabricate and the submit gate are unchanged.
− Some LinkedIn account risk remains (mitigated by caps/pause; alternative path via the extension).
− Vision steps cost more than DOM steps; measured per site family and reduced by recipes.

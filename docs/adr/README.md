# Architecture Decision Records

One decision per file, numbered, never edited after acceptance except to change status. Supersede with a new ADR.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-docs-first-spec-driven.md) | Docs-first, spec-driven development with AI coding agents | Accepted |
| [0002](0002-monorepo-python-typescript.md) | Monorepo: Python backend/agents + TypeScript web | Accepted |
| [0003](0003-temporal-durable-workflows.md) | Temporal for durable workflows and human-in-the-loop | Superseded by 0010 |
| [0004](0004-runner-local-first.md) | Local-first runner; cloud runner later; shared runner protocol | Accepted |
| [0005](0005-form-engine-deterministic-first.md) | Deterministic adapters + structured fill plans; single submit gate | Accepted |
| [0006](0006-apply-via-employer-ats.md) | Apply via employer ATS by default; platform-native apply opt-in | Accepted (amended) |
| [0007](0007-email-integration-path.md) | Email integration path: forwarding/IMAP first, Gmail API later | Accepted (amended) |
| [0008](0008-never-fabricate.md) | Never fabricate: grounded generation with provenance | Accepted |
| [0009](0009-licensing-policy.md) | Dependency licensing policy (no AGPL/GPL in core) | Accepted |
| [0010](0010-dbos-durable-workflows.md) | DBOS (Postgres-backed) durable workflows | Accepted |
| [0011](0011-llm-provider-abstraction.md) | Pluggable LLM providers (OpenRouter first) + per-task routing | Accepted |
| [0012](0012-notifications-whatsapp-resend.md) | Notifications: WhatsApp Cloud API + Resend email | Accepted |
| [0013](0013-staged-auth.md) | Staged authentication (owner token now, Clerk later) | Accepted |
| [0014](0014-learned-site-recipes.md) | Agents learn site recipes for recurring sites | Accepted |
| [0015](0015-auto-approval-rules.md) | Founder-configurable auto-approval rules | Accepted |
| [0016](0016-sign-in-walls.md) | Sign-in walls: Google SSO, vault accounts, consented account creation | Accepted |
| [0017](0017-no-aggregator-scraping.md) | Aggregator jobs via alert emails, not scraping libraries | Accepted |
| [0018](0018-typst-resume-rendering.md) | Render tailored resumes with our own Typst template (not RenderCV) | Accepted |
| [0019](0019-universal-link-apply.md) | Apply to any founder-supplied job link (LinkedIn resolution, screenshot fallback, takeover, Claude assist) | Proposed |

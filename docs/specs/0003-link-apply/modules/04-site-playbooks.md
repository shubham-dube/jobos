# Module 04 — Site playbooks (big platforms done properly)

Spec: [../spec.md](../spec.md) · ACs: AC5 · Effort: ~1–1.5 days per platform, ordered by the founder's links

## Purpose
Most large employers run one of a dozen hiring platforms. Each platform behaves the same across all its
employers, so a little platform-specific knowledge removes most AI calls and failures. A **playbook** is that
knowledge for one **site family**; a **recipe** (ADR-0014) is what JobOS learns about one specific site.

## Site family detection
`site_family(url, page)`: host patterns first, then DOM markers on the opened page (meta generator, script
hosts, known attributes). Shared table with module 01:

| Family | Host / marker | Founder's links |
|---|---|---|
| workday | `*.myworkdayjobs.com`, `*.myworkdaysite.com`, `data-automation-id` | Cisco, Visa ×2, Lumine |
| oracle_hcm | `*.oraclecloud.com/hcmUI/CandidateExperience` | Oracle, ICF ×2 |
| eightfold | `*.eightfold.ai`, `apply.careers.microsoft.com`, Eightfold script host | Microsoft ×2, PayPal |
| google_careers | `google.com/about/careers/applications` | Google ×2 |
| ripplehire | `*.ripplehire.com` | Paytm ×2 |
| successfactors / phenom | `*.successfactors.*`, `jobs.sap.com`, Phenom script host | NTT Data (verify) |
| apple_jobs | `jobs.apple.com` | Apple |
| jobvite, avature, breezy, zoho_recruit, turbohire | host patterns | one each |
| greenhouse, lever, ashby, workable, smartrecruiters, icims, taleo | host patterns | Canonical, Hevo, Workable |

## What a playbook contains (declarative where possible)
```yaml
family: workday
entry: {apply_button: "Apply", choose: "Autofill with Resume"}   # preferred start option
auth: {google_sso: true, account: "per-tenant", email_verification: link}
steps:                     # known step names → expectations
  - My Information: {sections: [], notes: "How did you hear: pick 'Job Board'/'LinkedIn' from answer bank"}
  - My Experience:  {sections: [work, education, languages, websites], resume_upload: true}
  - Application Questions: {}
  - Voluntary Disclosures: {legal: [terms_ack]}
  - Self Identify: {demographics: optional}
  - Review: {final_submit: "Submit"}
widgets: {select: popup-listbox, date: split-date, multiselect: prompt-with-search}
success: {text: ["Application Submitted", "Congratulations"], url_contains: "/userHome"}
known_traps: ["duplicate application warning", "session timeout after 30 min idle"]
```
Coded hooks (Python in the runner/workflow) only where data is not enough, e.g. Workday's prompt widgets and
Oracle's PIN step. Playbooks are versioned files in the repo (`apps/server/src/jobos/forms/playbooks/*.yaml`),
validated by a schema, unit-tested with saved fixture pages.

## Per-family notes (from public behaviour; each verified on real links during the dry run)
- **Workday** — account per employer tenant (Google SSO on many tenants; else create account + email
  verification link). 5–7 steps; resume autofill; repeaters for work/education. Highest value: very common in
  India for MNCs. Existing sign-in support is reused.
- **Oracle Recruiting Cloud (Candidate Experience)** — usually email-first: enter email → **one-time PIN by email**
  → short flow with resume upload and questions; returning candidates are recognised by email. Needs module 05
  code reading for full automation.
- **Eightfold (Microsoft, PayPal)** — sign-in (Microsoft/Google/LinkedIn/email), resume upload with parsing, a
  profile review step, then job questions. Microsoft's site requires a candidate account.
- **Google careers** — requires Google sign-in (the runner's profile is signed in); single long form, resume
  upload, education/work entries, a few questions. Google limits how many applications per period; respect caps.
- **SuccessFactors / Phenom** — Phenom is a front-end; the apply often hands off to SuccessFactors or Workday →
  detect after the Apply click and switch family.
- **Apple** — Apple ID sign-in required: always a `needs_you` login the first time (we never handle Apple ID
  passwords); after that, the session persists in the runner profile.
- **RippleHire, TurboHire, Zoho Recruit, Breezy, Jobvite, Avature** — usually single-page forms with resume
  upload; generic engine + learned recipe is expected to be enough; Avature often requires an account + email.

## Order of work (by founder's link volume × difficulty)
1. Workday (4 links, very common) 2. Oracle HCM (3) 3. Eightfold (3) 4. Google careers (2) 5. Phenom/SF
6. Others via generic engine + recipes; promote to a playbook only when ≥ 3 failures share a cause.

## Tests
One fixture set per family (saved pages per step, with personal data removed), playbook schema validation, a
dry-run canary per family against one live public posting (weekly, no submit) to catch site changes.

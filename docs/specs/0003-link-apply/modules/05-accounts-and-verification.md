# Module 05 — Accounts, one-time codes and email

Spec: [../spec.md](../spec.md) · ACs: AC2, AC5 · Effort: ~1.5 days · Builds on ADR-0016

## Today
`_authenticate` already does Google SSO → saved vault account → create account (with consent) → manual, and
after sign-up it looks for a **verification link** in connected inboxes (`services/verification.py`, IMAP mailboxes
with app passwords; emails are classified, category `verification_code` exists). One-time **codes** are not handled.

## Changes
1. **Codes, not just links.** Extend the inbox search to return `{kind: "link"|"code", value}`:
   - Candidate messages: category `verification_code`, received after the request time, sender or body related to
     the site host, company or family (Oracle, Workday, Eightfold, Avature, SuccessFactors senders).
   - Code extraction: regex first (4–8 digit or alphanumeric code near "code", "PIN", "OTP", "verification"),
     Haiku extraction only if the regex finds several candidates. The code is used once and not stored.
   - Fast polling: sync the mailbox every 10 s for up to 3 minutes (codes expire quickly), then `needs_you`.
2. **Runner fills the code**: new page kind `otp` (single code input or 6 split boxes) → `fill_code` task types it
   (split boxes handled) and continues. The LLM never sees the code.
3. **Email-first sign-in (Oracle style)**: "Enter your email" → code → continue, handled as a sign-in method
   `email_code` in `auth_plan_step` (no password, no account creation consent needed beyond the founder's email).
4. **Account creation policy** per Q4: `ask` / `always`; link batches can override (`always for this batch`).
   Every created account → audit log + visible in Settings → Accounts with site, email, created at, last used.
5. **Session keep-alive**: after a successful login on a family that persists sessions (Google, Apple, Microsoft,
   LinkedIn), record it; `check_session` before a batch starts so the founder logs in once up-front instead of
   in the middle of 30 applications ("Before we start: sign in to LinkedIn and Apple in the JobOS window").
6. **Phone OTP / SMS**: never automated → `needs_you` with the code input focused in the runner window.

## Without a connected inbox (Q5)
Everything still works, but each code becomes a `needs_you` card: "Enter the code Oracle emailed you" with an
input box in the dashboard (JobOS types it) — about 20 seconds of the founder's time per code.

## Security
- Codes and links are read only for the active application, matched by domain/company and time window, and are
  used once; email bodies stay in the existing `email_messages` table with its retention rules.
- Passwords: unchanged ADR-0016 handling (vault, fetched just-in-time, never to the LLM, never in screenshots).

## Tests
Code extraction fixtures (Oracle, Workday, Microsoft, Avature style emails; decoy codes like order numbers);
split-box OTP fixture page; email-first sign-in flow with a fake inbox; no-inbox fallback card.

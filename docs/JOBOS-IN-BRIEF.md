# JobOS in brief: what it does, its limits, what it costs

Status: In review · 2026-11-24 · Checked against the code at `25ca562`. "Est." = an estimate, not measured.

## 1. Start in 15 minutes

Open <http://localhost:3000> (password: `JOBOS_WEB_PASSWORD` in `.env`; it is still the placeholder, change it).

1. **Sign in to sites:** in the Chrome window the runner opened, sign in to Google first, then any job sites.
2. **Profile & answers:** paste your master profile → *Build profile with AI* → check every line → Save.
3. **Resumes:** upload PDFs with labels (Backend, AI…), mark one default.
4. **Answer bank:** notice period, expected pay (₹/$/£), relocation, start date.
5. **Settings → Searches:** add one search, `auto_apply` **off**. Run it. Discovery is automatic after that.
6. **Jobs:** open a good match → *Apply* → wait for it in **Review** → read every answer → approve.
7. **Settings → Mailboxes:** add a Gmail/Zoho app password, so replies update the status by themselves.

**Safe first test:** stop at step 6, before approving. By default nothing is sent until you approve.

## 2. What is built

| Part | What works |
|---|---|
| Find | Employer boards: Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Workday. 130 employers included; `uv run jobos discover-boards` adds more (389 in an earlier run). Paste a job URL or Google Form. LinkedIn/Naukri/Indeed alert emails |
| Check | Visa/eligibility for an Indian citizen, seniority, age, deadline, legitimacy, duplicates (free: no AI) |
| Score | AI fit score with reasons, gaps and which resume to use |
| Apply | Fills forms in your real Chrome, uploads files, multi-page, reads back what it typed |
| Ask | If it can't prove an answer from your facts, it asks once and remembers |
| Tailor (off) | One-page resume and cover letter per job from your own facts; code rejects invented numbers and terms |
| Review | Approve one or many, or write rules that submit by themselves |
| Track | Replies sorted: received, rejected, interview, test, offer |
| Prove | Screenshots, every answer and its source, timeline |
| Survive | Restarts, waits of up to 2 days for you, budget pauses |
| Notify | Email and WhatsApp (neither is configured yet) |

## 3. What it cannot do

- **CAPTCHAs and logins:** you do them, by design.
- **LinkedIn Easy Apply / Naukri apply:** no dedicated flow. The `platform_native_enabled` setting exists but
  **nothing enforces it yet**; leave those sites out of a search's `sources`.
- **Searches skip** SmartRecruiters, Workable, Workday and alert-email jobs unless you add them to `sources` (the
  default is Greenhouse, Lever, Ashby). Alert-email jobs usually have no description, so scores are weak.
- **Workday:** boards are read; applying is not proven past sign-in (needs your Google session).
- **No recruiter messages, referrals, interview prep or analytics.**
- **Your PC must be on:** the server and the runner both live on it.
- **Not proven at volume:** live runs were dry runs on Greenhouse and Lever. The "50 real applications" test is open.

## 4. Maximum capacity

| Limit | Value | Change it in |
|---|---|---|
| Submissions a day | 150 | `pacing.daily_cap` |
| Per company a day | 2 (same role again after 60 days) | `pacing` |
| Hours | 08:00–23:00 | `pacing.active_hours` |
| Tabs at once | 2 | runner setup |
| Jobs scored per run | 500; boards re-read every 3 h | code |
| AI spend a day | **$1** (it pauses and resumes itself) | `JOBOS_LLM_DAILY_BUDGET_USD` |

Realistically **15–30 good applications a day** (est.): your review time and the supply of matching jobs run out long
before 150.

## 5. What it costs

Hosting, database, browser and mail reading cost **₹0** (your PC). Only AI costs. OpenRouter prices on 2026-11-24, per
million tokens in/out: Haiku 5.5 $0.10/$0.50 · Sonnet 5.5 $2/$10 · Opus 5.5 $4/$20.

| Action | Cost |
|---|---|
| Find, check, duplicates | $0 |
| Score one job (Haiku) | ≈ $0.0006 (noted in the code) |
| Answer one form | est. ≈ $0.06 on Sonnet (today's setting); ≈ $0.01 Haiku first, Sonnet if stuck |
| Same question again | $0 (answer bank) |
| Tailored resume / + letter | ≈ $0.06 / + $0.035 (measured 2026-11-14, about $0.09 together) |
| Read one job email | est. < $0.001 |

| Plan, 30 days | Est. AI cost |
|---|---|
| **Lowest:** 20 a day, Haiku first, no tailoring | **≈ $10** |
| **Best value:** the same + a tailored resume for the top 5 a day | **≈ $19** |
| 20 a day on today's setting (Sonnet) | ≈ $40; the $1/day cap stops it at about $30 |
| 150 a day, Haiku first, no tailoring | ≈ $55 |
| 150 a day, all tailored with letters | ≈ $450 |

**For the lowest cost,** remove the `#` before `JOBOS_LLM_ROUTES` in `.env` and restart. Keep `tailoring.enabled` off,
or set `min_match_score: 80`. Sonnet still writes the tailored text. Avoid free models for your CV: many free tiers may
keep or train on what you send.

## 6. Recommended settings

1. Week 1: review everything, 5–10 a day. Teach it your answers.
2. Week 2: one rule: auto-submit only when score ≥ 80, legitimacy ≥ 70, `max_generated_fields: 0`,
   `max_low_confidence_fields: 0`.
3. `daily_cap: 25`, `JOBOS_LLM_DAILY_BUDGET_USD=1`.

## 7. What to build next (in order)

1. Measure: 20 real reviewed applications; record the real cost, fixes and failures.
2. Enforce `platform_native_enabled`.
3. Runner in the ORVYN Windows tray: start, stop, status (ORVYN spec 0021).
4. Workday past sign-in.
5. Extension "send this job to JobOS" (ORVYN spec 0020).
6. An always-on server, only if the PC being off actually loses you jobs.

## 8. Running it

| What | Where |
|---|---|
| Dashboard | <http://localhost:3000> |
| API | <http://localhost:8000/docs> |
| Logs | `%LOCALAPPDATA%\JobOS\logs` |
| Start all | `powershell -ExecutionPolicy Bypass -File scripts\windows\start.ps1` |

JobOS and ORVYN's local stack both use ports **5432 and 3000**: run one at a time. Data lives in the Docker volume
`jobos_pgdata` and in `data\`; neither is backed up.

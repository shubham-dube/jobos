"""Candidate settings: approval rules (ADR-0015), pacing, caps, search filters."""

from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field


class RuleConditions(BaseModel):
    ats_in: list[str] = Field(default_factory=list)
    company_in: list[str] = Field(default_factory=list)
    company_not_in: list[str] = Field(default_factory=list)
    countries_in: list[str] = Field(default_factory=list)
    remote_only: bool = False
    min_match_score: int | None = None
    min_legitimacy: int | None = None
    max_generated_fields: int | None = None
    max_low_confidence_fields: int | None = None
    answer_sources_subset_of: list[str] = Field(default_factory=list)
    platform_native: bool | None = None
    max_tailored_rephrases: int | None = None  # reworded resume lines allowed for auto-submit (spec 0002)
    allow_generated_cover_letter: bool | None = None


class ApprovalRule(BaseModel):
    name: str
    enabled: bool = True
    when: RuleConditions = Field(default_factory=RuleConditions)
    action: str = "review"  # auto_submit | review


class GateFacts(BaseModel):
    """Everything the approval rules can look at for one application."""

    ats: str
    company: str
    countries: list[str] = Field(default_factory=list)
    remote: bool = False
    match_score: int | None = None
    legitimacy: int | None = None
    generated_fields: int = 0
    low_confidence_fields: int = 0
    answer_sources: list[str] = Field(default_factory=list)
    platform_native: bool = False
    tailored_resume: bool = False
    tailored_rephrased: int = 0
    generated_cover_letter: bool = False


def _matches(cond: RuleConditions, f: GateFacts) -> bool:
    def low(xs: list[str]) -> set[str]:
        return {x.lower() for x in xs}

    if cond.ats_in and f.ats.lower() not in low(cond.ats_in):
        return False
    if cond.company_in and f.company.lower() not in low(cond.company_in):
        return False
    if cond.company_not_in and f.company.lower() in low(cond.company_not_in):
        return False
    if cond.countries_in and not (low(f.countries) & low(cond.countries_in)):
        return False
    if cond.remote_only and not f.remote:
        return False
    if cond.min_match_score is not None and (f.match_score or 0) < cond.min_match_score:
        return False
    if cond.min_legitimacy is not None and (f.legitimacy or 0) < cond.min_legitimacy:
        return False
    if cond.max_generated_fields is not None and f.generated_fields > cond.max_generated_fields:
        return False
    if cond.max_low_confidence_fields is not None and f.low_confidence_fields > cond.max_low_confidence_fields:
        return False
    if cond.answer_sources_subset_of and not set(f.answer_sources) <= set(cond.answer_sources_subset_of):
        return False
    if cond.max_tailored_rephrases is not None and f.tailored_rephrased > cond.max_tailored_rephrases:
        return False
    if cond.allow_generated_cover_letter is False and f.generated_cover_letter:
        return False
    return not (cond.platform_native is not None and cond.platform_native != f.platform_native)


def decide(rules: list[ApprovalRule], facts: GateFacts) -> tuple[str, str]:
    """Return (action, rule_name). Default is review (ADR-0015)."""
    for rule in rules:
        if rule.enabled and _matches(rule.when, facts):
            return rule.action, rule.name
    return "review", "default"


class ActiveHours(BaseModel):
    start: time = time(8, 0)
    end: time = time(23, 0)
    days: list[int] = Field(default_factory=lambda: [0, 1, 2, 3, 4, 5, 6])  # Mon=0

    def contains(self, now: datetime, tz: str) -> bool:
        local = now.astimezone(ZoneInfo(tz))
        if local.weekday() not in self.days:
            return False
        t = local.time()
        if self.start <= self.end:
            return self.start <= t <= self.end
        return t >= self.start or t <= self.end


class Pacing(BaseModel):
    daily_cap: int = 150  # max submissions per day (all sites)
    per_company_daily_cap: int = 2
    min_gap_seconds: int = 60  # min gap between two submissions on the same runner
    max_gap_seconds: int = 240
    active_hours: ActiveHours = Field(default_factory=ActiveHours)
    reapply_cooldown_days: int = 60  # same company + similar title


class Thresholds(BaseModel):
    min_match_score_to_queue: int = 60
    min_legitimacy_to_queue: int = 50
    max_jobs_scored_per_day: int = 100  # AI scoring cap (rolling 24h); the most promising unscored jobs go first
    auto_answer_confidence: float = 0.8  # answer-bank reuse threshold


class AccountSettings(BaseModel):
    use_google_sso: bool = True  # prefer "Sign in with Google" when a site offers it
    google_account: str = ""  # account to choose in Google's chooser (empty = first listed)
    account_creation: str = "ask"  # ask | always | never  (per-employer accounts, e.g. Workday)
    account_email: str = ""  # email for new accounts (default: profile email)


class TailoringSettings(BaseModel):
    """Grounded tailoring (spec 0002). Off by default: costs one LLM call (+1 verify) per application."""

    enabled: bool = False
    min_match_score: int = 0  # tailor only jobs scoring at least this (manual applies always qualify)
    rephrase: bool = True  # allow faithful rewording (checked); False = select/reorder only
    verify: bool = True  # second LLM opinion on reworded lines
    max_pages: int = 1
    cover_letter: str = "when_required"  # never | when_required | always


class ConsentPolicy(BaseModel):
    """What JobOS may accept on your behalf in application forms (spec 0003 AC8). "agree" = tick/answer yes
    automatically; "ask" = ask you once (your answer is remembered for the same wording). Privacy notices and
    "the information I gave is true" statements are always accepted: every value JobOS fills is traceable."""

    site_terms: str = "agree"  # the careers portal's own terms of use / terms and conditions
    background_check: str = "ask"  # background / criminal / credit / drug / reference checks
    arbitration: str = "ask"  # arbitration agreements, class-action or jury-trial waivers
    restrictive_covenant: str = "ask"  # non-compete, non-solicit, NDA


class LinkSettings(BaseModel):
    """Applying from pasted links (spec 0003). LinkedIn pages are opened only for links you paste, at human pace."""

    linkedin_daily_cap: int = 60  # LinkedIn job pages opened per 24 hours
    linkedin_min_gap_seconds: int = 20
    linkedin_max_gap_seconds: int = 60
    account_creation: str = "always"  # for link batches: always | ask | never (overrides accounts.account_creation)
    # Work through a paste one job at a time: read a link, apply, and only open the next link once that application
    # is finished (submitted, given up, failed). Easiest to follow while testing; turn off for volume.
    one_at_a_time: bool = True


class TakeoverSettings(BaseModel):
    """When an application gets stuck, keep its tab open and let the founder finish the step by hand."""

    on_stuck: bool = True  # False: fail and close the tab as before
    max_per_application: int = 5  # Continue presses per application before it gives up


class CandidateSettings(BaseModel):
    approval_rules: list[ApprovalRule] = Field(default_factory=list)  # empty => review everything
    consent: ConsentPolicy = Field(default_factory=ConsentPolicy)
    links: LinkSettings = Field(default_factory=LinkSettings)
    takeover: TakeoverSettings = Field(default_factory=TakeoverSettings)
    pacing: Pacing = Field(default_factory=Pacing)
    thresholds: Thresholds = Field(default_factory=Thresholds)
    platform_native_enabled: list[str] = Field(default_factory=list)  # e.g. ["linkedin", "naukri"]
    notify_channels: list[str] = Field(default_factory=lambda: ["email", "whatsapp"])
    accounts: AccountSettings = Field(default_factory=AccountSettings)
    tailoring: TailoringSettings = Field(default_factory=TailoringSettings)


class SearchFilters(BaseModel):
    """A saved search (search_profiles.filters)."""

    keywords_any: list[str] = Field(default_factory=list)  # title must contain one of these
    keywords_none: list[str] = Field(default_factory=list)  # title must contain none
    countries: list[str] = Field(default_factory=list)  # ISO2; empty = anywhere
    include_remote: bool = True
    remote_only: bool = False
    exclude_companies: list[str] = Field(default_factory=list)
    seniority_max: str = "mid"  # intern|junior|mid|senior|staff
    require_visa_friendly_abroad: bool = True
    posted_within_days: int = 45
    sources: list[str] = Field(default_factory=lambda: ["greenhouse", "lever", "ashby"])

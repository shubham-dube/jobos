"""resolve_link task (spec 0003 module 02): read one job link in the real browser.

Reads only. On LinkedIn it may click the outside "Apply" button to learn which employer page it opens, then closes
that tab: it never uses Easy Apply, never messages, follows, saves or searches.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from playwright.async_api import Page, Response

from jobos_common.runner import ApplyCandidate, ResolveLinkData, ResolveLinkPayload

from .page_ops import PageOps

CLOSED = re.compile(r"(no longer|not currently|not) accepting (applications|candidates)|applications? (are |is )?closed|"
                    r"(job|position|posting|vacancy|requisition) (is )?(no longer "
                    r"available|has been (filled|closed)|has expired|is closed)|this job (has )?expired|"
                    r"no longer (open|active|available)", re.I)
CHECKPOINT = re.compile(r"unusual activity|security (check|verification)|verify (you are|you're) (a )?human|"
                        r"let'?s do a quick security check|too many requests", re.I)
MISSING = re.compile(r"page you are looking for (doesn'?t|does not|no longer) exist|page (was )?not found|"
                     r"job (you are looking for )?(could not be|was not) found|"
                     r"(job|listing|posting|position|requisition) (listing )?(no longer exists|does not exist|doesn'?t exist)",
                     re.I)
MISSING_URL = re.compile(r"[?&](error|err)=404\b|/404(\b|$)|[?&]notfound\b", re.I)
APPLY_TEXT = re.compile(r"^\s*(easy apply|apply( now| for this (job|position|role)| on company (web)?site)?|"
                        r"i'?m interested|start (your )?application)\s*$", re.I)

PAGE_JS = """() => {
  const vis = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                        return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const ld = Array.from(document.querySelectorAll('script[type="application/ld+json"]')).map(s => s.textContent || '');
  const cands = [];
  for (const el of document.querySelectorAll('a, button, [role=button]')) {
    if (!vis(el)) continue;
    const text = (el.innerText || el.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
    if (!text || text.length > 60) continue;
    cands.push({text, href: el.href || el.getAttribute('href') || '', aria: el.getAttribute('aria-label') || ''});
  }
  const password = !!document.querySelector('input[type=password]');
  const captcha = !!document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="challenges.cloudflare"], #challenge-form');
  return {text: (document.body ? document.body.innerText : '').slice(0, 20000), ld, cands, password, captcha};
}"""

LINKEDIN_JS = """() => {
  const txt = (sel) => { const el = document.querySelector(sel); return el ? el.innerText.replace(/\\s+/g, ' ').trim() : ''; };
  const first = (...sels) => { for (const s of sels) { const t = txt(s); if (t) return t; } return ''; };
  return {
    title: first('.job-details-jobs-unified-top-card__job-title h1', '.jobs-unified-top-card__job-title', 'h1.top-card-layout__title', 'h1'),
    company: first('.job-details-jobs-unified-top-card__company-name a', '.job-details-jobs-unified-top-card__company-name',
                   '.jobs-unified-top-card__company-name', 'a.topcard__org-name-link', '.topcard__flavor'),
    location: first('.job-details-jobs-unified-top-card__primary-description-container .tvm__text',
                    '.job-details-jobs-unified-top-card__bullet', '.topcard__flavor--bullet'),
    description: first('.jobs-description__content', '.jobs-box__html-content', '.description__text', '#job-details'),
  };
}"""


def _unwrap(href: str) -> str:
    """LinkedIn wraps outside links: /redir/redirect?url=..., /safety/go?url=..."""
    p = urlsplit(href)
    if p.hostname and "linkedin.com" in p.hostname:
        q = dict(parse_qsl(p.query))
        for key in ("url", "redirect", "dest"):
            if q.get(key, "").startswith("http"):
                return unquote(q[key])
        return ""
    return href


def _outside(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return bool(host) and not host.endswith("linkedin.com") and not host.endswith("licdn.com")


async def _wait_off_linkedin(page: Page, seconds: float = 12.0) -> str:
    """A new apply tab often passes through LinkedIn redirects first; wait until it lands elsewhere."""
    for _ in range(int(seconds / 0.5)):
        if _outside(page.url):
            return page.url
        await asyncio.sleep(0.5)
    return page.url if _outside(page.url) else ""


async def resolve_link(page: Page, ops: PageOps, body: ResolveLinkPayload) -> ResolveLinkData:
    # Single-page career sites (Workday, Oracle…) load the job through their own API; when that API answers
    # 429 the page shows "doesn't exist". Count those so a busy site is retried later, not reported as missing.
    host = (urlsplit(body.url).hostname or "").lower()
    throttled: list[str] = []

    def on_response(r: Response) -> None:
        if r.status == 429 and (urlsplit(r.url).hostname or "").lower() == host:
            throttled.append(r.url)

    page.on("response", on_response)
    try:
        resp = await page.goto(body.url, wait_until="domcontentloaded", timeout=60000)
        status = resp.status if resp else None
        await ops.settle(timeout_ms=8000, stable_s=6.0)
        await ops.dismiss_banners()
        raw = await page.evaluate(PAGE_JS)
    finally:
        page.remove_listener("response", on_response)
    text = raw["text"]
    signals = {
        "rate_limited": status == 429 or bool(throttled),
        # removed jobs: a short "doesn't exist" page, or a redirect to the job list with an error flag
        "missing": bool(MISSING_URL.search(page.url)) or bool(MISSING.search(text[:3000])),
        "closed": bool(CLOSED.search(text[:5000])),  # banners sit at the top; descriptions can mention deadlines
        "checkpoint": bool(CHECKPOINT.search(text[:3000])) or any(
            k in page.url for k in ("/checkpoint/", "/authwall", "/uas/login")),
        "captcha": raw["captcha"],
        "login_wall": raw["password"],
    }
    cands = []
    for c in raw["cands"]:
        label = c["text"] if APPLY_TEXT.match(c["text"]) else (c["aria"] if APPLY_TEXT.match(c["aria"] or "") else "")
        if not label and not re.search(r"\bapply\b", c["aria"] or "", re.I):
            continue
        kind = "easy_apply" if re.search(r"easy apply", f"{c['text']} {c['aria']}", re.I) else "apply"
        href = _unwrap(c["href"]) if c["href"] else ""
        if kind == "apply" and href and _outside(href):
            kind = "external_apply"
        cands.append(ApplyCandidate(text=(label or c["aria"] or c["text"])[:80], href=href[:2000], kind=kind))
    data = ResolveLinkData(final_url=page.url, status=status, title=await page.title(), text=text,
                           json_ld=raw["ld"][:10], apply_candidates=cands[:20], signals=signals)
    if body.mode != "linkedin" or signals["checkpoint"]:
        return data

    data.details = {k: v[:20000 if k == "description" else 300] for k, v in (await page.evaluate(LINKEDIN_JS)).items()}
    easy = any(c.kind == "easy_apply" for c in cands)
    external = [c for c in cands if c.kind == "external_apply"]
    data.signals["easy_apply"] = easy
    if external:
        data.external_apply_url = external[0].href
    elif body.follow_external_apply and not easy and not signals["closed"]:
        data.external_apply_url = await _follow_apply_button(page)
    data.signals["external_apply"] = bool(data.external_apply_url)
    return data


async def _follow_apply_button(page: Page) -> str:
    """Click LinkedIn's outside "Apply" button and read where the new tab lands, then close that tab."""
    btn = page.locator("button.jobs-apply-button, a.jobs-apply-button, button[aria-label*='Apply' i], "
                       "a[aria-label*='Apply' i]").filter(has_not_text=re.compile("easy apply", re.I))
    if not await btn.count():
        return ""
    target = btn.first
    landed = ""
    try:
        async with page.context.expect_page(timeout=10000) as info:
            await target.click(timeout=5000)
        popup = await info.value
        with contextlib.suppress(Exception):
            await popup.wait_for_load_state("domcontentloaded", timeout=20000)
        landed = await _wait_off_linkedin(popup)
        with contextlib.suppress(Exception):
            await popup.close()
    except Exception:
        # Some jobs open the employer page in the same tab, or a "you're leaving LinkedIn" dialog first.
        landed = await _wait_off_linkedin(page, 6.0)
        if not landed:
            dialog = page.locator("[role=dialog] a[href]").filter(has_text=re.compile(r"continue|apply", re.I))
            if await dialog.count():
                landed = _unwrap(await dialog.first.get_attribute("href") or "")
    return landed if landed and _outside(landed) else ""

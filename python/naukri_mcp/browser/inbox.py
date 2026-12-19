"""
Naukri NVite inbox reader
=========================
Opens naukri.com/mnjuser/inbox, loads every NVite card, clicks each one and reads the detail pane.
Read-only: it only clicks the card itself, never Apply / Not interested. Opening a card marks it read.
"""

import asyncio
import logging
import re
from typing import Any, Dict, List

logger = logging.getLogger(__name__)

INBOX_URL = "https://www.naukri.com/mnjuser/inbox"
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?91[\s-]?|\(91\)\s?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
IGNORE_EMAIL = re.compile(r"naukri|naukimg|infoedge|sentry|example\.|@2x|\.png|\.jpg", re.I)


def parse_card(lines: List[str]) -> Dict[str, Any]:
    lines = [l.strip() for l in lines if l.strip()]
    out: Dict[str, Any] = {"title": lines[0] if lines else "", "location": lines[1] if len(lines) > 1 else ""}
    yrs = next((l for l in lines if re.search(r"\d+\s*-\s*\d+\s*Years", l)), "")
    m = re.match(r"\s*(\d+)\s*-\s*(\d+)\s*Years(.*)", yrs)
    out["exp_min"], out["exp_max"] = (int(m.group(1)), int(m.group(2))) if m else (None, None)
    sal = (m.group(3) if m else "").strip()
    out["salary"] = sal or "Not disclosed"
    s = re.match(r"([\d.]+)\s*-\s*([\d.]+)\s*(LPA|Lacs)", sal)
    out["salary_min_lpa"], out["salary_max_lpa"] = (float(s.group(1)), float(s.group(2))) if s else (None, None)
    posted = next((l[len("Posted by "):] for l in lines if l.startswith("Posted by ")), None)
    hiring_for = next((l for l in lines if l.startswith("Hiring for ")), None)
    company = None
    if yrs in lines:
        nxt = lines[lines.index(yrs) + 1:]
        company = next((l for l in nxt if not l.startswith(("Hiring for", "Posted by")) and not re.search(r"Reviews$", l)
                        and not re.fullmatch(r"[A-Z]", l) and not re.fullmatch(r"\d{1,2} [A-Z][a-z]{2}", l)), None)
    out["company"] = company if not posted else None
    out["recruiter"] = posted
    out["hiring_for"] = hiring_for
    out["date"] = next((l for l in lines if re.fullmatch(r"\d{1,2} [A-Z][a-z]{2}", l)), "")
    out["applied"] = "Applied" in lines
    out["walk_in"] = "Walk-in" in lines
    return out


class InboxReader:
    def __init__(self, page):
        self.page = page

    async def _ev(self, expr: str):
        return await self.page.evaluate(expr)

    async def read_all(self, max_items: int = 80, only_unread: bool = False) -> List[Dict[str, Any]]:
        await self.page.goto(INBOX_URL, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(5)
        if "login" in self.page.url:
            raise RuntimeError("Not logged in to Naukri: log in in the browser first.")
        if only_unread:
            try:
                await self.page.get_by_text(re.compile(r"^Unread \(\d+\)$")).first.click()
                await asyncio.sleep(3)
            except Exception:
                logger.warning("Unread filter not found; reading all NVites")
        last = -1
        for _ in range(20):
            n = await self._ev("(()=>{const s=document.querySelector('section.cards');if(s)s.scrollTop=s.scrollHeight;"
                               "return document.querySelectorAll('.inbox-card-wrapper').length})()")
            if n == last or n >= max_items:
                break
            last = n
            await asyncio.sleep(2.5)
        n = min(await self._ev("document.querySelectorAll('.inbox-card-wrapper').length"), max_items)
        items = []
        for i in range(n):
            card = await self._ev(f"(()=>{{const c=document.querySelectorAll('.inbox-card-wrapper')[{i}];"
                                  f"c.scrollIntoView({{block:'center'}});return c.innerText}})()")
            await asyncio.sleep(0.3)
            xy = await self._ev(f"(()=>{{const c=document.querySelectorAll('.inbox-card-wrapper')[{i}];"
                                f"const b=c.getBoundingClientRect();return [b.x+Math.min(60,b.width/4),b.y+14]}})()")
            await self.page.mouse.click(xy[0], xy[1])
            await asyncio.sleep(2.6)
            detail = await self._ev("(()=>{const d=document.querySelector('section.card-details-container');return d?d.innerText:''})()")
            html = await self._ev("(()=>{const d=document.querySelector('section.card-details-container');return d?d.innerHTML:''})()")
            link = await self._ev("(()=>{const d=document.querySelector('section.card-details-container');"
                                  "const a=d&&[...d.querySelectorAll('a[href*=job-listings]')][0];return a?a.href:null})()")
            info = parse_card(card.split("\n"))
            info["job_url"] = link
            if info["title"] and info["title"][:25].lower() not in detail.lower():
                info["detail_mismatch"] = True  # pane did not switch to this card
            emails = [e for e in dict.fromkeys(EMAIL_RE.findall(detail + " " + html)) if not IGNORE_EMAIL.search(e)]
            phones = list(dict.fromkeys(re.sub(r"[\s()-]", "", p) for p in PHONE_RE.findall(detail)))
            info.update({"index": i, "emails": emails, "phones": phones,
                         "whatsapp": bool(re.search(r"whats\s?app", detail, re.I)), "detail": detail})
            items.append(info)
        return items

"""
Naukri profile editor
=====================
Edits the logged-in Naukri profile page (naukri.com/mnjuser/profile) the way a person does:
open a section's pencil, fill the drawer, click Save, then read the section back.

Lessons built in (from a full profile rebuild on 2026-12-19):
- Inputs inside the edit drawer sit in a fixed layer, so `offsetParent` is null: visibility = getClientRects().
- Some ids are reused by the <form> (e.g. #resumeHeadline): always target `textarea#...` / `input#...`.
- The Save button has no type attribute: find it by its text.
- Suggestor inputs (key skills, preferred role) drop pasted text; type char by char, then click the exact
  `li.sugTouple`. Key skills: at most 15 and about 250 characters in total (input maxlength shrinks to what is left).
- Saving an older employment entry once flipped it to "current employment" (and ended the real current job).
  Every employment save compares all employment dates and the notice period before/after and reports any change.
- A snapshot of the whole profile text is saved before every edit, so any change can be undone by hand.
"""

import asyncio
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

PROFILE_URL = "https://www.naukri.com/mnjuser/profile"

# JS helpers injected once per call ------------------------------------------------------------
JS_LIB = r"""
(() => {
  const vis = e => !!e && e.getClientRects().length > 0;
  const norm = s => (s || '').split('\n').map(x => x.trim()).join(' ').replace(/\s+/g, ' ').trim();
  const cards = () => [...document.querySelectorAll('[class*=card]')]
      .filter(e => vis(e) && e.querySelector('[class*=edit-icon]'));
  // innermost card whose text starts with the section name (Employment, Projects, Key skills ...)
  const section = name => {
    const re = new RegExp('^' + name + '\\s*(\\n|$)', 'i');
    const c = cards().filter(e => re.test(e.innerText.trim()));
    return c.sort((a, b) => a.innerText.length - b.innerText.length)[0] || null;
  };
  // entries of a list section: one per edit icon, with the text block around it
  const entries = card => [...card.querySelectorAll('[class*=edit-icon]')].map((ic, i) => {
    let p = ic.parentElement;
    while (p && p !== card && !/[A-Z][a-z]{2} \d{4} to (Present|[A-Z][a-z]{2} \d{4})/.test(p.innerText)) p = p.parentElement;
    const lines = (p && p !== card ? p.innerText : '').split('\n').map(s => s.trim()).filter(Boolean);
    return { i, title: lines[0] || '', lines: lines.slice(0, 6) };
  });
  const center = e => { e.scrollIntoView({ block: 'center' }); const b = e.getBoundingClientRect(); return [b.x + b.width / 2, b.y + b.height / 2]; };
  const firstVis = sel => [...document.querySelectorAll(sel)].filter(vis)[0] || null;
  const drawer = () => { const b = [...document.querySelectorAll('button')].filter(x => vis(x) && norm(x.innerText) === 'Save'); return b.length ? (b[0].closest('form') || b[0].parentElement) : null; };
  window.__nk = { vis, norm, cards, section, entries, center, firstVis, drawer };
  return true;
})()
"""


class ProfileEditor:
    """Edit sections of the Naukri profile with read-back verification."""

    def __init__(self, page, snapshot_dir: Optional[str] = None):
        self.page = page
        self.snapshot_dir = Path(snapshot_dir or Path.home() / ".naukri_mcp_snapshots")

    # ---------- low-level helpers ----------
    async def _js(self, expr: str):
        await self.page.evaluate(JS_LIB)
        return await self.page.evaluate(expr)

    async def _click_xy(self, xy):
        if not xy:
            return False
        await self.page.mouse.click(xy[0], xy[1])
        return True

    async def open_profile(self) -> None:
        if not self.page.url.startswith(PROFILE_URL):
            await self.page.goto(PROFILE_URL, wait_until="domcontentloaded", timeout=60000)
        else:
            await self.page.reload(wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3)
        if "nlogin" in self.page.url or "login" in self.page.url.split("?")[0]:
            raise RuntimeError("Not logged in to Naukri: log in in the browser first (naukri_login_with_otp or by hand).")
        if await self._drawer_open():
            await self._cancel()

    async def snapshot(self, label: str) -> str:
        """Save the whole profile page text; returns the file path."""
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.snapshot_dir / f"profile_{datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^a-z0-9]+', '_', label.lower())[:40]}.txt"
        path.write_text(await self.page.evaluate("document.body.innerText"), encoding="utf-8")
        return str(path)

    async def _section_text(self, name: str) -> str:
        return await self._js(f"(()=>{{const c=__nk.section({name!r});return c?c.innerText:''}})()")

    async def _open_edit(self, section: str, index: int = 0) -> None:
        xy = await self._js(
            f"(()=>{{const c=__nk.section({section!r});if(!c)return null;"
            f"const e=c.querySelectorAll('[class*=edit-icon]')[{index}];return e?__nk.center(e):null}})()")
        if not xy:
            raise RuntimeError(f"Edit icon {index} of section '{section}' not found")
        await asyncio.sleep(0.4)
        xy = await self._js(
            f"(()=>{{const c=__nk.section({section!r});const e=c.querySelectorAll('[class*=edit-icon]')[{index}];"
            f"const b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]}})()")
        await self._click_xy(xy)
        await asyncio.sleep(2.5)
        if not await self._drawer_open():
            raise RuntimeError(f"Editor for '{section}' #{index} did not open")

    async def _drawer_open(self) -> bool:
        return bool(await self._js("!!__nk.drawer()"))

    async def _value(self, sel: str):
        return await self._js(f"(()=>{{const e=__nk.firstVis({sel!r});return e?e.value:null}})()")

    async def _fill(self, sel: str, text: str) -> str:
        xy = await self._js(f"(()=>{{const e=__nk.firstVis({sel!r});return e?__nk.center(e):null}})()")
        if not xy:
            raise RuntimeError(f"Field {sel} not found in the editor")
        await asyncio.sleep(0.3)
        xy = await self._js(f"(()=>{{const b=__nk.firstVis({sel!r}).getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]}})()")
        await self._click_xy(xy)
        await self._js(f"(()=>{{const e=__nk.firstVis({sel!r});e.focus();e.select&&e.select();}})()")
        await self.page.keyboard.press("Control+A")
        await self.page.keyboard.press("Delete")
        if text:
            await self.page.keyboard.insert_text(text)
        await asyncio.sleep(0.8)
        val = await self._value(sel)
        if (val or "") != text:
            raise RuntimeError(f"Field {sel} holds {len(val or '')} chars after fill, expected {len(text)} (field limit?)")
        return val

    async def _click_sel(self, sel: str) -> bool:
        xy = await self._js(f"(()=>{{const e=__nk.firstVis({sel!r});return e?__nk.center(e):null}})()")
        if not xy:
            return False
        await asyncio.sleep(0.3)
        xy = await self._js(f"(()=>{{const b=__nk.firstVis({sel!r}).getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]}})()")
        await self._click_xy(xy)
        await asyncio.sleep(1.0)
        return True

    async def _pick_li(self, text: str) -> bool:
        """Click the visible dropdown/suggestion <li> whose normalised text equals `text`."""
        xy = await self._js(
            f"(()=>{{const t={text.lower()!r};const e=[...document.querySelectorAll('li')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText).toLowerCase()===t)[0];"
            f"return e?__nk.center(e):null}})()")
        if not xy:
            return False
        await asyncio.sleep(0.3)
        xy = await self._js(
            f"(()=>{{const t={text.lower()!r};const e=[...document.querySelectorAll('li')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText).toLowerCase()===t)[0];"
            f"const b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]}})()")
        await self._click_xy(xy)
        await asyncio.sleep(1.2)
        return True

    async def _dropdown(self, sel: str, option: str) -> None:
        if not await self._click_sel(sel):
            raise RuntimeError(f"Dropdown {sel} not found")
        if not await self._pick_li(option):
            opts = await self._js("[...document.querySelectorAll('li')].filter(__nk.vis).map(x=>__nk.norm(x.innerText)).slice(0,30)")
            raise RuntimeError(f"Option '{option}' not in {sel}: {opts}")

    async def _save(self) -> None:
        xy = await self._js("(()=>{const b=[...document.querySelectorAll('button')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText)==='Save')[0];return b?__nk.center(b):null})()")
        if not xy:
            raise RuntimeError("Save button not found")
        await asyncio.sleep(0.3)
        xy = await self._js("(()=>{const b=[...document.querySelectorAll('button')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText)==='Save')[0];const r=b.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]})()")
        await self._click_xy(xy)
        await asyncio.sleep(3.5)
        if await self._drawer_open():
            errs = await self._js("[...document.querySelectorAll('[class*=error],[class*=Error],.erLbl')].filter(__nk.vis).map(e=>__nk.norm(e.innerText)).filter(Boolean).slice(0,5)")
            raise RuntimeError(f"Editor still open after Save (validation?): {errs}")

    async def _cancel(self) -> None:
        xy = await self._js("(()=>{const b=[...document.querySelectorAll('button')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText)==='Cancel')[0];return b?__nk.center(b):null})()")
        if xy:
            await self._click_xy(xy)
            await asyncio.sleep(1.5)

    async def _guard(self, coro, label: str) -> Dict[str, Any]:
        """Snapshot, run the edit, cancel the drawer on failure."""
        await self.open_profile()
        snap = await self.snapshot(label)
        try:
            result = await coro()
            result["snapshot_before"] = snap
            return result
        except Exception as e:
            if await self._drawer_open():
                await self._cancel()
            return {"success": False, "error": str(e), "snapshot_before": snap}

    # ---------- simple text sections ----------
    async def update_headline(self, headline: str) -> Dict[str, Any]:
        if not (5 <= len(headline.split())) or len(headline) > 250:
            return {"success": False, "error": f"Headline must be at least 5 words and at most 250 characters (got {len(headline)})"}

        async def run():
            await self._open_edit("Resume headline")
            await self._fill("textarea#resumeHeadline", headline)
            await self._save()
            await self.open_profile()  # reload: the section re-renders after Save
            after = await self._section_text("Resume headline")
            ok = headline in after
            return {"success": ok, "readback": after.split("\n", 1)[-1].strip()}
        return await self._guard(run, "headline")

    async def update_summary(self, summary: str) -> Dict[str, Any]:
        if len(summary) > 1000:
            return {"success": False, "error": f"Summary is {len(summary)} characters; Naukri allows 1000"}

        async def run():
            await self._open_edit("Profile summary")
            await self._fill("textarea#profileSummaryTxt", summary)
            await self._save()
            await self.open_profile()  # reload: the section re-renders after Save
            after = await self._section_text("Profile summary")
            ok = summary[:120] in after.replace("\n", " ")
            return {"success": ok, "readback": after[:400]}
        return await self._guard(run, "summary")

    # ---------- key skills ----------
    async def set_key_skills(self, skills: List[str]) -> Dict[str, Any]:
        skills = [s.strip() for s in skills if s.strip()]
        total = sum(len(s) for s in skills) + max(len(skills) - 1, 0)
        if len(skills) > 15:
            return {"success": False, "error": f"{len(skills)} skills given; Naukri allows 15"}
        if total > 250:
            return {"success": False, "error": f"Skills add up to about {total} characters; Naukri allows about 250. Use shorter names."}

        async def run():
            await self._open_edit("Key skills")
            current = await self._js("[...document.querySelectorAll('.chipsContainer .chip')].filter(__nk.vis).map(c=>c.title||__nk.norm(c.innerText))")
            want_l = {s.lower() for s in skills}
            removed, added, skipped = [], [], []
            for chip in current:
                if chip.lower() not in want_l:
                    if await self._click_sel(f'i[aria-label="Remove {chip}"]'):
                        removed.append(chip)
            have_l = {c.lower() for c in current} - {r.lower() for r in removed}
            for s in skills:
                if s.lower() in have_l:
                    continue
                room = await self._js("(()=>{const e=__nk.firstVis('input#FIELD_PROFILE_KEY_SKILLS');return e?e.maxLength:-1})()")
                if room != -1 and room < len(s):
                    skipped.append(f"{s} (no room: {room} chars left)")
                    continue
                await self._click_sel("input#FIELD_PROFILE_KEY_SKILLS")
                await self.page.keyboard.type(s, delay=90)
                await asyncio.sleep(1.5)
                if await self._pick_li(s):
                    added.append(s)
                else:
                    opts = await self._js("[...document.querySelectorAll('li.sugTouple')].filter(__nk.vis).map(x=>__nk.norm(x.innerText)).slice(0,6)")
                    skipped.append(f"{s} (no exact suggestion; Naukri offers: {opts})")
                    await self._fill("input#FIELD_PROFILE_KEY_SKILLS", "")
            final = await self._js("[...document.querySelectorAll('.chipsContainer .chip')].filter(__nk.vis).map(c=>c.title||__nk.norm(c.innerText))")
            await self._save()
            await self.open_profile()  # reload: the section re-renders after Save
            after = await self._section_text("Key skills")
            return {"success": not skipped, "removed": removed, "added": added, "skipped": skipped,
                    "final_skills": final, "readback": after.split("\n", 1)[-1].strip()}
        return await self._guard(run, "key_skills")

    # ---------- employment ----------
    async def list_employment(self) -> List[Dict[str, Any]]:
        return await self._js("(()=>{const c=__nk.section('Employment');return c?__nk.entries(c):[]})()")

    @staticmethod
    def _dates(entry: Dict[str, Any]) -> Dict[str, Any]:
        txt = " | ".join(entry.get("lines", []))
        m = re.search(r"([A-Z][a-z]{2}) (\d{4}) to (Present|([A-Z][a-z]{2}) (\d{4}))", txt)
        n = re.search(r"(\d+ (?:Days?|Months?|Month)|\d+ days or less|Serving[^|]*?) Notice Period", txt, re.I)
        return {"current": bool(m and m.group(3) == "Present"),
                "end_month": m.group(4) if m and m.group(3) != "Present" else None,
                "end_year": m.group(5) if m and m.group(3) != "Present" else None,
                "notice": n.group(1) if n else None,
                "line": m.group(0) if m else None}

    async def _assert_status(self, d: Dict[str, Any]) -> None:
        """Inside an open employment form: set current/previous, end date or notice period explicitly."""
        if d["current"]:
            await self._click_sel("input#FIELD_CURRENT_EMPLOYMENT-yes")
            if d.get("notice") and await self._js("!!__nk.firstVis('input#notice-period-droopeFor')"):
                if (await self._value("input#notice-period-droopeFor") or "") != d["notice"]:
                    await self._dropdown("input#notice-period-droopeFor", d["notice"])
        else:
            await self._click_sel("input#FIELD_CURRENT_EMPLOYMENT-no")
            end_vis = "!!__nk.firstVis('input#FIELD-PROFILE-DURATION-endYearFor')"
            if not await self._js(end_vis):
                # Root cause of the 'previous job becomes current' flip (2026-12-19): the form can open with
                # 'previous' ticked but the current-job layout (joining date only, no end date). Saving it drops
                # the end date. Toggling yes -> no re-renders the previous-job layout with the end-date fields.
                await self._click_sel("input#FIELD_CURRENT_EMPLOYMENT-yes")
                await asyncio.sleep(0.8)
                await self._click_sel("input#FIELD_CURRENT_EMPLOYMENT-no")
                await asyncio.sleep(0.8)
            if not await self._js(end_vis):
                raise RuntimeError("End-date fields did not appear for a previous job; not saving (it would become 'current')")
            if d.get("end_year"):
                await self._dropdown("input#FIELD-PROFILE-DURATION-endYearFor", d["end_year"])
                await self._dropdown("input#FIELD-PROFILE-DURATION-endMonthFor", d["end_month"])

    async def _restore_dates(self, before: List[Dict[str, Any]]) -> List[str]:
        """Put employment current/previous flags, end dates and notice back to `before` (wrong 'current' first)."""
        done = []
        for want_current in (False, True):
            for b in before:
                d = self._dates(b)
                if d["current"] != want_current:
                    continue
                now = next((x for x in await self.list_employment() if x["title"] == b["title"]), None)
                if not now or self._dates(now)["line"] == d["line"] and self._dates(now)["notice"] == d["notice"]:
                    continue
                await self._open_edit("Employment", now["i"])
                await self._assert_status(d)
                await self._save()
                await self.open_profile()
                done.append(f"restored {b['title']}: {d['line']}" + (f", notice {d['notice']}" if d.get("notice") else ""))
        return done

    def _date_changes(self, before, after) -> List[Dict[str, Any]]:
        out = []
        for b in before:
            a = next((x for x in after if x["title"] == b["title"]), None)
            bd, ad = self._dates(b), (self._dates(a) if a else {})
            if (bd.get("line"), bd.get("notice")) != (ad.get("line"), ad.get("notice")):
                out.append({"entry": b["title"], "before": [bd.get("line"), bd.get("notice")], "after": [ad.get("line"), ad.get("notice")]})
        return out

    async def update_employment_description(self, title_contains: str, description: str) -> Dict[str, Any]:
        if len(description) > 4000:
            return {"success": False, "error": f"Description is {len(description)} characters; Naukri allows 4000"}

        async def run():
            before = await self.list_employment()
            match = [e for e in before if title_contains.lower() in " ".join(e["lines"][:2]).lower()]
            if len(match) != 1:
                return {"success": False, "error": f"'{title_contains}' matches {len(match)} employment entries",
                        "entries": [e["lines"][:2] for e in before]}
            entry = match[0]
            await self._open_edit("Employment", entry["i"])
            # Naukri has turned a previous job into 'current' on a plain description save (seen twice on
            # 2026-12-19 for the oldest full-time job): re-assert status and dates in the form every time.
            await self._assert_status(self._dates(entry))
            await self._fill("textarea#jobDescription", description)
            await self._save()
            await self.open_profile()
            after = await self.list_employment()
            changes = self._date_changes(before, after)
            res = {"entry": entry["lines"][:3]}
            if changes:
                res["date_changes_after_save"] = changes
                res["repairs"] = await self._restore_dates(before)
                after = await self.list_employment()
                left = self._date_changes(before, after)
                if left:
                    res["WARNING"] = "Employment dates/notice still differ after automatic repair: fix on Naukri now"
                    res["still_different"] = left
            res["readback"] = next((x["lines"] for x in after if x["title"] == entry["title"]), [])
            desc_ok = description.split("\n")[0][:60] in " ".join(res["readback"])
            res["success"] = desc_ok and not res.get("WARNING")
            return res
        return await self._guard(run, "employment")

    async def repair_employment_dates(self, current_title_contains: str, notice: Optional[str] = None,
                                      previous_end_dates: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        """Make exactly one entry current (with notice period) and give previous entries their end dates.
        previous_end_dates: {"<title text>": "Jan 2023", ...} for entries that wrongly show 'to Present'."""
        async def run():
            entries = await self.list_employment()
            target = []
            for e in entries:
                d = self._dates(e)
                head = " ".join(e["lines"][:2]).lower()
                if current_title_contains.lower() in head:
                    target.append({**e, "lines": e["lines"] + ([f"{notice} Notice Period"] if notice else []),
                                   "_d": {**d, "current": True, "notice": notice or d.get("notice"),
                                          "line": (d["line"] or "").split(" to ")[0] + " to Present"}})
                else:
                    end = next((v for k, v in (previous_end_dates or {}).items() if k.lower() in head), None)
                    if d["current"] and not end:
                        return {"success": False, "error": f"'{e['title']}' shows 'to Present': give its end date in previous_end_dates"}
                    nd = dict(d)
                    if end:
                        mon, yr = end.split()
                        nd.update(current=False, end_month=mon, end_year=yr, notice=None,
                                  line=(d["line"] or "").split(" to ")[0] + f" to {mon} {yr}")
                    target.append({**e, "_d": nd})
            done = []
            for want_current in (False, True):
                for t in target:
                    d = t["_d"]
                    if d["current"] != want_current:
                        continue
                    now = next((x for x in await self.list_employment() if x["title"] == t["title"]), None)
                    nd = self._dates(now) if now else {}
                    if nd.get("line") == d["line"] and (not d["current"] or nd.get("notice") == d.get("notice")):
                        continue
                    await self._open_edit("Employment", now["i"])
                    await self._assert_status(d)
                    await self._save()
                    await self.open_profile()
                    done.append(f"{t['title']}: {d['line']}" + (f", notice {d['notice']}" if d['current'] and d.get('notice') else ""))
            final = [[x["title"], self._dates(x)["line"], self._dates(x)["notice"]] for x in await self.list_employment()]
            return {"success": True, "changed": done, "employment_now": final}
        return await self._guard(run, "repair_employment")

    # ---------- projects ----------
    async def list_projects(self) -> List[Dict[str, Any]]:
        return await self._js("(()=>{const c=__nk.section('Projects');return c?__nk.entries(c):[]})()")

    async def update_project(self, title_contains: str, details: Optional[str] = None, skills_used: Optional[str] = None,
                             client: Optional[str] = None) -> Dict[str, Any]:
        async def run():
            items = await self.list_projects()
            match = [p for p in items if title_contains.lower() in p["title"].lower()]
            if len(match) != 1:
                return {"success": False, "error": f"'{title_contains}' matches {len(match)} projects", "projects": [p["title"] for p in items]}
            await self._open_edit("Projects", match[0]["i"])
            if details is not None:
                await self._fill("textarea#projectDetails", details)
            if client is not None:
                await self._fill("input#FIELD_SUGGESTER_CLIENT", client)
            if skills_used is not None:
                await self._fill("input#FIELD_SUGGESTER_SKILLS_USED", skills_used)
            await self._save()
            await self.open_profile()  # reload: the section re-renders after Save
            after = next((p for p in await self.list_projects() if p["title"] == match[0]["title"]), None)
            text = " ".join(after["lines"]) if after else ""
            ok = bool(after)
            if details is not None:
                ok = ok and details.split("\n")[0][:60] in text
            if client is not None:
                # Naukri's client suggester can swap free text for an unrelated company on save: check it
                ok = ok and len(after["lines"]) > 1 and after["lines"][1].startswith(client)
            return {"success": ok, "project": match[0]["title"], "readback": after["lines"] if after else []}
        return await self._guard(run, "project")

    async def add_project(self, title: str, details: str, start_year: str, start_month: str,
                          in_progress: bool = True, end_year: Optional[str] = None, end_month: Optional[str] = None,
                          client: Optional[str] = None, tag: Optional[str] = None) -> Dict[str, Any]:
        """tag = the employment/education label exactly as Naukri lists it, e.g. 'Data Analyst - Acme Corp'."""
        async def run():
            if any(p["title"].lower() == title.lower() for p in await self.list_projects()):
                return {"success": False, "error": f"A project titled '{title}' already exists; use naukri_update_project"}
            xy = await self._js("(()=>{const e=[...document.querySelectorAll('*')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText)==='Add project'&&x.children.length<2).pop();return e?__nk.center(e):null})()")
            if not xy:
                raise RuntimeError("'Add project' link not found")
            await asyncio.sleep(0.4)
            xy = await self._js("(()=>{const e=[...document.querySelectorAll('*')].filter(x=>__nk.vis(x)&&__nk.norm(x.innerText)==='Add project'&&x.children.length<2).pop();const b=e.getBoundingClientRect();return [b.x+b.width/2,b.y+b.height/2]})()")
            await self._click_xy(xy)
            await asyncio.sleep(2.5)
            await self._fill("input#FIELD_INPUT_PROJECT_TITLE", title)
            if tag:
                await self._dropdown("input#FIELD-DROPDOWN-TAG-THIS-PROJECT-WITH-YOUR-EMPLOYMENT-EDUCATIONFor", tag)
            if client:
                await self._fill("input#FIELD_SUGGESTER_CLIENT", client)
            await self._click_sel("input#FIELD_RADIO_BUTTONS_PROJECT_STATUS-" + ("inProgress" if in_progress else "finished"))
            await self._dropdown("input#FIELD-PROFILE-DURATION-PROJECTDURATION-startYearFor", str(start_year))
            await self._dropdown("input#FIELD-PROFILE-DURATION-PROJECTDURATION-startMonthFor", start_month)
            if not in_progress:
                if not (end_year and end_month):
                    raise RuntimeError("A finished project needs end_year and end_month")
                await self._dropdown("input#FIELD-PROFILE-DURATION-PROJECTDURATION-endYearFor", str(end_year))
                await self._dropdown("input#FIELD-PROFILE-DURATION-PROJECTDURATION-endMonthFor", end_month)
            await self._fill("textarea#projectDetails", details)
            await self._save()
            await self.open_profile()  # reload: the section re-renders after Save
            after = next((p for p in await self.list_projects() if p["title"].lower() == title.lower()), None)
            return {"success": bool(after), "readback": after["lines"] if after else []}
        return await self._guard(run, "add_project")

    # ---------- resume ----------
    async def upload_resume(self, file_path: str) -> Dict[str, Any]:
        p = Path(file_path)
        if not p.is_file():
            return {"success": False, "error": f"File not found: {file_path}"}
        if p.suffix.lower() not in (".pdf", ".doc", ".docx", ".rtf") or p.stat().st_size > 2 * 1024 * 1024:
            return {"success": False, "error": "Naukri accepts pdf/doc/docx/rtf up to 2 MB"}

        async def run():
            await self.page.set_input_files("input#attachCV", str(p))
            await asyncio.sleep(7)
            await self.open_profile()
            text = await self._section_text("Resume")
            if not text:
                text = await self.page.evaluate("document.body.innerText")
            ok = p.name in text
            m = re.search(re.escape(p.name) + r"\s*\n\s*(Uploaded on [^\n]+)", text)
            return {"success": ok, "file": p.name, "uploaded": m.group(1) if m else None}
        return await self._guard(run, "resume")

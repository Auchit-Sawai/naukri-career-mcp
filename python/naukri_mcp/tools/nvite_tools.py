"""
NVite review: score every recruiter invite against the candidate's targets, decide the action
(APPLY / EMAIL / CALL / WAIT / SKIP) and draft recruiter e-mails. Drafts are text only: nothing is sent.

Config (naukri_mcp_config.json, keep it private):
  "candidate": {"name", "years", "phone", "email", "linkedin", "notice", "current_role", "pitch": [..], "cv_file"},
  "targets":   {"strong": [..], "medium": [..], "negative": [..], "gaps": [..], "locations": [..],
                "min_salary_lpa": 0, "strong_score": 8, "medium_score": 4}
"""

import difflib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_TARGETS = {
    "strong": [], "medium": ["business analyst", "data analyst"], "negative": [],
    "gaps": ["sql", "python", "power bi", "tableau", "cfa", "cipm", "frm"],
    "locations": [], "min_salary_lpa": 0, "strong_score": 8, "medium_score": 4,
}
GENERIC_MAILBOXES = re.compile(r"^(hr\d*|hiring\w*|careers?|jobs?|recruit\w*|talent\w*|info|resume|cv)$", re.I)


def _has(text: str, kw: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])", text) is not None


def _domain_warning(email: str, names: List[str]) -> Optional[str]:
    """Flag a domain that looks like a misspelling of the company name (e.g. "acmme" vs "acme")."""
    root = email.split("@")[-1].split(".")[0].lower()
    for name in names:
        for word in re.findall(r"[a-z]{5,}", (name or "").lower()):
            r = difflib.SequenceMatcher(None, root, word).ratio()
            if 0.75 <= r < 1.0 and root != word:
                return f"domain '{root}' looks like a misspelling of '{word}': check before sending (try {email.split('@')[0]}@{word}.com?)"
    return None


def score_nvite(item: Dict[str, Any], targets: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    t = {**DEFAULT_TARGETS, **(targets or {})}
    title = (item.get("title") or "").lower()
    text = (title + " \n" + (item.get("detail") or "")).lower()
    score, why = 0, []
    strong = [k for k in t["strong"] if _has(text, k)]
    medium = [k for k in t["medium"] if _has(text, k)]
    neg = [k for k in t["negative"] if _has(text, k)]
    s_pts = min(len(strong) * 3, 15) + sum(2 for k in strong if _has(title, k))
    score += s_pts + min(len(medium), 4) - 4 * len(neg)
    if strong:
        why.append("matches: " + ", ".join(strong[:8]))
    if neg:
        why.append("off-target: " + ", ".join(neg[:5]))
    yrs = candidate.get("years")
    if yrs and item.get("exp_min") is not None:
        if item["exp_min"] <= yrs <= item["exp_max"] + 1:
            score += 2
        else:
            score -= 3
            why.append(f"experience {item['exp_min']}-{item['exp_max']} yrs vs your {yrs}")
    if t["locations"]:
        if any(l.lower() in (item.get("location") or "").lower() for l in t["locations"]) or "india" == (item.get("location") or "").lower():
            score += 1
        else:
            score -= 2
            why.append(f"location {item.get('location')}")
    if t["min_salary_lpa"] and item.get("salary_max_lpa") is not None and item["salary_max_lpa"] < t["min_salary_lpa"]:
        score -= 2
        why.append(f"salary up to {item['salary_max_lpa']} LPA")
    gaps = [g for g in t["gaps"] if _has(text, g)]
    fit = "strong" if score >= t["strong_score"] else ("medium" if score >= t["medium_score"] else "low")
    names = [item.get("company"), item.get("recruiter"), item.get("hiring_for"), item.get("title")]
    warnings = [w for w in (_domain_warning(e, names) for e in item.get("emails", [])) if w]
    if item.get("detail_mismatch"):
        warnings.append("detail pane did not match the card: re-check this NVite by hand")
    # Naukri's own job match score (job page). Auchit's rule 2026-12-19: 3+ criteria matched, or Keyskills matched = must apply.
    ms = item.get("match_score") or []
    n_match = sum(1 for m in ms if m.get("matched"))
    key_ok = any(m.get("matched") and "keyskill" in m.get("criterion", "").lower().replace(" ", "") for m in ms)
    must = bool(ms) and (n_match >= 3 or key_ok)
    naukri_match = (f"{n_match}/{len(ms)}" + (" incl. Keyskills" if key_ok else "")) if ms else None
    # action
    contact = bool(item.get("emails") or item.get("phones"))
    if must and not item.get("applied"):
        action = "MUST APPLY" + (" + EMAIL" if item.get("emails") else (" + CALL" if item.get("phones") else ""))
        if item.get("company_site_apply"):
            action += " (on company site)"
    elif fit == "low" and not must:
        action = "SKIP"
    elif not item.get("applied"):
        base = "APPLY" if fit == "strong" else "MAYBE (read JD)"
        action = base + (" + EMAIL" if item.get("emails") else (" + CALL" if item.get("phones") else ""))
    elif item.get("emails"):
        action = "EMAIL (follow-up)"
    elif item.get("phones"):
        action = "CALL / WHATSAPP" if item.get("whatsapp") else "CALL"
    else:
        action = "WAIT (applied, no contact given)"
    return {"fit": fit, "score": score, "why": why, "matched": strong, "naukri_match": naukri_match, "must_apply": must, "gaps_mentioned": gaps, "action": action,
            "has_contact": contact, "warnings": warnings}


def _first_name(email: str) -> str:
    local = email.split("@")[0]
    part = re.split(r"[._\-\d]", local)[0]
    if not part or GENERIC_MAILBOXES.match(local) or GENERIC_MAILBOXES.match(part) or len(part) < 3:
        return "Hiring Team"
    return part.capitalize()


def draft_email(item: Dict[str, Any], review: Dict[str, Any], candidate: Dict[str, Any]) -> Optional[Dict[str, str]]:
    if not item.get("emails"):
        return None
    to = item["emails"][0]
    name = candidate.get("name", "")
    role = item.get("title", "")
    org = item.get("company") or item.get("hiring_for") or item.get("recruiter") or ""
    yrs = candidate.get("years")
    subj = f"{role} – {name}" + (f", {int(yrs)}+ yrs" if yrs else "") + (f" ({candidate['current_role']})" if candidate.get("current_role") else "")
    opener = (f"I received your NVite on Naukri for the {role} role" + (f" ({item.get('location')})" if item.get("location") else "")
              + (" and have applied." if item.get("applied") else ". I'd like to be considered for it."))
    generic = {"fund", "funds", "nav", "securities", "equities", "indices", "open-end", "reconciliation"}
    m = [k for k in review.get("matched", []) if k not in generic]
    m = [k for k in m if not any(k != o and k in o for o in m)][:4]
    match_line = ""
    if m:
        kws = m[0] if len(m) == 1 else ", ".join(m[:-1]) + " and " + m[-1]
        match_line = f"\nThe role's focus on {kws} is close to my day-to-day work.\n"
    pitch = "\n".join(f"- {p}" for p in candidate.get("pitch", []))
    tail = []
    if candidate.get("notice"):
        tail.append(f"Notice period: {candidate['notice']}.")
    tail.append("My CV is attached." if candidate.get("cv_file") else "I can share my CV on request.")
    if candidate.get("phone"):
        tail.append(f"I'm happy to talk at {candidate['phone']} at a time that suits you.")
    sig = " | ".join(x for x in [name, candidate.get("phone"), candidate.get("email"), candidate.get("linkedin")] if x)
    body = (f"Hi {_first_name(to)},\n\n{opener}\n{match_line}\n"
            + (f"In brief:\n{pitch}\n\n" if pitch else "")
            + " ".join(tail) + f"\n\nRegards,\n{sig}\n")
    return {"to": to, "cc": ", ".join(item["emails"][1:]), "subject": subj, "body": body,
            "attach": candidate.get("cv_file", ""), "org": org}


def call_notes(item: Dict[str, Any], review: Dict[str, Any], candidate: Dict[str, Any]) -> Optional[str]:
    if not item.get("phones"):
        return None
    kws = next((w[len("matches: "):] for w in review.get("why", []) if w.startswith("matches: ")), "")
    return (f"Call {', '.join(item['phones'])}" + (" (WhatsApp mentioned)" if item.get("whatsapp") else "") +
            f": 'Hi, this is {candidate.get('name', '')}. I got your NVite on Naukri for {item.get('title')}"
            + (" and applied" if item.get("applied") else "") + ". " +
            (f"I work on {kws}. " if kws else "") +
            (f"I have {candidate.get('years')} years of experience" if candidate.get("years") else "") +
            (f", notice period {candidate['notice']}" if candidate.get("notice") else "") +
            ". Can I share my CV, and what are the next steps?'")


ORDER = {"MUST APPLY + EMAIL": -3, "MUST APPLY + CALL": -2, "MUST APPLY": -1, "MUST APPLY (on company site)": -1,
         "MUST APPLY + EMAIL (on company site)": -3, "MUST APPLY + CALL (on company site)": -2, "APPLY + EMAIL": 0, "APPLY + CALL": 1, "APPLY": 2, "EMAIL (follow-up)": 3, "CALL / WHATSAPP": 4, "CALL": 4,
         "MAYBE (read JD) + EMAIL": 5, "MAYBE (read JD) + CALL": 5, "MAYBE (read JD)": 6,
         "WAIT (applied, no contact given)": 7, "SKIP": 9}


def build_report(items: List[Dict[str, Any]], config: Dict[str, Any], out_dir: Path) -> str:
    cand, targets = config.get("candidate", {}), config.get("targets", {})
    rows = []
    for it in items:
        rv = score_nvite(it, targets, cand)
        rows.append({**{k: v for k, v in it.items() if k != "detail"}, **rv,
                     "draft": draft_email(it, rv, cand) if rv["fit"] != "low" else None,
                     "call": call_notes(it, rv, cand) if rv["fit"] != "low" else None})
    rows.sort(key=lambda r: (ORDER.get(r["action"], 5), {"strong": 0, "medium": 1, "low": 2}[r["fit"]], -r["score"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    (out_dir / f"nvites_{stamp}.json").write_text(json.dumps(
        [{**r, "detail": next((i["detail"] for i in items if i["index"] == r["index"]), "")} for r in rows],
        indent=1, ensure_ascii=False), encoding="utf-8")

    def org(r):
        return r.get("company") or (f"via {r['recruiter']}" if r.get("recruiter") else "") or r.get("hiring_for") or ""

    lines = [f"NVITE REVIEW {datetime.now():%Y-%m-%d %H:%M} — {len(rows)} invites read (nothing applied, declined or sent)", ""]
    act = [r for r in rows if r["action"].startswith("MUST") or r["fit"] == "strong"
           or (r["fit"] == "medium" and not r["action"].startswith("WAIT"))]
    waiting = [r for r in rows if r["fit"] == "medium" and r["action"].startswith("WAIT")]
    lines.append(f"ACTION LIST ({len(act)}):")
    for r in act:
        c = ", ".join(r["emails"] + r["phones"]) or "no contact"
        nm = f" [Naukri match {r['naukri_match']}]" if r.get("naukri_match") else ""
        lines.append(f"- [{r['action']}]{nm} [{r['fit']} {r['score']}] {r['title']} | {org(r)} | {r['location']} | "
                     f"{r.get('exp_min')}-{r.get('exp_max')} yrs | {r['salary']} | {r.get('date', '')} | {c}")
        if r.get("job_url") or r.get("url"):
            lines.append(f"    {r.get('job_url') or r.get('url')}")
        if r["why"]:
            lines.append(f"    why: {'; '.join(r['why'])}")
        if r["gaps_mentioned"]:
            lines.append(f"    JD asks for: {', '.join(r['gaps_mentioned'])}")
        for w in r["warnings"]:
            lines.append(f"    WARNING: {w}")
        if r.get("call"):
            lines.append(f"    {r['call']}")
    if waiting:
        lines += ["", f"APPLIED, MEDIUM FIT, NOTHING TO DO ({len(waiting)}): " + "; ".join(f"{r['title']} ({org(r)})" for r in waiting)]
    skipped = [r for r in rows if r not in act and r not in waiting]
    lines += ["", f"SKIPPED ({len(skipped)}): " + "; ".join(f"{r['title']} ({', '.join(r['why'][-1:]) or 'low match'})" for r in skipped)]
    drafts = [r for r in act if r.get("draft")]
    if drafts:
        lines += ["", f"DRAFT E-MAILS ({len(drafts)}) — not sent; review, attach the CV and send yourself:"]
        for r in drafts:
            d = r["draft"]
            lines += ["", "-" * 70, f"To: {d['to']}" + (f"\nCc: {d['cc']}" if d["cc"] else ""), f"Subject: {d['subject']}",
                      f"Attach: {d['attach'] or '(your CV)'}", "", d["body"]]
            lines += [f"WARNING: {w}" for w in r["warnings"]]
    report = "\n".join(lines)
    (out_dir / f"nvites_{stamp}.md").write_text(report, encoding="utf-8")
    return report + f"\n\nSaved: {out_dir / f'nvites_{stamp}.md'} (+ .json with every JD)"

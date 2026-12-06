"""Deterministic fit score. Pure functions; no I/O.

fit = 100 × base × location × employment, then capped at 40 if a must-have skill is below the bar.

  base = 0.55·skills + 0.20·seniority + 0.15·role + 0.10·domain

  skills     weighted mean of min(your proficiency / required level, 1); must-haves count double.
             Untested skills count as 0, and the breakdown says "untested" so you know to take the test.
  seniority  1 if the job's level matches yours, 0.6 one step off, 0.2 two steps, 0 beyond.
  role       how well the title matches your target titles.
  domain     1 if the job is in a domain you care about, 0.5 if not (or you listed none).
  location   can you actually be hired? 0 means no, so the whole score is 0.
  employment your weight for full-time / contract / etc.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from .regions import region_includes

SENIORITY = ["intern", "junior", "mid", "senior", "staff", "principal"]
MUST_HAVE_BAR = 0.5          # proficiency / required level below this = "missing"
MISSING_CAP = 40
EVIDENCE_CAP = 0.7
SYNONYMS = [(r"machine learning", "ml"), (r"artificial intelligence", "ai"), (r"\bsr\b", "senior"),
            (r"\bmle\b", "ml engineer"), (r"engineering", "engineer"), (r"scientist", "scientist")]


def effective_proficiency(results: list[dict], now: datetime | None = None) -> dict[str, dict]:
    """Latest result per skill, with confidence decaying over two years (never below 60% of the score)."""
    now = now or datetime.now(timezone.utc)
    latest: dict[str, dict] = {}
    for r in sorted(results, key=lambda r: r["taken_at"]):
        latest[r["skill_id"]] = r
    out = {}
    for sid, r in latest.items():
        p = float(r["proficiency"])
        if r.get("method") == "evidence":
            p = min(p, EVIDENCE_CAP)
        age = (now - r["taken_at"]).days
        out[sid] = {"p": round(p * max(0.6, 1 - age / 730), 3), "method": r.get("method", "test"), "age_days": age}
    return out


def location_factor(job: dict, user: dict) -> tuple[float, str]:
    home = user.get("home_country", "KE")
    reloc = user.get("open_to_relocation", True)
    elig, visa = job.get("eligibility") or "unknown", job.get("visa_sponsorship")
    if elig == "worldwide":
        return 1.0, "remote, worldwide"
    if elig == "regions":
        regs = job.get("eligible_regions") or []
        if region_includes(regs, home):
            return 1.0, f"remote, open to {', '.join(regs)}"
        return 0.0, f"remote, limited to {', '.join(regs) or 'other regions'}"
    if elig == "onsite":
        jc = job.get("job_country")
        if jc and jc.upper() == home.upper():
            return 1.0, "in your country"
        if not reloc:
            return 0.0, "requires relocating"
        if visa is True:
            return 0.95, f"relocation to {jc or 'office'} with visa sponsorship"
        if visa is False:
            return 0.0, f"{jc or 'office'}: no visa sponsorship"
        return 0.5, f"relocation to {jc or 'office'}, sponsorship not mentioned"
    return 0.6, "location unclear, check the listing"


def seniority_score(job_level: str | None, user_level: str) -> float:
    try:
        d = abs(SENIORITY.index(job_level or "mid") - SENIORITY.index(user_level))
    except ValueError:
        return 0.6
    return [1.0, 0.6, 0.2][d] if d < 3 else 0.0


def _title_tokens(t: str) -> set[str]:
    t = t.lower()
    for a, b in SYNONYMS:
        t = re.sub(a, b, t)
    return {w for w in re.findall(r"[a-z]+", t) if w not in {"senior", "junior", "staff", "lead", "principal", "the", "and", "of", "i", "ii", "iii"}}


def role_score(title: str, targets: list[str]) -> float:
    tt = _title_tokens(title)
    best = 0.0
    for target in targets or []:
        g = _title_tokens(target)
        if g:
            best = max(best, len(tt & g) / len(g))
    return round(best, 3)


def score(job: dict, user: dict, prof: dict[str, dict]) -> tuple[int, dict]:
    must, nice = job.get("must_have") or [], job.get("nice_to_have") or []
    levels = job.get("required_levels") or {}
    skills, missing, untested = [], [], []
    num = den = 0.0
    for sid in must + nice:
        need = float(levels.get(sid, 0.7))
        have = prof.get(sid, {}).get("p", 0.0)
        ratio = min(have / need, 1.0) if need else 1.0
        w = 2.0 if sid in must else 1.0
        num, den = num + w * ratio, den + w
        state = "untested" if sid not in prof else ("met" if ratio >= 0.999 else ("below" if ratio >= MUST_HAVE_BAR else "missing"))
        skills.append({"id": sid, "must": sid in must, "need": need, "have": round(have, 2), "state": state})
        if sid in must and ratio < MUST_HAVE_BAR:
            (untested if sid not in prof else missing).append(sid)
    skill_s = num / den if den else 0.5          # no recognised skills listed: neutral

    sen = seniority_score(job.get("seniority"), user.get("seniority", "mid"))
    role = role_score(job.get("title", ""), user.get("target_titles") or [])
    doms = set(user.get("domains") or [])
    dom = 1.0 if doms & set(job.get("job_domains") or []) else 0.5
    loc, loc_why = location_factor(job, user)
    emp_type = job.get("employment_type") or "unknown"
    emp = float((user.get("employment_prefs") or {}).get(emp_type, 0.9))

    base = 0.55 * skill_s + 0.20 * sen + 0.15 * role + 0.10 * dom
    fit = 100 * base * loc * emp
    capped = bool(missing or untested) and fit > MISSING_CAP
    if missing or untested:
        fit = min(fit, MISSING_CAP)
    fit = int(round(fit))

    return fit, {
        "skills": skills, "skill_score": round(skill_s, 3), "seniority": sen, "role": role, "domain": dom,
        "location": loc, "location_reason": loc_why, "employment": emp, "employment_type": emp_type,
        "missing": missing, "untested": untested, "capped": capped,
        "uncapped": int(round(100 * base * loc * emp)),
    }

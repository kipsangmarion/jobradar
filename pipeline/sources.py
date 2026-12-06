"""Job sources. Each fetcher returns a list of normalised job dicts:

    source, source_id, company, title, location_raw, url, description,
    workplace (remote|hybrid|onsite|unknown), employment_type, posted_at (ISO str or None)

Parsers (parse_*) are pure functions of the API payload so they can be tested on fixtures.
"""
from __future__ import annotations

import html
import logging
import re
from datetime import datetime, timezone

import httpx

log = logging.getLogger(__name__)
UA = {"User-Agent": "JobRadar/1.0 (personal job search tool)"}
MAX_DESC = 12_000


def html_to_text(s: str | None) -> str:
    if not s:
        return ""
    s = html.unescape(s)                       # Greenhouse double-escapes its HTML
    s = re.sub(r"(?i)<(br|/p|/li|/h\d|/div)\s*/?>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n- ", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"[ \t\xa0]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n\n", s)
    return s.strip()[:MAX_DESC]


_EMP = {
    "fulltime": "full_time", "full-time": "full_time", "full time": "full_time", "permanent": "full_time",
    "contract": "contract", "contractor": "contract", "freelance": "contract",
    "parttime": "part_time", "part-time": "part_time", "part time": "part_time",
    "intern": "internship", "internship": "internship",
    "temporary": "temporary", "temp": "temporary",
}


def norm_employment(s: str | None) -> str:
    if not s:
        return "unknown"
    k = s.strip().lower().replace("_", " ")
    if k in _EMP:
        return _EMP[k]
    for key, v in _EMP.items():
        if key in k:
            return v
    return "unknown"


def norm_workplace(s: str | None, location: str = "") -> str:
    k = (s or "").lower().replace("-", "")
    if "remote" in k:
        return "remote"
    if "hybrid" in k:
        return "hybrid"
    if "onsite" in k or "office" in k:
        return "onsite"
    loc = location.lower()
    if "remote" in loc or "anywhere" in loc:
        return "remote"
    if "hybrid" in loc:
        return "hybrid"
    return "unknown"


def _iso_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ ATS boards (per company)
def parse_greenhouse(payload: dict, company: str) -> list[dict]:
    out = []
    for j in payload.get("jobs", []):
        loc = (j.get("location") or {}).get("name") or ""
        out.append(dict(
            source="greenhouse", source_id=str(j["id"]), company=company, title=j["title"].strip(),
            location_raw=loc, url=j.get("absolute_url"), description=html_to_text(j.get("content")),
            workplace=norm_workplace(None, loc), employment_type="unknown",
            posted_at=j.get("first_published") or j.get("updated_at"),
        ))
    return out


def parse_lever(payload: list, company: str) -> list[dict]:
    out = []
    for j in payload:
        cats = j.get("categories") or {}
        locs = cats.get("allLocations") or [cats.get("location") or ""]
        loc = " / ".join(x for x in locs if x)
        desc = j.get("descriptionPlain") or html_to_text(j.get("description"))
        for lst in j.get("lists") or []:
            desc += "\n\n" + lst.get("text", "") + "\n" + html_to_text(lst.get("content"))
        out.append(dict(
            source="lever", source_id=j["id"], company=company, title=j["text"].strip(),
            location_raw=loc, url=j.get("hostedUrl"), description=desc[:MAX_DESC],
            workplace=norm_workplace(j.get("workplaceType"), loc),
            employment_type=norm_employment(cats.get("commitment")),
            posted_at=_iso_ms(j.get("createdAt")),
        ))
    return out


def parse_ashby(payload: dict, company: str) -> list[dict]:
    out = []
    for j in payload.get("jobs", []):
        if j.get("isListed") is False:
            continue
        locs = [j.get("location") or ""] + [s.get("location", "") for s in j.get("secondaryLocations") or []]
        loc = " / ".join(x for x in locs if x)
        out.append(dict(
            source="ashby", source_id=j.get("id") or j.get("jobUrl"), company=company,
            title=j["title"].strip(), location_raw=loc, url=j.get("jobUrl"),
            description=(j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")))[:MAX_DESC],
            workplace=norm_workplace(j.get("workplaceType"), loc),
            employment_type=norm_employment(j.get("employmentType")),
            posted_at=j.get("publishedAt"),
        ))
    return out


# ------------------------------------------------------------------ remote job boards (global)
def parse_remoteok(payload: list) -> list[dict]:
    out = []
    for j in payload:
        if "position" not in j:                # first element is the legal notice
            continue
        out.append(dict(
            source="remoteok", source_id=str(j["id"]), company=j.get("company", "").strip(),
            title=j["position"].strip(), location_raw=j.get("location") or "Remote",
            url=j.get("url"), description=html_to_text(j.get("description")),
            workplace="remote", employment_type="unknown", posted_at=j.get("date"),
        ))
    return out


def parse_remotive(payload: dict) -> list[dict]:
    out = []
    for j in payload.get("jobs", []):
        out.append(dict(
            source="remotive", source_id=str(j["id"]), company=j.get("company_name", "").strip(),
            title=j["title"].strip(), location_raw=j.get("candidate_required_location") or "Remote",
            url=j.get("url"), description=html_to_text(j.get("description")),
            workplace="remote", employment_type=norm_employment(j.get("job_type")),
            posted_at=j.get("publication_date"),
        ))
    return out


# ------------------------------------------------------------------ fetching
ENDPOINTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{board}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{board}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{board}",
}
PARSERS = {"greenhouse": parse_greenhouse, "lever": parse_lever, "ashby": parse_ashby}


def fetch_all(config: dict, client: httpx.Client | None = None) -> tuple[list[dict], list[str]]:
    """Returns (jobs, errors). A failing board is logged and skipped, never fatal."""
    client = client or httpx.Client(timeout=30, headers=UA, follow_redirects=True)
    jobs, errors = [], []
    for ats, boards in (config.get("boards") or {}).items():
        for b in boards or []:
            board, company = (b["board"], b["name"]) if isinstance(b, dict) else (b, b)
            url = ENDPOINTS[ats].format(board=board)
            try:
                r = client.get(url)
                r.raise_for_status()
                got = PARSERS[ats](r.json(), company)
                jobs += got
                log.info("%s/%s: %d jobs", ats, board, len(got))
            except Exception as e:  # noqa: BLE001
                errors.append(f"{ats}/{board}: {e}")
                log.warning("skip %s/%s: %s", ats, board, e)

    feeds = config.get("feeds") or {}
    if feeds.get("remoteok"):
        try:
            r = client.get("https://remoteok.com/api")
            r.raise_for_status()
            jobs += parse_remoteok(r.json())
        except Exception as e:  # noqa: BLE001
            errors.append(f"remoteok: {e}")
    if feeds.get("remotive"):
        for cat in feeds.get("remotive_categories", ["software-dev", "data"]):
            try:
                r = client.get("https://remotive.com/api/remote-jobs", params={"category": cat})
                r.raise_for_status()
                jobs += parse_remotive(r.json())
            except Exception as e:  # noqa: BLE001
                errors.append(f"remotive/{cat}: {e}")
    return jobs, errors

"""Turn a raw listing into structured requirements.

The LLM only *extracts* (eligibility, skills, seniority, employment type). It never scores:
scoring is deterministic code in scoring.py, so a 72% means the same thing every day.
Without ANTHROPIC_API_KEY a keyword heuristic is used instead (worse, but free and testable).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re

import httpx

from .regions import country_in_text

log = logging.getLogger(__name__)
MODEL = os.environ.get("JOBRADAR_MODEL", "claude-haiku-5-5")
ELIGIBILITY = {"worldwide", "regions", "onsite", "unknown"}
EMPLOYMENT = {"full_time", "contract", "part_time", "internship", "temporary", "unknown"}
SENIORITY = ["intern", "junior", "mid", "senior", "staff", "principal"]
DOMAINS = ["health", "climate", "agriculture", "energy", "finance", "education", "research", "llms", "robotics",
           "autonomy", "security", "ads", "ecommerce", "developer_tools", "government", "nonprofit"]


# ------------------------------------------------------------------ dedup
def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


TITLE_SYNONYMS = [(r"\bmachine learning\b", "ml"), (r"\bartificial intelligence\b", "ai"), (r"\bsr\b", "senior"),
                  (r"\bjr\b", "junior"), (r"\bmle\b", "ml engineer")]


def _norm_title(t: str) -> str:
    t = _norm(t)
    for a, b in TITLE_SYNONYMS:
        t = re.sub(a, b, t)
    return t


def job_key(company: str, title: str, location: str) -> str:
    """Same company + title + location = same job, whichever board it came from or how often it's reposted."""
    return hashlib.sha1(f"{_norm(company)}|{_norm_title(title)}|{_norm(location)}".encode()).hexdigest()[:16]


def dedupe(jobs: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for j in jobs:
        k = job_key(j["company"], j["title"], j["location_raw"])
        if k not in seen or len(j.get("description") or "") > len(seen[k].get("description") or ""):
            seen[k] = {**j, "id": k}
    return list(seen.values())


def title_relevant(title: str, keywords: list[str]) -> bool:
    t = f" {_norm(title)} "
    return any(f" {_norm(k)} " in t or (len(_norm(k)) > 4 and _norm(k) in t) for k in keywords)


# ------------------------------------------------------------------ LLM extraction
PROMPT = """You extract structured facts from a job listing for a job-matching tool. Return ONLY a JSON object.

Skill taxonomy (use these ids only): {skills}
Domain tags (use these only): {domains}

Fields:
- eligibility: one of
    "worldwide" = remote and open to candidates anywhere
    "regions"   = remote but limited to specific countries/regions/time zones
    "onsite"    = on-site or hybrid at a specific location
    "unknown"   = can't tell
- eligible_regions: for "regions", the allowed places as ISO alpha-2 codes or names like "Africa", "EMEA",
  "Europe", "EU", "Americas", "APAC". A time-zone requirement like "UTC±3" → list the regions it covers. Else [].
- job_country: ISO alpha-2 country of the office for onsite/hybrid, else null.
- visa_sponsorship: true if the listing offers visa sponsorship or relocation support, false if it says it
  can't sponsor / must already have work authorisation, null if not mentioned.
- eligibility_quote: the shortest exact phrase from the listing that justifies eligibility (max 25 words), or "".
- employment_type: one of {employment}
- seniority: one of {seniority}
- must_have: taxonomy ids that are clearly required.
- nice_to_have: taxonomy ids that are preferred/bonus.
- required_levels: for each id in must_have + nice_to_have, 0.5 (basic familiarity), 0.7 (working proficiency)
  or 0.9 (expert / deep experience).
- job_domains: matching domain tags.
- other_requirements: up to 5 short strings for requirements outside the taxonomy (degrees, years, languages).

Listing
Company: {company}
Title: {title}
Location: {location}
Workplace: {workplace}
Description:
{description}"""


def _clean(d: dict, taxonomy_ids: set[str]) -> dict:
    must = [s for s in d.get("must_have") or [] if s in taxonomy_ids]
    nice = [s for s in d.get("nice_to_have") or [] if s in taxonomy_ids and s not in must]
    levels = {}
    for s in must + nice:
        try:
            levels[s] = min(max(float((d.get("required_levels") or {}).get(s, 0.7)), 0.3), 1.0)
        except (TypeError, ValueError):
            levels[s] = 0.7
    elig = d.get("eligibility") if d.get("eligibility") in ELIGIBILITY else "unknown"
    vs = d.get("visa_sponsorship")
    return dict(
        eligibility=elig,
        eligible_regions=[str(r) for r in d.get("eligible_regions") or []] if elig == "regions" else [],
        job_country=(d.get("job_country") or None) and str(d["job_country"]).upper()[:2],
        visa_sponsorship=vs if isinstance(vs, bool) else None,
        eligibility_quote=str(d.get("eligibility_quote") or "")[:300],
        employment_type=d.get("employment_type") if d.get("employment_type") in EMPLOYMENT else "unknown",
        seniority=d.get("seniority") if d.get("seniority") in SENIORITY else "mid",
        must_have=must, nice_to_have=nice, required_levels=levels,
        job_domains=[x for x in d.get("job_domains") or [] if x in DOMAINS],
        other_requirements=[str(x)[:120] for x in (d.get("other_requirements") or [])[:5]],
    )


def extract_llm(job: dict, taxonomy_ids: set[str], client: httpx.Client, api_key: str) -> dict:
    prompt = PROMPT.format(
        skills=", ".join(sorted(taxonomy_ids)), domains=", ".join(DOMAINS), employment=", ".join(sorted(EMPLOYMENT)),
        seniority=", ".join(SENIORITY), company=job["company"], title=job["title"],
        location=job.get("location_raw") or "", workplace=job.get("workplace") or "unknown",
        description=(job.get("description") or "")[:8000],
    )
    r = client.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
        json={"model": MODEL, "max_tokens": 1200, "messages": [{"role": "user", "content": prompt}]},
        timeout=60,
    )
    r.raise_for_status()
    text = "".join(b.get("text", "") for b in r.json()["content"])
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0)) if m else {}
    out = _clean(data, taxonomy_ids)
    # The ATS's own structured employment type beats the model's guess.
    if job.get("employment_type") not in (None, "unknown"):
        out["employment_type"] = job["employment_type"]
    out["extracted_by"] = MODEL
    return out


# ------------------------------------------------------------------ heuristic fallback
SKILL_PATTERNS = {
    "python": r"\bpython\b", "sql": r"\bsql\b|postgres|bigquery|snowflake",
    "backend_apis": r"\b(django|fastapi|flask|rest api|grpc|microservice)", "software_eng": r"code review|unit test|software engineering|ci/cd",
    "statistics": r"statistic|probabilit|bayesian|hypothesis test", "classical_ml": r"scikit|sklearn|xgboost|lightgbm|gradient boost|random forest",
    "deep_learning": r"deep learning|neural network", "pytorch": r"pytorch", "tensorflow": r"tensorflow|keras|\bjax\b",
    "nlp": r"\bnlp\b|natural language", "llm_apps": r"\brag\b|retrieval.augmented|langchain|llamaindex|agents?\b.*llm|llm.*agents?|prompt engineering|\bevals?\b",
    "llm_finetuning": r"fine.?tun|rlhf|\bdpo\b|\blora\b|post.?training", "computer_vision": r"computer vision|image|object detection|segmentation",
    "multimodal": r"multimodal|multi-modal|vision.language|\bvlm", "rl": r"reinforcement learning|\brl\b",
    "gnn": r"graph neural|\bgnn|graph ml", "time_series": r"time.series|forecast", "recsys": r"recommend(er|ation) system|ranking system",
    "geospatial": r"geospatial|\bgis\b|remote sensing|satellite", "mlops": r"mlops|model deployment|model serving|monitoring|mlflow|kubeflow",
    "docker": r"docker|container", "kubernetes": r"kubernetes|\bk8s\b", "cloud": r"\baws\b|\bgcp\b|azure|google cloud|sagemaker|vertex",
    "data_engineering": r"spark|kafka|airflow|dbt|data pipeline|etl", "distributed_training": r"distributed training|multi-gpu|cuda|deepspeed|fsdp|megatron",
    "experimentation": r"a/b test|experimentation|causal inference", "research_methods": r"publication|neurips|icml|iclr|acl\b|peer.reviewed|research papers?",
}
NICE_HEADER = re.compile(r"(nice to have|preferred|bonus|plus if|good to have|desirable)", re.I)


def extract_heuristic(job: dict, taxonomy_ids: set[str]) -> dict:
    desc = job.get("description") or ""
    loc = job.get("location_raw") or ""
    text = f"{job['title']}\n{loc}\n{desc}".lower()
    split = NICE_HEADER.search(desc)
    req_part, nice_part = (desc[: split.start()], desc[split.start():]) if split else (desc, "")
    must = [s for s, p in SKILL_PATTERNS.items() if s in taxonomy_ids and re.search(p, (job["title"] + "\n" + req_part).lower())]
    nice = [s for s, p in SKILL_PATTERNS.items() if s in taxonomy_ids and s not in must and re.search(p, nice_part.lower())]

    l = loc.lower()
    regions: list[str] = []
    if re.search(r"worldwide|anywhere|global|work from anywhere", l + " " + desc.lower()[:600]) and "remote" in text:
        elig = "worldwide"
    elif job.get("workplace") == "remote" or "remote" in l:
        for name in ["africa", "emea", "europe", "americas", "latam", "apac", "north america"]:
            if name in l:
                regions.append(name.title() if name not in ("emea", "latam", "apac") else name.upper())
        c = country_in_text(loc)
        if c:
            regions.append(c)
        elig = "regions" if regions else "unknown"
    elif loc:
        elig = "onsite"
    else:
        elig = "unknown"

    d = desc.lower()
    if re.search(r"(no|not able to|unable to|cannot|can't|do not|don't|will not)\s+(offer\s+|provide\s+)?(visa\s+)?sponsor", d) \
            or re.search(r"must (already )?(be authori[sz]ed|have (the )?right) to work", d):
        visa = False
    elif re.search(r"visa sponsorship|sponsor (your |a )?visa|relocation (support|assistance|package)", d):
        visa = True
    else:
        visa = None

    t = job["title"].lower()
    years = [int(y) for y in re.findall(r"(\d{1,2})\+?\s*(?:\+\s*)?years", d)[:3] if int(y) < 30]
    if re.search(r"\bintern", t):
        sen = "intern"
    elif re.search(r"principal|distinguished", t):
        sen = "principal"
    elif re.search(r"\bstaff\b", t):
        sen = "staff"
    elif re.search(r"senior|\bsr\.?\b|\blead\b", t) or (years and min(years) >= 6):
        sen = "senior"
    elif re.search(r"junior|\bjr\.?\b|graduate|associate|entry", t) or (years and max(years) <= 1):
        sen = "junior"
    else:
        sen = "mid"

    domains = [x for x, p in {
        "health": r"health|clinical|medical|patient", "climate": r"climate|carbon|emission", "agriculture": r"agricultur|farm|crop",
        "energy": r"energy|grid|solar", "finance": r"fintech|financial|payments|banking", "education": r"education|learning platform|edtech",
        "research": r"research", "llms": r"\bllm|large language", "robotics": r"robot", "nonprofit": r"non.?profit|ngo",
    }.items() if re.search(p, text)]

    return _clean(dict(
        eligibility=elig, eligible_regions=regions, job_country=country_in_text(loc) if elig == "onsite" else None,
        visa_sponsorship=visa, eligibility_quote=loc, employment_type=job.get("employment_type") or "unknown",
        seniority=sen, must_have=must, nice_to_have=nice, required_levels={}, job_domains=domains,
        other_requirements=[f"{min(years)}+ years" ] if years else [],
    ), taxonomy_ids) | {"extracted_by": "heuristic"}


def extract(job: dict, taxonomy_ids: set[str], client: httpx.Client | None = None) -> dict:
    key = os.environ.get("ANTHROPIC_API_KEY")
    if key:
        try:
            return extract_llm(job, taxonomy_ids, client or httpx.Client(), key)
        except Exception as e:  # noqa: BLE001
            log.warning("LLM extraction failed for %s (%s); using heuristic", job.get("id"), e)
    return extract_heuristic(job, taxonomy_ids)

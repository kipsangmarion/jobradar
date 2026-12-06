"""Daily run: fetch → dedupe → store → classify new relevant jobs → score for every user → ghost check → digest.

    SUPABASE_DB_URL=postgresql://... python -m pipeline.run [--no-fetch] [--no-email] [--fixtures DIR]
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import httpx
import psycopg
import yaml
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import classify, digest, scoring, sources

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("jobradar")
MAX_CLASSIFY = int(os.environ.get("JOBRADAR_MAX_CLASSIFY", "400"))
GHOST_DAYS = int(os.environ.get("JOBRADAR_GHOST_DAYS", "30"))
STALE_DAYS = 7


def load_taxonomy() -> list[dict]:
    return json.loads((ROOT / "site/data/taxonomy.json").read_text())["skills"]


def sync_skills(cur, taxonomy):
    for s in taxonomy:
        cur.execute("insert into skills (id, name, category) values (%s,%s,%s) "
                    "on conflict (id) do update set name = excluded.name, category = excluded.category",
                    (s["id"], s["name"], s["category"]))


def upsert_jobs(cur, jobs: list[dict]) -> int:
    new = 0
    for j in jobs:
        cur.execute(
            """insert into jobs (id, source, source_id, company, title, location_raw, url, description,
                                 workplace, employment_type, posted_at)
               values (%(id)s, %(source)s, %(source_id)s, %(company)s, %(title)s, %(location_raw)s, %(url)s,
                       %(description)s, %(workplace)s, %(employment_type)s, %(posted_at)s)
               on conflict (id) do update set last_seen = now(), active = true,
                       url = excluded.url, description = coalesce(excluded.description, jobs.description)
               returning (xmax = 0) as inserted""", j)
        new += cur.fetchone()["inserted"]
    cur.execute("update jobs set active = false where active and last_seen < now() - %s * interval '1 day'", (STALE_DAYS,))
    return new


def classify_pending(cur, keywords: list[str], tax_ids: set[str]) -> int:
    cur.execute("select * from jobs where active and extracted_at is null order by first_seen desc")
    pending = [j for j in cur.fetchall() if classify.title_relevant(j["title"], keywords)][:MAX_CLASSIFY]
    client = httpx.Client(timeout=60)
    for j in pending:
        x = classify.extract(j, tax_ids, client)
        cur.execute(
            """update jobs set eligibility=%s, eligible_regions=%s, job_country=%s, visa_sponsorship=%s,
                   eligibility_quote=%s, employment_type=%s, seniority=%s, must_have=%s, nice_to_have=%s,
                   required_levels=%s, job_domains=%s, other_requirements=%s, extracted_by=%s, extracted_at=now()
               where id=%s""",
            (x["eligibility"], x["eligible_regions"], x["job_country"], x["visa_sponsorship"], x["eligibility_quote"],
             x["employment_type"], x["seniority"], x["must_have"], x["nice_to_have"], Jsonb(x["required_levels"]),
             x["job_domains"], x["other_requirements"], x["extracted_by"], j["id"]))
    return len(pending)


def score_all(cur) -> int:
    cur.execute("select * from profiles")
    users = cur.fetchall()
    cur.execute("select * from jobs where active and extracted_at is not null")
    jobs = cur.fetchall()
    n = 0
    for u in users:
        cur.execute("select skill_id, proficiency, method, taken_at from skill_results where user_id=%s", (u["id"],))
        prof = scoring.effective_proficiency(cur.fetchall())
        for j in jobs:
            if not classify.title_relevant(j["title"], u["target_titles"] or []) and scoring.role_score(j["title"], u["target_titles"]) < 0.5:
                continue
            fit, br = scoring.score(j, u, prof)
            if fit <= 0:
                continue
            cur.execute(
                """insert into matches (user_id, job_id, fit, breakdown) values (%s,%s,%s,%s)
                   on conflict (user_id, job_id) do update set fit=excluded.fit, breakdown=excluded.breakdown, scored_at=now()""",
                (u["id"], j["id"], fit, Jsonb(br)))
            n += 1
    return n


def ghost_check(cur) -> int:
    cur.execute("select set_config('jobradar.source', 'pipeline', true)")
    cur.execute("""update applications set stage = 'ghosted'
                   where stage in ('applied','screen') and last_activity_at < now() - %s * interval '1 day'""", (GHOST_DAYS,))
    return cur.rowcount


def send_digests(cur, dry_run: bool) -> int:
    site = os.environ.get("SITE_URL", "")
    cur.execute("select * from profiles where digest_enabled")
    sent = 0
    for u in cur.fetchall():
        cur.execute("""select m.*, j.title, j.company, j.url, j.source from matches m join jobs j on j.id = m.job_id
                       where m.user_id=%s and m.notified_at is null and m.status='new' and j.active
                       order by m.fit desc""", (u["id"],))
        ms = [m for m in cur.fetchall() if digest.worth_sending(m, u["min_fit"])][:20]
        cur.execute("""select e.*, a.company, a.title from application_events e join applications a on a.id = e.application_id
                       where e.user_id=%s and e.kind='stage_change' and e.source in ('gmail','pipeline')
                         and e.created_at > coalesce(%s, now() - interval '1 day')""", (u["id"], u["last_digest_at"]))
        evs = cur.fetchall()
        if not ms and not evs:
            continue
        subject, body = digest.render(u, ms, evs, site)
        if dry_run:
            log.info("[dry run] would email %s: %s", u["email"], subject)
        else:
            digest.send(u["email"], subject, body)
        cur.execute("update matches set notified_at = now() where user_id=%s and job_id = any(%s)",
                    (u["id"], [m["job_id"] for m in ms]))
        cur.execute("update profiles set last_digest_at = now() where id=%s", (u["id"],))
        sent += 1
    return sent


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--no-email", action="store_true", help="log digests instead of sending")
    ap.add_argument("--fixtures", help="load jobs from JSON files in this dir instead of the network")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    cfg = yaml.safe_load((ROOT / "pipeline/sources.yaml").read_text())
    taxonomy = load_taxonomy()
    tax_ids = {s["id"] for s in taxonomy}
    stats = {"started": datetime.now(timezone.utc).isoformat()}

    with psycopg.connect(os.environ["SUPABASE_DB_URL"], row_factory=dict_row, autocommit=False) as conn:
        cur = conn.cursor()
        sync_skills(cur, taxonomy)
        if a.fixtures:
            raw = [j for f in sorted(Path(a.fixtures).glob("*.json")) for j in json.loads(f.read_text())]
            errors = []
        elif a.no_fetch:
            raw, errors = [], []
        else:
            raw, errors = sources.fetch_all(cfg)
        jobs = classify.dedupe(raw)
        stats |= {"fetched": len(raw), "unique": len(jobs), "source_errors": errors}
        stats["new_jobs"] = upsert_jobs(cur, jobs)
        conn.commit()

        cur.execute("select coalesce(array_agg(distinct t), '{}') as t from profiles, unnest(target_titles) t")
        keywords = (cfg.get("title_keywords") or []) + list(cur.fetchone()["t"])
        stats["classified"] = classify_pending(cur, keywords, tax_ids)
        conn.commit()
        stats["scored"] = score_all(cur)
        stats["ghosted"] = ghost_check(cur)
        conn.commit()
        stats["digests"] = send_digests(cur, dry_run=a.no_email)
        conn.commit()

    log.info("run summary: %s", json.dumps(stats))
    return stats


if __name__ == "__main__":
    main()

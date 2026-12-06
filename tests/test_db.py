"""Runs the real schema on a throwaway Postgres database.

    TEST_PG=postgresql://postgres@/postgres?host=/tmp&port=54329 pytest tests/test_db.py
"""
import json
import os
import uuid
from pathlib import Path

import psycopg
import pytest
from psycopg.rows import dict_row

from pipeline import run as pipeline_run
from pipeline import sources

ROOT = Path(__file__).parent.parent
ADMIN = os.environ.get("TEST_PG")
pytestmark = pytest.mark.skipif(not ADMIN, reason="set TEST_PG to a Postgres admin URL")

MARION, FRIEND = uuid.UUID(int=1), uuid.UUID(int=2)


@pytest.fixture(scope="module")
def db_url():
    name = f"jr_test_{uuid.uuid4().hex[:8]}"
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f"create database {name}")
    url = ADMIN.replace("/postgres?", f"/{name}?")
    with psycopg.connect(url, autocommit=True) as c:
        c.execute((ROOT / "tests/supabase_stub.sql").read_text())
        c.execute((ROOT / "supabase/schema.sql").read_text())
        c.execute((ROOT / "supabase/seed_skills.sql").read_text())
        c.execute("insert into auth.users values (%s,'marion@example.com'), (%s,'friend@example.com')", (MARION, FRIEND))
    yield url
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute(f"drop database {name} with (force)")


def as_user(conn, uid):
    conn.execute("set role authenticated")
    conn.execute("select set_config('request.jwt.claim.sub', %s, false)", (str(uid),))


def test_signup_creates_profile(db_url):
    with psycopg.connect(db_url, row_factory=dict_row) as c:
        rows = c.execute("select email, home_country, min_fit from profiles order by email").fetchall()
    assert [r["email"] for r in rows] == ["friend@example.com", "marion@example.com"]
    assert rows[0]["home_country"] == "KE"


def test_rls_isolates_users(db_url):
    with psycopg.connect(db_url, autocommit=True) as c:
        as_user(c, MARION)
        c.execute("insert into applications (company, title) values ('Acme','ML Engineer')")
        c.execute("insert into skill_results (user_id, skill_id, proficiency, method) "
                  "select %s, 'python', 0.8, 'test' where exists (select 1 from skills where id='python')", (MARION,))
        assert c.execute("select count(*) from applications").fetchone()[0] == 1
        as_user(c, FRIEND)
        assert c.execute("select count(*) from applications").fetchone()[0] == 0
        assert c.execute("select count(*) from profiles").fetchone()[0] == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            c.execute("insert into applications (user_id, company, title) values (%s,'Evil','x')", (MARION,))
        # nobody can read token hashes
        assert c.execute("select count(*) from ingest_tokens").fetchone()[0] == 0


def test_rejection_records_stage_and_history(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as c:
        as_user(c, MARION)
        app = c.execute("insert into applications (company, title) values ('Globex','AI Engineer') returning id").fetchone()["id"]
        c.execute("update applications set stage='interview' where id=%s", (app,))
        c.execute("update applications set stage='rejected' where id=%s", (app,))
        row = c.execute("select stage, rejected_at_stage from applications where id=%s", (app,)).fetchone()
        assert row == {"stage": "rejected", "rejected_at_stage": "interview"}
        ev = c.execute("select kind, from_stage, to_stage from application_events where application_id=%s order by id", (app,)).fetchall()
        assert [(e["kind"], e["from_stage"], e["to_stage"]) for e in ev] == [
            ("created", None, "applied"), ("stage_change", "applied", "interview"), ("stage_change", "interview", "rejected")]


def test_gmail_ingest(db_url):
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as c:
        as_user(c, FRIEND)
        token = c.execute("select rotate_ingest_token() as t").fetchone()["t"]
        c.execute("insert into applications (company, title) values ('Initech','Data Scientist')")
        c.execute("reset role")
        c.execute("set role anon")                        # Apps Script calls with the anon key + token
        r = c.execute("select ingest_email_event(%s, '', 'careers@initech.com', 'Next steps: interview with Initech', 'interview', now()) as r",
                      (token,)).fetchone()["r"]
        assert r == {"status": "matched", "company": "Initech", "from": "applied", "to": "interview"}
        again = c.execute("select ingest_email_event(%s, '', 'careers@initech.com', 'Next steps: interview with Initech', 'interview', now()) as r",
                          (token,)).fetchone()["r"]
        assert again["status"] == "duplicate"
        r = c.execute("select ingest_email_event(%s, 'Initech Talent Team', 'no-reply@greenhouse.io', 'Your application', 'rejection', now()) as r",
                      (token,)).fetchone()["r"]
        assert r["to"] == "rejected"
        with pytest.raises(psycopg.errors.RaiseException):
            c.execute("select ingest_email_event('wrong', '', 'a', 'b', 'rejection', now())")
        c.execute("reset role")
        row = c.execute("select stage, rejected_at_stage from applications where company='Initech'").fetchone()
        assert row == {"stage": "rejected", "rejected_at_stage": "interview"}
        src = c.execute("select source from application_events e join applications a on a.id=e.application_id "
                        "where a.company='Initech' and e.kind='stage_change' order by e.id").fetchall()
        assert {s["source"] for s in src} == {"gmail"}


def test_full_pipeline_run(db_url, tmp_path, monkeypatch):
    load = lambda n: json.loads((ROOT / f"tests/fixtures/{n}_payload.json").read_text())
    jobs = (sources.parse_greenhouse(load("greenhouse"), "Acme") + sources.parse_lever(load("lever"), "Lever Co")
            + sources.parse_ashby(load("ashby"), "Ashby Co") + sources.parse_remoteok(load("remoteok")))
    (tmp_path / "jobs.json").write_text(json.dumps(jobs))
    monkeypatch.setenv("SUPABASE_DB_URL", db_url)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)

    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("update profiles set domains='{health}' where id=%s", (MARION,))
        for sid, p in [("python", 0.85), ("pytorch", 0.8), ("llm_finetuning", 0.75), ("sql", 0.7), ("docker", 0.7),
                       ("mlops", 0.6), ("llm_apps", 0.8), ("rl", 0.75), ("statistics", 0.8)]:
            c.execute("insert into skill_results (user_id, skill_id, proficiency, method) values (%s,%s,%s,'test')", (MARION, sid, p))

    s1 = pipeline_run.main(["--fixtures", str(tmp_path), "--no-email"])
    assert s1["fetched"] == 7 and s1["unique"] == 6 and s1["new_jobs"] == 6    # "ML Engineer" = "Machine Learning Engineer"
    assert s1["classified"] == 5                                              # Account Executive + hidden skipped
    assert s1["digests"] >= 1

    with psycopg.connect(db_url, row_factory=dict_row) as c:
        m = {r["title"]: r for r in c.execute(
            "select j.title, m.fit, m.breakdown, m.notified_at from matches m join jobs j on j.id=m.job_id where m.user_id=%s", (MARION,))}
    assert "Senior Research Engineer" not in m                                # US only, no sponsorship → fit 0, not stored
    health = m["Machine Learning Engineer, Health AI"]                          # EMEA includes Kenya…
    assert health["fit"] == 40 and health["breakdown"]["untested"] == ["nlp"]   # …but NLP is required and untested
    assert health["breakdown"]["uncapped"] >= 70 and health["notified_at"] is not None  # still emailed, with a nudge
    assert m["AI Engineer"]["breakdown"]["location"] == 0.95                  # London with sponsorship
    assert m["Applied Scientist (Contract)"]["breakdown"]["employment"] == 0.85

    s2 = pipeline_run.main(["--fixtures", str(tmp_path), "--no-email"])        # second day: nothing new
    assert s2["new_jobs"] == 0 and s2["classified"] == 0 and s2["digests"] == 0


def test_ghosting(db_url, monkeypatch):
    monkeypatch.setenv("SUPABASE_DB_URL", db_url)
    with psycopg.connect(db_url, autocommit=True, row_factory=dict_row) as c:
        c.execute("insert into applications (user_id, company, title, last_activity_at) values (%s,'Silent Co','MLE', now() - interval '45 days')", (MARION,))
    pipeline_run.main(["--no-fetch", "--no-email"])
    with psycopg.connect(db_url, row_factory=dict_row) as c:
        assert c.execute("select stage from applications where company='Silent Co'").fetchone()["stage"] == "ghosted"
        ev = c.execute("select source from application_events e join applications a on a.id=e.application_id "
                       "where a.company='Silent Co' and kind='stage_change'").fetchone()
        assert ev["source"] == "pipeline"

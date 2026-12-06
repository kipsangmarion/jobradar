import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from pipeline import classify, digest, regions, scoring, sources

FIX = Path(__file__).parent / "fixtures"
TAX = {s["id"] for s in json.loads((Path(__file__).parent.parent / "site/data/taxonomy.json").read_text())["skills"]}
NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def load(name):
    return json.loads((FIX / f"{name}_payload.json").read_text())


def all_jobs():
    return (sources.parse_greenhouse(load("greenhouse"), "Acme") + sources.parse_lever(load("lever"), "Lever Co")
            + sources.parse_ashby(load("ashby"), "Ashby Co") + sources.parse_remoteok(load("remoteok")))


# ---------------------------------------------------------------- parsing
def test_greenhouse_unescapes_html():
    j = sources.parse_greenhouse(load("greenhouse"), "Acme")[0]
    assert j["title"] == "Machine Learning Engineer, Health AI"
    assert "<" not in j["description"] and "Strong Python and PyTorch" in j["description"]
    assert j["workplace"] == "remote"


def test_lever_fields():
    j = sources.parse_lever(load("lever"), "Lever Co")[0]
    assert (j["employment_type"], j["workplace"], j["location_raw"]) == ("full_time", "hybrid", "London")
    assert j["posted_at"].startswith("2025-11-29") or j["posted_at"].startswith("2025-11")
    assert "Kubernetes" in j["description"]                     # lists are folded into the description


def test_ashby_skips_unlisted_and_maps_contract():
    js = sources.parse_ashby(load("ashby"), "Ashby Co")
    assert len(js) == 1 and js[0]["employment_type"] == "contract" and js[0]["workplace"] == "remote"


def test_remoteok_skips_legal_notice():
    assert [j["source_id"] for j in sources.parse_remoteok(load("remoteok"))] == ["ro-9", "ro-10"]


@pytest.mark.parametrize("raw,want", [("Full-time", "full_time"), ("FullTime", "full_time"), ("Contract", "contract"),
                                      ("Intern", "internship"), ("Part time", "part_time"), (None, "unknown"), ("Permanent", "full_time")])
def test_employment(raw, want):
    assert sources.norm_employment(raw) == want


# ---------------------------------------------------------------- dedup + relevance
def test_job_key_ignores_case_and_punctuation():
    assert classify.job_key("Acme AI", "Senior ML Engineer ", "Remote") == classify.job_key("ACME AI", "senior ml engineer", "remote")
    assert classify.job_key("Acme", "ML Engineer", "Remote") != classify.job_key("Acme", "ML Engineer", "London")
    assert classify.job_key("Acme", "Sr. Machine Learning Engineer", "Remote") == classify.job_key("acme", "Senior ML Engineer", "Remote")


def test_dedupe_keeps_longest_description():
    a = dict(company="X", title="ML Engineer", location_raw="Remote", description="short")
    b = dict(a, description="a much longer description")
    out = classify.dedupe([a, b])
    assert len(out) == 1 and out[0]["description"] == "a much longer description"


def test_title_relevance():
    kw = ["machine learning", "ml engineer", "ai engineer", "applied scientist", "research engineer"]
    rel = [j["title"] for j in all_jobs() if classify.title_relevant(j["title"], kw)]
    assert "Account Executive" not in rel and "Machine Learning Engineer, Health AI" in rel and "AI Engineer" in rel
    assert not classify.title_relevant("Email Marketing Manager", ["ml engineer"])   # "ml" inside "email"


# ---------------------------------------------------------------- regions
def test_kenya_regions():
    assert regions.region_includes(["EMEA"], "KE") and regions.region_includes(["Africa"], "KE")
    assert regions.region_includes(["East Africa"], "KE") and not regions.region_includes(["Europe", "US"], "KE")
    assert not regions.region_includes(["North Africa"], "KE") and regions.region_includes(["MENA"], "EG")


def test_country_in_text():
    assert regions.country_in_text("Nairobi, Kenya") == "KE"
    assert regions.country_in_text("London, UK") == "GB"
    assert regions.country_in_text("Remote - US only") == "US"
    assert regions.country_in_text("Ukraine") is None or regions.country_in_text("Ukraine") != "GB"


# ---------------------------------------------------------------- heuristic extraction
def by_title(t):
    return next(j for j in all_jobs() if j["title"] == t)


def test_heuristic_emea_health_role():
    x = classify.extract_heuristic(by_title("Machine Learning Engineer, Health AI"), TAX)
    assert x["eligibility"] == "regions" and "EMEA" in x["eligible_regions"]
    assert {"python", "pytorch", "llm_finetuning"} <= set(x["must_have"])
    assert "kubernetes" in x["nice_to_have"] and "kubernetes" not in x["must_have"]
    assert "health" in x["job_domains"] and x["seniority"] == "mid"


def test_heuristic_us_only_no_visa():
    x = classify.extract_heuristic(by_title("Senior Research Engineer"), TAX)
    assert x["eligibility"] == "regions" and x["eligible_regions"] == ["US"]
    assert x["visa_sponsorship"] is False and x["seniority"] == "senior"


def test_heuristic_onsite_with_sponsorship():
    x = classify.extract_heuristic(by_title("AI Engineer"), TAX)
    assert x["eligibility"] == "onsite" and x["job_country"] == "GB" and x["visa_sponsorship"] is True
    assert "llm_apps" in x["must_have"]


def test_heuristic_worldwide_contract():
    x = classify.extract_heuristic(by_title("Applied Scientist (Contract)"), TAX)
    assert x["eligibility"] == "worldwide" and x["employment_type"] == "contract"


def test_llm_output_is_sanitised():
    x = classify._clean({"eligibility": "everywhere!", "must_have": ["pytorch", "made_up"], "nice_to_have": ["pytorch", "sql"],
                         "required_levels": {"pytorch": "9", "sql": None}, "employment_type": "gig", "seniority": "god"}, TAX)
    assert x["eligibility"] == "unknown" and x["must_have"] == ["pytorch"] and x["nice_to_have"] == ["sql"]
    assert x["required_levels"] == {"pytorch": 1.0, "sql": 0.7}
    assert x["employment_type"] == "unknown" and x["seniority"] == "mid"


# ---------------------------------------------------------------- scoring
USER = dict(home_country="KE", open_to_relocation=True, seniority="mid", domains=["health"],
            target_titles=["machine learning engineer", "ai engineer", "applied scientist"],
            employment_prefs={"full_time": 1.0, "contract": 0.85, "unknown": 0.9})


def results(**skills):
    return [dict(skill_id=k, proficiency=v, method="test", taken_at=NOW - timedelta(days=10)) for k, v in skills.items()]


def job(**kw):
    base = dict(title="Machine Learning Engineer", eligibility="worldwide", employment_type="full_time", seniority="mid",
                must_have=["python", "pytorch"], nice_to_have=["sql"], required_levels={"python": 0.7, "pytorch": 0.7, "sql": 0.5},
                job_domains=["health"])
    return base | kw


def test_strong_match_scores_high():
    prof = scoring.effective_proficiency(results(python=0.9, pytorch=0.85, sql=0.6), NOW)
    fit, b = scoring.score(job(), USER, prof)
    assert fit >= 95 and not b["missing"] and not b["capped"]


def test_missing_must_have_caps_at_40():
    prof = scoring.effective_proficiency(results(python=0.9, pytorch=0.2, sql=0.6), NOW)
    fit, b = scoring.score(job(), USER, prof)
    assert fit == 40 and b["missing"] == ["pytorch"] and b["uncapped"] > 40


def test_untested_is_reported_separately():
    prof = scoring.effective_proficiency(results(python=0.9, sql=0.6), NOW)
    fit, b = scoring.score(job(), USER, prof)
    assert fit == 40 and b["untested"] == ["pytorch"] and b["missing"] == []
    m = {"fit": fit, "breakdown": b}
    assert digest.worth_sending(m, 55) is (b["uncapped"] >= 55)


@pytest.mark.parametrize("kw,expect_zero", [
    (dict(eligibility="regions", eligible_regions=["US", "Canada"]), True),
    (dict(eligibility="regions", eligible_regions=["EMEA"]), False),
    (dict(eligibility="onsite", job_country="US", visa_sponsorship=False), True),
    (dict(eligibility="onsite", job_country="KE", visa_sponsorship=False), False),
    (dict(eligibility="onsite", job_country="DE", visa_sponsorship=True), False),
])
def test_location_gate(kw, expect_zero):
    prof = scoring.effective_proficiency(results(python=0.9, pytorch=0.9, sql=0.9), NOW)
    fit, _ = scoring.score(job(**kw), USER, prof)
    assert (fit == 0) is expect_zero


def test_no_relocation_blocks_abroad_onsite():
    prof = scoring.effective_proficiency(results(python=0.9, pytorch=0.9), NOW)
    fit, b = scoring.score(job(eligibility="onsite", job_country="DE", visa_sponsorship=True), USER | {"open_to_relocation": False}, prof)
    assert fit == 0 and b["location_reason"] == "requires relocating"


def test_contract_scores_below_equivalent_permanent():
    prof = scoring.effective_proficiency(results(python=0.9, pytorch=0.9, sql=0.9), NOW)
    perm, _ = scoring.score(job(), USER, prof)
    contract, _ = scoring.score(job(employment_type="contract"), USER, prof)
    assert contract == round(perm * 0.85) or abs(contract - perm * 0.85) <= 1


def test_evidence_capped_and_old_results_decay():
    r = [dict(skill_id="pytorch", proficiency=0.95, method="evidence", taken_at=NOW),
         dict(skill_id="python", proficiency=0.9, method="test", taken_at=NOW - timedelta(days=730))]
    p = scoring.effective_proficiency(r, NOW)
    assert p["pytorch"]["p"] == 0.7 and p["python"]["p"] == pytest.approx(0.54)


def test_latest_result_wins():
    r = [dict(skill_id="sql", proficiency=0.3, method="test", taken_at=NOW - timedelta(days=100)),
         dict(skill_id="sql", proficiency=0.8, method="test", taken_at=NOW - timedelta(days=1))]
    assert scoring.effective_proficiency(r, NOW)["sql"]["p"] == pytest.approx(0.8, abs=0.01)


def test_seniority_distance():
    assert [scoring.seniority_score(l, "mid") for l in ["mid", "senior", "staff", "principal"]] == [1.0, 0.6, 0.2, 0.0]


def test_role_score_synonyms():
    assert scoring.role_score("Senior Machine Learning Engineer", ["ml engineer"]) == 1.0
    assert scoring.role_score("MLE, Ranking", ["machine learning engineer"]) == 1.0
    assert scoring.role_score("Data Analyst", ["ml engineer"]) == 0.0


# ---------------------------------------------------------------- digest
def test_digest_renders_and_credits_source():
    m = dict(fit=80, breakdown={"location_reason": "remote, worldwide", "employment_type": "full_time"},
             title="ML <Engineer>", company="Acme", url="https://x", source="remoteok")
    subj, body = digest.render({"email": "marion@example.com"}, [m], [], "https://site")
    assert subj == "JobRadar: 1 new match" and "via Remote OK" in body and "&lt;Engineer&gt;" in body

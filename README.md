# JobRadar

A job tracker you can share with friends. Every morning it:

1. pulls ML/AI listings from company job boards (Greenhouse, Lever, Ashby) and Remote OK,
2. merges duplicates and reposts, and works out **whether each job can actually hire someone where you live** (worldwide remote, region-limited remote, or relocation with or without visa sponsorship),
3. scores your fit using **skill tests you've taken**, not a skills list you typed in,
4. emails you only what's new, plus any changes to your applications,
5. marks applications as ghosted after 30 days of silence, and an optional Gmail script logs rejections, interviews, assessments and offers automatically.

```
GitHub Actions (daily) ──► Supabase Postgres ◄── GitHub Pages site (each person signs in)
   fetch · classify · score · email            ▲
                                               └── Apps Script in each person's own Gmail
```

Everything runs on free tiers. The only optional cost is the Anthropic API key for classifying listings. It only classifies new listings with relevant titles, at most 400 a day.

## How the fit score works

```
fit = 100 × (0.55·skills + 0.20·seniority + 0.15·title + 0.10·domain) × can_hire_you × job_type
      capped at 40% if a required skill is below the bar or untested
```

- **The LLM only extracts.** It reads the listing and pulls out required skills, the level each needs, eligibility, seniority and job type. All scoring is plain code in `pipeline/scoring.py`, so a 72% means the same thing every day, and the site shows the breakdown behind every score.
- **can_hire_you:**
  - remote worldwide, or remote in a region that includes your country: 1
  - remote limited to regions that exclude you: 0
  - on-site abroad with visa sponsorship: 0.95
  - on-site abroad, sponsorship not mentioned: 0.5
  - on-site abroad, explicitly no sponsorship: 0
  - Region names like "EMEA", "Africa" and "East Africa" are resolved per person, so the same listing can score differently for friends in different countries.
- **job_type** is your own weight in Settings. The defaults are full-time 1.0 and contract 0.85.
- **Untested vs. missing.** A required skill you haven't been tested on is shown as *untested*, along with what the score would be after a test ("40%, up to 71%"). This keeps a missing test from looking the same as a real gap.
- **Skill tests** are 6 adaptive questions (Rasch model, `site/irt.js`): the next question gets harder after a right answer and easier after a wrong one. Getting all 6 right gives 90%, which is expert level. You can add **evidence** (a repo, paper or project) for skills that don't have a test yet. Evidence is capped at 70%. Results lose weight over two years, but never fall below 60% of the original score.

## Setup (about 30 minutes)

1. **Repository.** Push this folder to a new GitHub repo. A public repo is fine: it holds code only, and nobody's data lives in it.
2. **Supabase.** Create a free project. In *SQL Editor*, run `supabase/schema.sql`, then `supabase/seed_skills.sql`.
   - Under *Authentication → URL Configuration*, set the Site URL to your Pages URL (e.g. `https://you.github.io/jobradar/`).
   - Supabase's built-in email sender has low rate limits. That's fine for a few friends; add custom SMTP under *Auth → SMTP* if sign-in emails get slow.
3. **Site config.** Put your project URL and anon key (*Project Settings → API*) and your repo name into `site/config.js`. The anon key is meant to be public; row-level security keeps each person's data private.
4. **Pages.** Go to *Settings → Pages → Source: GitHub Actions*. The site deploys whenever `site/` changes.
5. **Secrets.** Under *Settings → Secrets and variables → Actions*:

   | Secret | Value |
   |---|---|
   | `SUPABASE_DB_URL` | *Connect* → **Session pooler** connection string. GitHub runners need the IPv4 pooler; the direct connection may not work from them. |
   | `ANTHROPIC_API_KEY` | Optional. Without it, a keyword heuristic is used, which is noticeably worse at eligibility. |
   | `SMTP_USER`, `SMTP_PASSWORD` | A Gmail address and an [app password](https://support.google.com/accounts/answer/185833) for sending the daily emails. A separate "bot" Gmail is a good idea. |
   | `DIGEST_FROM` | Optional, e.g. `JobRadar <bot@gmail.com>` |

   Also add a *variable* (not a secret) called `SITE_URL` containing your Pages URL.
6. **Check the job boards.** Run `pip install -r requirements.txt && python -m pipeline.check_boards`. Any board name that comes back `BAD` needs fixing in `pipeline/sources.yaml`. This is also where you add companies you care about.
7. **First run.** Go to *Actions → Daily job run → Run workflow*. After that it runs every day at 06:17 Nairobi time.
8. **Invite friends.** Send them the link. They sign in with their email, set their country and targets in Settings, and take a few skill tests.

### Gmail tracking (each person, optional)

In *Settings → Gmail*, click "Generate token". Then follow the steps shown there: paste `apps-script/Code.gs` into [script.google.com](https://script.google.com), fill in the three values at the top, and run `setup` once.

The first run looks back 60 days. After that it checks daily. It matches replies to your applications by company name, sender domain and subject.

Only the sender, subject, sender name and reply type are sent; email bodies never leave Gmail. "Thanks for applying" confirmations are ignored.

## Customising

- **Companies and feeds:** `pipeline/sources.yaml`
- **Skills:** `site/data/taxonomy.json`. Run `python scripts/gen_seed.py` afterwards and re-run `seed_skills.sql`.
- **Test questions:** `site/data/questions.json`. A skill becomes testable once it has at least 6 questions; use difficulty `b` of -1 (easy), 0 (medium) or 1 (hard). Answer positions are shuffled when shown.
- **Scoring weights and thresholds:** top of `pipeline/scoring.py`
- **Ghosting window and daily classification cap:** env vars `JOBRADAR_GHOST_DAYS` and `JOBRADAR_MAX_CLASSIFY`

## Tests

```bash
pip install -r requirements.txt
TEST_PG="postgresql://postgres@/postgres?host=/tmp&port=5432" pytest -q   # DB tests need a Postgres you can create databases on
node --test tests/*.test.mjs
python tests/ui/smoke.py                                                  # headless browser check against a fake backend
```

What they cover:

- **Unit tests:** source parsing, duplicate merging, region logic, eligibility and skill extraction, every scoring rule, and the email digest
- **Database:** the real schema on Postgres, checking:
  - users can't see each other's data
  - rejections record the stage you reached
  - Gmail updates, duplicate emails and bad tokens are handled
  - a full two-day pipeline run sends nothing new on day two
  - ghosting works
- **Gmail script:** the email classifier
- **Skill tests:** the scoring and question selection
- **Site:** all four pages in a headless browser

## Known limits

- The board names in `sources.yaml` are a starting list and haven't been checked against the live APIs. Run `check_boards` before relying on them.
- Test answers ship inside the public `questions.json`. These are self-assessments, so peeking only fools you.
- Scores update at the next morning run, not the moment you finish a test or change Settings.
- Remotive is off by default because its terms don't allow showing its jobs behind a sign-in. Remote OK listings are credited and linked back.

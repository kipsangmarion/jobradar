"""Headless smoke test of the site against an in-memory fake Supabase.

    python tests/ui/smoke.py   (needs playwright + a Chrome/Chromium binary)
"""
import functools
import http.server
import shutil
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(tempfile.mkdtemp())
OUT.mkdir(parents=True, exist_ok=True)

site = Path(tempfile.mkdtemp()) / "site"
shutil.copytree(ROOT / "site", site)
shutil.copy(ROOT / "tests/ui/mock-supabase.js", site / "mock-supabase.js")
app = (site / "app.js").read_text()
(site / "app.js").write_text(app.replace("https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm", "./mock-supabase.js"))

handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(site))
httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
threading.Thread(target=httpd.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{httpd.server_port}/index.html"

errors, checks = [], []
def check(name, cond):
    checks.append((name, bool(cond)))

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
    page = browser.new_page(viewport={"width": 1200, "height": 900})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("dialog", lambda d: errors.append("unexpected dialog: " + d.message))

    page.goto(url + "#matches"); page.wait_for_selector(".card")
    check("matches: two cards", page.locator(".card").count() == 2)
    check("matches: untested nudge shown", "up to 71%" in page.inner_text("#cards"))
    check("matches: HTML in titles escaped", page.locator("#cards script").count() == 0)
    check("matches: Remote OK credited", "via Remote OK" in page.inner_text("#cards"))
    page.click("details.why summary >> nth=0")
    check("matches: breakdown opens", "Can hire you" in page.inner_text("#cards"))
    page.screenshot(path=OUT / "matches.png", full_page=True)
    page.fill("#f-min", "60"); page.dispatch_event("#f-min", "input")
    page.uncheck("#f-pot")
    check("matches: min-fit filter hides capped job", page.locator(".card").count() == 1)
    page.click("button[data-act=apply]")
    page.fill("input[name=cv_version]", "ml-v3"); page.click("#af button.primary")
    page.wait_for_timeout(200)
    check("apply: application created with snapshot",
          page.evaluate("__db.applications.some(a => a.job_id === 'j1' && a.cv_version === 'ml-v3' && a.posting_snapshot)"))

    page.goto(url + "#tracker"); page.wait_for_selector("table.list")
    check("tracker: open filter hides rejected", "Initech" not in page.inner_text("table.list"))
    page.select_option("#t-filter", "closed")
    check("tracker: rejected-at-stage shown", "rejected at interview" in page.inner_text("table.list"))
    check("tracker: stats", "reached interview" in page.inner_text(".stats"))
    check("tracker: new application is open", page.evaluate("__db.applications.find(a => a.job_id === 'j1').stage") == "applied")
    page.screenshot(path=OUT / "tracker.png", full_page=True)
    page.select_option("#t-filter", "all")
    page.click("tr[data-id=a1]"); page.wait_for_selector(".timeline")
    check("tracker: history shows gmail source", "gmail" in page.inner_text(".timeline"))
    page.click("#cancel")

    page.goto(url + "#skills"); page.wait_for_selector(".skill")
    check("skills: all 27 listed", page.locator(".skill").count() == 27)
    check("skills: 10 testable", page.locator("[data-test]").count() == 10)
    page.screenshot(path=OUT / "skills.png", full_page=True)
    page.click("[data-test=pytorch]")
    check("test: Next hidden until answered", not page.is_visible("#next"))
    for i in range(6):
        page.wait_for_selector(".option:not([disabled])")
        if i == 1:
            page.screenshot(path=OUT / "test-question.png")
        page.click(".option >> nth=0"); page.click("#next")
    page.wait_for_selector("#ok")
    check("test: result saved", page.evaluate("__db.skill_results.some(r => r.skill_id === 'pytorch' && r.method === 'test' && r.n_questions === 6)"))
    page.click("#ok")

    page.goto(url + "#settings"); page.wait_for_selector("#sf")
    page.fill("input[name=target_titles]", "ML Engineer, Research Engineer")
    page.click("#sf button.primary"); page.wait_for_timeout(200)
    check("settings: titles saved lowercase", page.evaluate("__db.profiles[0].target_titles.join('|')") == "ml engineer|research engineer")
    page.click("#tok"); page.wait_for_selector(".token")
    check("settings: token shown", len(page.inner_text(".token")) == 48)
    page.screenshot(path=OUT / "settings.png", full_page=True)

    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(url + "#matches"); page.wait_for_selector(".card")
    page.screenshot(path=OUT / "matches-mobile.png", full_page=True)
    check("mobile: no horizontal overflow", page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
    browser.close()

for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + name)
print("JS errors:", errors or "none")
print("screenshots:", OUT)
sys.exit(0 if all(ok for _, ok in checks) and not errors else 1)

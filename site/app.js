import { createClient } from "https://cdn.jsdelivr.net/npm/@supabase/supabase-js@2/+esm";
import { SUPABASE_URL, SUPABASE_ANON_KEY, GITHUB_REPO } from "./config.js";
import { nextQuestion, proficiency, testLength } from "./irt.js";

const sb = createClient(SUPABASE_URL, SUPABASE_ANON_KEY);
const $ = (s, el = document) => el.querySelector(s);
const app = $("#app");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmtDate = (d) => (d ? new Date(d).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "—");
const daysAgo = (d) => Math.floor((Date.now() - new Date(d)) / 864e5);
const STAGES = ["shortlisted", "applied", "screen", "assessment", "interview", "final", "offer", "accepted", "rejected", "ghosted", "withdrawn"];
const OPEN = new Set(["shortlisted", "applied", "screen", "assessment", "interview", "final", "offer"]);
const DOMAINS = ["health", "climate", "agriculture", "energy", "finance", "education", "research", "llms", "robotics", "nonprofit", "government", "developer_tools"];
const EMP = ["full_time", "contract", "temporary", "part_time", "internship"];
const CREDIT = { remoteok: "Remote OK", remotive: "Remotive" };

let state = { user: null, profile: null, taxonomy: [], questions: [] };

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.classList.add("show");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("show"), 2400);
}
function fail(error) { if (error) { console.error(error); toast(error.message || "Something went wrong"); throw error; } }
function modal(html) { $("#modal-body").innerHTML = html; $("#modal").showModal(); return $("#modal-body"); }
function closeModal() { $("#modal").close(); }

// ------------------------------------------------------------------ boot
async function boot() {
  const [tax, qs] = await Promise.all([fetch("data/taxonomy.json").then((r) => r.json()), fetch("data/questions.json").then((r) => r.json())]);
  state.taxonomy = tax.skills; state.questions = qs.questions;
  sb.auth.onAuthStateChange((_e, session) => { if (session?.user?.id !== state.user?.id) start(session); });
  const { data } = await sb.auth.getSession();
  start(data.session);
}

async function start(session) {
  state.user = session?.user ?? null;
  if (!state.user) { $(".topbar").hidden = true; return renderAuth(); }
  const { data, error } = await sb.from("profiles").select("*").eq("id", state.user.id).single();
  fail(error); state.profile = data;
  $(".topbar").hidden = false;
  route();
}

window.addEventListener("hashchange", () => state.user && route());
$("#signout").onclick = () => sb.auth.signOut();

function route() {
  const view = (location.hash.slice(1) || "matches").split("/")[0];
  app.onclick = null;
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === view));
  ({ matches: renderMatches, tracker: renderTracker, skills: renderSkills, settings: renderSettings }[view] || renderMatches)();
}

function renderAuth() {
  app.innerHTML = `<div class="auth">
    <h1>JobRadar</h1>
    <p class="muted">Daily job matches that can actually hire you, scored against skills you've tested.</p>
    <form id="login"><input type="email" required placeholder="you@example.com" autocomplete="email">
    <button class="primary" style="width:100%">Email me a sign-in link</button></form>
    <p class="muted small" id="sent"></p></div>`;
  $("#login").onsubmit = async (e) => {
    e.preventDefault();
    const email = $("input", e.target).value.trim();
    const { error } = await sb.auth.signInWithOtp({ email, options: { emailRedirectTo: location.origin + location.pathname } });
    fail(error);
    $("#sent").textContent = `Check ${email} for the link.`;
  };
}

// ------------------------------------------------------------------ matches
async function renderMatches() {
  app.innerHTML = `<h1>Matches</h1><p class="muted">Scores refresh every morning. Each one is fit × whether you can be hired there.</p>
    <div id="nudge"></div>
    <div class="toolbar">
      <select id="f-status"><option value="review">To review</option><option value="shortlisted">Shortlisted</option><option value="applied">Applied</option><option value="dismissed">Dismissed</option><option value="all">All</option></select>
      <select id="f-emp"><option value="">Any type</option>${EMP.map((e) => `<option value="${e}">${e.replace("_", " ")}</option>`).join("")}</select>
      <label style="margin:0" class="small">Min fit <input id="f-min" type="range" min="0" max="100" step="5" value="${state.profile.min_fit}"> <span id="f-min-v">${state.profile.min_fit}</span>%</label>
      <label style="margin:0" class="small"><input type="checkbox" id="f-pot" checked> include "after a test" matches</label>
      <span class="spacer"></span><span class="muted small" id="count"></span>
    </div><div class="cards" id="cards"><p class="muted">Loading…</p></div>`;

  const { count: nSkills } = await sb.from("skill_results").select("id", { count: "exact", head: true });
  if (!nSkills) $("#nudge").innerHTML = `<div class="banner">You haven't taken any skill tests yet, so every required skill counts as untested and scores are capped at 40%. <a href="#skills">Take a few tests →</a></div>`;

  const { data, error } = await sb.from("matches")
    .select("job_id, fit, breakdown, status, created_at, jobs(title, company, url, location_raw, source, posted_at, eligibility_quote, other_requirements, description)")
    .order("fit", { ascending: false }).limit(500);
  fail(error);
  const all = data;
  const draw = () => {
    const st = $("#f-status").value, emp = $("#f-emp").value, min = +$("#f-min").value, pot = $("#f-pot").checked;
    $("#f-min-v").textContent = min;
    const rows = all.filter((m) => (st === "all" || m.status === st || (st === "review" && ["new", "seen"].includes(m.status))) && (!emp || m.breakdown.employment_type === emp)
      && (m.fit >= min || (pot && m.breakdown.untested?.length && !m.breakdown.missing?.length && m.breakdown.uncapped >= min)));
    $("#count").textContent = `${rows.length} shown`;
    $("#cards").innerHTML = rows.length ? rows.map(card).join("") : `<p class="muted">Nothing here. Try lowering the minimum fit or another filter.</p>`;
  };
  ["f-status", "f-emp", "f-min", "f-pot"].forEach((id) => ($("#" + id).oninput = draw));
  draw();

  $("#cards").onclick = async (e) => {
    const b = e.target.closest("button[data-act]"); if (!b) return;
    const m = all.find((x) => x.job_id === b.dataset.id);
    if (b.dataset.act === "apply") return applyFromMatch(m, draw);
    const status = b.dataset.act;
    fail((await sb.from("matches").update({ status }).eq("job_id", m.job_id).eq("user_id", state.user.id)).error);
    m.status = status; draw(); toast(status === "dismissed" ? "Dismissed" : "Shortlisted");
  };
  $("#cards").addEventListener("toggle", async (e) => {
    const d = e.target; if (d.tagName !== "DETAILS" || !d.open) return;
    const m = all.find((x) => x.job_id === d.dataset.id);
    if (m && m.status === "new") { m.status = "seen"; await sb.from("matches").update({ status: "seen" }).eq("job_id", m.job_id).eq("user_id", state.user.id); }
  }, true);
}

function fitClass(f) { return f >= 70 ? "hi" : f >= 45 ? "mid" : "lo"; }
const skillName = (id) => state.taxonomy.find((s) => s.id === id)?.name || id;

function card(m) {
  const j = m.jobs, b = m.breakdown;
  const pot = b.untested?.length && b.uncapped > m.fit ? `<small>up to ${b.uncapped}%</small>` : "<small>fit</small>";
  const pills = (b.skills || []).map((s) =>
    `<span class="pill ${s.state}" title="need ${s.need}, have ${s.have}">${esc(skillName(s.id))}${s.must ? "" : " (bonus)"}${s.state === "untested" ? " · untested" : ""}</span>`).join("");
  const credit = CREDIT[j.source] ? ` · via <a href="${esc(j.url)}" target="_blank" rel="noopener">${CREDIT[j.source]}</a>` : "";
  const pct = (x) => Math.round(x * 100) + "%";
  return `<div class="card">
    <div class="fit ${fitClass(m.fit)}">${m.fit}%${pot}</div>
    <div>
      <h3><a href="${esc(j.url)}" target="_blank" rel="noopener">${esc(j.title)}</a>${m.status === "new" ? ` <span class="pill met">new</span>` : ""}</h3>
      <div class="meta">${esc(j.company)} · ${esc(b.location_reason)} · ${esc((b.employment_type || "").replace("_", " "))}${credit}</div>
      <div class="pills">${pills}</div>
      ${b.untested?.length ? `<div class="meta" style="color:var(--warn)">Capped because ${b.untested.map(skillName).map(esc).join(", ")} ${b.untested.length > 1 ? "are" : "is"} untested. <a href="#skills">Take the test</a></div>` : ""}
      ${b.missing?.length ? `<div class="meta" style="color:var(--bad)">Below the bar on: ${b.missing.map(skillName).map(esc).join(", ")}</div>` : ""}
      <details class="why" data-id="${esc(m.job_id)}"><summary>Why this score</summary>
        <table>
          <tr><td>Skills</td><td>${pct(b.skill_score)}</td><td class="muted">55% of base</td></tr>
          <tr><td>Seniority</td><td>${pct(b.seniority)}</td><td class="muted">20%</td></tr>
          <tr><td>Role / title</td><td>${pct(b.role)}</td><td class="muted">15%</td></tr>
          <tr><td>Domain</td><td>${pct(b.domain)}</td><td class="muted">10%</td></tr>
          <tr><td>Can hire you</td><td>×${b.location}</td><td class="muted">${esc(b.location_reason)}</td></tr>
          <tr><td>Job type</td><td>×${b.employment}</td><td class="muted">${esc(b.employment_type)}</td></tr>
        </table>
        ${j.eligibility_quote ? `<p>Listing says: “${esc(j.eligibility_quote)}”</p>` : ""}
        ${j.other_requirements?.length ? `<p>Also asks for: ${j.other_requirements.map(esc).join("; ")}</p>` : ""}
      </details>
    </div>
    <div class="actions">
      ${m.status === "applied" ? `<span class="stage">applied</span>` : `<button class="primary" data-act="apply" data-id="${esc(m.job_id)}">I applied</button>
      ${m.status !== "shortlisted" ? `<button data-act="shortlisted" data-id="${esc(m.job_id)}">Shortlist</button>` : ""}
      ${m.status !== "dismissed" ? `<button class="ghost" data-act="dismissed" data-id="${esc(m.job_id)}">Dismiss</button>` : ""}`}
    </div></div>`;
}

function applyFromMatch(m, redraw) {
  const body = modal(`<h3>Log application</h3><p class="muted small">${esc(m.jobs.title)} at ${esc(m.jobs.company)}</p>
    <form id="af"><label>Date applied</label><input type="date" name="applied_at" value="${new Date().toISOString().slice(0, 10)}">
    <label>CV version</label><input name="cv_version" placeholder="e.g. ml-eng-v3">
    <label>Notes</label><textarea name="notes"></textarea>
    <div class="toolbar"><span class="spacer"></span><button type="button" class="ghost" id="cancel">Cancel</button><button class="primary">Save</button></div></form>`);
  $("#cancel", body).onclick = closeModal;
  $("#af", body).onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    const { error } = await sb.from("applications").insert({
      job_id: m.job_id, company: m.jobs.company, title: m.jobs.title, url: m.jobs.url, fit_at_apply: m.fit, stage: "applied",
      applied_at: f.applied_at, cv_version: f.cv_version || null, notes: f.notes || null,
      posting_snapshot: (m.jobs.description || "").slice(0, 20000),
    });
    fail(error); m.status = "applied"; closeModal(); redraw(); toast("Added to applications");
  };
}

// ------------------------------------------------------------------ tracker
async function renderTracker() {
  const { data: apps, error } = await sb.from("applications").select("*").order("last_activity_at", { ascending: false });
  fail(error);
  const applied = apps.filter((a) => a.stage !== "shortlisted");
  const responded = applied.filter((a) => !["applied", "ghosted"].includes(a.stage));
  const interviews = applied.filter((a) => ["interview", "final", "offer", "accepted"].includes(a.stage) || ["interview", "final"].includes(a.rejected_at_stage));
  const rej = applied.filter((a) => a.stage === "rejected");
  const byStage = rej.reduce((o, a) => ((o[a.rejected_at_stage || "?"] = (o[a.rejected_at_stage || "?"] || 0) + 1), o), {});
  const pct = (a, b) => (b ? Math.round((100 * a) / b) + "%" : "—");

  app.innerHTML = `<h1>Applications</h1>
    <div class="stats">
      <div class="stat"><b>${applied.length}</b><span>applied</span></div>
      <div class="stat"><b>${applied.filter((a) => OPEN.has(a.stage)).length}</b><span>still open</span></div>
      <div class="stat"><b>${pct(responded.length, applied.length)}</b><span>got a response</span></div>
      <div class="stat"><b>${pct(interviews.length, applied.length)}</b><span>reached interview</span></div>
      <div class="stat"><b>${rej.length}</b><span>rejected${rej.length ? ": " + Object.entries(byStage).map(([k, v]) => `${v} at ${k}`).join(", ") : ""}</span></div>
      <div class="stat"><b>${applied.filter((a) => ["offer", "accepted"].includes(a.stage)).length}</b><span>offers</span></div>
    </div>
    <div class="toolbar"><select id="t-filter"><option value="open">Open</option><option value="closed">Closed</option><option value="all">All</option></select>
      <span class="spacer"></span><label class="btn" style="margin:0;color:var(--ink)">Import CSV<input type="file" id="csv" accept=".csv,text/csv" hidden></label>
      <button class="primary" id="add">+ Add application</button></div>
    <table class="list"><thead><tr><th>Role</th><th>Stage</th><th>Applied</th><th>Last activity</th><th>Fit</th><th>CV</th></tr></thead><tbody id="rows"></tbody></table>`;

  const draw = () => {
    const f = $("#t-filter").value;
    const rows = apps.filter((a) => f === "all" || (f === "open" ? OPEN.has(a.stage) : !OPEN.has(a.stage)));
    $("#rows").innerHTML = rows.map((a) => `<tr class="clickable" data-id="${a.id}">
      <td><b>${esc(a.company)}</b><div class="meta">${esc(a.title)}</div></td>
      <td><span class="stage ${a.stage}">${a.stage}${a.stage === "rejected" && a.rejected_at_stage ? ` at ${a.rejected_at_stage}` : ""}</span></td>
      <td>${fmtDate(a.applied_at)}</td><td>${daysAgo(a.last_activity_at)}d ago</td>
      <td>${a.fit_at_apply ?? "—"}${a.fit_at_apply != null ? "%" : ""}</td><td class="mono">${esc(a.cv_version || "")}</td></tr>`).join("")
      || `<tr><td colspan="6" class="muted">Nothing here yet.</td></tr>`;
  };
  $("#t-filter").onchange = draw; draw();
  $("#rows").onclick = (e) => { const tr = e.target.closest("tr[data-id]"); if (tr) editApplication(apps.find((a) => a.id === tr.dataset.id), renderTracker); };
  $("#add").onclick = () => editApplication(null, renderTracker);
  $("#csv").onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return;
    const rows = parseCSV(await file.text());
    const key = (a) => [a.company, a.title, a.applied_at].map((x) => String(x || "").toLowerCase().trim()).join("|");
    const have = new Set(apps.map(key));
    const fresh = rows.filter((r) => r.company && STAGES.includes(r.stage || "applied") && !have.has(key(r))).map((r) => ({
      company: r.company, title: r.title || "(role not named)", stage: r.stage || "applied",
      rejected_at_stage: r.rejected_at_stage || null, applied_at: r.applied_at || null,
      last_activity_at: r.last_activity_at ? new Date(r.last_activity_at).toISOString() : new Date().toISOString(),
      url: r.url || r.gmail_link || null, notes: r.notes || null, cv_version: r.cv_version || null,
    }));
    if (!fresh.length) return toast("Nothing new to import");
    fail((await sb.from("applications").insert(fresh)).error);
    toast(`Imported ${fresh.length} application${fresh.length > 1 ? "s" : ""}${rows.length > fresh.length ? ` (${rows.length - fresh.length} already there)` : ""}`);
    renderTracker();
  };
}

// Small RFC-4180 CSV parser: quoted fields, escaped quotes, commas and newlines inside quotes.
export function parseCSV(text) {
  const rows = []; let row = [], field = "", q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"') { if (text[i + 1] === '"') { field += '"'; i++; } else q = false; } else field += c; }
    else if (c === '"') q = true;
    else if (c === ",") { row.push(field); field = ""; }
    else if (c === "\n" || c === "\r") { if (c === "\r" && text[i + 1] === "\n") i++; row.push(field); rows.push(row); row = []; field = ""; }
    else field += c;
  }
  if (field || row.length) { row.push(field); rows.push(row); }
  const [head, ...body] = rows.filter((r) => r.some((x) => x !== ""));
  return body.map((r) => Object.fromEntries(head.map((h, i) => [h.trim(), (r[i] ?? "").trim()])));
}

async function editApplication(a, done) {
  const isNew = !a; a = a || { stage: "applied", applied_at: new Date().toISOString().slice(0, 10) };
  let events = [];
  if (!isNew) {
    const r = await sb.from("application_events").select("*").eq("application_id", a.id).order("created_at");
    fail(r.error); events = r.data;
  }
  const field = (n, label, type = "text") => `<label>${label}</label><input name="${n}" type="${type}" value="${esc(a[n] ?? "")}">`;
  const body = modal(`<h3>${isNew ? "Add application" : esc(a.company) + " — " + esc(a.title)}</h3>
    <form id="ef">
      ${isNew ? field("company", "Company") + field("title", "Role") : ""}
      <label>Stage</label><select name="stage">${STAGES.map((s) => `<option ${s === a.stage ? "selected" : ""}>${s}</option>`).join("")}</select>
      ${field("url", "Listing URL", "url")}${field("applied_at", "Date applied", "date")}${field("cv_version", "CV version")}
      <label>Contacts</label><textarea name="contacts">${esc(a.contacts || "")}</textarea>
      <label>Notes</label><textarea name="notes">${esc(a.notes || "")}</textarea>
      <div class="toolbar">${isNew ? "" : `<button type="button" class="ghost" id="del" style="color:var(--bad)">Delete</button>`}
        <span class="spacer"></span><button type="button" class="ghost" id="cancel">Cancel</button><button class="primary">Save</button></div>
    </form>
    ${isNew ? "" : `<h3 style="margin-top:12px">History</h3><ul class="timeline">${events.map((ev) => `<li><span class="muted">${fmtDate(ev.created_at)}</span> ·
      ${ev.kind === "stage_change" ? `${esc(ev.from_stage)} → <b>${esc(ev.to_stage)}</b>` : ev.kind === "created" ? `added as <b>${esc(ev.to_stage)}</b>` : esc(ev.detail)}
      ${ev.source !== "manual" ? `<span class="pill">${ev.source}</span>` : ""}</li>`).join("")}</ul>
      ${a.posting_snapshot ? `<details><summary class="small">Listing as it was when you applied</summary><div class="small" style="white-space:pre-wrap;max-height:240px;overflow:auto">${esc(a.posting_snapshot)}</div></details>` : ""}`}`);
  $("#cancel", body).onclick = closeModal;
  if (!isNew) $("#del", body).onclick = async () => {
    if (!confirm("Delete this application and its history?")) return;
    fail((await sb.from("applications").delete().eq("id", a.id)).error); closeModal(); done();
  };
  $("#ef", body).onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    for (const k of Object.keys(f)) if (f[k] === "") f[k] = null;
    const q = isNew ? sb.from("applications").insert(f) : sb.from("applications").update(f).eq("id", a.id);
    fail((await q).error); closeModal(); toast("Saved"); done();
  };
}

// ------------------------------------------------------------------ skills
async function renderSkills() {
  const { data, error } = await sb.from("skill_results").select("*").order("taken_at", { ascending: false });
  fail(error);
  const latest = {};
  for (const r of data) if (!latest[r.skill_id]) latest[r.skill_id] = r;
  const bank = (id) => state.questions.filter((q) => q.skill === id);
  const cats = [...new Set(state.taxonomy.map((s) => s.category))];

  app.innerHTML = `<h1>Skills</h1>
    <p class="muted">Each test is 6 adaptive questions: the next question gets harder or easier depending on your answers. No test for a skill yet? Add evidence instead (a repo, paper or project). Evidence is capped at "working proficiency", since only a test can show expert level.</p>
    ${cats.map((c) => `<h2>${esc(c)}</h2><div class="skillgrid">${state.taxonomy.filter((s) => s.category === c).map((s) => {
      const r = latest[s.id], n = bank(s.id).length;
      return `<div class="skill"><div class="row"><b>${esc(s.name)}</b><span class="mono">${r ? Math.round(r.proficiency * 100) + "%" : ""}</span></div>
        <div class="bar"><i style="width:${r ? r.proficiency * 100 : 0}%"></i></div>
        <div class="row"><span class="muted small">${r ? `${r.method === "test" ? "tested" : "evidence"} ${fmtDate(r.taken_at)}` : "not assessed"}</span>
        <span>${n >= 6 ? `<button data-test="${s.id}">${r?.method === "test" ? "Retake" : "Take test"}</button>` : ""}
        <button class="ghost" data-ev="${s.id}">Evidence</button></span></div></div>`;
    }).join("")}</div>`).join("")}`;

  app.onclick = (e) => {
    const t = e.target.closest("[data-test]"), ev = e.target.closest("[data-ev]");
    if (t) runTest(t.dataset.test);
    if (ev) addEvidence(ev.dataset.ev);
  };
}

function shuffle(arr) { const a = arr.map((x, i) => [x, i]); for (let i = a.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [a[i], a[j]] = [a[j], a[i]]; } return a; }

function runTest(skillId) {
  const bank = state.questions.filter((q) => q.skill === skillId);
  const n = testLength(bank), responses = [];
  const ask = () => {
    if (responses.length >= n) return finish();
    const q = nextQuestion(bank, responses);
    const opts = shuffle(q.options); // so the answer isn't always in the same position
    const body = modal(`<div class="muted small">${esc(skillName(skillId))} · question ${responses.length + 1} of ${n}</div>
      <div class="q">${esc(q.q)}</div>
      ${opts.map(([text, orig]) => `<button class="option" data-o="${orig}">${esc(text)}</button>`).join("")}
      <p id="exp" class="small muted"></p>
      <div class="toolbar"><button class="ghost" id="quit">Quit (nothing saved)</button><span class="spacer"></span><button class="primary" id="next" hidden>Next</button></div>`);
    $("#quit", body).onclick = closeModal;
    body.querySelectorAll(".option").forEach((b) => (b.onclick = () => {
      const correct = +b.dataset.o === q.answer;
      responses.push({ id: q.id, b: q.b, correct });
      body.querySelectorAll(".option").forEach((x) => { x.disabled = true; if (+x.dataset.o === q.answer) x.classList.add("right"); });
      if (!correct) b.classList.add("wrong");
      $("#exp", body).textContent = q.explain || "";
      $("#next", body).hidden = false; $("#next", body).focus();
    }));
    $("#next", body).onclick = ask;
  };
  const finish = async () => {
    const p = proficiency(responses);
    const right = responses.filter((r) => r.correct).length;
    const { error } = await sb.from("skill_results").insert({ user_id: state.user.id, skill_id: skillId, proficiency: p, method: "test", n_questions: n });
    fail(error);
    modal(`<h3>${esc(skillName(skillId))}: ${Math.round(p * 100)}%</h3>
      <p class="muted">${right} of ${n} right, weighted by difficulty. Matches will be rescored at the next morning run.</p>
      <div class="toolbar"><span class="spacer"></span><button class="primary" id="ok">Done</button></div>`);
    $("#ok").onclick = () => { closeModal(); renderSkills(); };
  };
  ask();
}

function addEvidence(skillId) {
  const body = modal(`<h3>Evidence: ${esc(skillName(skillId))}</h3>
    <p class="muted small">Link something that shows this skill (repo, paper, project, certificate) and rate yourself honestly. This is capped at 70%; take a test to go higher.</p>
    <form id="evf"><label>Link or description</label><input name="evidence" required style="width:100%">
    <label>Level</label><select name="p"><option value="0.4">Basic: used it a little</option><option value="0.55">Comfortable: used it in a project</option><option value="0.7" selected>Working: used it repeatedly, could do it at work</option></select>
    <div class="toolbar"><span class="spacer"></span><button type="button" class="ghost" id="cancel">Cancel</button><button class="primary">Save</button></div></form>`);
  $("#cancel", body).onclick = closeModal;
  $("#evf", body).onsubmit = async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    fail((await sb.from("skill_results").insert({ user_id: state.user.id, skill_id: skillId, proficiency: +f.p, method: "evidence", evidence: f.evidence })).error);
    closeModal(); renderSkills();
  };
}

// ------------------------------------------------------------------ settings
function renderSettings() {
  const p = state.profile;
  const empSlider = (k) => `<div class="slider-row"><span>${k.replace("_", " ")}</span>
    <input type="range" min="0" max="1" step="0.05" name="emp_${k}" value="${p.employment_prefs?.[k] ?? 0.9}"><span class="mono" data-for="emp_${k}">${p.employment_prefs?.[k] ?? 0.9}</span></div>`;
  app.innerHTML = `<h1>Settings</h1>
    <form class="form" id="sf">
      <label>Name</label><input name="display_name" value="${esc(p.display_name || "")}">
      <label>Country you live in (2-letter code, e.g. KE, NG, RW)</label><input name="home_country" maxlength="2" value="${esc(p.home_country)}" style="width:80px;text-transform:uppercase">
      <label><input type="checkbox" name="open_to_relocation" ${p.open_to_relocation ? "checked" : ""}> Open to relocating for a job</label>
      <label>Job titles you're targeting (comma-separated)</label><input name="target_titles" style="width:100%" value="${esc((p.target_titles || []).join(", "))}">
      <label>Your level</label><select name="seniority">${["intern", "junior", "mid", "senior", "staff", "principal"].map((s) => `<option ${s === p.seniority ? "selected" : ""}>${s}</option>`).join("")}</select>
      <label>Domains you'd especially like</label><div class="chips">${DOMAINS.map((d) => `<label><input type="checkbox" name="domain" value="${d}" ${(p.domains || []).includes(d) ? "checked" : ""}>${d.replace("_", " ")}</label>`).join("")}</div>
      <label>How much you want each job type (1 = ideal, 0 = never show)</label>${EMP.map(empSlider).join("")}
      <label>Minimum fit for the daily email</label><input type="number" min="0" max="100" name="min_fit" value="${p.min_fit}" style="width:80px">
      <label><input type="checkbox" name="digest_enabled" ${p.digest_enabled ? "checked" : ""}> Send me a daily email</label>
      <div class="toolbar"><span class="spacer"></span><button class="primary">Save</button></div>
    </form>
    <h2>Gmail: track replies automatically</h2>
    <div class="form"><p class="small">A small Google Apps Script runs in <b>your own</b> Gmail once a day. It looks for replies from companies you've applied to (rejections, interview invites, assessments, offers) and updates your applications here. Your emails never go anywhere else: it only sends the company name, sender, subject line and what kind of reply it was.</p>
      <ol class="small">
        <li>Generate your personal token below (it's shown once).</li>
        <li>Go to <a href="https://script.google.com" target="_blank" rel="noopener">script.google.com</a> → New project, and paste in <a href="https://github.com/${esc(GITHUB_REPO)}/blob/main/apps-script/Code.gs" target="_blank" rel="noopener">this script</a>.</li>
        <li>Fill in the three values at the top of the script, then run <code>setup</code> once and allow access.</li>
      </ol>
      <button id="tok">Generate token</button><div id="tokout"></div></div>`;
  app.querySelectorAll('input[type="range"]').forEach((r) => (r.oninput = () => ($(`[data-for="${r.name}"]`).textContent = r.value)));
  $("#tok").onclick = async () => {
    const { data, error } = await sb.rpc("rotate_ingest_token"); fail(error);
    $("#tokout").innerHTML = `<p class="small">Your token (generating a new one disconnects the old):</p><div class="token">${esc(data)}</div>
      <p class="small">Supabase URL: <code>${esc(SUPABASE_URL)}</code><br>Anon key: <code style="word-break:break-all">${esc(SUPABASE_ANON_KEY)}</code></p>`;
  };
  $("#sf").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const prefs = Object.fromEntries(EMP.map((k) => [k, +fd.get("emp_" + k)])); prefs.unknown = 0.9;
    const upd = {
      display_name: fd.get("display_name") || null, home_country: (fd.get("home_country") || "KE").toUpperCase(),
      open_to_relocation: fd.has("open_to_relocation"), seniority: fd.get("seniority"),
      target_titles: fd.get("target_titles").split(",").map((s) => s.trim().toLowerCase()).filter(Boolean),
      domains: fd.getAll("domain"), employment_prefs: prefs, min_fit: +fd.get("min_fit"), digest_enabled: fd.has("digest_enabled"),
    };
    const { data, error } = await sb.from("profiles").update(upd).eq("id", state.user.id).select().single();
    fail(error); state.profile = data; toast("Saved. Scores update at the next morning run.");
  };
}

$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
boot();

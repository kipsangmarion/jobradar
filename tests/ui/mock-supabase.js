// In-memory stand-in for supabase-js, just enough for UI smoke tests.
const uid = "00000000-0000-0000-0000-000000000001";
const now = new Date().toISOString();
const job = (id, title, company, extra = {}) => ({ id, title, company, url: "https://example.com/" + id, location_raw: "Remote", source: "greenhouse",
  description: "Build ML systems.", eligibility_quote: "Remote - EMEA", other_requirements: ["3+ years"], ...extra });
const db = {
  profiles: [{ id: uid, email: "marion@example.com", display_name: "Marion", home_country: "KE", open_to_relocation: true,
    target_titles: ["ml engineer", "ai engineer"], seniority: "mid", domains: ["health"], min_fit: 55, digest_enabled: true,
    employment_prefs: { full_time: 1, contract: 0.85, temporary: 0.7, part_time: 0.4, internship: 0, unknown: 0.9 } }],
  skill_results: [{ id: 1, user_id: uid, skill_id: "python", proficiency: 0.9, method: "test", taken_at: now }],
  matches: [
    { user_id: uid, job_id: "j1", fit: 82, status: "new", created_at: now, jobs: job("j1", "Machine Learning Engineer, Health AI", "Acme Health"),
      breakdown: { skills: [{ id: "python", must: true, need: 0.7, have: 0.9, state: "met" }, { id: "sql", must: false, need: 0.5, have: 0.6, state: "met" }],
        skill_score: 1, seniority: 1, role: 1, domain: 1, location: 1, location_reason: "remote, open to EMEA", employment: 1, employment_type: "full_time", missing: [], untested: [], capped: false, uncapped: 82 } },
    { user_id: uid, job_id: "j2", fit: 40, status: "new", created_at: now, jobs: job("j2", "AI Engineer <script>alert(1)</script>", "Globex", { source: "remoteok" }),
      breakdown: { skills: [{ id: "pytorch", must: true, need: 0.7, have: 0, state: "untested" }], skill_score: 0.4, seniority: 0.6, role: 1, domain: 0.5,
        location: 0.95, location_reason: "relocation to GB with visa sponsorship", employment: 0.85, employment_type: "contract", missing: [], untested: ["pytorch"], capped: true, uncapped: 71 } },
  ],
  applications: [
    { id: "a1", user_id: uid, company: "Initech", title: "Data Scientist", stage: "rejected", rejected_at_stage: "interview", applied_at: "2026-10-01", last_activity_at: now, fit_at_apply: 64, cv_version: "v2" },
    { id: "a2", user_id: uid, company: "Hooli", title: "ML Engineer", stage: "interview", applied_at: "2026-11-01", last_activity_at: now, fit_at_apply: 77 },
  ],
  application_events: [{ id: 1, application_id: "a1", kind: "stage_change", from_stage: "interview", to_stage: "rejected", source: "gmail", created_at: now }],
};
window.__db = db;

class Q {
  constructor(t) { this.t = t; this.f = []; this.op = "select"; this.one = false; this.head = false; }
  select(_c, o) { if (this.op === "select") this.op = "select"; if (o?.head) this.head = true; this.returning = true; return this; }
  eq(k, v) { this.f.push((r) => r[k] === v); return this; }
  order(k, o) { this.ord = [k, o?.ascending !== false]; return this; }
  limit() { return this; }
  single() { this.one = true; return this; }
  insert(row) { this.op = "insert"; this.row = row; return this; }
  update(row) { this.op = "update"; this.row = row; return this; }
  delete() { this.op = "delete"; return this; }
  then(res, rej) { return Promise.resolve(this.run()).then(res, rej); }
  run() {
    const rows = (db[this.t] ||= []);
    const hit = rows.filter((r) => this.f.every((f) => f(r)));
    if (this.op === "insert") { const r = { id: "n" + Math.random(), user_id: uid, taken_at: new Date().toISOString(), last_activity_at: new Date().toISOString(), ...this.row }; rows.push(r); return { data: r, error: null }; }
    if (this.op === "update") { hit.forEach((r) => Object.assign(r, this.row)); return { data: this.one ? hit[0] : hit, error: null }; }
    if (this.op === "delete") { db[this.t] = rows.filter((r) => !hit.includes(r)); return { data: null, error: null }; }
    let out = [...hit];
    if (this.ord) { const [k, asc] = this.ord; out.sort((a, b) => (a[k] > b[k] ? 1 : -1) * (asc ? 1 : -1)); }
    if (this.head) return { count: out.length, data: null, error: null };
    return { data: this.one ? out[0] : out, error: null };
  }
}
export function createClient() {
  const session = { user: { id: uid, email: "marion@example.com" } };
  return {
    auth: { onAuthStateChange() {}, getSession: async () => ({ data: { session: window.__signedOut ? null : session } }),
            signOut: async () => {}, signInWithOtp: async () => ({ error: null }) },
    from: (t) => new Q(t),
    rpc: async () => ({ data: "deadbeef".repeat(6), error: null }),
  };
}

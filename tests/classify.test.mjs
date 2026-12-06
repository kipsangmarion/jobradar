import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { classifyEmail } = require("../apps-script/classify.js");

const cases = [
  ["Your application to Acme", "Unfortunately, we have decided to move forward with other candidates.", "rejection"],
  ["Update on your application", "Thank you for your interest. We regret to inform you that the position has been filled.", "rejection"],
  ["Thank you for applying to Acme!", "We have received your application and will review it.", "confirmation"],
  ["Next steps", "We'd like to invite you to an interview. Please share your availability for a call.", "interview"],
  ["Acme: technical assessment", "Please complete the HackerRank challenge within 5 days.", "assessment"],
  ["Quick chat?", "Would you be open to an introductory call with our recruiter?", "screen"],
  ["Offer", "We are pleased to extend an offer for the role of ML Engineer.", "offer"],
  ["Your weekly newsletter", "Top 10 tips for productivity", "other"],
  ["Interview feedback", "Unfortunately we won't be moving forward after your interview.", "rejection"],
  ["Book your interview", "Pick a slot: https://calendly.com/acme/interview", "interview"],
];
for (const [s, b, want] of cases) test(`${want}: ${s}`, () => assert.equal(classifyEmail(s, b), want));

test("Code.gs has the same classifier as classify.js", () => {
  const grab = (f) => { const t = readFileSync(new URL(f, import.meta.url), "utf8"); return t.slice(t.indexOf("// BEGIN classifyEmail"), t.indexOf("// END classifyEmail")); };
  assert.equal(grab("../apps-script/Code.gs"), grab("../apps-script/classify.js"));
});

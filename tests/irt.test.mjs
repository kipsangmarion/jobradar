import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { proficiency, nextQuestion, testLength } from "../site/irt.js";

const bank = JSON.parse(readFileSync(new URL("../site/data/questions.json", import.meta.url))).questions;
const tax = JSON.parse(readFileSync(new URL("../site/data/taxonomy.json", import.meta.url))).skills.map((s) => s.id);

test("question bank is well-formed", () => {
  const ids = new Set();
  for (const q of bank) {
    assert.ok(!ids.has(q.id), `duplicate id ${q.id}`); ids.add(q.id);
    assert.ok(tax.includes(q.skill), `${q.id}: unknown skill ${q.skill}`);
    assert.ok(q.answer >= 0 && q.answer < q.options.length, `${q.id}: answer out of range`);
    assert.equal(new Set(q.options).size, q.options.length, `${q.id}: duplicate options`);
    assert.ok([-1, 0, 1].includes(q.b), `${q.id}: difficulty`);
  }
  const per = {}; bank.forEach((q) => (per[q.skill] = (per[q.skill] || 0) + 1));
  for (const [s, n] of Object.entries(per)) assert.ok(n >= 6, `${s} has only ${n} questions`);
});

test("score ordering makes sense", () => {
  const r = (c) => [-1, -1, 0, 0, 1, 1].map((b, i) => ({ b, correct: !!c[i] }));
  assert.equal(proficiency(r([1, 1, 1, 1, 1, 1])), 0.9);
  assert.equal(proficiency(r([0, 0, 0, 0, 0, 0])), 0.1);
  assert.ok(proficiency(r([1, 1, 1, 1, 0, 0])) > proficiency(r([1, 1, 0, 0, 0, 0])));
});

test("adaptive: right answers lead to harder questions, wrong to easier", () => {
  const py = bank.filter((q) => q.skill === "python");
  const first = nextQuestion(py, []);
  assert.equal(first.b, 0);
  const afterRight = nextQuestion(py, [{ id: first.id, b: first.b, correct: true }]);
  const afterWrong = nextQuestion(py, [{ id: first.id, b: first.b, correct: false }]);
  assert.ok(afterRight.b > afterWrong.b);
  // a full run never repeats a question
  const resp = [];
  for (let i = 0; i < testLength(py); i++) { const q = nextQuestion(py, resp); resp.push({ id: q.id, b: q.b, correct: i % 2 === 0 }); }
  assert.equal(new Set(resp.map((r) => r.id)).size, 6);
});

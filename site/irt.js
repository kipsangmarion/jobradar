// Adaptive skill test using a 1-parameter (Rasch) model.
//   P(correct | ability θ, difficulty b) = 1 / (1 + e^-(θ - b))
// The final score uses a MAP estimate with a N(0, 1) prior, so a short test can't claim extreme scores.
// Picking the next question uses a looser N(0, 2²) prior so the test moves after a single answer,
// then asks the unanswered question whose difficulty is closest to that estimate (most informative item).

const sigmoid = (x) => 1 / (1 + Math.exp(-x));
export const SCALE = 1.6; // maps θ to 0–1 proficiency: all 6 right = 0.90 (expert), 4 of 6 ≈ 0.67, none = 0.10

export function estimateAbility(responses, priorSd = 1) {
  // responses: [{ b, correct }]
  let best = 0, bestLp = -Infinity;
  for (let i = -400; i <= 400; i++) {
    const t = i / 100;
    let lp = (-0.5 * t * t) / (priorSd * priorSd);
    for (const r of responses) {
      const p = sigmoid(t - r.b);
      lp += Math.log(r.correct ? p : 1 - p);
    }
    if (lp > bestLp) { bestLp = lp; best = t; }
  }
  return best;
}

export function proficiency(responses) {
  return Math.round(sigmoid(SCALE * estimateAbility(responses)) * 100) / 100;
}

export function nextQuestion(bank, responses) {
  const asked = new Set(responses.map((r) => r.id));
  const theta = estimateAbility(responses, 2);
  let best = null;
  for (const q of bank) {
    if (asked.has(q.id)) continue;
    const d = Math.abs(q.b - theta);
    if (!best || d < best.d || (d === best.d && Math.random() < 0.5)) best = { q, d };
  }
  return best ? best.q : null;
}

export function testLength(bank) {
  return Math.min(6, bank.length);
}

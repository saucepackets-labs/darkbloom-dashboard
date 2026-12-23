import { test } from "node:test";
import assert from "node:assert/strict";
import { demandRows, demandTip } from "./demand.js";
const H = 1796832000, h = (i) => H + i * 3600;
const pay = (...ms) => ms.map((m, i) => ({ t: h(i), models: m ? (typeof m === "string" ? { [m]: { usd: 0.05, jobs: 10 } } : m) : {} }));
const lm = (model, name, loads, usuals = []) => ({ model, name, day: loads.map((l, i) => ({ t: h(i), load: l, usual: usuals[i] ?? null })) });
const Q4 = "qwen4-35b-a3b", G = "gemma-4-26b-qat-4bit";

test("test_busy_share_per_hour", () => {
  const r = demandRows(pay(Q4, Q4, Q4), [lm(Q4, "Qwen 4 35B", [0.41, 0.4472, 0.322], [0.137, 0.1134, null])], null);
  assert.deepEqual(r.map((x) => [x.busy, x.usual]), [[41, 13.7], [44.7, 11.3], [32.2, null]]);
  assert.equal(r[0].name, "Qwen 4 35B");
});
test("test_each_hour_uses_its_own_model", () => {
  const r = demandRows(pay(G, G, Q4), [lm(G, "Gemma 4 26B", [0.1, 0.2, 0.3]), lm(Q4, "Qwen 4 35B", [0.5, 0.6, 0.7])], null);
  assert.deepEqual(r.map((x) => [x.model, x.busy]), [[G, 10], [G, 20], [Q4, 70]]);
});
test("test_top_earner_wins_a_shared_hour", () => {
  const r = demandRows(pay({ [Q4]: { usd: 0.05, jobs: 9 }, [G]: { usd: 0.01, jobs: 40 } }), [lm(G, "Gemma 4 26B", [0.1]), lm(Q4, "Qwen 4 35B", [0.5])], null);
  assert.equal(r[0].model, Q4);
});
test("test_unpaid_hours_carry_the_nearest_model", () => {
  const L = [lm(G, "Gemma 4 26B", [0.1, 0.1, 0.1, 0.1, 0.1]), lm(Q4, "Qwen 4 35B", [0.5, 0.5, 0.5, 0.5, 0.5])];
  assert.deepEqual(demandRows(pay(null, G, null, Q4, null), L, null).map((x) => x.model), [G, G, G, Q4, Q4]);
  assert.deepEqual(demandRows(pay(null, null), L, "Qwen 4 35B").map((x) => x.model), [Q4, Q4]);
});
test("test_missing_hour_is_no_reading", () => {
  const m = lm(Q4, "Qwen 4 35B", [0.4, null, 0.3]);
  assert.deepEqual(demandRows(pay(Q4, Q4, Q4), [m], null).map((x) => x.busy), [40, null, 30]);
  m.day.splice(1, 1);   // hour 1 missing altogether
  assert.deepEqual(demandRows(pay(Q4, Q4, Q4), [m], null).map((x) => x.busy), [40, null, 30]);
});
test("test_variant_ids_match", () => {
  assert.equal(demandRows(pay("gemma-4-26b"), [lm(G, "Gemma 4 26B", [0.2])], null)[0].busy, 20);
  assert.equal(demandRows(pay(G), [lm("gemma-4-26b", "Gemma 4 26B", [0.2])], null)[0].busy, 20);
});
test("test_no_scores_no_rows", () => {
  assert.deepEqual(demandRows(pay(Q4), null, null), []);
  assert.deepEqual(demandRows(pay(Q4), [], null), []);
  assert.deepEqual(demandRows([], [lm(Q4, "Qwen 4 35B", [0.4])], null), []);
});

// Deferred minors (2026-12-09)
test("test_rows_without_models_wait", () => {
  // before the live feed connects, the hourly rows have no per-model pay: no strip yet, rather
  // than every hour wearing the model loaded now
  const rows = [{ t: h(0), total: 0.1 }, { t: h(1), total: 0.2 }];
  assert.deepEqual(demandRows(rows, [lm(Q4, "Qwen 4 35B", [0.4, 0.5])], "Qwen 4 35B"), []);
});
test("test_ambiguous_prefix_is_no_match", () => {
  const L = [lm("gemma-4-26b-qat-4bit", "Gemma 4 26B", [0.2]), lm("gemma-4-31b-8bit", "Gemma 4 31B", [0.6])];
  const r = demandRows(pay("gemma-4"), L, null)[0];
  assert.equal(r.busy, null);
  assert.equal(r.name, null);
});
test("test_tip_now_and_past", () => {
  assert.deepEqual(demandTip({ name: "Qwen 4 35B", busy: 64.6, usual: 61.8 }, false), ["Qwen 4 35B", "65% busy · usual 62%"]);
  assert.deepEqual(demandTip({ name: "Qwen 4 35B", busy: 30, usual: null }, true), ["Qwen 4 35B", "30% busy so far"]);
  assert.deepEqual(demandTip({ name: "Qwen 4 35B", busy: null, usual: 40 }, true), ["Qwen 4 35B", "No reading yet this hour"]);
  assert.deepEqual(demandTip({ name: null, busy: null, usual: null }, false), ["No model", "No reading"]);
});

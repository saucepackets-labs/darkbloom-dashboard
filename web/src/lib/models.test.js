import { test } from "node:test";
import assert from "node:assert/strict";
import { modelRows, sortModelRows } from "./models.js";

const LG = (model, name, o = {}) => ({ model, name, mine: false, macs: 100, now: 0.3, usual: 0.1, low: 0.05, high: 0.4, ratio: 3, level: "Busy", avg_24h: 0.25, avg_7d: 0.2, hours_seen: 200, ...o });
const MK = (model, name, o = {}) => ({ model, name, status: "balanced", requests: 1000, hours: 24, per_hour: 40, machines: 90, busy_pct: 26, yield_h: 0.06, yours: false, ...o });
const PR = (model, o = {}) => ({ model, input: 0.03, output: 0.16, cache_read: 0.01, pay_mac_day: 0.5, ...o });
const ES = (model, name, o = {}) => ({ model, name, usd_per_hour: 0.15, low: 0.1, high: 0.17, confidence: "good", source: "this Studio", loaded: false, ...o });
const PE = (model, name, o = {}) => ({ model, name, macs: 60, serving: 50, ...o });
const G = "gemma-4-26b-qat-4bit", Q = "qwen4-35b-a3b";

test("test_one_row_per_model", () => {
  const r = modelRows({
    load: [LG(G, "Gemma 4 26B"), LG(Q, "Qwen 4 35B")], market: [MK(G, "Gemma 4 26B"), MK(Q, "Qwen 4 35B")],
    estimates: [ES(G, "Gemma 4 26B"), ES(Q, "Qwen 4 35B")], peers: [PE(G, "Gemma 4 26B"), PE(Q, "Qwen 4 35B")], prices: [PR(G), PR(Q)],
  });
  assert.equal(r.length, 2);
  for (const x of r) for (const k of ["yield_h", "busy_now", "price_out", "est_h", "peers_macs"]) assert.notEqual(x[k], null, `${x.name} ${k}`);
  assert.equal(r.find((x) => x.key === G).busy_now, 30);
});
test("test_alias_ids_make_one_row", () => {
  const r = modelRows({ market: [MK("gemma-4-26b", "Gemma 4 26B")], load: [LG(G, "Gemma 4 26B")],
    prices: [PR("gemma-4-26b", { pay_mac_day: null }), PR(G, { pay_mac_day: 0.779 })] });
  assert.equal(r.length, 1);
  assert.equal(r[0].key, G);
  assert.ok(r[0].ids.includes("gemma-4-26b") && r[0].ids.includes(G));
  assert.equal(r[0].pay_mac_day, 0.779);
});
test("test_variants_stay_apart", () => {
  const r = modelRows({ load: [LG(G, "Gemma 4 26B"), LG("gemma-4-26b-8bit", "Gemma 4 26B (8-bit)")], peers: [{ model: "gemma-4-26b", macs: 3, serving: 1 }] });
  assert.equal(r.length, 3);
  assert.equal(r.find((x) => x.key === "gemma-4-26b").peers_macs, 3);
});
test("test_rows_without_load", () => {
  const r = modelRows({ load: null, market: [MK(Q, "Qwen 4 35B", { busy_pct: 63 })] });
  assert.equal(r.length, 1);
  assert.equal(r[0].busy_now, null);
  assert.equal(r[0].busy_24h, 63);
});
test("test_price_only_models", () => {
  const r = modelRows({ market: [MK(Q, "Qwen 4 35B")], prices: [PR("qwen3.8-flash-next", { output: 0.4 })] });
  const p = r.find((x) => x.key === "qwen3.8-flash-next");
  assert.equal(p.price_out, 0.4);
  assert.equal(p.yield_h, null);
  assert.equal(p.machines, null);
});
test("test_yours_and_new", () => {
  const y = (src) => modelRows(src)[0];
  assert.equal(y({ market: [MK(Q, "Q", { yours: true })] }).yours, true);
  assert.equal(y({ load: [LG(Q, "Q", { mine: true })] }).yours, true);
  assert.equal(y({ estimates: [ES(Q, "Q", { loaded: true })] }).yours, true);
  assert.equal(y({ market: [MK(Q, "Q")] }).yours, false);
});
test("test_no_data", () => {
  assert.deepEqual(modelRows({}), []);
  assert.deepEqual(modelRows({ market: null, load: null, prices: null, estimates: null, peers: null }), []);
});
const R = (key, o) => ({ key, yield_h: null, busy_24h: null, busy_now: null, requests_h: null, machines: null, price_out: null, est_h: null, ...o });
const rows3 = [R("a", { yield_h: 1, busy_24h: 3, busy_now: 2, requests_h: 1, machines: 5, price_out: 2, est_h: 3 }),
  R("b", { yield_h: 3, busy_24h: 1, busy_now: 3, requests_h: 2, machines: 9, price_out: 1, est_h: 1 }),
  R("c", { yield_h: 2, busy_24h: 2, busy_now: 1, requests_h: 3, machines: 1, price_out: 3, est_h: 2 })];
test("test_sort_by_each_key", () => {
  const o = (k, d) => sortModelRows(rows3, k, d).map((x) => x.key).join("");
  assert.equal(o("macs", "desc"), "bac");
  assert.equal(o("macs", "asc"), "cab");
  assert.equal(o("yield", "desc"), "bca");
  assert.equal(o("busy", "desc"), "acb");
  assert.equal(o("now", "desc"), "bac");
  assert.equal(o("req", "desc"), "cba");
  assert.equal(o("out", "desc"), "cab");
  assert.equal(o("est", "desc"), "acb");
  assert.equal(rows3[0].key, "a");   // a new array; the input keeps its order
});
test("test_nulls_sort_last", () => {
  const rows = [R("n"), ...rows3];
  assert.equal(sortModelRows(rows, "yield", "desc").at(-1).key, "n");
  assert.equal(sortModelRows(rows, "yield", "asc").at(-1).key, "n");
});

// Preview finding (2026-12-09): with no scores, the market's own two Gemma rows merged by prefix.
test("test_one_list_never_merges_its_own_rows", () => {
  const r = modelRows({ load: null, market: [MK("gemma-4-26b", "Gemma 4 26B"), MK("gemma-4-26b-8bit", "Gemma 4 26B (8-bit)")] });
  assert.equal(r.length, 2);
});

// Review fixes (2026-12-09)
test("test_alias_without_scores_keeps_pay", () => {
  const r = modelRows({ load: null, market: [MK("gemma-4-26b", "Gemma 4 26B")], estimates: [ES(G, "Gemma 4 26B")], peers: [PE(G, "Gemma 4 26B")],
    prices: [PR("gemma-4-26b", { pay_mac_day: null }), PR(G, { pay_mac_day: 0.779 })] });
  assert.equal(r.length, 1);
  assert.equal(r[0].key, G);              // the served id, not the market's alias
  assert.equal(r[0].pay_mac_day, 0.779);
});
test("test_new_means_new_to_the_network", () => {
  const one = (src) => modelRows(src)[0];
  // a few published hours in the window, but seen for a week: not new
  assert.equal(one({ load: [LG(Q, "Q", { hours_seen: 169 })], market: [MK(Q, "Q", { hours: 6 })] }).isNew, false);
  assert.equal(one({ load: [LG(Q, "Q", { hours_seen: 20 })], market: [MK(Q, "Q")] }).isNew, true);
  assert.equal(one({ load: null, market: [MK(Q, "Q", { hours: 6 })] }).isNew, true);   // no scores: the market's hours
});
test("test_yours_means_loaded_here", () => {
  const one = (src) => modelRows(src)[0];
  assert.equal(one({ load: [LG(Q, "Q", { mine: true })], estimates: [ES(Q, "Q", { loaded: false })] }).yours, false);
  assert.equal(one({ load: [LG(Q, "Q", { mine: false })], estimates: [ES(Q, "Q", { loaded: true })] }).yours, true);
  assert.equal(one({ load: [LG(Q, "Q", { mine: true })] }).yours, true);              // no estimate: scores' "mine"
  assert.equal(one({ market: [MK(Q, "Q", { yours: true })] }).yours, true);           // only the market: its "yours"
});
test("test_row_keeps_the_figures_the_old_cards_showed", () => {
  const r = modelRows({ load: [LG(Q, "Q", { macs: 401, hours_seen: 20 })], market: [MK(Q, "Q", { machines: 175, hours: 6, requests: 300 })] })[0];
  assert.deepEqual([r.machines, r.macs_now, r.hours_24, r.requests_total, r.hours_seen], [175, 401, 6, 300, 20]);
});

// Deferred minors (2026-12-09): models only on the price list are listed apart, not as empty rows.
test("test_price_only_flag", () => {
  const r = modelRows({ market: [MK(Q, "Qwen 4 35B")], prices: [PR(Q), PR("RecursiveSI/flint-int4", { output: 0.4 })] });
  assert.equal(r.find((x) => x.key === Q).priceOnly, false);
  assert.equal(r.find((x) => x.key === "RecursiveSI/flint-int4").priceOnly, true);
});

// Control's model picker (2026-12-09): opens on the model being served, Switch only for a change
import { servedModel } from "./models.js";
test("test_picker_opens_on_served_model", () => {
  const items = [{ value: G, label: "Gemma 4 26B" }, { value: Q, label: "Qwen 4 35B" }, { value: "thinkingmachines/Inkling-2-Mini", label: "Inkling 2 Mini" }];
  assert.equal(servedModel(items, ["Qwen 4 35B"]), Q);
  assert.equal(servedModel(items, ["Gemma 4 26B", "Inkling 2 Mini"]), null);     // a pair: no single model to show
  assert.equal(servedModel(items, []), null);
  assert.equal(servedModel(items, ["Something else"]), null);
  assert.equal(servedModel([], ["Qwen 4 35B"]), null);
});

// Darkbloom's console view (2026-12-09): 7-day status, no-free-Mac share, last published hour
test("test_console_fields", () => {
  const lh = { t: 1796864400, requests: 8600, away: 26, away_pct: 0.3 };
  const [r] = modelRows({ market: [MK("qwen4-35b-a3b", "Qwen 4 35B", { status: "needs_machines", status_7d: "balanced", no_mac_7d_pct: 2.9, last_hour: lh })] });
  assert.deepEqual([r.status, r.no_mac_7d, r.last_hour], ["balanced", 2.9, lh]);
  const [o] = modelRows({ market: [MK("x", "X", { status: "crowded" })] });
  assert.deepEqual([o.status, o.no_mac_7d, o.last_hour], ["crowded", null, null]);
});

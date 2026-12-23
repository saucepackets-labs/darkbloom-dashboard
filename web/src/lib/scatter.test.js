import { test } from "node:test";
import assert from "node:assert/strict";
import { scatterPoints } from "./scatter.js";
const row = (name, machines, busy_pct, status = "balanced", extra = {}) => ({ name, machines, busy_pct, status, ...extra });

test("test_maps_rows_to_points", () => {
  const [p] = scatterPoints([row("Gemma 4 26B", 444, 24.6, "balanced", { yield_h: 0.063 })]);
  assert.deepEqual([p.x, p.y, p.kind, p.yield_h], [444, 24.6, "ok", 0.063]);
});
test("test_drops_rows_without_macs", () => {
  assert.equal(scatterPoints([row("A", 0, 5), row("B", null, 5), row("C", 3, null), row("D", 9, 50, "insufficient_data")]).length, 0);
});
test("test_unknown_status_is_neutral", () => {
  assert.equal(scatterPoints([row("A", 5, 5, "something_new")])[0].kind, "other");   // not drawn as Crowded (2026-12-09)
  assert.equal(scatterPoints([row("A", 5, 5, "needs_machines")])[0].kind, "open");
});
test("test_labels_yours_and_top_three", () => {
  const ps = scatterPoints([0.139, 0.085, 0.063, 0.044, 0.033].map((y, i) => row("M" + i, 10, 10, "balanced", { yield_h: y }))
    .concat([row("Mine", 26, 58.9, "needs_machines", { yield_h: 0.045, yours: true })]));
  assert.deepEqual(ps.filter((p) => p.label).map((p) => p.name).sort(), ["M0", "M1", "M2", "Mine"]);
});
test("test_labels_without_yield", () => {
  const ps = scatterPoints([row("A", 5, 5), row("Mine", 26, 58.9, "balanced", { yours: true })]);
  assert.deepEqual(ps.filter((p) => p.label).map((p) => p.name), ["Mine"]);
});
test("test_close_labels_split_sides", () => {
  // MiMo (17 Macs, 59.3%) and Qwen 4 (26 Macs, 58.9%) sit side by side: the left one's name goes on its left.
  const ps = scatterPoints([row("MiMo", 17, 59.3, "needs_machines", { yield_h: 0.085 }), row("Qwen 4", 26, 58.9, "needs_machines", { yield_h: 0.045, yours: true }),
    row("Gemma", 444, 24.6, "balanced", { yield_h: 0.063 })]);
  assert.deepEqual(ps.map((p) => [p.name, p.side]), [["MiMo", "left"], ["Qwen 4", "right"], ["Gemma", "left"]]);
});

// Deferred minors (2026-12-09): sides from the names actually shown, ties, and the plot edges.
test("test_narrow_sides_from_shown_labels", () => {
  const rows = [row("Mine", 17, 59, "needs_machines", { yours: true }), row("MiMo", 26, 59, "needs_machines", { yield_h: 0.085 })];
  assert.equal(scatterPoints(rows).find((p) => p.name === "Mine").side, "left");     // desktop: MiMo's name is shown
  const n = scatterPoints(rows, { narrow: true });
  assert.deepEqual(n.filter((p) => p.label).map((p) => p.name), ["Mine"]);
  assert.equal(n.find((p) => p.name === "Mine").side, "right");                      // phone: MiMo's isn't
});
test("test_equal_macs_split_sides", () => {
  const ps = scatterPoints([row("A", 20, 50, "balanced", { yield_h: 0.1 }), row("B", 20, 52, "balanced", { yield_h: 0.09 })]);
  assert.deepEqual(ps.map((p) => p.side).sort(), ["left", "right"]);
});
test("test_left_edge_keeps_names_right", () => {
  const ps = scatterPoints([row("A", 1, 50, "balanced", { yield_h: 0.1 }), row("B", 2, 52, "balanced", { yield_h: 0.09 }), row("Big", 900, 5)]);
  assert.equal(ps.find((p) => p.name === "A").side, "right");
});
test("test_right_edge_puts_names_left", () => {
  const ps = scatterPoints([row("Gemma", 444, 24.6, "balanced", { yield_h: 0.063 })]);
  assert.equal(ps[0].side, "left");
});

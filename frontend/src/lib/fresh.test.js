import { test } from "node:test";
import assert from "node:assert/strict";
import { freshTotals, offlineStatus, ageGrid } from "./fresh.js";
import { sandboxType, modelName } from "./format.js";

test("test_fresh_totals", () => {
  const L = (o) => ({ pay: { ok: true, polled_at: 1000, totals: { today: 1 }, ...o } });
  assert.ok(freshTotals(L(), 1100));
  assert.equal(freshTotals(L({ ok: false }), 1100), null);
  assert.equal(freshTotals(L(), 1601), null);
  assert.equal(freshTotals(null, 1), null);
});
test("test_known_problems_stay_while_offline", () => {
  const bad = { updated: 1000, pill: { level: "bad", text: "Darkbloom is not running" }, problems: [{ id: "running", level: "bad", label: "Darkbloom is not running" }] };
  const r = offlineStatus(bad, 1100, 5);
  assert.deepEqual([r.pill.text, r.problems.length, r.connecting], ["Darkbloom is not running", 1, false]);
  const ok = { updated: 1000, pill: { level: "ok", text: "All good" }, problems: [] };
  assert.equal(offlineStatus(ok, 1100, 5).pill.text, "Connecting to the Studio…");
  assert.deepEqual([offlineStatus(ok, 1100, 60).pill.text, offlineStatus(ok, 1100, 60).pill.level], ["Live feed off", "stale"]);   // never "All good" from an old check
  assert.equal(offlineStatus(ok, 9000, 60).old, true);
});
test("test_old_lights_go_gray", () => {
  const g = [{ key: "a", level: "ok", label: "Running", text: "up" }, { key: "b", level: "bad", label: "Down", text: "Down" }];
  assert.equal(ageGrid(g, 60), g);
  assert.deepEqual(ageGrid(g, 3600).map((x) => x.level), ["none", "bad"]);
});
test("test_sandbox_names", () => {
  assert.equal(sandboxType("sandbox:macos-arm64-12cpu-32gb"), "macOS · 12 CPU");
  assert.equal(sandboxType("sandbox:linux-arm64-4cpu-16gb"), "Linux · 4 CPU");
  assert.equal(sandboxType("sandbox:mac-c8-m16"), "Agent session · 8 CPU");
  assert.equal(sandboxType("sandbox:macos-arm64"), "macOS");
  assert.equal(modelName("sandbox:macos-arm64"), "Sandbox · macOS");
  assert.equal(modelName("EigenLabs/Some-New-Model"), "Some-New-Model");
});

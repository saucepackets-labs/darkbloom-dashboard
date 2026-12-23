import { test } from "node:test";
import assert from "node:assert/strict";
import { healthGrid } from "./health.js";
const KEYS = ["running", "online", "approved", "model", "jobs", "demand", "paid", "sandbox", "power", "storage", "display", "manager", "update", "data"];
const ok = (id, label = id) => ({ id, level: "ok", label });
const BASE = [ok("running"), ok("approved"), ok("loaded"), ok("jobs"), ok("demand"), ok("unpaid")];
const slot = (g, k) => g.find((s) => s.key === k);

test("test_thirteen_slots_in_order", () => {
  assert.deepEqual(healthGrid(BASE).map((s) => s.key), KEYS);
});
test("test_worst_check_wins", () => {
  const s = slot(healthGrid([...BASE, ok("network"), { id: "fleet", level: "warn", label: "Darkbloom network problem", detail: "d", fix: "f" }]), "online");
  assert.deepEqual([s.level, s.label, s.detail, s.fix], ["warn", "Darkbloom network problem", "d", "f"]);
});
test("test_trouble_only_slot_defaults_ok", () => {
  const s = slot(healthGrid(BASE), "manager");
  assert.deepEqual([s.level, s.label], ["ok", "Only our watchdog"]);
});
test("test_power_and_cache_need_a_reading", () => {
  const g = healthGrid(BASE);
  assert.deepEqual([slot(g, "power").level, slot(g, "storage").level], ["none", "none"]);
  const r = healthGrid([...BASE, { id: "ups", level: "ok", label: "On wall power", detail: "UPS 100%, about 52 min runtime" }]);
  assert.deepEqual([slot(r, "power").level, slot(r, "power").text], ["ok", "UPS 100%, about 52 min runtime"]);
});
test("test_missing_always_on_check_is_no_reading", () => {
  const s = slot(healthGrid(BASE.filter((c) => c.id !== "jobs")), "jobs");
  assert.deepEqual([s.level, s.label], ["none", "No reading"]);
});
test("test_no_checks_is_no_reading", () => {
  for (const g of [healthGrid(null), healthGrid(undefined), healthGrid([])]) {
    assert.equal(g.length, 14);
    assert.ok(g.every((s) => s.level === "none" && s.label === "No reading"));
  }
});
test("test_unknown_ids_are_ignored", () => {
  assert.ok(healthGrid([...BASE, { id: "brand_new", level: "bad", label: "x" }]).every((s) => s.level !== "bad"));
});
test("test_ok_light_shows_its_detail", () => {
  const g = healthGrid([...BASE.filter((c) => c.id !== "loaded"), { id: "loaded", level: "ok", label: "Model loaded", detail: "Qwen 4 35B" },
    { id: "ups", level: "warn", label: "Running on battery", detail: "62% left" }]);
  assert.equal(slot(g, "model").text, "Qwen 4 35B");          // ok: the detail says more than the label
  assert.equal(slot(g, "power").text, "Running on battery");  // trouble: the problem itself
  assert.equal(slot(g, "online").text, "No outage seen");     // quiet ok: its default
  assert.equal(slot(g, "running").text, "running");           // ok without detail: the label
});

// Fresh review (2026-12-09): no green without a reading, and the same live corrections as the header pill.
test("test_sandbox_needs_a_reading", () => {
  assert.equal(slot(healthGrid(BASE), "sandbox").level, "none");
  assert.equal(slot(healthGrid([...BASE, { id: "sandbox", level: "ok", label: "Sandbox ready", detail: "State: ready" }]), "sandbox").level, "ok");
});
test("test_quiet_texts_claim_no_more_than_known", () => {
  const g = healthGrid(BASE);
  assert.deepEqual([slot(g, "online").text, slot(g, "update").title, slot(g, "update").text], ["No outage seen", "Updates", "No update issues"]);
});
test("test_stale_feeds_light_online", () => {
  assert.equal(slot(healthGrid([...BASE, { id: "feeds", level: "info", label: "Darkbloom's public feeds aren't answering" }]), "online").level, "info");
});
test("test_live_corrections_match_the_pill", () => {
  const jobsBad = [...BASE.filter((c) => c.id !== "jobs"), { id: "jobs", level: "bad", label: "No jobs in the last 10 min" }];
  assert.deepEqual([slot(healthGrid(jobsBad, { jobsBack: true }), "jobs").level, slot(healthGrid(jobsBad, { jobsBack: true }), "jobs").text], ["ok", "Jobs are coming in again"]);
  const sb = healthGrid([...jobsBad, { id: "loaded", level: "bad", label: "No model loaded" }], { sandboxRunning: true });
  assert.deepEqual([slot(sb, "model").level, slot(sb, "model").text, slot(sb, "jobs").level], ["info", "Paused for a Sandbox job", "info"]);
  assert.equal(slot(healthGrid(jobsBad), "jobs").level, "bad");   // no flags: unchanged
});

import test from "node:test";
import assert from "node:assert/strict";
import { NONE, readMac, pageOn, quietLights, drive } from "./mac.js";
import { healthGrid } from "./health.js";
import { driveRows } from "./livetops.js";

const FULL = readMac(JSON.stringify({ name: "Studio", sandbox: true, drives: [{ key: "external", name: "Cache SSD", use: "prompt cache" }],
  addons: { control: true, ups: { max_watts: 900 }, backups: true, helper: true } }));

test("nothing optional shows when the page wasn't told which Mac it is", () => {
  for (const t of [null, undefined, "", "{", "[]", "3"]) assert.deepEqual(readMac(t), NONE);
  assert.equal(pageOn("control", NONE), false);
  assert.equal(pageOn("home", NONE), true);
});

test("tabs follow the add-ons", () => {
  assert.deepEqual(["home", "sandbox", "control"].filter((p) => pageOn(p, FULL)), ["home", "sandbox", "control"]);
  assert.deepEqual(["home", "sandbox", "control"].filter((p) => pageOn(p, readMac('{"sandbox":false}'))), ["home"]);
});

test("lights with nothing to read are left out, unless their check speaks up", () => {
  const bare = readMac('{"sandbox":false}'), checks = [{ id: "running", level: "ok", label: "Running" }];
  assert.equal(healthGrid(checks, {}, quietLights(FULL)).length, 14);
  const keys = healthGrid(checks, {}, quietLights(bare)).map((s) => s.key);
  assert.equal(keys.length, 10);
  for (const k of ["sandbox", "power", "storage", "manager"]) assert.ok(!keys.includes(k), k);
  const loud = healthGrid([...checks, { id: "cache", level: "warn", label: "Cache drive problem" }], {}, quietLights(bare));
  assert.equal(loud.find((s) => s.key === "storage").level, "warn");
});

test("drives are named by the settings", () => {
  const d = [{ key: "internal", total_gb: 100, free_gb: 50 }, { key: "external", total_gb: 100, free_gb: 50 }, { key: "sandbox_ssd", missing: true }];
  assert.deepEqual(driveRows(d, null, FULL).map((r) => r.name), ["Internal", "Cache SSD", "Sandbox drive"]);
  assert.equal(drive("external", NONE), null);
});

test("Home has no Sandbox row on a Mac without it", async () => {
  const { roomView } = await import("./room.js");
  const now = 1.8e9, live = { now, last_job_at: now - 300, jobs_10m: 0, sandbox: { running: false }, status: { at: now, now: { model: ["Qwen 4 35B"] }, why: { checks: [] } } };
  const lanes = (mac) => roomView({ home: { problems: [] }, live, sandbox: null, market: null, nowS: now, today: null, mac }).act.lanes.map((l) => l.key);
  assert.ok(lanes(FULL).includes("sb"));
  assert.ok(!lanes(readMac('{"sandbox":false}')).includes("sb"));
});

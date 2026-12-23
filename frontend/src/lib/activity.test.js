import test from "node:test";
import assert from "node:assert/strict";
import { activity, reloading } from "./activity.js";
const NOW = 1798040000;
const live = (sandbox = {}, x = {}) => ({ now: NOW, last_job_at: NOW - 8, sandbox: { running: false, ...sandbox }, machine: { running: 2 }, ...x });
const Q = { loaded: ["Qwen 4 35B"] };
const on = (a) => a.lanes.map((l) => l.on);

test("model jobs: only the model lane is on, and it says how many answers", () => {
  const a = activity(live(), NOW, { ...Q, lastSb: NOW - 3600 });
  assert.deepEqual([a.kind, a.word, on(a)], ["model", "Model jobs", [false, true]]);
  assert.equal(a.lanes[1].text, "Qwen 4 35B · answering 2 now");
  assert.match(a.lanes[0].text, /^Ready, no job now · last /);
  assert.equal(activity(live({}, { machine: { running: 0 } }), NOW, Q).lanes[1].text, "Qwen 4 35B · last answer 8 s ago");
  assert.equal(activity(live({}, { machine: { error: "x" } }), NOW, Q).kind, "model");
});
test("a Sandbox job: only the Sandbox lane is on", () => {
  const a = activity(live({ running: true, since: NOW - 240, profile: "linux_arm64", jobs: 1 }), NOW, Q);
  assert.deepEqual([a.kind, a.word, on(a)], ["sandbox", "Sandbox job", [true, false]]);
  assert.match(a.lanes[0].text, /^Linux slot · 4\.0 min so far/);
  assert.equal(activity(live({ running: true, jobs: 2 }), NOW, Q).word, "2 Sandbox jobs");
  assert.equal(activity(live({ running: true, kind: "agent" }), NOW, Q).word, "Sandbox agent");
});
test("starting: both are on only while the model finishes its answers", () => {
  const a = activity(live({ running: true, starting: true, phase: "draining" }), NOW, Q);
  assert.deepEqual([a.word, on(a), a.lanes[1].text], ["Sandbox job starting", [true, true], "Finishing 2 answers first"]);
  assert.deepEqual(on(activity(live({ running: true, starting: true, phase: "starting" }), NOW, Q)), [true, false]);
  assert.equal(activity(live({ running: true, starting: true, phase: "between" }), NOW, Q).word, "Between Sandbox jobs");
});
test("after a Sandbox job an unloaded model isn't a fault for 10 minutes", () => {
  const at = (s, x = {}) => activity(live({ ended_at: NOW - s }, { last_job_at: NOW - s - 200, machine: { running: 0 }, ...x }), NOW, { loaded: [] });
  assert.deepEqual([at(180).kind, at(180).word], ["loading", "Model reloading"]);
  assert.equal(at(601).kind, "none");
  assert.equal(at(180, { sandbox: { running: true } }).kind, "sandbox");
  const st = (level, age = 5) => ({ status: { at: NOW - age, why: { checks: [{ id: "loaded", level }] } } });
  assert.equal(at(5000, st("info")).kind, "loading");          // the health check: loading it now
  assert.equal(at(5000, st("bad")).kind, "none");
  assert.equal(at(5000, st("info", 90)).kind, "none");         // too old to go by
  assert.equal(reloading(null), false);
});
test("neither: idle, reloaded, nothing loaded, not live", () => {
  const quiet = { last_job_at: NOW - 900, machine: { running: 0 } };
  assert.deepEqual([activity(live({}, quiet), NOW, Q).kind, on(activity(live({}, quiet), NOW, Q))], ["idle", [false, false]]);
  assert.equal(activity(live({ model_loaded_at: NOW - 60 }, quiet), NOW, Q).kind, "loading");
  assert.equal(activity(live(), NOW, { loaded: [] }).kind, "none");
  assert.equal(activity(null, NOW, Q).kind, "unknown");
  assert.equal(activity(live({}, { now: NOW - 500 }), NOW, Q).kind, "unknown");
  assert.equal(activity(live({}, { ...quiet, last_job_at: 0 }), NOW, {}).lanes[1].text, "no jobs yet");
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { clock, slotCards, jobLanes, jobAt, payCheck, driveRows, machineView, dayOf, gb } from "./livetops.js";

const N = 1798050000, slots = { linux: { free: 1, total: 1 }, macos: { free: 2, total: 2 } };
const payments = [{ t: N - 600, model: "sandbox:linux-arm64-4cpu-16gb", usd: 0.02, busy: 420 }, { t: N - 7200, model: "sandbox:macos-arm64-8cpu-16gb", usd: 0.2, busy: 900 }];
const types = [{ os: "macos", mid_min: 5 }, { os: "linux", mid_min: 2 }];

test("clock", () => assert.deepEqual([clock(7), clock(400), clock(3729), clock(-3)], ["0:07", "6:40", "1:02:09", "0:00"]));

test("three slots, each with its own job", () => {
  const S = { running: true, list: [{ os: "linux", since: null, agent: false }, { os: "macos", since: N - 150, agent: false }] };
  const c = slotCards({ slots, S, payments, types, now: N });
  assert.deepEqual(c.map((x) => [x.name, x.on, x.big]), [["macOS 1", true, "2:30"], ["macOS 2", false, "Free"], ["Linux", true, "Starting"]]);
  assert.equal(c[0].pct, 50);
  assert.equal(c[1].text, "Last macOS job 2.0 h ago");
});
test("slots when not live, paused, or from an older server", () => {
  assert.deepEqual(slotCards({ slots, S: null, now: N }).map((x) => x.big), ["—", "—", "—"]);
  assert.equal(slotCards({ slots, S: { running: false }, accepting: false, now: N })[0].big, "Paused");
  assert.equal(slotCards({ slots, S: { running: true, since: N - 60, profile: "linux_arm64" }, now: N })[2].big, "1:00");
  assert.equal(slotCards({ slots, S: { running: true, starting: true, phase: "draining", since: N }, now: N }).some((x) => x.on), false);
  assert.deepEqual(slotCards({ slots: null, S: null, now: N }), []);
  assert.equal(slotCards({ slots: null, S: { running: true, list: [{ os: "macos", since: N - 5 }] }, now: N }).length, 1);   // a running job is never hidden
});
test("job lanes", () => {
  const [mac, linux] = jobLanes({ payments: [...payments, { t: N - 90000, model: "sandbox:macos", usd: 1 }, null], S: { running: true, list: [{ os: "macos", since: N - 3600 }] }, now: N });
  assert.deepEqual([mac.n, mac.jobs.length, linux.n, linux.usd], [1, 2, 1, 0.02]);
  assert.ok(Math.abs(mac.jobs[1].left + mac.jobs[1].width - 100) < 1e-9);
  assert.equal(jobAt(mac.jobs, 99).now, true);
  assert.equal(jobAt(mac.jobs, 10), null);
});
test("pay check", () => {
  assert.equal(payCheck({ at: N, checked_7d: 40, unpaid_7d: 0 }, N).text, "All 40 jobs of the last 7 days were paid");
  const p = payCheck({ at: N, checked_7d: 40, unpaid_7d: 1, unpaid: [{ id: "a", t: N - 9000 }, { id: "b", t: N - 9e6 }] }, N);
  assert.deepEqual([p.ok, p.text, p.ids.length], [true, "39 of 40 jobs of the last 7 days were paid", 1]);
  assert.equal(payCheck({ at: N, checked_7d: 40, unpaid_7d: 3 }, N).ok, false);
  assert.equal(payCheck({ at: N - 7200, checked_7d: 4 }, N), null);
  assert.equal(payCheck(null, N), null);
});
test("drives", () => {
  const r = driveRows([{ key: "internal", total_gb: 494, free_gb: 40 }, { key: "sandbox_ssd", missing: true }, { key: "other" }], { per_day: { internal: 268 } });
  assert.deepEqual(r.map((x) => [x.name, x.tone, x.val]), [["Internal", "warn", "40 GB free"], ["Sandbox drive", "warn", "Not connected"]]);
  assert.match(r[0].note, /writes 268 GB a day/);
  assert.equal(gb(1999), "2.0 TB");
});
test("the machine", () => {
  const v = machineView({ chip_temp_c: 58.2, thermal: "Nominal", mem_used_gb: 71.2, mem_pct: 52, total_gb: 128, gpu_active_gb: 37.9, gpu_cache_gb: 7.7, power_w: 120.2, cpu_pct: 7 });
  assert.deepEqual([v.heat.big, v.heat.tone, v.memory.note, v.power.big, v.chips], [58, "", "Model 46 GB · the rest 26 GB", 120, [["CPU", 7]]]);
  assert.equal(machineView({ chip_temp_c: 70, thermal: "Warning level 2" }).heat.note, "macOS: warning level 2");
  assert.equal(machineView({ error: "x" }), null);
  assert.deepEqual(machineView({}), { heat: null, memory: null, power: null, chips: [] });
  assert.equal(dayOf([{ t: N - 10, w: 1 }, { t: N - 20, w: null }], "w", N).length, 0);
});

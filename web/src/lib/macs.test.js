import test from "node:test";
import assert from "node:assert/strict";
import { pickMacs, macRows, sharedRows, macTotal, macsHead } from "./macs.js";

const now = 1798056000, pay = (micro, jobs = 1) => ({ today: { micro, jobs }, last24: { micro, jobs }, last7: { micro, jobs } }), none = pay(0, 0);
const mac = (key, o = {}) => ({ key, name: key, hardware: "M5 Max · 128 GB", local: false, status: "serving", model: "qwen4-35b-a3b", seen: now - 60, last_job: now - 30, pay: pay(1000), ...o });
const M = { at: now - 60, macs: [mac("a"), mac("b", { local: true }), mac("c", { status: "online", last_job: now - 5000 }), mac("d", { status: "online", model: null }), mac("e", { status: null, model: null, seen: now - 7200 })],
  sandbox: pay(500000, 3), reward: none, unplaced: none };

test("one Mac has no list", () => {
  assert.equal(pickMacs(null, {}), null);
  assert.equal(pickMacs({ macs: { macs: [mac("a")] } }, {}), null);
  assert.equal(pickMacs(null, { macs: M }), M);
  assert.deepEqual(macRows(null, now), []);
});

test("what each Mac is doing", () => {
  const r = macRows(M, now, { kind: "sandbox", words: "running Sandbox" });
  assert.deepEqual(r.map((x) => [x.key, x.kind]), [["b", "sandbox"], ["a", "model"], ["c", "ready"], ["d", "nomodel"], ["e", "gone"]]);
  assert.match(r[4].words, /^not listed for 2/);
  assert.equal(macsHead(r), "2 of 5 Macs running jobs · 1 not listed");
  assert.ok(macRows({ ...M, at: now - 4000 }, now).every((x) => x.kind === "unknown"));
});

test("shared pay and the total", () => {
  assert.deepEqual(sharedRows(M).map((x) => x.key), ["sandbox"]);
  assert.equal(macTotal(M, "today"), 0.505);
});

test("Home's scene gets every Mac, and jobs land on the right one", async () => {
  const { roomView, newPay } = await import("./room.js");
  const live = { now, last_job_at: now - 5, jobs_10m: 9, sandbox: { running: false }, pay: { ok: true, polled_at: now, recent: [], totals: { at: now, macs: M } }, status: { at: now, now: { model: ["Qwen 4 35B"] }, why: { checks: [] } } };
  const v = roomView({ home: { problems: [] }, live, sandbox: null, market: null, nowS: now, today: null });
  assert.deepEqual(v.macs.map((m) => m.name), ["Studio", "a", "c", "d", "e"]);
  assert.deepEqual(v.macs.map((m) => [m.link, m.model]), [["ok", "on"], ["ok", "on"], ["ok", "on"], ["ok", "paused"], ["unknown", "paused"]]);
  assert.equal(v.rowsMacs.length, 5);
  const one = roomView({ home: { problems: [] }, live: { ...live, pay: { ...live.pay, totals: { at: now } } }, sandbox: null, market: null, nowS: now, today: null });
  assert.equal(one.macs.length, 1);
  assert.equal(one.rowsMacs.length, 0);
  assert.equal(newPay([{ t: 5, model: "x", usd: 1, mac: "a" }], 1).jobs[0].mac, "a");
});

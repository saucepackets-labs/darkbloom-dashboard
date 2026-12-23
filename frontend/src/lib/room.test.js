import { test } from "node:test";
import assert from "node:assert/strict";
import { roomView, roomAlerts, slotNames, newPay, jobUsd } from "./room.js";

const NOW = 1798039172, DAY = "2026-12-23";
const hourly = [...Array(24).keys()].map((i) => ({ t: 1797955200 + i * 3600, sandbox: i === 3 ? 2 : 0, inference: 0.05, total: 0.05 }));
const home = (o = {}) => ({ updated: NOW - 100, problems: [], now: { model: ["Qwen 4 35B"], sandbox: { state: "ready", accepting: true } }, today: { day: DAY, sandbox: 2.8, inference: 0.62, total: 3.42, sandbox_jobs: 9, inference_jobs: 1776 },
  yesterday: { total: 7.5 }, hourly, payoff: { pct: 10, pace: { per_day_7d: 10, per_day_30d: 5, days_left_7d: 387, days_left_30d: 793 } }, balance: { balance_usd: 120 }, ...o });
const live = (o = {}, st = {}) => ({ now: NOW - 3, last_job_at: NOW - 12, sandbox: { running: false }, machine: { last_request_at: NOW - 9 }, pay: { ok: true, polled_at: NOW - 10, rate_10m: 0.06, recent: [], last_sandbox: { t: NOW - 2640 } },
  status: { at: NOW - 5, problems: [], why: { checks: [{ id: "running", level: "ok", detail: "up 17h" }, { id: "ups", level: "ok", label: "On wall power", detail: "UPS 100%, about 41 min" }] }, now: { model: ["Qwen 4 35B"], sandbox: { state: "ready", accepting: true } }, ...st }, ...o });
const sandbox = { state: { state: "ready", accepting: true, slots: { macos: { free: 2, total: 2 }, linux: { free: 1, total: 1 } } }, payments: [], changes: [] };
const market = { updated: NOW - 200, whole: { sandbox: { macs_online: 120, macs_busy: 78, jobs_24h: 3545, ours_jobs_24h: 34 }, inference: { models: [{ model: "gemma-4-26b", warm_now: 400, running_now: 60 }, { model: "qwen4-35b-a3b", yours: true, warm_now: 105, running_now: 90 }] } } };
const view = (o = {}) => roomView({ home: home(), live: live(), sandbox, market, nowS: NOW, today: DAY, ...o });
const bad = (...ids) => ids.map((id) => ({ id, level: "bad", label: "L " + id, detail: "", fix: "do it" }));

test("normal: serving, ready, real counts", () => {
  const v = view(), m = v.macs[0];
  assert.equal(v.mode, "normal");
  assert.equal(v.head, "Running model jobs");
  assert.deepEqual([v.act.kind, v.act.lanes.map((l) => l.on)], ["model", [false, true]]);
  assert.equal(v.sub, "Sandbox ready for a job · last one 44 min ago");
  assert.deepEqual([m.link, m.model, m.slot, m.slots], ["ok", "on", -1, ["macOS 1", "macOS 2", "Linux"]]);
  assert.deepEqual([v.net.model, v.net.sandbox], [{ n: 105, busy: 90 }, { n: 120, busy: 78 }]);
  assert.equal(v.money.note, "Yesterday $7.50");
  assert.equal(v.payoff.text, "Studio 10% paid off · 13 to 26 months to go");
  assert.equal(v.ok.text, "All 2 checks pass.");
  assert.deepEqual(v.ok.list, ["Darkbloom up 17h", "On wall power · UPS 100%"]);
  assert.equal(v.hours.length, 24);
  assert.ok(v.hours[23].now);
});

test("a Sandbox job lights its slot, pauses the model and explains the model warnings", () => {
  const S = { running: true, since: NOW - 370, profile: "linux-arm64", kind: "job" };
  const v = view({ live: live({ sandbox: S }), home: home({ problems: bad("loaded", "approved") }) });
  assert.equal(v.mode, "sandbox");
  assert.equal(v.head, "Sandbox job running");
  assert.match(v.sub, /^Linux slot · 6\.2 min so far · model paused$/);
  assert.deepEqual([v.macs[0].slot, v.macs[0].model, v.macs[0].link], [2, "paused", "ok"]);
  assert.equal(v.alerts.length, 0);
  assert.equal(v.rows[0][1], "paid when it ends");
});

test("draining still serves the model", () => {
  const v = view({ live: live({ sandbox: { running: true, starting: true, phase: "draining", since: NOW - 20 } }) });
  assert.equal(v.macs[0].model, "on");
  assert.match(v.mdl.state, / · finishing$/);
  assert.match(v.sub, /finishing model answers first/);
});

test("problems: worst first, link down, no model", () => {
  const L = live({ last_job_at: NOW - 723 }, { now: { model: [], sandbox: { state: "ready", accepting: true } } });
  const v = view({ live: L, home: home({ problems: [{ id: "managers", level: "warn", label: "Nobody" }, ...bad("approved", "loaded")] }) });
  assert.equal(v.mode, "problem");
  assert.equal(v.head, "Not earning");
  assert.equal(v.sub, "3 things need you · Last model job 12 min ago");
  assert.deepEqual(v.alerts.map((a) => [a.id, a.cam]), [["approved", "link"], ["loaded", "core"], ["managers", "core"]]);
  assert.deepEqual([v.macs[0].link, v.macs[0].model], ["down", "none"]);
});

test("a warning alone doesn't turn the page red, and an unplaced one has no close-up", () => {
  const v = view({ home: home({ problems: [{ id: "history", level: "warn", label: "History" }] }) });
  assert.equal(v.mode, "normal");
  assert.equal(v.needs, 1);
  assert.equal(v.alerts[0].cam, null);
  assert.equal(roomAlerts([{ id: "zzz", level: "strange", label: "New kind" }])[0].level, "warn");
});

test("no live feed: says so, claims nothing, keeps the known problem", () => {
  const v = view({ live: null });
  assert.equal(v.mode, "offline");
  assert.equal(v.head, "Live feed off");
  assert.deepEqual([v.macs[0].link, v.macs[0].model, v.macs[0].slot], ["unknown", "unknown", -1]);
  assert.equal(v.ok.known, false);
  assert.deepEqual([v.sbx.state, v.sbx.rows[0][1], v.mdl.state], ["Last seen: ready", "—", "Last seen: Qwen 4 35B"]);
  assert.equal(view({ live: live({ now: NOW - 500 }) }).mode, "offline");
  assert.equal(view({ live: null, waited: 0 }).head, "Connecting to the Studio…");
  assert.equal(view({ live: null, home: home({ problems: bad("approved") }) }).mode, "problem");
});

test("old figures: yesterday's day isn't today's pay, old busy counts aren't now", () => {
  const v = view({ live: null, home: home({ updated: NOW - 9000, today: { day: "2026-12-22", total: 8, sandbox: 6, inference: 2 } }), market: { ...market, updated: NOW - 5000 } });
  assert.equal(v.money.total, null);
  assert.match(v.money.note, /last figures: 2026-12-22/);
  assert.equal(v.net.model.busy, null);
  assert.ok(!v.hours[23].now);
});

test("missing everything doesn't throw or invent", () => {
  for (const a of [{ home: null, live: null, sandbox: null, market: null }, { home: {}, live: { now: NOW }, sandbox: {}, market: {} }, { home: { now: {}, problems: null, payoff: null }, live: live({ pay: null, machine: null, sandbox: null, status: null }), sandbox: { state: null }, market: { whole: null } }]) {
    const v = roomView({ ...a, nowS: NOW, today: DAY });
    assert.equal(v.net.model, null);
    assert.deepEqual(v.macs[0].slots, []);
    assert.doesNotMatch(JSON.stringify([v.head, v.sub, v.rows, v.sbx, v.mdl, v.money.note, v.ok]), /NaN|undefined|null (job|%)/);
  }
});

test("a live check without the Sandbox falls back to the file", () => {
  const v = view({ live: live({}, { now: { model: ["Qwen 4 35B"], sandbox: { state: null, accepting: null } } }) });
  assert.equal(v.sbx.state, "Ready");
  assert.equal(view({ sandbox: null, live: live({}, { now: { model: [], sandbox: {} } }) }).sbx.state, "Not known yet");
});

test("what a job paid", () => {
  assert.deepEqual([0.000043, 0.00021, 0.0042, 0.0821, 1.5, 0, null].map(jobUsd), ["$0.000043", "$0.00021", "$0.0042", "$0.08", "$1.50", "", ""]);
});

test("slots: names and the limit of three", () => {
  assert.deepEqual(slotNames({ macos: { total: 1 }, linux: { total: 2 } }), ["macOS", "Linux 1", "Linux 2"]);
  assert.equal(slotNames({ macos: { total: 9 }, linux: { total: 9 } }).length, 3);
  assert.deepEqual(slotNames(null), []);
});

test("new pay: nothing played back at first, then only newer jobs", () => {
  const a = newPay([{ t: 10, model: "m", usd: 1 }], null);
  assert.deepEqual(a, { seen: 10, jobs: [] });
  const b = newPay([{ t: 12, model: "sandbox:linux-arm64", usd: 0.5 }, { t: 11, model: "m", usd: 0.1 }, { t: 10, model: "m" }], 10);
  assert.equal(b.seen, 12);
  assert.deepEqual(b.jobs.map((j) => j.kind), ["inf", "sb"]);
});

test("after a Sandbox job the model reloading isn't a problem, until it stays away", () => {
  const at = (s) => view({ live: live({ last_job_at: NOW - s - 200, sandbox: { running: false, ended_at: NOW - s } }, { now: { model: [], sandbox: { state: "ready", accepting: true } } }) });
  const v = at(180);
  assert.deepEqual([v.mode, v.head, v.macs[0].model, v.macs[0].act, v.mdl.bad], ["normal", "Model reloading", "paused", "loading", false]);
  const late = at(700);
  assert.deepEqual([late.head, late.macs[0].model, late.mdl.bad], ["No model jobs", "none", true]);
});

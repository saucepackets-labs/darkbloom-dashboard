import { test } from "node:test";
import assert from "node:assert/strict";
import { sparks, marketTop, ticker } from "./board.js";

const hr = (n, f) => Array.from({ length: n }, (_, i) => f(i));
const NOW = 1796844000;

test("test_sparks_from_live", () => {
  const live = { pay: { totals: { hourly: hr(26, (i) => ({ t: i, total: i / 10, inference: i / 20 })) } } };
  const home = { hourly: hr(24, () => ({ total: 9, inference: 9 })), daily14: hr(14, (i) => ({ day: "d" + i, total: i })) };
  const s = sparks(home, live);
  assert.equal(s.today.length, 24);
  assert.equal(s.model[0], 0.05);
  assert.deepEqual(s.week, hr(13, (i) => i));
});
test("test_sparks_without_live", () => {
  const s = sparks({ hourly: hr(24, (i) => ({ total: i, inference: 1 })) }, null);
  assert.equal(s.today[5], 5);
  assert.deepEqual(s.week, []);
  assert.deepEqual(sparks(null, null), { today: [], week: [], model: [], sandbox: [] });
});

const M = (name, y, status = "balanced", yours = false) => ({ name, yield_h: y, busy_pct: 40, machines: 10, status, yours });
test("test_market_top_by_yield", () => {
  const r = marketTop([M("A", 0.05), M("B", null), M("C", 0.13, "needs_machines"), M("D", 0.08, "crowded"), M("E", 0.06, "brand_new")]);
  assert.deepEqual(r.map((x) => x.name), ["C", "D", "E", "A"]);
  assert.deepEqual(r.map((x) => x.word), ["Needs Macs", "Crowded", "—", "Balanced"]);
});
test("test_market_top_keeps_yours", () => {
  const r = marketTop([M("A", 0.2), M("B", 0.15), M("C", 0.12), M("D", 0.1), M("Mine", 0.05, "needs_machines", true)]);
  assert.deepEqual(r.map((x) => x.name), ["A", "B", "C", "Mine"]);
  assert.equal(r[3].yours, true);
  assert.deepEqual(marketTop([M("A", 0.2), M("Mine", 0.15, "balanced", true)]).map((x) => x.name), ["A", "Mine"]);
});
test("test_market_top_busy_now_from_scores", () => {
  const rows = [{ ...M("Qwen 4", 0.03, "needs_machines", true), model: "qwen4-35b-a3b" }, { ...M("Gemma", 0.06), model: "gemma-4-26b" }, { ...M("Other", 0.01), model: "x" }];
  const load = [{ model: "qwen4-35b-a3b", now: 0.2921 }, { model: "gemma-4-26b-qat-4bit", now: 0.0833 }];
  const r = marketTop(rows, 4, load);
  assert.deepEqual(r.map((x) => [x.name, x.busy_now]), [["Gemma", 8.3], ["Qwen 4", 29.2], ["Other", null]]);
  assert.equal(marketTop(rows, 4)[0].busy_now, null);
});
test("test_market_top_macs_like_yours", () => {
  const rows = [{ ...M("Qwen 4", 0.03, "needs_machines", true), model: "qwen4-35b-a3b" }, { ...M("Gemma", 0.06), model: "gemma-4-26b" }, { ...M("Other", 0.01), model: "x" }];
  const peers = [{ model: "qwen4-35b-a3b", macs: 14, serving: 1 }, { model: "gemma-4-26b-qat-4bit", macs: 55, serving: 8 }, { model: "x", macs: 0, serving: 0 }];
  const r = marketTop(rows, 4, null, peers);
  assert.deepEqual(r.map((x) => [x.name, x.like]), [["Gemma", { busy: 8, macs: 55 }], ["Qwen 4", { busy: 1, macs: 14 }], ["Other", null]]);
  assert.equal(marketTop(rows, 4)[0].like, null);
});
test("test_market_top_without_rows", () => {
  assert.deepEqual(marketTop(null), []);
  assert.deepEqual(marketTop([]), []);
});

const nameOf = (m) => ({ "qwen4-35b-a3b": "Qwen 4 35B" }[m] || m);
test("test_ticker_newest_first", () => {
  const recent = [{ t: NOW - 100, model: "qwen4-35b-a3b", usd: 0.0002 }, { t: NOW - 10, model: "qwen4-35b-a3b", usd: 0.0003 }, { t: NOW - 4000, model: "qwen4-35b-a3b", usd: 0.1 }];
  const r = ticker(recent, null, NOW, 8, nameOf);
  assert.deepEqual(r.map((x) => [x.t, x.label, x.usd]), [[NOW - 10, "Qwen 4 35B", 0.0003], [NOW - 100, "Qwen 4 35B", 0.0002]]);
  assert.equal(ticker(hr(20, (i) => ({ t: NOW - i, model: "x", usd: 0.1 })), null, NOW, 8, nameOf).length, 8);
});
test("test_ticker_empty_and_sandbox", () => {
  assert.deepEqual(ticker([], null, NOW, 8, nameOf), []);
  assert.deepEqual(ticker(null, null, NOW, 8, nameOf), []);
  const r = ticker([{ t: NOW - 50, model: "qwen4-35b-a3b", usd: 0.0002 }], { t: NOW - 7200, model: "sandbox-ci", usd: 0.048 }, NOW, 8, nameOf);
  assert.deepEqual(r.map((x) => x.label), ["Qwen 4 35B", nameOf("sandbox-ci")]);
  assert.deepEqual(ticker([], { t: NOW - 90000, model: "sandbox-ci", usd: 0.05 }, NOW, 8, nameOf), []);
});

// Review fixes (2026-12-09)
import { freshLive } from "./board.js";
test("test_stale_live_is_not_used", () => {
  const L = { now: NOW - 100 };
  assert.equal(freshLive(L, NOW), null);          // 100 s old: the strip already says "Live feed off"
  assert.equal(freshLive({ now: NOW - 30 }, NOW).now, NOW - 30);
  assert.equal(freshLive(null, NOW), null);
});
// Deferred minors (2026-12-09)
test("test_sparks_leave_out_the_part_hour_and_today", () => {
  const live = { pay: { totals: { hourly: hr(26, (i) => ({ t: i, total: i / 10, inference: i / 20 })) } } };
  const s = sparks({ daily14: hr(14, (i) => ({ day: "d" + i, total: i })) }, live);
  assert.equal(s.today.length, 24);
  assert.equal(s.today[23], 2.4);           // the hour in progress (2.5) is left out
  assert.deepEqual(s.week, hr(13, (i) => i)); // today (13) is left out
});
test("test_ticker_marks_older_payouts", () => {
  const r = ticker([{ t: NOW - 50, model: "qwen4-35b-a3b", usd: 0.0002 }], { t: NOW - 7200, model: "sandbox-ci", usd: 0.048 }, NOW, 8, nameOf);
  assert.deepEqual(r.map((x) => !!x.old), [false, true]);
});

// Sandbox on Home (2026-12-23)
import { sandboxJobs, sandboxShare, slotWords } from "./board.js";
const dayOf = (t) => new Date(t * 1000).toISOString().slice(0, 10);
test("test_ticker_does_not_repeat_the_sandbox_payout", () => {
  const sb = { t: NOW - 300, model: "sandbox:macos-arm64-8cpu-16gb", usd: 0.18 };
  assert.equal(ticker([sb, { t: NOW - 5, model: "x", usd: 0.1 }], sb, NOW, 8, nameOf).filter((x) => x.sandbox).length, 1);
  // twenty newer model payouts must not push it off the row
  const r = ticker([...hr(20, (i) => ({ t: NOW - i, model: "x", usd: 0.1 })), sb], sb, NOW, 8, nameOf);
  assert.deepEqual([r.length, r[7].sandbox], [8, true]);
});
test("test_sandbox_jobs_today_and_newer_live_payout", () => {
  const D = Math.floor(NOW / 86400) * 86400, pays = hr(9, (i) => ({ t: D + 9000 - i * 1000, model: "sandbox:linux-arm64-4cpu", usd: 0.02, busy: 60 }));
  const r = sandboxJobs(pays, [{ t: D + 9500, model: "sandbox:macos-arm64", usd: 0.4 }, { t: D + 9600, model: "qwen", usd: 1 }], dayOf(D), dayOf);
  assert.deepEqual([r.today, r.rows.length, r.rows[0].usd, r.rows[0].busy], [true, 5, 0.4, null]);
  const old = sandboxJobs(pays, null, dayOf(D + 86400 * 2), dayOf);
  assert.deepEqual([old.today, old.rows.length], [false, 3]);
  assert.deepEqual(sandboxJobs(null, null, "x", dayOf).rows, []);
});
test("test_sandbox_share", () => {
  const S = (o) => sandboxShare({ jobs_24h: 3600, macs_online: 120, ours_jobs_24h: 30, ...o });
  assert.deepEqual([S().even, S().verdict], [30, "share"]);
  assert.equal(S({ ours_jobs_24h: 15 }).verdict, "under");
  assert.equal(S({ ours_jobs_24h: 0 }).verdict, "low");
  assert.equal(S({ jobs_24h: 100, ours_jobs_24h: 0 }).verdict, "quiet");
  assert.equal(S({ macs_online: 0 }), null);
  assert.equal(sandboxShare(null), null);
});
test("test_slot_words", () => {
  const slots = { linux: { free: 1, total: 1 }, macos: { free: 1, total: 2 } };
  assert.equal(slotWords({ macos: { total: null, free: null } }, null), null);
  assert.equal(slotWords(slots, null), "Busy: macOS 1/2 · Linux 0/1");
  assert.equal(slotWords(slots, { running: false }), "Busy: macOS 0/2 · Linux 0/1");
  assert.equal(slotWords(slots, { running: true, profile: "linux_arm64" }), "Busy: macOS 0/2 · Linux 1/1");
});
test("test_sparks_ignore_a_failed_pay_check", () => {
  const live = { pay: { ok: false, totals: { hourly: hr(25, () => ({ total: 9 })) } } };
  assert.equal(sparks({ hourly: hr(25, () => ({ total: 1, sandbox: 0.5 })) }, live, NOW).today[0], 1);
  assert.equal(sparks({ hourly: hr(25, () => ({ total: 1, sandbox: 0.5 })) }, live, NOW).sandbox[0], 0.5);
});

// Darkbloom's console view on Home's Market table (2026-12-09)
test("test_market_top_uses_7_day_status_and_last_hour", () => {
  const r = marketTop([{ ...M("Qwen 4", 0.03, "needs_machines", true), status_7d: "balanced", no_mac_7d_pct: 2.9,
    last_hour: { t: 1796864400, requests: 8600, away: 26, away_pct: 0.3 } }, M("Old", 0.01, "crowded")]);
  assert.deepEqual([r[0].status, r[0].word, r[0].no_mac_7d, r[0].last_hour.away_pct], ["balanced", "Balanced", 2.9, 0.3]);
  assert.deepEqual([r[1].status, r[1].no_mac_7d, r[1].last_hour], ["crowded", null, null]);
});

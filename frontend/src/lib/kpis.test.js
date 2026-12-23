import { test } from "node:test";
import assert from "node:assert/strict";
import { kpiTiles } from "./kpis.js";

const NOW = 1796843000;
const usd = (v) => (v == null ? "—" : (v < 0 ? "−$" : "$") + Math.abs(v).toFixed(2));
const usdSmart = (v) => (v == null ? "—" : v >= 1 ? usd(v) : "$" + v.toFixed(3));
const mins = (s) => (s < 90 ? Math.round(s) + " s" : Math.round(s / 60) + " min");
const F = { usd, usdSmart, mins };
const home = (over = {}) => ({
  today: { total: 1.0 }, yesterday: { total: 2.5 }, last7: { total: 14 }, last24: { inference: 2.0, total: 2.1 },
  payoff: { pct: 7.9, pace: { per_day_30d: 8.9, days_left_30d: 527, per_day_7d: 2.11, days_left_7d: 2200, week_pct: -18 }, sandbox_era: { per_day: 9 } },
  power: { profit_hour_24h: 0.08, cost_day: 0.36 }, benchmark: { usd_per_hour: 0.085, label: "Best model on an M5 Max 128 GB" }, ...over });
const live = (over = {}) => ({
  pay: { totals: { today: { total: 1.2 }, yesterday: { total: 3.1 }, last7: { total: 14.7831 }, last24: { inference: 2.2432, total: 2.31 }, eod: { usd: 2.06 } } },
  machine: { last_request_at: NOW - 4, warm: ["qwen4-35b-a3b"], running: 3 }, sandbox: { running: false }, ...over });
const by = (ts) => Object.fromEntries(ts.map((t) => [t.key, t]));

test("test_tiles_order_and_copy", () => {
  const h = home({ today: { total: 1, sandbox: 0.6, inference: 0.4, sandbox_jobs: 9 }, yesterday: { total: 2.5, sandbox: 2, sandbox_jobs: 1 }, last_sandbox_t: NOW - 2640 });
  const ts = kpiTiles(h, live(), NOW, F), t = by(ts);
  assert.deepEqual(ts.map((x) => x.key), ["today", "sandbox", "week", "bench", "last", "payoff"]);
  assert.deepEqual([t.today.lbl, t.today.val, t.today.note], ["Today", "$1.20", "vs $3.10 yesterday\nlikely $2.06 by midnight"]);
  const f = by(kpiTiles(h, null, NOW, F));
  assert.equal(f.today.note, "$0.60 Sandbox · $0.40 models\nvs $2.50 yesterday");
  assert.deepEqual([f.sandbox.val, f.sandbox.note], ["$0.60", "9 jobs · last one 44 min ago\nyesterday $2.00 from 1 job"]);
  assert.deepEqual([t.week.lbl, t.week.val, t.week.note], ["Per day, 7 days", "$2.11", "−18% vs the week before\n30-day pace $8.90"]);
  assert.match(t.week.more, /\$0\.36 a day/);
  assert.deepEqual([t.bench.lbl, t.bench.val, t.bench.note], ["Model pay per hour", "$0.093", "24 h · benchmark $0.085/h"]);
  assert.deepEqual([t.last.lbl, t.last.val, t.last.note, t.last.tone], ["Last request", "4 s ago", "3 running", ""]);
  assert.deepEqual([t.payoff.lbl, t.payoff.val, t.payoff.bar, t.payoff.note], ["Studio payoff", "7.9%", 7.9, "18 months to 6 years\nat $8.90 to $2.11 a day"]);
});
test("test_payoff_range_dec_23", () => {
  const P = { price: 4000, earned: 400, pct: 10, sandbox_era: { per_day: 8, days_left: 450 }, pace: { per_day_30d: 5, days_left_30d: 793, per_day_7d: 10, days_left_7d: 387, week_pct: 233 } };
  const t = by(kpiTiles(home({ payoff: P }), null, NOW, F)).payoff;
  assert.match(t.note, /^13 to 26 months\n/);
  assert.equal(t.more.split("\n").length, 4);
  assert.match(t.more, /Since Sandbox started \(\$8\.00\/day\): about 15 months/);
});
test("test_old_pay_totals_are_not_used", () => {
  const L = (o) => live({ pay: { ok: true, polled_at: NOW - 10, totals: { today: { total: 7.25 } }, ...o } });
  const v = (l) => by(kpiTiles(home(), l, NOW, F)).today.val;
  assert.equal(v(L()), "$7.25");
  assert.equal(v(L({ ok: false })), "$1.00");             // the pay check is failing: the file is newer
  assert.equal(v(L({ polled_at: NOW - 3600 })), "$1.00");
});
test("test_yesterdays_file_is_not_today", () => {
  const h = home({ today: { day: "2026-12-22", total: 7.25, sandbox: 6.4, inference: 1.7, sandbox_jobs: 34 } });
  const t = by(kpiTiles(h, null, NOW, F, "2026-12-23"));
  assert.deepEqual([t.today.val, t.sandbox.val], ["—", "—"]);
  assert.equal(by(kpiTiles(h, null, NOW, F, "2026-12-22")).today.val, "$7.25");
});
test("test_machine_error_is_not_none_yet", () => {
  assert.deepEqual(by(kpiTiles(home(), live({ machine: { error: "unavailable" } }), NOW, F)).last, { key: "last", lbl: "Last request", val: "—", note: "Couldn't read Darkbloom", tone: "" });
});

test("test_last_request_warns_when_quiet", () => {
  const quiet = live({ machine: { last_request_at: NOW - 700, warm: ["qwen4-35b-a3b"], running: 0 } });
  assert.equal(by(kpiTiles(home(), quiet, NOW, F)).last.tone, "warn");
  assert.equal(by(kpiTiles(home(), { ...quiet, sandbox: { running: true } }, NOW, F)).last.tone, "");
  assert.equal(by(kpiTiles(home(), live({ machine: { last_request_at: NOW - 700, warm: [], running: 0 } }), NOW, F)).last.tone, "");
  assert.equal(by(kpiTiles(home(), live({ machine: { last_request_at: NOW - 30, warm: ["x"], running: 0 } }), NOW, F)).last.tone, "");
  const none = by(kpiTiles(home(), live({ machine: { last_request_at: 0, warm: ["x"], running: 0 } }), NOW, F)).last;
  assert.deepEqual([none.val, none.tone], ["None yet", ""]);
});

test("test_tiles_without_live", () => {
  const t = by(kpiTiles(home(), null, NOW, F));
  assert.deepEqual([t.last.val, t.last.note, t.last.tone], ["—", "Live feed off", ""]);
  assert.deepEqual([t.today.val, t.today.note], ["$1.00", "vs $2.50 yesterday"]);
  assert.equal(t.week.val, "$2.00");
  assert.equal(t.bench.val, "$0.083");
});

test("test_tiles_week_without_prior", () => {
  const t = by(kpiTiles(home({ payoff: { pct: 1, pace: { per_day_30d: 2, days_left_30d: 2000, week_pct: null } } }), live(), NOW, F));
  assert.equal(t.week.note, "First week");
});

test("test_tiles_without_benchmark", () => {
  assert.equal(by(kpiTiles(home({ benchmark: null }), live(), NOW, F)).bench.note, "24 h");
});

test("test_payoff_ends", () => {
  const note = (d, per = 2.11, pct = 7.9) => by(kpiTiles(home({ payoff: { pct, pace: { per_day_7d: per, days_left_7d: d, week_pct: 0 } } }), live(), NOW, F)).payoff.note;
  assert.equal(note(2200), "6 years\nat $2.11 a day");
  assert.equal(note(null, 0), "No recent pay");
  assert.equal(note(-30), "Paid off");
  assert.equal(note(0), "Paid off");
  assert.equal(note(10, 5), "10 days\nat $5.00 a day");
});
test("test_per_day_in_the_first_week", () => {
  const t = (days) => by(kpiTiles(home({ payoff: { pct: 1, pace: { history_days: days } } }), live({ pay: { totals: { last7: { total: 9 } } } }), NOW, F)).week.val;
  assert.equal(t(3), "$3.00");     // 3 days of history: $9 / 3
  assert.equal(t(40), "$1.29");    // a full week: $9 / 7
  assert.equal(t(undefined), "$1.29");
});
test("with several Macs the payoff is everyone's", () => {
  const lbl = (macs) => by(kpiTiles(home({ payoff: { price: 100, pct: 5, pace: {} }, macs: { macs } }), live(), NOW, F)).payoff.lbl;
  assert.equal(lbl([{ key: "mac-1" }]), "Studio payoff");
  assert.equal(lbl([{ key: "mac-1" }, { key: "mac-2" }]), "All Macs payoff");
});
test("test_no_price_no_payoff_tile", () => {
  const ts = kpiTiles(home({ payoff: { price: null, pct: null, pace: { per_day_7d: 2, days_left_7d: null } } }), live(), NOW, F);
  assert.ok(!ts.some((t) => t.key === "payoff"));
  assert.equal(ts.length, 5);
});

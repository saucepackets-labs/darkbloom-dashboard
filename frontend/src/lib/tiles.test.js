import { test } from "node:test";
import assert from "node:assert/strict";
import { earningsTiles, earningsSparks } from "./tiles.js";

const usd = (v) => (v == null ? "—" : "$" + Number(v).toFixed(2));
const num = (v) => (v == null ? "—" : String(Math.round(v)));
const day = (ts) => "Nov " + new Date(ts * 1000).getUTCDate();
const dayName = (d) => d;   // "2026-12-08" → as given
const F = { usd, usdSmart: usd, num, day, dayName, mins: (s) => s + " s", ago: (t) => t + " ago" };
const by = (ts) => Object.fromEntries(ts.map((t) => [t.key, t]));
const hr = (n, f) => Array.from({ length: n }, (_, i) => f(i));

const E = (o = {}) => ({
  last24: { total: 2.275, sandbox: 0.06, inference: 2.2, sandbox_jobs: 3, inference_jobs: 20032 },
  last7: { total: 14.77, sandbox: 5.4, inference: 9.3, sandbox_jobs: 191, inference_jobs: 127580 },
  totals: { usd: 300.47, jobs: 500000, first_job: 1793655070 },
  balance: { balance_usd: 20.07, withdrawable_usd: 20.07 },
  unpaid: { count_30d: 754, unexplained_30d: 346 },
  daily: [{ day: "2026-12-07", total: 3 }, { day: "2026-12-08", total: 12.5 }, { day: "2026-12-09", total: 1.3 }],
  balance_history: [{ day: "2026-12-08", usd: 18.7 }, { day: "2026-12-09", usd: 20.07 }],
  hourly7d: hr(30, (i) => ({ t: i * 3600, total: i })), ...o });   // hour 29 is the one in progress at NOW
const NOW = 29 * 3600 + 600;
const T = { last24: { total: 2.28, sandbox: 0.06, inference: 2.21 }, last7: { total: 14.78, sandbox_jobs: 191, inference_jobs: 127597 },
  all: { total: 300.48, jobs: 500007, first_job: 1793655070 } };

test("test_earnings_tiles_with_live", () => {
  const t = earningsTiles(E(), T, 20.074, F);
  assert.deepEqual(t.map((x) => x.key), ["last24", "last7", "all", "balance", "unpaid", "best"]);
  const b = by(t);
  assert.deepEqual([b.last24.val, b.last7.val, b.all.val, b.balance.val], ["$2.28", "$14.78", "$300.48", "$20.07"]);
  assert.equal(b.balance.note, "+$1.37 since yesterday");
  assert.equal(b.unpaid.val, "754");
  assert.equal(b.unpaid.note, "346 unexplained · last 30 days");
  assert.deepEqual([b.best.val, b.best.note], ["$12.50", "2026-12-08"]);
});
test("test_earnings_tiles_without_live", () => {
  const b = by(earningsTiles(E(), null, null, F));
  assert.deepEqual([b.last24.val, b.last7.val, b.all.val, b.balance.val], ["$2.27", "$14.77", "$300.47", "$20.07"]);
  for (const x of Object.values(b)) assert.ok(!/Connecting/.test(x.note), x.key);
});
test("test_tiles_short_history", () => {
  const s = earningsSparks(E({ daily: [{ day: "2026-12-09", total: 1 }], balance_history: [], hourly7d: [] }), null);
  assert.deepEqual([s.last24, s.last7, s.balance], [[], [], []]);
  const full = earningsSparks(E(), null, NOW);
  assert.equal(full.last24.length, 24);
  assert.equal(full.last24[23], 28);           // the hour in progress (29) left out
  assert.deepEqual(full.last7, [3, 12.5]);     // today left out
  assert.deepEqual(full.balance, [18.7, 20.07]);
});
test("test_earnings_optional_tiles_left_out", () => {
  const t = earningsTiles(E({ unpaid: null, balance: null }), null, null, F);
  assert.deepEqual(t.map((x) => x.key), ["last24", "last7", "all", "best"]);
});

// Sandbox (2026-12-09)
import { sandboxTiles, sandboxDays } from "./tiles.js";
const SB = (o = {}) => ({ stats: { jobs: 3000, usd: 300, avg_usd: 0.11, avg_min: 4.9, usd_per_busy_hour: 1.3, inference_usd_per_hour: 0.1019, first: 1793912046 },
  daily: hr(10, (i) => ({ day: `2026-11-${String(20 + i).padStart(2, "0")}`, jobs: i, usd: i / 10, busy_min: i * 10 })), ...o });
const HM = { today: { day: "2026-11-29", total: 3, sandbox: 2.9, sandbox_jobs: 11 }, yesterday: { sandbox: 6, sandbox_jobs: 1 }, last7: { sandbox: 70, sandbox_jobs: 565 } };
test("test_sandbox_tiles", () => {
  const t = sandboxTiles(SB(), HM, null, F, 0), b = by(t);
  assert.deepEqual(t.map((x) => x.key), ["today", "week", "perjob", "rate", "earned"]);
  assert.equal(b.today.val, "$2.90");
  assert.equal(b.today.note, "11 jobs · 1.5 h busy\nyesterday $6.00 from 1 job");
  assert.deepEqual([b.week.val, b.week.note], ["$70.00", "565 jobs"]);   // the same 168 hours as Home and Earnings
  assert.equal(b.rate.val, "$1.30/h");
  assert.equal(b.rate.note, "vs $0.10/h for model jobs");
});
test("test_sandbox_tiles_live_totals_win_while_fresh", () => {
  const L = (o) => ({ pay: { ok: true, polled_at: 1000, totals: { ...HM, last7: { sandbox: 80, sandbox_jobs: 600 }, all: { sandbox: 83, total: 100 } }, ...o } });
  assert.equal(by(sandboxTiles(SB(), HM, L(), F, 1010)).week.val, "$80.00");
  assert.match(by(sandboxTiles(SB(), HM, L(), F, 1010)).earned.note, /83% of all pay$/);
  assert.equal(by(sandboxTiles(SB(), HM, L({ ok: false }), F, 1010)).week.val, "$70.00");
  assert.equal(by(sandboxTiles(SB(), HM, L(), F, 99999)).week.val, "$70.00");
});
test("test_optional_tiles_left_out", () => {
  assert.deepEqual(sandboxTiles({}, {}, null, F, 0), []);
  assert.deepEqual(sandboxTiles(null, null, null, F, 0), []);
});
test("test_sandbox_days_for_the_chart", () => {
  const d = sandboxDays(SB().daily);
  assert.equal(d.length, 10);
  assert.deepEqual(d[3], { day: "2026-11-23", sandbox: 0.3, inference: 0, reward: 0, total: 0.3, jobs: 3, busy_min: 30 });
  assert.equal(sandboxDays(hr(40, (i) => ({ day: "d" + i, usd: 1, jobs: 1, busy_min: 1 }))).length, 30);
});

// Control (2026-12-09)
import { controlTiles } from "./tiles.js";
const C = (o = {}) => ({ manager: "bloomgauge", bloomgauge_mode: "pick", quiet: [], enabled: ["Qwen 4 35B"],
  shadow: { same_pct_24h: 46, same_checks_24h: 276, agree_pct_24h: 52 }, ...o });
const SC = { picks: { days: 7, scored: 10, right: 7, right_pct: 70 }, estimates: { in_range_pct: 53, estimates_checked: 174, within_2x_pct: 34 } };
// Who manages, loaded and Quiet mode left the tiles: the cards below show each (2026-12-09).
test("test_control_tiles", () => {
  const t = controlTiles(C(), SC, F);
  assert.deepEqual(t.map((x) => x.key), ["same", "best", "range"]);
  const b = by(t);
  assert.deepEqual([b.same.val, b.best.val, b.range.val], ["46%", "7 of 10", "53%"]);
  assert.equal(b.best.note, "70% of side-by-side hours, 7 days");
  assert.match(b.same.more, /52% counting a pair that includes our pick/);
  assert.doesNotMatch(b.same.more, /BloomGauge/);
});
test("test_control_score_tiles_left_out", () => {
  assert.deepEqual(controlTiles(C({ shadow: null }), null, F), []);
  const none = by(controlTiles(C(), { picks: { days: 7, scored: 0 }, estimates: null }, F));
  assert.deepEqual([none.best.val, none.best.note], ["None yet", "No hour with two models side by side and no Sandbox"]);
  assert.equal(none.range, undefined);
});

// System (2026-12-09)
import { systemTiles } from "./tiles.js";
const SY = (o = {}) => ({ uptime: "15h18m", thermal: null, availability: { window_h: 53, running_pct: 100, earning_pct: 98, sandbox_pct: 13 },
  ups: { status: "OL", charge: 100, runtime: 2725, load: 21 }, power: { source: "studio", watts_avg24: 99, cost_day: 0.36, rate: 0.15 }, ...o });
// Power and UPS left the tiles (the Power card and the Power light show them), and so did uptime
// (This Mac shows it), 2026-12-09.
test("test_system_tiles", () => {
  const t = systemTiles(SY(), { machine: { chip_temp_c: 61.4, thermal: "Nominal" } }, F);
  assert.deepEqual(t.map((x) => x.key), ["online", "earning", "sandbox", "heat"]);
  const b = by(t);
  assert.deepEqual([b.online.val, b.online.note], ["100%", "Darkbloom running, last 53 h"]);
  assert.deepEqual([b.earning.val, b.sandbox.val, b.heat.val], ["98%", "13%", "61 °C"]);
});
test("test_system_tiles_without_live", () => {
  const t = systemTiles(SY({ ups: null }), null, F);
  assert.deepEqual([by(t).heat.val, by(t).heat.note], ["Normal", "from Darkbloom's status"]);
  assert.deepEqual(systemTiles({}, null, F), []);
});

// Review fixes (2026-12-09)
test("test_balance_history_in_hover", () => {
  const e = { balance: { balance_usd: 12 }, balance_history: [{ day: "2026-12-06", usd: 30 }, { day: "2026-12-07", usd: 10 }, { day: "2026-12-08", usd: 12 }] };
  const b = by(earningsTiles(e, null, null, F)).balance;
  assert.match(b.more, /2026-12-07 \$10\.00/);          // dates and amounts, so a withdrawal can be found
  assert.match(b.more, /A drop means a withdrawal/);
});
test("test_sandbox_days_fill_gaps_by_date", () => {
  const daily = [{ day: "2026-12-01", usd: 1, jobs: 1, busy_min: 10 }, { day: "2026-12-05", usd: 2, jobs: 2, busy_min: 20 }];
  const d = sandboxDays(daily, "2026-12-09");
  assert.equal(d.length, 30);
  assert.equal(d[29].day, "2026-12-09");
  assert.deepEqual([d[25].day, d[25].total, d[26].total], ["2026-12-05", 2, 0]);
});
test("test_system_ups_alone_keeps_heat", () => {
  assert.deepEqual(systemTiles({ ups: { status: "OL", charge: 90 } }, null, F).map((x) => x.key), ["heat"]);
});
test("test_sandbox_status_tile_split", async () => {
  const { sandboxStatus } = await import("./tiles.js");
  const run = sandboxStatus({ state: "ready", slots: { macos: { free: 2, total: 2 } } }, { running: true, kind: "ci", since: 100, profile: "macos_arm64" }, 700, F);
  assert.deepEqual([run.val, run.tone], ["Running a job", "info"]);
  assert.equal(run.note, "600 s so far\nBusy: macOS 1/2");
  const idle = sandboxStatus({ state: "ready", slots: { linux: { free: 1, total: 1 } }, version: "1.3.14" }, null, 1000, F, 400);
  assert.deepEqual([idle.val, idle.note, idle.tone, idle.more], ["Ready", "Last job 600 s ago\nBusy: Linux 0/1", "ok", "Sandbox add-on 1.3.14"]);
  // the file still says "running" for up to five minutes after a job; live knows better
  assert.equal(sandboxStatus({ state: "running", jobs_running: 1 }, { running: false }, 0, F).val, "Ready");
  assert.equal(sandboxStatus({ state: "running", jobs_running: 1 }, null, 0, F).val, "Running a job");
  assert.deepEqual([sandboxStatus({ state: "running", accepting: false }, { running: false }, 0, F).val, sandboxStatus({ state: "error" }, { running: false }, 0, F).tone], ["Paused", "warn"]);
});

// Deferred minors (2026-12-09)
test("test_last7_hover_average_day", () => {
  const b = by(earningsTiles({ last7: { total: 14.77, sandbox_jobs: 1, inference_jobs: 2 } }, null, null, F)).last7;
  assert.equal(b.more, "Average day: $2.11");
});
test("test_hourly_spark_24_full_hours", () => {
  const H = 3600, now = 100 * H + 1200;                      // 20 minutes into hour 100
  const e = { hourly7d: hr(168, (i) => ({ t: (i - 67) * H, total: 1 })) };   // last row: hour 100, in progress
  const T = { hourly: hr(24, (i) => ({ t: (77 + i) * H, total: 2 })) };      // hours 77..100, live
  const s = earningsSparks(e, T, now);
  assert.equal(s.last24.length, 24);                         // hours 76..99: 76 from the 5-minute file, the rest live
  assert.deepEqual([s.last24[0], s.last24[23]], [1, 2]);
  assert.equal(earningsSparks(e, null, now).last24.length, 24);
});
test("test_control_agreed_fallback", () => {
  const b = by(controlTiles(C({ shadow: { agree_pct_24h: 60, checks_24h: 200 } }), null, F));
  assert.deepEqual([b.same.lbl, b.same.val, b.same.note], ["Agreed", "60%", "of 200 checks, 24 h"]);
});
test("test_system_heat_note_and_uptime_fallback", () => {
  const h = by(systemTiles(SY(), { machine: { chip_temp_c: 51.7, chip_temp_avg_c: 49.7, ssd_temp_c: 38, thermal: "Nominal" } }, F)).heat;
  assert.equal(h.note, "chip · avg 50 °C · SSD 38 °C · Nominal");
  const t = by(systemTiles({ uptime: "15h18m", ups: null }, null, F));
  assert.deepEqual([t.online.lbl, t.online.val, t.online.note], ["Up", "15h18m", "since Darkbloom started"]);
});

// System's prompt-cache line (2026-12-09)
import { cacheLine } from "./tiles.js";
test("test_cache_line", () => {
  const n = (v) => v.toLocaleString("en-US");
  assert.deepEqual(cacheLine({ hours: 24, jobs: 2027, hit_jobs: 0, pct: 0 }, n),
    { value: "0 of 2,027 jobs", note: "none read cached tokens", tone: "warn", hours: 24 });
  assert.deepEqual(cacheLine({ hours: 24, jobs: 400, hit_jobs: 37, pct: 12.5 }, n),
    { value: "37 of 400 jobs", note: "12.5% of input tokens cached", tone: null, hours: 24 });
  assert.equal(cacheLine(null, n), null);
  assert.equal(cacheLine({ jobs: 0 }, n), null);
});

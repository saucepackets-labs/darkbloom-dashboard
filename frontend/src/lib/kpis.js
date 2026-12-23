// Home's row of six key numbers (2026-12-09; Sandbox in, profit per hour out, 2026-12-23). Pure:
// formatting helpers are passed in. home: home.json (5-minute); live: /api/live or null (its pay
// totals win while they're fresh). note: up to three lines; more: what a tap or hover opens.
import { freshTotals } from "./fresh.js";
import { span, spanRange } from "./payoff.js";
import { payoffWho } from "./macs.js";
import { MAC } from "./mac.js";
const SIGN = (n) => (n > 0 ? "+" : n < 0 ? "−" : "") + Math.abs(n) + "%";
const QUIET_S = 600;   // Last request turns amber after 10 quiet minutes with a model loaded
const lines = (...xs) => xs.filter(Boolean).join("\n");

// day: today as "YYYY-MM-DD" on this device, or nothing. Files from before midnight must not show
// yesterday's pay as today's.
export function kpiTiles(home, live, nowS, { usd, usdSmart, mins }, day) {
  const H = home || {}, T = freshTotals(live, nowS) || {};
  const pick = (k) => T[k] || H[k] || null;
  const total = (x) => (x && Number.isFinite(x.total) ? x.total : null);
  const today = pick("today"), yday = pick("yesterday"), last7 = pick("last7"), last24 = pick("last24");
  const P = H.payoff || {}, pace = P.pace || {}, power = H.power || {}, bench = H.benchmark;
  const old = !!(day && today && today.day && today.day !== day);

  const eod = T.eod && Number.isFinite(T.eod.usd) ? `likely ${usd(T.eod.usd)} by midnight` : null;
  const split = today && Number.isFinite(today.sandbox) && Number.isFinite(today.inference) ? `${usd(today.sandbox)} Sandbox · ${usd(today.inference)} models` : null;
  const todayTile = old ? { val: "—", note: `No pay data yet for today\nlast figures: ${today.day}` }
    : { val: usd(total(today)), note: lines(split, total(yday) != null ? `vs ${usd(total(yday))} yesterday` : null, eod) };

  // Sandbox today: most of the pay, so it gets its own tile
  const S = live && live.sandbox, lastSb = live && live.pay && live.pay.last_sandbox;
  const lastT = Math.max(lastSb && Number.isFinite(lastSb.t) ? lastSb.t : 0, Number.isFinite(H.last_sandbox_t) ? H.last_sandbox_t : 0);
  const jobs = (n) => `${n || 0} job${n === 1 ? "" : "s"}`;
  const lastLine = S && S.running && !S.starting ? "one running now" : lastT ? `last one ${mins(Math.max(0, nowS - lastT))} ago` : null;
  const sb = old || !today || !Number.isFinite(today.sandbox) ? { val: "—", note: "No Sandbox pay data yet" }
    : { val: usd(today.sandbox), note: lines([jobs(today.sandbox_jobs), lastLine].filter(Boolean).join(" · "), yday && Number.isFinite(yday.sandbox) ? `yesterday ${usd(yday.sandbox)} from ${jobs(yday.sandbox_jobs)}` : null) };

  // An account under a week old divides by the days it has (2026-12-09)
  const hist = Number.isFinite(pace.history_days) ? Math.min(7, Math.max(1, pace.history_days)) : 7;
  const per7 = total(last7) != null ? total(last7) / hist : null;
  const modelH = last24 && Number.isFinite(last24.inference) ? last24.inference / 24 : null;

  // Last request: from the live machine status only
  const M = live && live.machine;
  let last;
  if (!M) last = { val: "—", note: "Live feed off", tone: "" };
  else if (M.error) last = { val: "—", note: "Couldn't read Darkbloom", tone: "" };
  else if (!M.last_request_at) last = { val: "None yet", note: `${M.running || 0} running`, tone: "" };
  else {
    const age = Math.max(0, nowS - M.last_request_at);
    const quiet = age > QUIET_S && (M.warm || []).length > 0 && !(live.sandbox && live.sandbox.running);
    last = { val: `${mins(age)} ago`, note: `${M.running || 0} running`, tone: quiet ? "warn" : "" };
  }

  // A range from the 7-day and the 30-day pace (2026-12-23): one good week alone halved it.
  const d7 = pace.days_left_7d, d30 = pace.days_left_30d;
  const range = spanRange(d7, d30);
  const paces = [d7 > 0 ? pace.per_day_7d : null, d30 > 0 ? pace.per_day_30d : null].filter(Number.isFinite).sort((a, b) => b - a).map((v) => usd(v));
  const perDay = paces.length ? `at ${[...new Set(paces)].join(" to ")} a day` : null;
  const payNote = (d7 != null && d7 <= 0) || P.pct >= 100 ? "Paid off" : !range ? "No recent pay"
    : lines(range, perDay);
  const at = (label, d, per) => (Number.isFinite(d) && d > 0 && Number.isFinite(per) ? `${label} (${usd(per)}/day): about ${span(d)}` : null);
  const era = P.sandbox_era || {};
  const payMore = lines(Number.isFinite(P.earned) && Number.isFinite(P.price) ? `${usd(P.earned)} of ${usd(P.price, 0)} earned` : null,
    at("This week's pace", d7, pace.per_day_7d), at("30-day pace", d30, pace.per_day_30d), at("Since Sandbox started", era.days_left, era.per_day)) || undefined;

  return [
    { key: "today", lbl: "Today", ...todayTile, tone: "" },
    { key: "sandbox", lbl: "Sandbox today", ...sb, tone: "" },
    { key: "week", lbl: "Per day, 7 days", val: usd(per7), note: lines(pace.week_pct == null ? "First week" : `${SIGN(pace.week_pct)} vs the week before`, pace.week_pct != null && Number.isFinite(pace.per_day_30d) ? `30-day pace ${usd(pace.per_day_30d)}` : null), tone: "",
      more: Number.isFinite(power.cost_day) ? `Before power, which costs ${usd(power.cost_day)} a day` : undefined },
    { key: "bench", lbl: "Model pay per hour", val: usdSmart(modelH),
      note: bench ? `24 h · benchmark ${usdSmart(bench.usd_per_hour)}/h` : "24 h", tone: "", more: bench && bench.label ? `Benchmark: ${bench.label}` : undefined },
    { key: "last", lbl: "Last request", ...last },
    // only with a price in goals.json (2026-12-23)
    ...(Number.isFinite(P.pct) ? [{ key: "payoff", lbl: `${payoffWho(H, MAC.name, T)} payoff`, val: P.pct + "%", bar: P.pct, note: payNote, tone: "", more: payMore }] : []),
  ];
}

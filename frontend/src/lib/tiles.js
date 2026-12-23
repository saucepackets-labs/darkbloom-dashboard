// Each page's row of number tiles (2026-12-09, plans/2026-12-09-pages-as-boards.md). Pure:
// formatters are passed in as fmt = {usd, usdSmart, num, day (unix s → short date), dayName
// ("YYYY-MM-DD" → label), mins, ago}. A tile whose source is missing is left out, not shown as dashes.
// Tile shape as Home's: {key, lbl, val, note, tone, more} (more: what a tap or hover opens).
import { here } from "./mac.js";
import { freshTotals } from "./fresh.js";
import { slotWords } from "./board.js";
const fin = (v) => typeof v === "number" && Number.isFinite(v);
const vals = (rows, k) => (Array.isArray(rows) ? rows.map((r) => (r && fin(r[k]) ? r[k] : 0)) : []);

// Earnings. e: earnings.json; T: live pay totals or null; bal: live balance (USD) or null.
export function earningsTiles(e, T, bal, f) {
  const E = e || {}, l24 = (T && T.last24) || E.last24, l7 = (T && T.last7) || E.last7;
  const all = T && T.all ? { usd: T.all.total, jobs: T.all.jobs, first: T.all.first_job } : E.totals ? { usd: E.totals.usd, jobs: E.totals.jobs, first: E.totals.first_job } : null;
  const out = [];
  if (l24) out.push({ key: "last24", lbl: "Last 24 hours", val: f.usd(l24.total), note: `${f.usd(l24.sandbox)} Sandbox · ${f.usd(l24.inference)} models` });
  if (l7) out.push({ key: "last7", lbl: "Last 7 days", val: f.usd(l7.total), note: `${f.num(l7.sandbox_jobs)} Sandbox jobs · ${f.num(l7.inference_jobs)} model jobs`,
    more: fin(l7.total) ? `Average day: ${f.usd(l7.total / 7)}` : undefined });
  if (all) out.push({ key: "all", lbl: "All time", val: f.usd(all.usd), note: all.first ? `${f.num(all.jobs)} jobs since ${f.day(all.first)}` : "no jobs yet" });
  const b = fin(bal) ? bal : E.balance && fin(E.balance.balance_usd) ? E.balance.balance_usd : null;
  // the change since yesterday's balance; a drop means a withdrawal
  const bh = Array.isArray(E.balance_history) ? E.balance_history : [];
  const prev = bh.length >= 2 && fin(bh[bh.length - 2].usd) ? bh[bh.length - 2].usd : null;
  // the last 7 days' balances in the hover, so a withdrawal's day and size can be found (review, 2026-12-09)
  const hist = bh.slice(-7).filter((x) => x && fin(x.usd)).map((x) => `${x.day} ${f.usd(x.usd)}`).join(" · ");
  if (b != null) out.push({ key: "balance", lbl: "Balance", val: f.usd(b), more: `A drop means a withdrawal${hist ? ". By day: " + hist : ""}`,
    note: prev == null ? "Change shows from the second day" : `${b - prev >= 0 ? "+" : "−"}${f.usd(Math.abs(b - prev))} since yesterday` });
  if (E.unpaid && fin(E.unpaid.count_30d)) out.push({ key: "unpaid", lbl: "Unpaid jobs", val: f.num(E.unpaid.count_30d), note: `${f.num(E.unpaid.unexplained_30d)} unexplained · last 30 days`,
    more: here("Jobs the Studio ran that Darkbloom didn't pay. Most land right after a restart or model switch.") });
  const best = (E.daily || []).reduce((m, d) => (d && fin(d.total) && (!m || d.total > m.total) ? d : m), null);
  if (best) out.push({ key: "best", lbl: "Best day", val: f.usd(best.total), note: f.dayName(best.day) });
  return out.map((t) => ({ tone: "", ...t }));
}

// Earnings sparklines, the hour and the day in progress left out (as on Home).
// now (unix s): hours from it on are in progress. The live feed's 24 hours include the current one,
// so the 5-minute file fills in the 24th full hour (review, 2026-12-09).
export function earningsSparks(e, T, now = Date.now() / 1000) {
  const E = e || {}, cut = Math.floor(now / 3600) * 3600, byT = new Map();
  for (const r of [...(Array.isArray(E.hourly7d) ? E.hourly7d : []), ...(T && Array.isArray(T.hourly) ? T.hourly : [])]) if (r && fin(r.t) && r.t < cut) byT.set(r.t, r);
  const hourly = [...byT.values()].sort((a, b) => a.t - b.t).slice(-24);
  return { last24: vals(hourly, "total"), last7: vals((E.daily || []).slice(-14, -1), "total"), balance: vals(E.balance_history, "usd") };
}

// Sandbox. sb: sandbox.json; home: home.json; L: the live feed or null. The week is the last 168
// hours, the same window as "7 days" on Home and Earnings (it was 7 calendar days, so the pages
// showed $73 and $54 for the same words; 2026-12-23). Time on Sandbox is on System only.
export function sandboxTiles(sb, home, L, f, nowS) {
  const S = sb || {}, H = home || {}, x = S.stats, T = freshTotals(L, nowS) || {}, out = [];
  const jobs = (n) => `${f.num(n || 0)} job${n === 1 ? "" : "s"}`;
  const td = T.today || H.today, yd = T.yesterday || H.yesterday, l7 = T.last7 || H.last7;
  if (td && fin(td.sandbox)) {
    const row = (S.daily || []).find((d) => d && d.day === td.day);
    out.push({ key: "today", lbl: "Today", val: f.usd(td.sandbox), note: [`${jobs(td.sandbox_jobs)}${row && row.busy_min ? ` · ${(row.busy_min / 60).toFixed(1)} h busy` : ""}`,
      yd && fin(yd.sandbox) ? `yesterday ${f.usd(yd.sandbox)} from ${jobs(yd.sandbox_jobs)}` : null].filter(Boolean).join("\n") });
  }
  if (l7 && fin(l7.sandbox)) out.push({ key: "week", lbl: "Last 7 days", val: f.usd(l7.sandbox), note: jobs(l7.sandbox_jobs) });
  if (x && fin(x.avg_usd)) out.push({ key: "perjob", lbl: "Per job", val: f.usd(x.avg_usd), note: `about ${x.avg_min ?? "—"} min each` });
  if (x && fin(x.usd_per_busy_hour)) out.push({ key: "rate", lbl: "Pay per hour of work", val: `${f.usd(x.usd_per_busy_hour)}/h`,
    note: fin(x.inference_usd_per_hour) ? `vs ${f.usdSmart(x.inference_usd_per_hour)}/h for model jobs` : "",
    more: "Compare it with model pay: a Sandbox job pauses model jobs while it runs." });
  const all = T.all && fin(T.all.sandbox) && T.all.total > 0 ? Math.round((T.all.sandbox / T.all.total) * 100) : null;
  if (x && fin(x.usd)) out.push({ key: "earned", lbl: "All time", val: f.usd(x.usd), note: `${jobs(x.jobs)} since ${f.day(x.first)}${all != null ? `\n${all}% of all pay` : ""}` });
  return out.map((t) => ({ tone: "", ...t }));
}

// The Sandbox per-day chart's rows: the last 30 days, in StackChart's shape (Sandbox pay only).
// With today ("YYYY-MM-DD"), the 30 calendar days ending today, a day without jobs as zero.
const addDays = (ymd, n) => { const [y, m, d] = ymd.split("-").map(Number); const c = new Date(Date.UTC(y, m - 1, d + n)); return c.toISOString().slice(0, 10); };
const dayRow = (day, d) => ({ day, sandbox: d && fin(d.usd) ? d.usd : 0, inference: 0, reward: 0, total: d && fin(d.usd) ? d.usd : 0, jobs: (d && d.jobs) || 0, busy_min: (d && d.busy_min) || 0 });
export function sandboxDays(daily, today) {
  const rows = Array.isArray(daily) ? daily.filter(Boolean) : [];
  if (!today) return rows.slice(-30).map((d) => dayRow(d.day, d));
  const by = Object.fromEntries(rows.map((d) => [d.day, d]));
  return Array.from({ length: 30 }, (_, i) => { const day = addDays(today, i - 29); return dayRow(day, by[day]); });
}

// The Sandbox Status tile: whether it is working, in plain words, with the age of the last job.
// st: sandbox.json state; S: live sandbox or null; lastT: when the last job was paid.
// While live says no job runs, the file's own word is ignored: it said "running" for up to five
// minutes after every job (audit, 2026-12-23).
export function sandboxStatus(st, S, now, f, lastT) {
  const T = st || {};
  const calm = { ready: "Ready", running: "Ready", busy: "Ready" };
  const word = (w) => (w ? String(w).replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()) : "Unknown");
  const running = (T.jobs_running || 0) > 0 || T.state === "running";
  const idle = T.accepting === false ? "Paused" : T.state === "ready" ? "Ready" : S && calm[T.state] ? calm[T.state] : word(T.state);
  let val, lead = null;
  if (S) {
    if (S.running && S.starting) {
      val = S.phase === "between" ? "Between jobs" : "Starting a job";
      lead = S.phase === "between" ? `Mac still held · ${f.mins(now - S.since)} so far` : S.phase === "draining" ? `Finishing model answers · ${f.mins(now - S.since)} so far` : null;
    } else if (S.running) { val = S.kind === "agent" ? "Agent session" : "Running a job"; lead = `${f.mins(now - S.since)} so far`; }
    else val = idle;
  } else val = running ? "Running a job" : T.agent_session ? "Agent session" : T.active ? "Sandbox busy" : idle;
  const busy = ["Running a job", "Agent session", "Starting a job", "Between jobs", "Sandbox busy"].includes(val);
  if (!busy && lastT) lead = `Last job ${f.mins(Math.max(0, now - lastT))} ago`;
  const note = [lead, slotWords(T.slots, S)].filter(Boolean).join("\n");
  return { key: "status", lbl: "Status", val, note, tone: val === "Ready" ? "ok" : busy ? "info" : "warn", more: T.version ? `Sandbox add-on ${T.version}` : undefined };
}

// Control. c: control.json; sc: /api/scores or null (picks, estimates). How good our pick is. Who manages, what's loaded and Quiet mode are the cards just
// below, so they're not repeated here (2026-12-09).
export function controlTiles(c, sc, f) {
  const sh = (c || {}).shadow, out = [];
  // older shadow data has only "agreed" (a pair that includes our pick counts)
  if (sh && !fin(sh.same_pct_24h) && fin(sh.agree_pct_24h)) out.push({ key: "same", lbl: "Agreed", val: `${sh.agree_pct_24h}%`, note: `of ${f.num(sh.checks_24h)} checks, 24 h` });
  if (sh && fin(sh.same_pct_24h)) out.push({ key: "same", lbl: "Ran our pick", val: `${sh.same_pct_24h}%`, note: `of ${f.num(sh.same_checks_24h)} checks, 24 h`,
    more: `How often ${here("the Studio")} ran the model our pick chose${fin(sh.agree_pct_24h) ? ` · ${sh.agree_pct_24h}% counting a pair that includes our pick` : ""}` });
  const p = sc && sc.picks, e = sc && sc.estimates;
  if (p) out.push(p.scored ? { key: "best", lbl: "Picked the best-paying", val: `${p.right} of ${p.scored}`, note: `${p.right_pct}% of side-by-side hours, ${p.days} days` }
    : { key: "best", lbl: "Picked the best-paying", val: "None yet", note: "No hour with two models side by side and no Sandbox" });
  if (e && fin(e.in_range_pct)) out.push({ key: "range", lbl: "Pay in the estimate's range", val: `${e.in_range_pct}%`, note: `of ${f.num(e.estimates_checked)} hours · within 2× in ${e.within_2x_pct}%` });
  return out.map((t) => ({ tone: "", ...t }));
}

// System. s: system.json; L: the live feed or null (chip heat).
const UPS = { OL: "On wall power", OB: "On battery", LB: "Battery low" };
export function systemTiles(s, L, f) {
  const S = s || {}, A = S.availability, U = S.ups, out = [];
  if (A && fin(A.running_pct)) {
    out.push({ key: "online", lbl: "Online", val: `${A.running_pct}%`, note: `Darkbloom running, last ${A.window_h} h` });
    out.push({ key: "earning", lbl: "Earning", val: `${A.earning_pct}%`, note: "serving a model or running Sandbox" });
    out.push({ key: "sandbox", lbl: "On Sandbox", val: `${A.sandbox_pct}%`, note: "of the time, model jobs paused" });
  } else if (S.uptime) out.push({ key: "online", lbl: "Up", val: S.uptime, note: "since Darkbloom started" });   // uptime without availability
  const M = L && L.machine;
  // an empty file gives no row; one figure of any kind keeps Heat (review, 2026-12-09)
  if (!out.length && !U && !(M && fin(M.chip_temp_c)) && !S.thermal) return [];
  out.push(M && fin(M.chip_temp_c)
    ? { key: "heat", lbl: "Heat", val: `${Math.round(M.chip_temp_c)} °C`, note: ["chip", fin(M.chip_temp_avg_c) ? `avg ${Math.round(M.chip_temp_avg_c)} °C` : null, fin(M.ssd_temp_c) ? `SSD ${Math.round(M.ssd_temp_c)} °C` : null, M.thermal || "Nominal"].filter(Boolean).join(" · "),
      more: "Hottest chip sensor; avg is all chip sensors; the last part is macOS's thermal state" }
    : { key: "heat", lbl: "Heat", val: S.thermal || "Normal", note: "from Darkbloom's status" });
  return out.map((t) => ({ tone: "", ...t }));
}

// System's prompt-cache line (2026-12-09): how many served jobs read cached prompt tokens over the
// last day (system.json prompt_cache, from pages.cache_hits). None at all is worth a warning tone.
export function cacheLine(pc, num) {
  if (!pc || !pc.jobs) return null;
  const value = `${num(pc.hit_jobs || 0)} of ${num(pc.jobs)} jobs`;
  return pc.hit_jobs ? { value, note: `${pc.pct}% of input tokens cached`, tone: null, hours: pc.hours }
    : { value, note: "none read cached tokens", tone: "warn", hours: pc.hours };
}

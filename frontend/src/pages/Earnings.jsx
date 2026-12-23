import { useEffect, useMemo, useState } from "react";
import { Select } from "@base-ui/react/select";
import { toast } from "sonner";
import { usd, usdSmart, num, pct, ago, dshort, dayLabel, hourName, ymdLocal, SRC, srvNow, plural, mins, modelName, modelColor, sandboxType, perM, perHour } from "../lib/format.js";
import { Seg, PageHeader, Badge, Legend, SplitBar } from "../components/ui.jsx";
import { IconDownload, IconChevronDown, IconCheck } from "../components/icons.jsx";
import { StackChart } from "../components/Charts.jsx";
import WeekHeat from "../components/WeekHeat.jsx";
import { ModelTrend } from "./Home.jsx";
import { KpiRow } from "../components/Board.jsx";
import { earningsTiles, earningsSparks } from "../lib/tiles.js";
import { dayRows, sourceRows } from "../lib/days.js";
import { MAC } from "../lib/mac.js";
import { payoffRows, paceNote, span, withGoals } from "../lib/payoff.js";
import { payoffWho, pickMacs } from "../lib/macs.js";
import { SettingsButton, useSettings } from "../components/SettingsForm.jsx";
import { groupChanges, chartMarks, inDayRows } from "../lib/events.js";
import { freshTotals } from "../lib/fresh.js";
import { useFile, useNarrow } from "../lib/data.js";

const seg = { lb: "24h", day: null, range: "30", filt: "all" }; // remembered across tab switches, like v2

async function unpaidCsv() {
  try {
    const rows = await fetch("/unpaid.json?_=" + Date.now(), { cache: "no-store" }).then((r) => { if (!r.ok) throw new Error(); return r.json(); });
    const q = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
    const lines = [["job_id", "model", "completed_local", "completed_unix", "input_tokens", "output_tokens", "why"].join(",")]
      .concat(rows.map((u) => [u[6], u[1], new Date(u[0] * 1000).toLocaleString(), u[0], u[2], u[3], u[4] || (u[5] ? "paid late" : "no known reason")].map(q).join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n") + "\n"], { type: "text/csv" }));
    a.download = `darkbloom-unpaid-${new Date().toISOString().slice(0, 10)}.csv`; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    toast.success(`Downloaded ${num(rows.length)} unpaid jobs`);
  } catch (e) { toast.error("Couldn't load the unpaid-jobs list."); }
}

const payName = (m) => (/^sandbox/.test(m) ? `Sandbox · ${sandboxType(m)}` : modelName(m));

function Payouts({ L }) {
  const P = L && L.pay && L.pay.ok ? L.pay : null;
  const [all, setAll] = useState(false);   // newest 10 unless asked (2026-12-09)
  if (!P || !(P.recent || []).length) return null;
  const rows = all ? P.recent : P.recent.slice(0, 10);
  return (
    <div className="card mb">
      <h2><span>Recent payouts</span><span className="aside">Newest first</span></h2>
      <div className="scroll table-scroll"><table><tbody>
        <tr><th>Time</th><th>Source</th><th className="n hide-sm">Tokens</th><th className="n">Earned</th></tr>
        {rows.map((r, i) => (
          <tr key={r.t + "-" + i}>
            <td className="nw">{new Date(r.t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" })}</td>
            <td><span className="sw" style={{ background: `var(${r.model.startsWith("sandbox") ? "--sb" : r.model === "base_reward" ? "--rw" : modelColor(r.model)})` }} />{payName(r.model)}</td>
            <td className="n hide-sm">{r.tokens_in || r.tokens_out ? <>{num(r.tokens_in + r.tokens_out)} <span className="faint small">({num(r.tokens_out)} out)</span></> : "—"}</td>
            <td className="n nw">+{r.usd >= 0.01 ? usd(r.usd) : "$" + r.usd.toFixed(6)}</td>
          </tr>
        ))}
      </tbody></table></div>
      {P.recent.length > 10 ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${P.recent.length}`}</button> : null}
    </div>
  );
}

// "Your earning days" (2026-11-17, after BloomGauge's): a calendar of daily pay over 7, 30 or 90
// days or all history, for all earnings, model jobs only, Sandbox only or one model. Days are
// colored by how they rank against your own complete days (steady, good, great, outstanding),
// and the picked day is explained below: pay by hour, and pay and jobs by source and model.
// History comes from the job database (/api/days); today is the live total, every 15 s.
const WEEKDAYS = ["S", "M", "T", "W", "T", "F", "S"];
// dollars and cents ($9.50, $26.00, $0.69); a model's small days get a third decimal ($0.003)
const cellUsd = (v) => !v ? "$0" : v >= 0.995 ? usd(v) : v >= 0.01 ? usd(v) : "$" + v.toFixed(3);
const RANGES = [["7", "7 days"], ["30", "30 days"], ["90", "90 days"], ["all", "All"]];
const TIERS = [["steady", 0.25, 22], ["good", 0.5, 40], ["great", 0.75, 60], ["best", 0.9, 85]];
const TIER_NAME = { low: "Under", steady: "steady", good: "good", great: "great", best: "outstanding" };
const isModel = (k) => k !== "sandbox" && k !== "base_reward" && k !== "__models";
const pick = (by, f) => {
  if (!by) return [0, 0];
  if (f === "all") return Object.values(by).reduce((s, v) => [s[0] + v[0], s[1] + v[1]], [0, 0]);
  if (f === "models") return Object.entries(by).filter(([k]) => isModel(k) || k === "__models").reduce((s, [, v]) => [s[0] + v[0], s[1] + v[1]], [0, 0]);
  return by[f] || [0, 0];
};
const srcName = (k) => k === "sandbox" ? "Sandbox" : k === "base_reward" ? "Base reward" : k === "__models" ? "Model jobs" : modelName(k);
const srcColor = (k) => k === "sandbox" ? "--sb" : k === "base_reward" ? "--rw" : k === "__models" ? "--inf" : modelColor(k);
const addDays = (ymd, n) => { const [y, m, d] = ymd.split("-").map(Number); const c = new Date(y, m - 1, d, 12); c.setDate(c.getDate() + n); return ymdLocal(c); };

function useDays() {
  const [days, setDays] = useState(null);
  useEffect(() => {
    let alive = true;
    const get = async () => {
      try { const r = await fetch("/api/days", { cache: "no-store" }); if (r.ok && (r.headers.get("content-type") || "").includes("json")) { const j = await r.json(); if (alive) setDays(j); } } catch (e) { /* plain address: the 5-minute days below */ }
    };
    get(); const id = setInterval(get, 300000);
    return () => { alive = false; clearInterval(id); };
  }, []);
  return days;
}

// {day: {key: [usd, jobs]}} for the per-day chart and the calendar.
function useByDay(e, T, today) {
  const api = useDays();
  // {day: {key: [usd, jobs]}}: the database's days, or the 5-minute ones (by source only) until
  // it answers; today from the live totals either way.
  const byDay = useMemo(() => {
    const o = {};
    if (api) for (const d of api.days) o[d.day] = d.by;
    else for (const d of e.daily) o[d.day] = { sandbox: [d.sandbox || 0, 0], __models: [d.inference || 0, 0], base_reward: [d.reward || 0, 0] };
    if (T && T.today && T.today.day === today) {
      const t = { ...(o[today] || {}) };
      delete t.__models;
      if (T.today.sandbox || T.today.sandbox_jobs) t.sandbox = [T.today.sandbox, T.today.sandbox_jobs];
      if (T.today.reward) t.base_reward = [T.today.reward, (t.base_reward || [0, 0])[1]];
      for (const m of T.models || []) if (m.today.jobs) t[m.model] = [m.today.usd, m.today.jobs];
      if (!api && T.today.inference && !(T.models || []).length) t.__models = [T.today.inference, T.today.inference_jobs];
      o[today] = t;
    }
    return o;
  }, [api, e.daily, T, today]);
  return { api, byDay };
}

function EarningDays({ e, today, api, byDay }) {
  const first = useMemo(() => Object.keys(byDay).sort()[0] || today, [byDay, today]);

  const [range, setRangeS] = useState(seg.range || "30");
  const [filt, setFiltS] = useState(seg.filt || "all");
  const setRange = (v) => { seg.range = v; setRangeS(v); };
  const setFilt = (v) => { seg.filt = v; setFiltS(v); };
  const models = useMemo(() => {
    const tot = {};
    for (const by of Object.values(byDay)) for (const [k, v] of Object.entries(by)) if (isModel(k)) tot[k] = (tot[k] || 0) + v[0];
    return Object.keys(tot).sort((a, b) => tot[b] - tot[a]);
  }, [byDay]);
  // The filter's choices: everything, model jobs, Sandbox, then each model you've been paid for
  // (base-ui Select, from the pick-ui-library list; 2026-11-17).
  const filters = useMemo(() => [{ value: "all", label: "All earnings" }, { value: "models", label: "Model jobs only", sw: "--inf" }, { value: "sandbox", label: "Sandbox only", sw: "--sb" },
    ...(api ? models.map((m) => ({ value: m, label: modelName(m), sw: modelColor(m) })) : [])], [api, models]);
  const f = filt === "all" || filt === "models" || filt === "sandbox" || models.includes(filt) ? filt : "all";
  const fColor = f === "all" || f === "sandbox" ? "--sb" : f === "models" ? "--inf" : modelColor(f);
  const fName = f === "all" ? "All earnings" : f === "models" ? "Model jobs" : f === "sandbox" ? "Sandbox" : modelName(f);

  const [sel, setSel] = useState(seg.day && byDay[seg.day] ? seg.day : today);
  const choose = (k) => { seg.day = k; setSel(k); };

  const view = useMemo(() => {
    const start = range === "all" ? first : [addDays(today, -(Number(range) - 1)), first].sort()[1];
    // the ranking uses every complete day you have (not the first, part day, nor today)
    const complete = Object.keys(byDay).filter((d) => d !== today && d !== first).sort();
    const vals = complete.map((d) => pick(byDay[d], f)[0]).filter((v) => v > 0).sort((x, y) => x - y);
    const q = (p) => vals.length ? vals[Math.min(vals.length - 1, Math.floor(p * vals.length))] : null;
    const cuts = vals.length >= 4 ? TIERS.map(([k, p, mix]) => [k, q(p), mix]) : null;
    const tierOf = (v) => { if (!cuts || !(v > 0)) return null; let t = ["low", 0, 6]; for (const c of cuts) if (v >= c[1]) t = c; return t; };
    const inRange = [];
    for (let d = start; d <= today; d = addDays(d, 1)) inRange.push(d);
    const cdays = inRange.filter((d) => d !== today && d !== first);
    const total = inRange.reduce((s, d) => s + pick(byDay[d], f)[0], 0);
    const jobs = inRange.reduce((s, d) => s + pick(byDay[d], f)[1], 0);
    const ctotal = cdays.reduce((s, d) => s + pick(byDay[d], f)[0], 0);
    const [y, m, dd] = start.split("-").map(Number);
    const c = new Date(y, m - 1, dd, 12); c.setDate(c.getDate() - c.getDay());
    const weeks = [];
    for (; ymdLocal(c) <= today || c.getDay() !== 0; c.setDate(c.getDate() + 1)) {
      if (c.getDay() === 0) weeks.push([]);
      const k = ymdLocal(c);
      weeks[weeks.length - 1].push({ k, n: c.getDate(), mon: c.getDate() === 1 || k === start ? c.toLocaleDateString([], { month: "short" }) : null, off: k > today || k < start });
    }
    const max = Math.max(0, ...inRange.map((d) => pick(byDay[d], f)[0]));
    return { start, weeks, total, jobs, nDays: cdays.length, avg: cdays.length ? ctotal / cdays.length : null, cuts, tierOf, max };
  }, [byDay, f, range, first, today]);

  const D = byDay[sel];
  const det = (e.day_detail || {})[sel];
  const hours = useMemo(() => det ? det.hours.map((h, i) => ({ hour: i, inference: h[0], sandbox: h[1], reward: h[2] })) : [], [det]);
  const sources = useMemo(() => Object.entries(D || {}).filter(([, v]) => v[0] > 0 || v[1] > 0)
    .map(([k, v]) => ({ k, name: srcName(k), color: srcColor(k), usd: v[0], jobs: v[1] })).sort((a, b) => b.usd - a.usd), [D]);
  const best = hours.length ? hours.reduce((a, b) => (b.inference + b.sandbox + b.reward > a.inference + a.sandbox + a.reward ? b : a)) : null;
  const selVal = pick(D, f)[0], selAll = pick(D, "all")[0];
  const diff = D && view.avg != null && sel !== today && sel !== first ? selVal - view.avg : null;
  const tierLabel = (t) => t === "low" ? `Under ${cellUsd(view.cuts[0][1])}` : `${cellUsd(view.cuts.find((c) => c[0] === t)[1])}+ ${TIER_NAME[t]}`;

  return (
    <div className="card mb">
      <h2><span>Your earning days</span><span className="cal-ctl">
        <Seg value={range} options={RANGES} onChange={setRange} label="Days shown" />
        <Select.Root items={filters} value={f} onValueChange={(v) => v && setFilt(v)}>
          <Select.Trigger className="b sm sel" aria-label="Which earnings">
            <Select.Value />
            <Select.Icon><IconChevronDown /></Select.Icon>
          </Select.Trigger>
          <Select.Portal>
            <Select.Positioner className="sel-pos" sideOffset={6} alignItemWithTrigger={false} align="end" collisionPadding={12}>
              <Select.Popup className="sel-pop">
                <Select.List>
                  {filters.map((o) => (
                    <Select.Item key={o.value} value={o.value} className="sel-item">
                      <Select.ItemIndicator><IconCheck /></Select.ItemIndicator>
                      <Select.ItemText className="sel-text">{o.sw ? <span className="sw" style={{ background: `var(${o.sw})` }} /> : null}{o.label}</Select.ItemText>
                    </Select.Item>
                  ))}
                </Select.List>
              </Select.Popup>
            </Select.Positioner>
          </Select.Portal>
        </Select.Root>
      </span></h2>
      <div className="cal-sum">
        <span><b className="num">{usdSmart(view.total)}</b> <span className="muted">{f === "all" ? "earned" : f === "models" ? "from model jobs" : `from ${fName}`} {range === "all" ? "in all history" : `in ${range} calendar days, with today`}{view.jobs ? ` · ${plural(view.jobs, "job")}` : ""}</span></span>
        <span className="muted small">{view.avg != null ? `${plural(view.nDays, "complete day")} · ${usdSmart(view.avg)} a day on average` : "No complete day in this range yet"}</span>
      </div>
      <div className={"cal" + (range === "90" || range === "all" ? " dense" : "")} role="grid" aria-label={`Pay per day, ${fName}`}>
        <div className="cal-row" role="row">{WEEKDAYS.map((w, i) => <div key={i} className="cal-wd" role="columnheader">{w}</div>)}</div>
        {view.weeks.map((wk, i) => (
          <div className="cal-row" role="row" key={i}>
            {wk.map((c) => {
              if (c.off) return <div key={c.k} className="cal-cell off" role="gridcell" aria-hidden="true"><span className="cal-n">{c.n}</span></div>;
              const v = pick(byDay[c.k], f)[0];
              const part = c.k === today || c.k === first;
              const t = part ? null : view.tierOf(v);
              const mix = t ? t[2] : v > 0 && view.max > 0 ? Math.round(8 + 40 * Math.sqrt(v / view.max)) : 0;
              return (
                <button key={c.k} role="gridcell" aria-selected={c.k === sel} aria-label={`${dayLabel(c.k)}: ${cellUsd(v)}${t ? ", " + TIER_NAME[t[0]] : ""}${part ? ", part day" : ""}`}
                  className={`cal-cell${c.k === sel ? " on" : ""}${c.k === today ? " today" : ""}${part ? " part" : ""}${mix >= 45 ? " bright" : ""}`}
                  style={mix ? { background: `color-mix(in srgb, var(${fColor}) ${mix}%, var(--card))` } : null}
                  onClick={() => choose(c.k)}>
                  <span className="cal-n">{c.mon ? <span className="cal-mon">{c.mon} </span> : null}{c.n}</span>
                  <span className="cal-v"><span className="cal-cur">$</span>{cellUsd(v).slice(1)}</span>
                </button>
              );
            })}
          </div>
        ))}
      </div>
      {view.cuts ? (
        <div className="cal-key" aria-label="Day colors">
          {[["low", 6], ...view.cuts.map((c) => [c[0], c[2]])].map(([k, mix]) => (
            <span key={k}><span className="sw" style={{ background: `color-mix(in srgb, var(${fColor}) ${mix}%, var(--card))` }} />{tierLabel(k)}</span>
          ))}
          <span><span className="sw part" />Part day</span>
        </div>
      ) : null}
      <div className="cal-detail">
        <div className="cal-head">
          <div>
            <div className="small muted">{sel === today ? "Today so far" : dayLabel(sel)}{sel === first ? " · first day, part day" : ""}</div>
            <div className="cal-total">{usdSmart(selVal)}{f !== "all" ? <span className="small muted" style={{ fontWeight: 400 }}> {f === "models" ? "from model jobs" : `from ${fName}`} · {usd(selAll)} in all</span> : null}</div>
          </div>
          {diff != null ? <div className={`small ${diff >= 0 ? "pos" : "muted"}`}>{diff >= 0 ? "+" : "−"}{usdSmart(Math.abs(diff))} vs average day</div> : null}
        </div>
        {D && selAll > 0 ? (
          <>
            {hours.length ? <StackChart rows={hours} h={130} label={`Pay by hour, ${dayLabel(sel)}`} title={(r) => `${hourName(r.hour)}–${hourName((r.hour + 1) % 24)}`}
              ticks={hours.filter((r) => r.hour % 6 === 0).map((r) => [r.hour, hourName(r.hour)])} /> : null}
            <div className="list" style={{ marginTop: 10 }}>
              {sources.map((s) => (
                <div className="row" key={s.k}>
                  <span className="k"><span className="sw" style={{ background: `var(${s.color})` }} />{s.name}</span>
                  <span className="v"><span className="nw">{usdSmart(s.usd)}</span>{s.jobs ? <div className="faint small">{plural(s.jobs, "job")} · {usdSmart(s.usd / s.jobs)} each</div> : null}</span>
                </div>
              ))}
            </div>
            {best ? <p className="card-foot">Best hour: {hourName(best.hour)}–{hourName((best.hour + 1) % 24)}, {usdSmart(best.inference + best.sandbox + best.reward)}.</p> : null}
          </>
        ) : <div className="empty">No pay recorded {sel === today ? "yet today" : "this day"}.</div>}
      </div>
    </div>
  );
}

// Every source (2026-11-17, Sandbox added 2026-12-23): the last 7 days and all time, from the job database.
// 2026-12-09: list price per 1M tokens and the 7-day pay check (paid vs the list-price value of
// the tokens served; server.py db_models). Pay per hour serving replaces pay per job.
const ofList = (c) => <>{(c.of_list * 100).toFixed(1).replace(/\.0$/, "")}%<span className="hide-sm"> of list</span></>;
function SourceTable({ T, e }) {
  const [all, setAll] = useState(false);
  const week = (T && T.last7) || e.last7 || {};
  const rows = sourceRows(T ? T.models : [], e.totals && e.totals.by_model, week);
  if (!rows.length) return null;
  const idle = rows.filter((r) => r.idle), shown = all ? rows : rows.filter((r) => !r.idle);
  const sum = (k) => rows.filter((r) => (k === "sandbox") === (r.key === "sandbox")).reduce((x, r) => x + r.usd, 0);
  const sbPct = sum("sandbox") + sum("rest") > 0 ? Math.round((sum("sandbox") / (sum("sandbox") + sum("rest"))) * 100) : null;
  return (
    <div className="card mb">
      {/* one table since 2026-12-23: "By source, all time" repeated this list */}
      <h2><span>By source</span><span className="aside">Last 7 days and all time</span></h2>
      <div className="scroll"><table className="tight"><tbody>
        <tr><th>Source</th><th className="n">7 days</th><th className="n">All time</th><th className="n hide-sm">List price / 1M</th><th className="n">Pay check<span className="hide-sm">, 7 days</span></th></tr>
        {shown.map((r) => {
          const m = r.model;
          return (
            <tr key={r.key} className={r.idle ? "faint" : ""}>
              <td><span className="sw" style={{ background: `var(${r.key === "sandbox" ? "--sb" : modelColor(r.key)})` }} />{r.key === "sandbox" ? "Sandbox" : modelName(r.key)}
                {r.parts && r.parts.length ? <div className="faint small">{r.parts.map(([k, v]) => `${k} ${usd(v)}`).join(" · ")} all time</div> : null}
                {r.idle && m && m.last_t ? <div className="faint small">last paid {dshort(m.last_t)}</div> : null}</td>
              <td className="n">{usdSmart(r.week)}{r.weekJobs ? <div className="faint small nw">{plural(r.weekJobs, "job")}</div> : null}
                {m && perHour(m.last7.per_hour) ? <div className="faint small nw"><b className="num" style={{ color: "var(--text)", fontWeight: 500 }}>{perHour(m.last7.per_hour)}</b><span className="hide-sm"> serving</span></div> : null}</td>
              <td className="n">{usdSmart(r.usd)}<div className="faint small nw hide-sm">{plural(r.jobs, "job")}</div></td>
              <td className="n hide-sm nw">{m && m.price ? <>{perM(m.price.input)} in<div className="faint small">{perM(m.price.output)} out</div></> : "—"}</td>
              <td className="n">{m && m.check ? <><Badge tone={m.check.price_changed ? "info" : m.check.ok ? "ok" : "warn"} sm>{ofList(m.check)}</Badge>{m.check.price_changed ? <div className="faint small">price changed this week</div> : m.check.high ? <div className="faint small">higher than list: check prices</div> : null}</> : "—"}</td>
            </tr>
          );
        })}
      </tbody></table></div>
      {idle.length ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>{all ? "Hide the idle ones" : `Show ${idle.length} with nothing in 7 days`}</button> : null}
      {sbPct != null ? <><SplitBar o={{ sandbox: sum("sandbox"), inference: sum("rest") }} label="Share of all-time pay by source" /><p className="small muted" style={{ margin: 0 }}>All time: {sbPct}% Sandbox, {100 - sbPct}% model jobs.</p></> : null}
      {/* Each model's pay or output per hour, 1 h to 7 days (moved from Home, 2026-12-09) */}
      <ModelTrend />
      <details className="how card-foot"><summary>How the pay check works</summary>
        <p>List price is what Darkbloom charges per million tokens. The pay check compares what you were paid this week with those prices for the tokens you served. A little under 100% is normal, because cached input costs less. Under 95% is flagged, unless the price changed this week: then the whole week is valued at the new price, so the figure is off for a while and shows in blue. Over 120% is flagged too, since a wrong list price is more likely than a windfall. Models with fewer than 50 jobs this week aren't checked.</p>
        <p>Pay per hour serving counts only 10-minute stretches with paid jobs, so it flatters quiet models.</p>
        {e.tiny && e.tiny.last24 ? <p>Tiny model jobs (paying {e.tiny.threshold_micro_usd} millionths of a dollar or less): {num(e.tiny.last24.tiny)} of {num(e.tiny.last24.jobs)} in the last 24 h, {num(e.tiny.last7.tiny)} in 7 days. They add to the job count, not to pay.</p> : null}
      </details>
    </div>
  );
}

// Pay per day (2026-12-23): is it better or worse than usual, and what made the difference.
function PerDay({ byDay, today }) {
  const sbf = useFile("sandbox"), narrow = useNarrow();
  const rows = useMemo(() => dayRows(byDay, today, 30), [byDay, today]);
  const marks = useMemo(() => chartMarks(groupChanges(sbf && sbf.changes, mins), inDayRows(rows, ymdLocal), { gap: narrow ? 10 : 7, max: 3 }), [sbf, rows, narrow]);
  if (!rows.length) return null;
  const inf = rows.slice(0, -1).map((r) => r.inference), lastAvg = [...rows].reverse().find((r) => r.avg != null);
  return (
    <div className="card"><h2><span>Per day, last {rows.length} days</span><Legend keys={["sandbox", "inference"]} /></h2>
      <StackChart rows={rows} h={narrow ? 200 : 340} label="Pay per day, Sandbox and model jobs, with the 7-day average" marks={marks} line="avg"
        title={(r) => dayLabel(r.day) + (r.day === today ? " · so far" : "")}
        ticks={rows.map((r, i) => [i, r]).filter(([i]) => i % 5 === (rows.length - 1) % 5).map(([i, r]) => [i, dayLabel(r.day).replace(/^\w+, /, "")])} />
      <p className="card-foot">Dashed line: the average of the 7 whole days up to each day{lastAvg ? `, now ${usd(lastAvg.avg)}` : ""}.{inf.length > 6 ? ` Model jobs stay between ${usd(Math.min(...inf))} and ${usd(Math.max(...inf))} a day; Sandbox makes the swings.` : ""} Upright lines and dots are updates and outages: tap a bar to read them.</p>
    </div>
  );
}

// When the Studio pays for itself, at three paces, and how far the balance goes to the next Mac.
function Payoff({ home, e, balance, set, edit }) {
  const P = withGoals(home && home.payoff, set), G = set || e.goals || {};
  if (!P || !(P.price > 0)) return null;
  const b = Number.isFinite(balance) ? balance : e.balance && Number.isFinite(e.balance.balance_usd) ? e.balance.balance_usd : null;
  const r = payoffRows(P, G.second_mac_price, b), note = paceNote(P.pace && P.pace.week_pct);
  const when = (days) => new Date((srvNow() + days * 86400) * 1000).toLocaleDateString([], { month: "short", year: "numeric" });
  const cost = home.power && home.power.cost_day;
  return (
    <div className="card"><h2><span>Payoff</span><span className="aside">{payoffWho(home, MAC.name)} · {usd(P.price, 0)} {edit}</span></h2>
      <div className="cal-total" style={{ fontSize: 26 }}>{P.pct}%</div>
      <div className="kpi-bar" style={{ height: 8, margin: "10px 0 8px" }}><i style={{ width: `${Math.min(100, Math.max(1, P.pct))}%` }} /></div>
      <div className="small muted" style={{ marginBottom: 12 }}>{usd(P.earned)} earned{r.left > 0 ? ` · ${usd(r.left)} to go` : " · paid off"}</div>
      <div className="list">
        {r.left > 0 ? r.rows.map((x) => (
          <div className="row" key={x.key}><span className="k"><span>{x.label}<div className="faint small">{usd(x.per)} a day</div></span></span>
            <span className="v">{x.days == null ? "—" : <>{span(x.days)}{x.days <= 3650 ? <div className="faint small">about {when(x.days)}</div> : null}</>}</span></div>
        )) : null}
        {r.next ? <div className="row"><span className="k"><span>Next Mac<div className="faint small">{usd(r.next.price, 0)}{r.next.balance != null ? ` · balance ${usd(r.next.balance)} is ${r.next.pct.toFixed(1)}% of it` : ""}</div></span></span>
          <span className="v">{r.next.range || "—"}<div className="faint small">saving all pay from now</div></span></div> : null}
      </div>
      <p className="card-foot">{note ? note + " " : ""}{Number.isFinite(cost) ? `Power costs ${usd(cost)} a day and isn't taken off here.` : ""}</p>
    </div>
  );
}

export default function Earnings({ data: e, home, live }) {
  const P = live && live.pay && live.pay.ok ? live.pay : null;
  // Totals straight from the Studio's job database, refreshed every 15 s (2026-11-16).
  const T = freshTotals(live, srvNow());
  const balNow = P && P.balance ? P.balance.balance_usd : null;
  const today = ymdLocal(new Date());
  const { api, byDay } = useByDay(e, T, today);
  const [lb, setLbS] = useState(seg.lb);
  const setLb = (v) => { seg.lb = v; setLbS(v); };
  const L = (e.leaderboard || {})[lb] || { top: [] };
  const [lbAll, setLbAll] = useState(false);   // top 5 unless asked (2026-12-23)
  const top = L.top.slice(0, lbAll ? 20 : 5);
  const mineRow = L.top.find((r) => r.mine);
  const mine = lb === "24h" ? e.last24.total : e.last7.total;
  // best hours with their Sandbox / model split (the hour-of-day chart that showed it was dropped, 2026-12-09)
  const bestHours = e.by_hour.slice().sort((a, x) => x.total - a.total).slice(0, 3)
    .map((r) => `${hourName(r.hour)} (${usdSmart(r.total)}: ${usdSmart(r.sandbox)} Sandbox · ${usdSmart(r.inference)} models)`);
  const bestLine = bestHours.length ? <>Best hours of the day so far, average day over {e.by_hour_days} days: {bestHours.join("; ")}.{e.by_hour_days < 7 ? " Still early: this gets more reliable after a couple of weeks." : ""}</> : null;

  const sp = earningsSparks(e, T);
  const [set, setSet] = useSettings();
  const payoff = home && withGoals(home.payoff, set), priced = !!payoff && payoff.price > 0;
  const edit = <SettingsButton settings={set} onSaved={setSet} macs={pickMacs(T, home)}>{priced ? "Edit" : "Set up payoff"}</SettingsButton>;

  return (
    <>
      {/* A board like Home (2026-12-09, plans/2026-12-09-pages-as-boards.md) */}
      <PageHeader title="Earnings" meta={<>{e.updated ? `Updated ${ago(e.updated)}` : null}{priced ? null : <> {edit}</>}</>} />
      <KpiRow tiles={earningsTiles(e, T, balNow, { usd, usdSmart, num, day: dshort, dayName: dayLabel })}
        sparks={{ last24: [sp.last24, "Pay per hour, last 24 full hours", "--muted"], last7: [sp.last7, "Pay per day, last 13 full days", "--muted"], balance: [sp.balance, "Balance per day", "--muted"] }} />
      <div className={priced ? "grid g2" : "grid"}>
        <PerDay byDay={byDay} today={today} />
        <Payoff home={home} e={e} balance={balNow} set={set} edit={edit} />
      </div>
      <EarningDays e={e} today={today} api={api} byDay={byDay} />
      <SourceTable T={T} e={e} />
      <Payouts L={live} />
      {e.pay_week ? (
        <div className="card mb"><h2><span>When it pays, by weekday</span><span className="aside">Average pay per hour, last {e.pay_week.days} days</span></h2>
          <WeekHeat grid={e.pay_week.usd} fmt={(v) => usdSmart(v) + "/h"} color="--muted" label="Average pay per hour by weekday and hour" />
          <p className="card-foot">{bestLine} Model jobs and Sandbox together, by the hour they were paid (your local time), averaged over each weekday in the window. Brighter is more. Sandbox jobs make some hours jump, so read it as a pattern, not a promise.</p>
        </div>
      ) : bestLine ? <p className="small muted mb">{bestLine}</p> : null}
      <div className="grid g2e">
        <div className="card"><h2><span>Leaderboard</span><Seg value={lb} options={[["24h", "24 hours"], ["7d", "7 days"]]} onChange={setLb} label="Leaderboard window" /></h2>
          <p className="small muted" style={{ margin: "0 0 14px" }}>You earned {usd(mine)} in this window{L.top.length && mine > L.top[0].usd ? ", more than #1" : ""}, but you're not listed: the leaderboard appears to count model jobs only, not Sandbox.{mineRow ? ` ${mineRow.name} (${MAC.leaderboardLabel}) is #${mineRow.rank}.` : ""}</p>
          <div className="scroll"><table><tbody><tr><th>#</th><th>Account</th><th className="n">Earned</th></tr>
            {top.map((r) => <tr key={r.rank} className={r.mine ? "me" : ""}><td>{r.rank}</td><td>{r.name}{r.mine ? ` · ${MAC.leaderboardLabel}` : ""}</td><td className="n">{usd(r.usd)}</td></tr>)}
            {mineRow && mineRow.rank > (lbAll ? 20 : 5) ? <tr className="me"><td>{mineRow.rank}</td><td>{mineRow.name} · {MAC.leaderboardLabel}</td><td className="n">{usd(mineRow.usd)}</td></tr> : null}
            <tr className="me"><td>—</td><td>You <span className="faint small">all pay, not listed</span></td><td className="n">{usd(mine)}</td></tr>
          </tbody></table></div>
          {L.top.length > 5 ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setLbAll(!lbAll)}>{lbAll ? "Show top 5" : `Show top ${Math.min(20, L.top.length)}`}</button> : null}</div>
        <div className="card"><h2><span>Unpaid jobs</span><button className="b sm" onClick={unpaidCsv}><IconDownload />Download CSV</button></h2>
          <div className="list">
            <div className="row"><span className="k">Checked in the last {mins((e.unpaid.audit.window_min || 0) * 60)}</span><span className="v">{num(e.unpaid.audit.checked)} jobs</span></div>
            <div className="row"><span className="k">Missing pay, no known reason</span><span className="v">{num(e.unpaid.audit.unexplained)} ({e.unpaid.audit.unexplained_pct}%)</span></div>
            <div className="row"><span className="k">Unpaid, last 30 days</span><span className="v">{num(e.unpaid.count_30d)} jobs · {num(e.unpaid.unexplained_30d)} unexplained</span></div>
          </div>
          <div className="card-foot">Most unpaid jobs land right after a restart or model switch. Unexplained ones are the ones worth reporting.</div>
          {e.unpaid.recent.length ? <table style={{ marginTop: 14 }}><tbody><tr><th>When</th><th>Model</th><th className="n">Tokens out</th></tr>
            {e.unpaid.recent.slice(0, 6).map((u, i) => <tr key={u.t + "-" + i}><td className="nw">{new Date(u.t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}</td><td>{modelName(u.model)}</td><td className="n">{num(u.tokens_out)}</td></tr>)}</tbody></table> : null}
        </div>
      </div>
    </>
  );
}

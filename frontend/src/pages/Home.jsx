import { MAC, here } from "../lib/mac.js";
import { reloading } from "../lib/activity.js";
import { pickMacs, macRows, macsHead, sharedRows, macTotal } from "../lib/macs.js";
import { useEffect, useMemo, useRef, useState } from "react";
import { usd, usdSmart, num, mins, ago, srvNow, tm, dshort, ymdLocal, modelName, modelColor, sandboxType, sameModel, MODEL_NAMES, perHour } from "../lib/format.js";
import { Legend, Dot, Money, Seg, PageGuard } from "../components/ui.jsx";
import { StackChart, LiveLine, ModelChart, DemandStrip, tok } from "../components/Charts.jsx";
import Room from "./Room.jsx";
import { useScores } from "../lib/scores.js";
import { demandRows } from "../lib/demand.js";
import { kpiTiles } from "../lib/kpis.js";
import { freshTotals } from "../lib/fresh.js";
import { Panel, Ticker, KpiRow } from "../components/Board.jsx";
import { sparks, marketTop, ticker, freshLive, sandboxJobs, sandboxShare, slotWords } from "../lib/board.js";
import { groupChanges, chartMarks, inTimeRows } from "../lib/events.js";
import { useFile, useNarrow } from "../lib/data.js";

// x labels: "24 h ago" at the left edge, every 6 hours between, "Now" under the current hour.
const edgeTicks = (rows, now = true) => rows.map((r, i) => [i, i === rows.length - 1 && now ? "Now" : i === 0 ? "24 h ago"
  : (rows.length - 1 - i) % 6 === 0 ? new Date(r.t * 1000).toLocaleTimeString([], { hour: "numeric" }) : null]).filter(([, l]) => l);
const hourTicks = (rows, every) => rows.map((r, i) => [i, r]).filter(([i]) => i % every === 0).map(([i, r]) => [i, new Date(r.t * 1000).toLocaleTimeString([], { hour: "numeric" })]);

// a week by default: the scene above already shows the last 24 hours (2026-12-23)
const payView = { range: "7d" }; // remembered across tab switches

// The scene, then the details. A bad value in the details leaves the scene up.
export default function Home({ data: h, live: L }) {
  return (
    <>
      <Room home={h} live={L} />
      <div className="wrap more">
        <h2 className="more-h">Details</h2>
        <PageGuard><HomeDetails h={h} L={L} /></PageGuard>
      </div>
    </>
  );
}

function HomeDetails({ h, L }) {
  const n = h.now || {};
  const liveAge = L ? Math.max(0, Math.round(srvNow() - L.now)) : null;
  const liveOn = liveAge != null && liveAge < 90;
  const P = L && L.pay && L.pay.ok ? L.pay : null;
  // Every money figure comes from the Studio's job database, refreshed with each 15-second pay
  // check (pay.totals); nothing is added up in the page any more. (2026-11-16)
  const T = freshTotals(L, srvNow());
  const many = pickMacs(T, h);
  const sb = L ? L.sandbox.running : false;
  const since = L ? L.now - L.last_job_at : null;
  // After Sandbox work the model reloads and model jobs take a few minutes to return.
  const reloaded = L && !sb && since >= 120 && L.sandbox.model_loaded_at && L.now - L.sandbox.model_loaded_at < 600;
  // The loaded models from the live status (every 15 s), the 5-minute copy until it connects.
  const loadedShort = L && L.status && L.status.now && Array.isArray(L.status.now.model) ? L.status.now.model : n.model || [];


  // Sandbox earns most of the pay, so the strip says when it last had a job (2026-12-23).
  const sbf = useFile("sandbox"), mkt = useFile("market"), narrow = useNarrow();
  const lastSb = Math.max((P && P.last_sandbox && P.last_sandbox.t) || 0, (sbf && sbf.payments && sbf.payments[0] && sbf.payments[0].t) || 0);
  // Pay per clock hour from the database; the 5-minute bars only until the live feed connects.
  const hourly = (T ? T.hourly : h.hourly) || [];
  // The pay chart's range (2026-11-17): 24 hours comes with the live feed every 15 s, the other
  // ranges from /api/series. It replaced the Earnings page's separate 7-day hourly chart.
  const [payRange, setPayRangeS] = useState(payView.range);
  const setPayRange = (v) => { payView.range = v; setPayRangeS(v); };
  const ser = useSeries(payRange === "24h" ? null : payRange);
  const bars = payRange === "24h" ? hourly : ser ? ser.rows || [] : [];

  // Without live totals and with an old file, no bar is the current hour (audit, 2026-12-23).
  const chartNow = !!(T || ser) || srvNow() - h.updated < 900;
  const nowBar = chartNow && bars.length ? bars[bars.length - 1] : null;
  // The network-demand strip (2026-12-09): 24 h view only, since /api/scores keeps 24 hourly rows.
  const scores = useScores();
  const demand = useMemo(() => payRange === "24h" && scores && scores.load
    ? demandRows(bars, scores.load.models, Array.isArray(loadedShort) ? loadedShort[0] : loadedShort) : [],
  [payRange, scores, bars, loadedShort]);
  // The pay rows and loaded model are new objects every 15 s, so the pairing above reruns each poll
  // (24 rows, cheap); the ticks only change when the hours do.
  const demandKey = demand.map((r) => r.t).join();
  const demandTicks = useMemo(() => edgeTicks(demand), [demandKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const day24 = bars.reduce((x, r) => x + (r.total || 0), 0);
  const Lf = freshLive(L, srvNow());   // tiles and sparklines use live data only while it's fresh
  const today = ymdLocal(new Date());
  // Today, Sandbox and the last request are in the scene's cards; these three add the trend.
  const kpis = kpiTiles({ ...h, last_sandbox_t: lastSb || null }, Lf, srvNow(), { usd, usdSmart, mins }, today).filter((k) => ["week", "bench", "payoff"].includes(k.key));
  const sp = sparks(h, Lf, srvNow());
  const tick = ticker(P ? P.recent : null, P ? P.last_sandbox : null, srvNow(), 8, modelName);
  const mtop = marketTop(mkt && mkt.whole && mkt.whole.inference ? mkt.whole.inference.models : null, 3, scores && scores.load ? scores.load.models : null);
  // Updates and outages on the pay chart, from the Sandbox page's change log (2026-12-23)
  const barsKey = bars.map((r) => r.t).join();
  const marks = useMemo(() => chartMarks(groupChanges(sbf && sbf.changes, mins), inTimeRows(bars), { gap: Math.ceil(bars.length * (narrow ? 0.34 : 0.16)), max: 4 }),
    [sbf, barsKey, narrow]); // eslint-disable-line react-hooks/exhaustive-deps
  // the header number flashes when this hour's pay grows (same moment the bar glows)
  const nowTotal = nowBar ? nowBar.total : 0;
  const seenNow = useRef({ t: null, total: null });
  const [nowGlow, setNowGlow] = useState(0);
  useEffect(() => {
    const p = seenNow.current, t = nowBar ? nowBar.t : null;
    if (p.t === t && p.total != null && nowTotal > p.total + 1e-9) setNowGlow((g) => g + 1);
    seenNow.current = { t, total: nowTotal };
  }, [nowBar && nowBar.t, nowTotal]);

  return (
    <>
      <div className="board">
        <KpiRow tiles={kpis} sparks={Object.fromEntries(Object.entries(SPARK).map(([k, [src, label, color]]) => [k, [sp[src], label, color]]))} />
        <div className="board-main one">
          <Panel title={`Pay, last ${RANGE_NAME[payRange]}`} aside={`${usdSmart(day24)} in these bars`}
            tip={`Each bar is ${BAR[payRange]}; the dashed bar is the one you're in and grows as jobs are paid. Upright lines and dots are updates and outages: tap a bar to read them.${demand.length ? here(" Below it: how busy your model was across the whole network in the same hour. A low pay bar over a low network bar means everyone was quiet; over a busy one, check the Studio.") : ""}`}>
        <div className="trend-ctl"><Seg value={payRange} options={RANGES} onChange={setPayRange} label="Time shown" />
          <span className="small muted">{nowBar ? <>{payRange === "24h" ? "This hour" : "This bar"} so far <b className={"num" + (nowGlow ? " now-grow" : "")} key={nowGlow}>{usdSmart(nowBar.total)}</b></> : `Data from ${ago(h.updated)}`}</span>
          <Legend keys={["sandbox", "inference"]} />
        </div>
        {bars.length ? <StackChart rows={bars} h={140} label={`Pay, last ${RANGE_NAME[payRange]}`} live={chartNow} marks={marks} ticks={payRange === "24h" ? edgeTicks(bars, chartNow) : rangeTicks(bars, payRange)}
          title={(r) => (nowBar && r.t === nowBar.t ? "So far, since " : "") + (payRange === "24h" ? new Date(r.t * 1000).toLocaleTimeString([], { weekday: "short", hour: "numeric" }) : barWhen(r.t, payRange))} />
          : <div className="empty" style={{ height: 140 }}>Loading…</div>}
        {demand.length ? (
          <>
            <div className="faint small" style={{ marginTop: 6 }}>Network: share of your model's Macs busy</div>
            <DemandStrip rows={demand} ticks={demandTicks} h={64} nowT={nowBar ? nowBar.t : null}
              title={(r) => (nowBar && r.t === nowBar.t ? "So far, since " : "") + new Date(r.t * 1000).toLocaleTimeString([], { weekday: "short", hour: "numeric" })} />
          </>
        ) : null}
          </Panel>
        </div>
        {many ? <MacsPanel M={many} rows={macRows(many, srvNow(), hereState(L, liveOn, sb, loadedShort))} /> : null}
        <div className="board-tables">
          {MAC.sandbox ? <SandboxPanel f={sbf} P={P} S={liveOn ? L.sandbox : null} share={sandboxShare(mkt && mkt.whole && mkt.whole.sandbox)} today={today} /> : null}
          <ModelsPanel T={T} L={L} loadedShort={loadedShort} sb={sb} liveOn={liveOn} market={mtop} />
        </div>
        {liveOn ? <Panel title="Payouts" aside="last hour"><Ticker items={tick} /></Panel> : null}
      </div>
      {L ? <LiveCard L={L} P={P} sb={sb} since={since} reloaded={reloaded} /> : null}
    </>
  );
}

// The live words for this Mac; the public list's words when the live feed is off.
const hereState = (L, liveOn, sb, loaded) => (!liveOn ? null : sb ? { kind: "sandbox", words: "running Sandbox" } : !loaded.length ? (reloading(L) ? { kind: "ready", words: "model reloading" } : { kind: "down", words: "no model loaded" })
  : L.jobs_10m > 0 ? { kind: "model", words: "running model jobs" } : { kind: "ready", words: "ready, no job now" });

// Every Mac on the account and what it earned (2026-12-23). The lines add up to the account's total.
function MacsPanel({ M, rows }) {
  const cell = (p, k) => <td>{usd(p[k].micro / 1e6)}</td>;
  return (
    <Panel title="Your Macs" aside={macsHead(rows)}>
      <table className="btable macs"><thead><tr><th>Mac</th><th className="hide-sm">Model</th><th>Today</th><th className="hide-sm">24 h</th><th>7 days</th></tr></thead><tbody>
        {rows.map((r) => <tr key={r.key}><td><b>{r.name}</b><div className="faint small">{r.words}{r.name.startsWith(r.hardware.replace(" · ", " ")) ? null : <span className="hide-sm"> · {r.hardware}</span>}</div></td><td className="hide-sm">{r.model || "—"}</td>{cell(r.pay, "today")}<td className="hide-sm">{usd(r.pay.last24.micro / 1e6)}</td>{cell(r.pay, "last7")}</tr>)}
        {sharedRows(M).map((r) => <tr key={r.key}><td className="muted">{r.name}</td><td className="hide-sm" />{cell(r.pay, "today")}<td className="hide-sm">{usd(r.pay.last24.micro / 1e6)}</td>{cell(r.pay, "last7")}</tr>)}
        <tr className="sum"><td>Account total</td><td className="hide-sm" /><td>{usd(macTotal(M, "today"))}</td><td className="hide-sm">{usd(macTotal(M, "last24"))}</td><td>{usd(macTotal(M, "last7"))}</td></tr>
      </tbody></table>
      <div className="panel-foot">A Mac's pay is its model jobs. Darkbloom doesn't say which Mac ran a Sandbox job, so those share one line; a Mac with no model loaded may be running one. "Not listed" means Darkbloom's public list doesn't show that Mac now.</div>
    </Panel>
  );
}

// Sandbox, today (2026-12-23): the newest jobs, the slots, and this Studio against the network.
function SandboxPanel({ f, P, S, share, today }) {
  if (f === undefined) return <Panel title="Sandbox, today"><div className="faint small">Loading…</div></Panel>;
  const { today: any, rows } = sandboxJobs(f && f.payments, P ? P.recent : null, today, ymdLocal);
  return (
    <Panel title="Sandbox, today" aside={slotWords(f && f.state && f.state.slots, S)}>
      {!any && rows.length ? <div className="small muted" style={{ margin: "2px 0 4px" }}>No jobs yet today. The last ones:</div> : null}
      {rows.length ? (
        <table className="btable sb"><thead><tr><th>Finished</th><th>Type</th><th>Length</th><th>Pay</th></tr></thead><tbody>
          {rows.map((r, i) => <tr key={r.t + "-" + i}><td>{any ? tm(r.t) : `${dshort(r.t)}, ${tm(r.t)}`}</td><td>{sandboxType(r.model)}</td><td>{r.busy != null ? mins(r.busy) : "—"}</td><td>{usd(r.usd)}</td></tr>)}
        </tbody></table>
      ) : <div className="faint small">{f ? "No Sandbox jobs yet" : "Couldn't load the Sandbox jobs"}</div>}
      <div className="panel-foot">{share ? <>Whole network, 24 h: {num(share.jobs)} jobs. You ran {num(share.ours)}; an even share across {num(share.macs)} Macs is {num(share.even)}. </> : null}<a href="#sandbox">Sandbox page</a></div>
    </Panel>
  );
}

// Live · last 60 minutes. Pay rate line (rolling 10 minutes, as $/h) from the pay feed, or model
// jobs per minute when the pay feed is down.
const live = { mode: "pay" }; // remembered across tab switches
function LiveCard({ L, P, sb, since, reloaded }) {
  const rate = P ? P.rate_10m : null;
  const lp = P && P.last_sandbox;
  const [mode, setModeS] = useState(live.mode);
  const setMode = (v) => { live.mode = v; setModeS(v); };
  // Output tokens per hour, over the 10 minutes before each point, from Darkbloom's own job
  // history (every few seconds), like BloomGauge's tokens/hour. (2026-11-17)
  const tokPer = L.minutes.map((r) => r.tokens || 0);
  const tokPoints = L.minutes.map((r, i) => i < 9 ? null : { time: r.t + 60, value: tokPer.slice(i - 9, i + 1).reduce((a, b) => a + b, 0) * 6 }).filter(Boolean);
  const tokNow = tokPoints.length ? tokPoints[tokPoints.length - 1].value : 0;
  const tokHour = tokPer.reduce((a, b) => a + b, 0);
  let points, value, fmt, color, label;
  if (mode === "tok") {
    points = tokPoints; value = tokNow; fmt = (v) => tok(v) + "/h"; color = "--inf"; label = "Output tokens per hour over the last hour";
  } else if (P) {
    const m = P.minutes;
    const per = m.map((r) => (r.inference || 0) + (r.sandbox || 0) + (r.reward || 0));
    points = m.map((r, i) => i < 9 ? null : { time: r.t + 60, value: per.slice(i - 9, i + 1).reduce((a, b) => a + b, 0) * 6 }).filter(Boolean);
    value = rate ?? (points.length ? points[points.length - 1].value : 0);
    fmt = (v) => usd(v) + "/h"; color = sb ? "--sb" : "--inf"; label = "Pay rate over the last hour, dollars per hour";
  } else {
    points = L.minutes.map((r) => ({ time: r.t + 60, value: r.jobs }));
    value = points.length ? points[points.length - 1].value : 0;
    fmt = (v) => Math.round(v) + " jobs/min"; color = "--inf"; label = "Model jobs per minute, last hour";
  }
  return (
    <div className="card mb">
      <div className="ch">Last 60 minutes<span className="aside">{P || mode === "tok" ? null : "Pay feed unavailable · showing model jobs "}<Seg value={mode} options={[["pay", "Pay"], ["tok", "Output"]]} onChange={setMode} label="Line shows" /></span></div>
      <div className="live-stats">
        {mode === "tok" ? <div className="big"><div className="k">Output now</div><div className="v">{tok(tokNow)}<small> tokens/h</small></div></div>
          : rate != null ? <div className="big"><div className="k">Earning now</div><div className="v"><Money value={rate} /><small>/h</small></div></div> : null}
        {mode === "tok" ? <div><div className="k">Last hour</div><div className="v">{tok(tokHour)} <span className="small faint" style={{ fontWeight: 400 }}>tokens</span></div></div> : null}
        {P && mode !== "tok" ? <div><div className="k">Last 10 min</div><div className="v">{usdSmart(P.last_10m)}</div></div> : null}
        <div><div className="k">Jobs, 10 min</div><div className="v">{num(L.jobs_10m)}</div></div>
        {lp && L.now - lp.t < 3600 ? <div><div className="k">Last Sandbox job</div><div className="v">{usdSmart(lp.usd)} <span className="small faint" style={{ fontWeight: 400 }}>{mins(L.now - lp.t)} ago</span></div></div> : null}
      </div>
      <LiveLine points={points} value={value} color={color} fmt={fmt} label={label} />
      <p className="card-foot" style={{ marginTop: 8 }}>{mode === "tok" ? "Output tokens per hour over the 10 minutes before each point, all models. Flat at zero while a Sandbox job runs." : P ? "Pay per hour over the 10 minutes before each point; Sandbox payouts show as steps." : "Model jobs per minute."} Drag across the line to read a minute.</p>
    </div>
  );
}

// A model id from the name the status shows ("Qwen3.8-27B-4bit-mtp" -> "EigenLabs/Qwen3.8-27B-4bit-mtp").
// `known` adds the ids the job database has seen, so a model missing from MODEL_NAMES still maps
// to its full id instead of becoming a second row (Inkling 2 Mini, 2026-11-25).
const fullId = (shown, known = []) => [...Object.keys(MODEL_NAMES), ...known].find((k) => sameModel(k, shown)) || shown;

// Each model on its own (2026-11-17), like BloomGauge's "Serving pair": whether it's loaded and
// getting jobs right now, and what it has earned today. Pay and jobs come from the job
// database (15 s), jobs in the last 10 minutes from Darkbloom's own history (a few seconds).
function ModelsPanel({ T, L, loadedShort, sb, liveOn, market }) {
  const all = T ? T.models : [];
  const loaded = loadedShort.map((s) => fullId(s, all.map((m) => m.model)));
  const recent = (L && L.models_jobs) || {};
  const ids = [...new Set([...loaded, ...all.filter((m) => m.today.jobs > 0).map((m) => m.model)])];
  const rows = ids.map((id) => {
    const m = all.find((x) => x.model === id) || { model: id, today: { usd: 0, jobs: 0 }, last24: { usd: 0, jobs: 0 }, last_t: 0 };
    const r = Object.entries(recent).find(([k]) => sameModel(k, id));
    return { ...m, on: loaded.includes(id), j10: r ? r[1].jobs_10m : 0, j60: r ? r[1].jobs_60m : 0 };
  }).sort((a, b) => (b.on - a.on) || (b.today.usd - a.today.usd));
  // During a Sandbox job Darkbloom unloads every model, so "not loaded" then just means paused.
  const state = (m) => !liveOn ? ["", "…"] : sb && (m.on || m.today.jobs > 0) ? ["", "Paused"] : !m.on ? ["", "Off"] : m.j10 > 0 ? ["ok", "Running"] : ["warn", "Loaded · quiet"];
  const lastAgo = (m) => m.last_t ? `last paid ${mins(Math.max(0, srvNow() - m.last_t))} ago` : "no paid jobs yet";
  return (
    <Panel title="Models, today" aside={sb && liveOn ? "Paused for Sandbox" : loaded.length === 2 ? "Serving a pair" : loaded.length === 1 ? "One loaded" : loaded.length ? `${loaded.length} loaded` : "None loaded"}
      tip="Pay and jobs since midnight. $/h is pay per 10-minute stretch with paid jobs. Running means paid jobs in the last 10 minutes. The per-model chart is on Earnings.">
      {rows.length ? <table className="btable"><thead><tr><th>Model</th><th>Today</th><th>$/h</th><th className="hide-sm">Jobs</th><th>State</th></tr></thead><tbody>
        {rows.map((m) => {
          const [tone, word] = state(m);
          return (
            <tr key={m.model}><td title={`${modelName(m.model)} · ${lastAgo(m)}`}><span className="sw" style={{ background: `var(${modelColor(m.model)})` }} />{modelName(m.model)}</td>
              <td>{usdSmart(m.today.usd)}</td><td>{perHour(m.today.per_hour) || "—"}</td><td className="hide-sm">{num(m.today.jobs)}</td>
              <td style={{ color: tone === "ok" ? "var(--inf)" : tone === "warn" ? "var(--warn)" : undefined }}>{word}</td></tr>
          );
        })}
      </tbody></table> : <div className="faint small">No model loaded and no model jobs today</div>}
      {market && market.length ? (
        <>
          <div className="panel-h" style={{ marginTop: 10 }}><span>Best yield on the network, 24 h</span><span>per Mac-hour</span></div>
          <table className="btable mk"><tbody>
            {market.map((r) => <tr key={r.name} className={r.yours ? "mine" : undefined}><td>{r.name}{r.yours ? " · yours" : ""}</td><td>{r.yield_h != null ? usdSmart(r.yield_h) : "—"}</td><td>{r.busy_pct != null ? `${Math.round(r.busy_pct)}% busy` : "—"}</td></tr>)}
          </tbody></table>
        </>
      ) : null}
      <div className="panel-foot"><a href="#market">All models</a></div>
    </Panel>
  );
}

// Time ranges for the charts below, from the job database through /api/series (2026-11-17).
const RANGES = [["1h", "1h"], ["3h", "3h"], ["6h", "6h"], ["12h", "12h"], ["24h", "24h"], ["3d", "3d"], ["7d", "7d"]];
const BAR = { "1h": "2 minutes", "3h": "5 minutes", "6h": "10 minutes", "12h": "20 minutes", "24h": "one hour", "3d": "2 hours", "7d": "4 hours" };
// Which tiles get a sparkline, from lib/board.js sparks()
// [values, label, colour]: totals in a neutral ink, model pay in the model-jobs colour (2026-12-09)
const SPARK = { week: ["week", "Pay per day, last 13 full days", "--muted"], bench: ["model", "Model pay per hour, last 24 full hours", "--inf"] };
const RANGE_NAME = { "1h": "hour", "3h": "3 hours", "6h": "6 hours", "12h": "12 hours", "24h": "24 hours", "3d": "3 days", "7d": "7 days" };
// /api/series for a range (null: none), refreshed every 15 s for short ranges, every minute else
function useSeries(range) {
  const [data, setData] = useState(null);
  useEffect(() => {
    if (!range) return undefined;
    let alive = true;
    const get = async () => {
      try {
        const r = await fetch(`/api/series?range=${range}`, { cache: "no-store" });
        if (r.ok && (r.headers.get("content-type") || "").includes("json")) { const j = await r.json(); if (alive && j.range === range) setData(j); }
      } catch (e) { /* plain address or offline: keep the last chart */ }
    };
    get();
    const id = setInterval(get, ["1h", "3h", "6h"].includes(range) ? 15000 : 60000);
    return () => { alive = false; clearInterval(id); };
  }, [range]);
  return data && data.range === range ? data : null;
}
const longRange = (range) => range === "3d" || range === "7d";
// about six labels, the last one "Now"
const rangeTicks = (rows, range) => rows.map((r, i) => [i, r]).filter(([i]) => (rows.length - 1 - i) % Math.ceil(rows.length / 6) === 0)
  .map(([i, r]) => [i, i === rows.length - 1 ? "Now" : longRange(range) ? new Date(r.t * 1000).toLocaleDateString([], { weekday: "short" })
    : new Date(r.t * 1000).toLocaleTimeString([], { hour: "numeric", minute: range === "1h" || range === "3h" ? "2-digit" : undefined })]);
const barWhen = (t, range) => new Date(t * 1000).toLocaleString([], longRange(range) ? { weekday: "short", hour: "numeric" } : { hour: "numeric", minute: "2-digit" });

// Each model's pay (or output) per hour over 1 hour to 7 days, like BloomGauge's "cents per hour".
const trend = { range: "12h", metric: "usd_h" };
export function ModelTrend() {
  const [range, setRangeS] = useState(trend.range);
  const [metric, setMetricS] = useState(trend.metric);
  const setRange = (v) => { trend.range = v; setRangeS(v); };
  const setMetric = (v) => { trend.metric = v; setMetricS(v); };
  const data = useSeries(range);
  const rows = data ? data.rows : [];
  // models in a fixed order (most paid in the range first), so a refresh never reshuffles colors
  const models = useMemo(() => {
    const tot = {};
    for (const r of rows) for (const [m, v] of Object.entries(r.usd_h)) tot[m] = (tot[m] || 0) + v;
    return Object.keys(tot).sort((a, b) => tot[b] - tot[a]);
  }, [rows]);
  const when = (t) => barWhen(t, range);
  const ticks = rangeTicks(rows, range);
  const sum = rows.reduce((a, r) => a + models.reduce((b, m) => b + (r.usd_h[m] || 0) * (Math.min(data.step, (data.at - r.t)) / 3600), 0), 0);
  return (
    <div className="trend">
      <div className="trend-ctl">
        <Seg value={range} options={RANGES} onChange={setRange} label="Time shown" />
        <Seg value={metric} options={[["usd_h", "Pay"], ["tok_h", "Output"]]} onChange={setMetric} label="Chart shows" />
      </div>
      {rows.length ? (
        <>
          <div className="chart-sub"><span>{metric === "usd_h" ? <>Model pay in this range <b className="num">{usdSmart(sum)}</b></> : "Output tokens per hour"}</span>
            <span className="legend">{models.map((m) => <span key={m}><i style={{ background: `var(${modelColor(m)})` }} />{modelName(m)}</span>)}</span></div>
          <ModelChart rows={rows} models={models} metric={metric} h={170} ticks={ticks} label={`Model ${metric === "usd_h" ? "pay" : "output"} per hour, last ${range}`}
            title={(r) => (r.live ? "Now, so far · " : "") + when(r.t)} />
        </>
      ) : <div className="empty">{data ? "No model jobs in this range." : "Loading…"}</div>}
    </div>
  );
}

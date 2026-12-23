import { useEffect, useMemo, useRef, useState } from "react";
import { ResponsiveContainer, ComposedChart, Bar, Cell, XAxis, YAxis, ZAxis, CartesianGrid, Tooltip, LineChart, Line, ScatterChart, Scatter, ReferenceArea, ReferenceLine } from "recharts";
import { scatterPoints, scatterXMax, KIND_LABEL } from "../lib/scatter.js";
import { demandTip } from "../lib/demand.js";
import { Liveline } from "liveline";
import { niceStep, axisMoney, STACK, SRC, usdSmart, modelName, modelColor } from "../lib/format.js";
import { cssv, useVisible } from "../lib/data.js";

// Tooltip body used by every chart: a title, then "swatch label … value" rows, then an
// optional total line. rows: [colorVar | null, label, value].
export function TipRows({ title, rows, total }) {
  return (
    <>
      <div className="tt">{title}</div>
      {rows.map(([c, l, v], i) => (
        <div className="tr" key={i}><span>{c ? <span className="sw" style={{ background: `var(${c})` }} /> : null}{l}</span><b>{v}</b></div>
      ))}
      {total ? <div className="tr total"><span>{total[0]}</span><b>{total[1]}</b></div> : null}
    </>
  );
}

const AXIS = { fill: "var(--faint)", fontSize: 11 };

// One bar chart for every bar chart on the page (recharts). Rows get an index, ticks are
// [index, label] pairs, tip(row) returns the tooltip body. Series stack bottom-up in order.
// No enter animation: these redraw on every refresh and are data, not decoration.
// live: the last bar is the period still running ("Now"): drawn lighter with a dashed outline,
// and it glows for a moment each time its total grows, so you can see an update land.
// marks: lib/events.js chartMarks: a dashed line with words for the newest few updates or outages, a
// dot for the others, and all of them in the bar's tooltip. line: a row key drawn as a dashed line over the bars.
const markColor = (m) => (m.tone === "bad" ? "var(--warn)" : "var(--faint)");
function MarkLabel({ viewBox, text, right, color }) {
  if (!viewBox) return null;
  if (!text) return <circle cx={viewBox.x} cy={(viewBox.y || 0) - 7} r={2.5} fill={color} />;
  return <text x={viewBox.x + (right ? -4 : 4)} y={(viewBox.y || 0) + 9} textAnchor={right ? "end" : "start"} fill="var(--muted)" stroke="var(--card)" strokeWidth={3} paintOrder="stroke" fontSize={10.5}>{text}</text>;
}
function Bars({ rows, series, h, yFmt, ticks = [], tip, label, steps = 3, padL = 44, minMax = 0.0001, live = false, marks = [], line = null }) {
  const lastTotal = rows.length ? series.reduce((s, x) => s + (Number(x.get ? x.get(rows[rows.length - 1]) : rows[rows.length - 1][x.key]) || 0), 0) : 0;
  const prev = useRef({ t: null, total: null });
  const [glow, setGlow] = useState(0);
  useEffect(() => {
    if (!live || !rows.length) return;
    const t = rows[rows.length - 1].t, p = prev.current;
    if (p.t === t && p.total != null && lastTotal > p.total + 1e-9) setGlow((g) => g + 1);
    prev.current = { t, total: lastTotal };
  }, [live, rows, lastTotal]);
  useEffect(() => { if (!glow) return; const id = setTimeout(() => setGlow(0), 1300); return () => clearTimeout(id); }, [glow]);
  const nowIdx = live ? rows.length - 1 : -1;
  const data = useMemo(() => rows.map((r, i) => ({ ...r, __i: i })), [rows]);
  const { max, step, yt } = useMemo(() => {
    const tot = rows.map((r) => series.reduce((s, x) => s + (Number(x.get ? x.get(r) : r[x.key]) || 0), 0));
    let mx = Math.max(...tot, minMax); const st = niceStep(mx / steps); mx = Math.ceil(mx / st) * st;
    const list = []; for (let v = 0; v <= mx + st * 1e-9; v += st) list.push(+v.toFixed(10));
    return { max: mx, step: st, yt: list };
  }, [rows, series, steps, minMax]);
  // Fewer x labels when the chart is narrow, so they never run into each other.
  const box = useRef(null);
  const [w, setW] = useState(0);
  useEffect(() => {
    const el = box.current; if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.observe(el); return () => ro.disconnect();
  }, []);
  const shown = useMemo(() => {
    if (!w || !ticks.length) return ticks;
    const longest = Math.max(...ticks.map(([, l]) => String(l).length));
    const fit = Math.max(2, Math.floor((w - padL) / Math.max(48, longest * 7 + 16)));
    if (ticks.length <= fit) return ticks;
    const every = Math.ceil(ticks.length / fit);
    // keep the last label (usually "now" or today) and step back from it
    return ticks.filter((_, i) => (ticks.length - 1 - i) % every === 0);
  }, [ticks, w, padL]);
  const tickMap = useMemo(() => Object.fromEntries(shown.map(([i, l]) => [i, l])), [shown]);
  return (
    <div className="chart" role="img" aria-label={label} ref={box}>
      <ResponsiveContainer width="100%" height={h}>
        <ComposedChart data={data} margin={{ top: marks.length ? 14 : 8, right: 2, bottom: 0, left: 0 }} barCategoryGap="20%">
          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
          <XAxis dataKey="__i" type="category" ticks={shown.map((t) => t[0])} interval={0} tickFormatter={(i) => tickMap[i] ?? ""} axisLine={{ stroke: "var(--line-2)" }} tickLine={false} height={ticks.length ? 24 : 4} tick={AXIS} tickMargin={8} />
          <YAxis domain={[0, max]} ticks={yt} tickFormatter={(v) => yFmt(v, step)} axisLine={false} tickLine={false} width={padL} tick={AXIS} tickMargin={6} />
          <Tooltip cursor={{ fill: "var(--card-2)", opacity: 0.9 }} isAnimationActive={false} allowEscapeViewBox={{ x: false, y: true }} wrapperStyle={{ zIndex: 3, outline: "none" }}
            content={({ active, payload }) => active && payload && payload.length ? <div className="tipbox">{tip(payload[0].payload)}
              {(marks.find((m) => m.i === payload[0].payload.__i) || { notes: [] }).notes.map((n, i) => <div key={i} className="tn">{n}</div>)}</div> : null} />
          {marks.map((m) => <ReferenceLine key={"m" + m.i} x={m.i} stroke={m.label ? markColor(m) : "none"} strokeDasharray="2 3"
            label={<MarkLabel text={m.label} right={m.i > rows.length * 0.85} color={markColor(m)} />} />)}
          {series.map((s, j) => (
            <Bar key={s.key} dataKey={s.get || s.key} stackId="a" fill={`var(${s.color})`} fillOpacity={s.opacity ?? 1} isAnimationActive={false}
              radius={j === series.length - 1 ? [3, 3, 0, 0] : 0} minPointSize={s.minPx}>
              {nowIdx >= 0 ? data.map((r) => r.__i === nowIdx
                ? <Cell key={r.__i} className={"bar-now" + (glow ? " bar-glow g" + (glow % 2) : "")} fillOpacity={0.55} stroke={`var(${s.color})`} strokeDasharray="3 2" strokeWidth={1} />
                : <Cell key={r.__i} />) : null}
            </Bar>
          ))}
          {line ? <Line dataKey={line} stroke="var(--text)" strokeOpacity={0.75} strokeWidth={1.5} strokeDasharray="4 3" dot={false} activeDot={false} isAnimationActive={false} /> : null}
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  );
}

// Pay stacked by source (model jobs, Sandbox, base rewards). When a row knows its models
// (r.models), the tooltip splits model jobs into one line per model.
export function StackChart({ rows, h, ticks, title, label, live, marks, line }) {
  const series = useMemo(() => STACK.map((k) => ({ key: k, color: SRC[k][1] })), []);
  return <Bars rows={rows} series={series} h={h} ticks={ticks} label={label} live={live} marks={marks} line={line} yFmt={axisMoney} tip={(r) => <StackTip r={r} title={title(r)} />} />;
}
function StackTip({ r, title }) {
  const parts = STACK.filter((k) => r[k] > 0).reverse();
  const t = STACK.reduce((s, k) => s + (r[k] || 0), 0);
  const jobs = (k) => k === "sandbox" && r.sandbox_jobs ? ` · ${r.sandbox_jobs.toLocaleString()} job${r.sandbox_jobs > 1 ? "s" : ""}` : k === "inference" && r.inference_jobs ? ` · ${r.inference_jobs.toLocaleString()} jobs` : "";
  const ms = r.models ? Object.entries(r.models).filter(([, v]) => v.jobs > 0).sort((a, b) => b[1].usd - a[1].usd) : [];
  const line = (k) => k === "inference" && ms.length
    ? ms.map(([m, v]) => [modelColor(m), `${modelName(m)} · ${v.jobs.toLocaleString()} job${v.jobs > 1 ? "s" : ""}`, usdSmart(v.usd)])
    : [[SRC[k][1], SRC[k][0] + jobs(k), usdSmart(r[k])]];
  return <TipRows title={title} rows={parts.length ? parts.flatMap(line) : [[null, "No pay", "$0"]]}
    total={parts.length > 1 || r.avg != null ? [r.avg != null ? `Total · 7-day average ${usdSmart(r.avg)}` : "Total", usdSmart(t)] : null} />;
}

// The network-demand strip under Home's 24-hour pay bars (2026-12-09): how busy the model that
// earned each hour was across the whole network. Same Bars, padding and ticks as the pay chart, so
// each strip bar sits under its pay bar. A second chart, not a line on the first: dollars and busy %
// don't share a scale.
const DEMAND_SERIES = [{ key: "busy", color: "--rw" }];
export function DemandStrip({ rows, ticks, h = 84, title, nowT }) {
  return <Bars rows={rows} series={DEMAND_SERIES} h={h} ticks={ticks} steps={1} minMax={100 /* always 0–100%: a quiet day mustn't fill the strip (review, 2026-12-09) */}
    label="Network: share of your model's Macs busy, per hour" yFmt={(v) => Math.round(v) + "%"}
    tip={(r) => <TipRows title={title(r)} rows={[[null, ...demandTip(r, r.t === nowT)]]} />} />;
}

// A tile's sparkline on Home's board (2026-12-09): the shape only, no axes, dots or tooltip.
// Under two values it keeps the height blank so the tiles line up.
export function Spark({ values, color = "--inf", label }) {
  const data = useMemo(() => (values || []).map((v, i) => ({ i, v })), [values]);
  if (data.length < 2) return <div className="spark-gap" aria-hidden="true" />;
  return (
    <div className="spark" role="img" aria-label={label}>
      <ResponsiveContainer width="100%" height={20}>
        <LineChart data={data} margin={{ top: 2, right: 1, bottom: 2, left: 1 }} accessibilityLayer={false}>
          <YAxis hide domain={["dataMin", "dataMax"]} />
          <Line dataKey="v" stroke={`var(${color})`} strokeWidth={1.5} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

// Tokens on an axis or in a tip: 0, 850, 52k, 1.2M
export const tok = (v) => v >= 1e6 ? (v / 1e6).toFixed(v >= 1e7 ? 0 : 1) + "M" : v >= 1e3 ? Math.round(v / 1e3) + "k" : String(Math.round(v));

// Model jobs over time, one stacked color per model (2026-11-17, like BloomGauge's "cents per
// hour"): metric "usd_h" (dollars per hour) or "tok_h" (output tokens per hour). Rows come from
// /api/series; the last bar is still filling, drawn dashed like the other live charts.
export function ModelChart({ rows, models, metric, h, ticks, label, title }) {
  const series = useMemo(() => models.map((m) => ({ key: m, get: (r) => (r[metric] || {})[m] || 0, color: modelColor(m) })), [models, metric]);
  const money = metric === "usd_h";
  const fmtV = (v) => money ? usdSmart(v) + "/h" : tok(v) + "/h";
  return <Bars rows={rows} series={series} h={h} ticks={ticks} label={label} live minMax={money ? 0.001 : 100}
    yFmt={(v, st) => money ? axisMoney(v, st) : tok(v)}
    tip={(r) => {
      const parts = models.filter((m) => ((r[metric] || {})[m] || 0) > 0).reverse();
      const t = parts.reduce((a, m) => a + r[metric][m], 0);
      return <TipRows title={title(r)} rows={parts.length ? parts.map((m) => [modelColor(m), `${modelName(m)}${r.jobs && r.jobs[m] ? ` · ${r.jobs[m].toLocaleString()} job${r.jobs[m] > 1 ? "s" : ""}` : ""}`, fmtV(r[metric][m])]) : [[null, "No model jobs", money ? "$0" : "0"]]}
        total={parts.length > 1 ? ["Total", fmtV(t)] : null} />;
    }} />;
}

// Load (share of a model's Macs busy) over the last 24 hours, one solid line per model, with a
// dashed line in the same color for what's usual at each hour. (2026-11-17)
export function LoadLines({ models, h = 170, label }) {
  const rows = useMemo(() => {
    const n = models.length ? models[0].day.length : 0;
    return Array.from({ length: n }, (_, i) => Object.assign({ t: models[0].day[i].t, __i: i },
      ...models.map((m) => ({ [m.model]: m.day[i].load == null ? null : m.day[i].load * 100, [m.model + "~u"]: m.day[i].usual == null ? null : m.day[i].usual * 100 }))));
  }, [models]);
  const ticks = rows.filter((r) => (rows.length - 1 - r.__i) % 6 === 0).map((r) => r.__i);
  const hourLbl = (i) => i === rows.length - 1 ? "Now" : rows[i] ? new Date(rows[i].t * 1000).toLocaleTimeString([], { hour: "numeric" }) : "";
  return (
    <div className="chart" role="img" aria-label={label}>
      <ResponsiveContainer width="100%" height={h}>
        <LineChart data={rows} margin={{ top: 8, right: 6, bottom: 0, left: 0 }}>
          <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
          <XAxis dataKey="__i" type="category" ticks={ticks} interval={0} tickFormatter={hourLbl} axisLine={{ stroke: "var(--line-2)" }} tickLine={false} tick={AXIS} tickMargin={8} height={24} />
          <YAxis tickFormatter={(v) => Math.round(v) + "%"} axisLine={false} tickLine={false} width={40} tick={AXIS} tickMargin={6} allowDecimals={false} />
          <Tooltip isAnimationActive={false} cursor={{ stroke: "var(--line-2)" }} wrapperStyle={{ zIndex: 3, outline: "none" }}
            content={({ active, payload }) => active && payload && payload.length ? (
              <div className="tipbox"><TipRows title={new Date(payload[0].payload.t * 1000).toLocaleTimeString([], { weekday: "short", hour: "numeric" })}
                rows={models.map((m) => { const r = payload[0].payload; return [modelColor(m.model), modelName(m.model), `${r[m.model] == null ? "—" : r[m.model].toFixed(1) + "%"}${r[m.model + "~u"] == null ? "" : ` · usual ${r[m.model + "~u"].toFixed(1)}%`}`]; })} /></div>) : null} />
          {models.map((m) => <Line key={m.model + "~u"} dataKey={m.model + "~u"} stroke={`var(${modelColor(m.model)})`} strokeOpacity={0.55} strokeDasharray="4 4" strokeWidth={1.5} dot={false} isAnimationActive={false} connectNulls />)}
          {models.map((m) => <Line key={m.model} dataKey={m.model} stroke={`var(${modelColor(m.model)})`} strokeWidth={2} dot={false} isAnimationActive={false} connectNulls />)}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

// One series (balance per day, watts).
export function SimpleBars({ vals, color, h, fmt, ticks, tip, label, padL, steps = 2, minMax }) {
  const rows = useMemo(() => vals.map((v) => ({ v })), [vals]);
  const series = useMemo(() => [{ key: "v", color }], [color]);
  return <Bars rows={rows} series={series} h={h} yFmt={fmt} ticks={ticks} label={label} padL={padL} steps={steps} minMax={minMax} tip={(r) => tip(r.__i)} />;
}

// A network total with your part at the bottom of each bar.
// color: the kind of work, as everywhere (green Sandbox, purple model jobs).
export function OverlayBars({ rows, total, part, h, fmt, ticks, tip, label, color = "--inf" }) {
  const series = useMemo(() => [
    { key: "ours", get: (r) => r[part] || 0, color, minPx: (v) => (v > 0 ? 2 : 0) },
    { key: "rest", get: (r) => Math.max(0, (r[total] || 0) - (r[part] || 0)), color: "--rw", opacity: 0.5 },
  ], [total, part, color]);
  return <Bars rows={rows} series={series} h={h} yFmt={fmt} ticks={ticks} label={label} padL={44} tip={tip} />;
}

// Live line (Liveline): pay rate in $/h over the last hour, or model jobs per minute when the
// pay feed is down. Canvas, scrolls with the clock, eases to each 15 s update.
export function LiveLine({ points, value, color, fmt, label }) {
  const visible = useVisible();
  const accent = useMemo(() => cssv(color) || "#6a5cf0", [color]); // eslint-disable-line react-hooks/exhaustive-deps
  const tfmt = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return (
    <div className="livewrap" role="img" aria-label={label}>
      <Liveline data={points} value={value} theme="dark" color={accent} window={3600} grid badge badgeVariant="minimal" badgeTail={false}
        momentum={false} pulse fill scrub formatValue={fmt} formatTime={tfmt} paused={!visible} lineWidth={2} />
    </div>
  );
}

// Crowded vs open (2026-12-09): each model is a dot, x = Macs loaded (log), y = share of them busy.
// Colour = Darkbloom's status; Crowded is a hollow ring so it recedes. Names only for yours and
// the top 3 by yield (narrow: yours only); the rest by tooltip. Colours checked with the dataviz
// validator in light and dark (--chart-open / --chart-ok).
const STATUS_NAME = { needs_machines: "Needs Macs", balanced: "Balanced", crowded: "Crowded" };
const KIND_FILL = { open: "var(--chart-open)", ok: "var(--chart-ok)", crowded: "none", other: "var(--faint)" };
function ScatterDot({ cx, cy, payload: p }) {
  if (cx == null || cy == null) return null;
  const hollow = p.kind === "crowded";
  const left = p.side === "left", show = p.label;
  return (
    <g>
      <circle cx={cx} cy={cy} r={12} fill="transparent" />
      {p.yours ? <circle cx={cx} cy={cy} r={9} fill="none" stroke="var(--text)" strokeWidth={2} /> : null}
      {/* a status this page doesn't know: a small gray dot, in no legend group (2026-12-09) */}
      <circle cx={cx} cy={cy} r={hollow ? 4 : p.kind === "other" ? 3 : 5} fill={KIND_FILL[p.kind]} stroke={hollow ? "var(--faint)" : "var(--card)"} strokeWidth={2} />
      {show ? <text x={left ? cx - 13 : cx + 13} y={cy + 4} textAnchor={left ? "end" : "start"} fill="var(--muted)" fontSize={11}>{p.name}</text> : null}
    </g>
  );
}

export function SupplyScatter({ models, h = 260, narrow = false }) {
  const pts = useMemo(() => scatterPoints(models, { narrow }), [models, narrow]);
  const xMax = useMemo(() => scatterXMax(pts), [pts]);
  const xt = [1, 10, 100, 1000, 10000].filter((t) => t <= xMax);
  if (!pts.length) return null;
  const swatch = (k) => k === "crowded"
    ? { background: "none", border: "2px solid var(--faint)", borderRadius: "50%", width: 9, height: 9, boxSizing: "border-box" }
    : { background: KIND_FILL[k], borderRadius: "50%", width: 9, height: 9 };
  return (
    <>
      <div className="chart" role="img" aria-label="Models by Macs loaded and share busy" style={{ position: "relative" }}>
        <ResponsiveContainer width="100%" height={h}>
          <ScatterChart margin={{ top: 12, right: 12, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--line)" />
            <XAxis dataKey="x" type="number" scale="log" domain={[1, xMax]} ticks={xt} tickFormatter={(v) => v.toLocaleString()} axisLine={{ stroke: "var(--line-2)" }} tickLine={false} tick={AXIS} tickMargin={8} height={36}
              label={{ value: "Macs loaded", position: "insideBottom", offset: -2, fill: "var(--faint)", fontSize: 11 }} />
            <YAxis dataKey="y" type="number" domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(v) => v + "%"} axisLine={false} tickLine={false} width={40} tick={AXIS} tickMargin={6} />
            <ZAxis range={[80, 80]} />
            <Tooltip isAnimationActive={false} cursor={false} wrapperStyle={{ zIndex: 3, outline: "none" }}
              content={({ active, payload }) => { const p = active && payload && payload[0] && payload[0].payload; return p ? (
                <div className="tipbox"><TipRows title={p.name + (p.yours ? " · yours" : "")} rows={[
                  [null, "Status", STATUS_NAME[p.status] || p.status],
                  [null, "Macs loaded", p.x.toLocaleString()], [null, "Busy", p.y + "%"],
                  [null, "Yield", p.yield_h == null ? "—" : usdSmart(p.yield_h) + "/h"]]} /></div>) : null; }} />
            {/* Corner words inside the plot, drawn behind the dots (2026-12-09: as page text they sat on top of them) */}
            <ReferenceArea x1={1} x2={xMax} y1={0} y2={100} fill="none" stroke="none" ifOverflow="hidden"
              zIndex={-50} label={{ value: "Work waiting", position: "insideTopLeft", fill: "var(--faint)", fontSize: 11, offset: 8, zIndex: -50 }} />
            <ReferenceArea x1={1} x2={xMax} y1={0} y2={100} fill="none" stroke="none" ifOverflow="hidden"
              zIndex={-50} label={{ value: "Mostly idle", position: "insideBottomRight", fill: "var(--faint)", fontSize: 11, offset: 8, zIndex: -50 }} />
            {["other", "crowded", "ok", "open"].map((k) => (
              <Scatter key={k} name={KIND_LABEL[k]} data={pts.filter((p) => p.kind === k)} isAnimationActive={false}
                shape={(props) => <ScatterDot {...props} />} />
            ))}
          </ScatterChart>
        </ResponsiveContainer>
      </div>
      <div className="legend" style={{ marginTop: 6 }}>
        {["open", "ok", "crowded"].map((k) => <span key={k}><i style={swatch(k)} />{KIND_LABEL[k]}</span>)}
      </div>
    </>
  );
}

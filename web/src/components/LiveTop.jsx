// The live panels at the top of Sandbox and System, in the style of Home's (2026-12-23).
// What they say comes from lib/livetops.js.
import { MAC } from "../lib/mac.js";
import { useEffect, useState } from "react";
import { usd, usdSmart, num, tm, dshort, mins, plural, srvNow, hourName, MODEL_NAMES } from "../lib/format.js";
import { slotCards, jobLanes, jobAt, payCheck, driveRows, machineView, dayOf, osName } from "../lib/livetops.js";
import { activity } from "../lib/activity.js";
import { freshLive } from "../lib/board.js";
import { SimpleBars, TipRows } from "./Charts.jsx";
import { IDot } from "./ui.jsx";

function useNow(fast) {
  const [, tick] = useState(0);
  useEffect(() => { const id = setInterval(() => { if (!document.hidden) tick((x) => x + 1); }, fast ? 1000 : 10000); return () => clearInterval(id); }, [fast]);
  return srvNow();
}
const Feed = ({ on }) => <span className={"lv-feed" + (on ? "" : " off")}>{on ? "Live" : "Not live"}</span>;

export function SandboxLive({ s, live }) {
  const now = useNow(!!(live && live.sandbox && live.sandbox.running)), L = freshLive(live, now), S = L && L.sandbox;
  const st = s.state || {}, accepting = st.accepting !== false;
  const lastSb = Math.max((L && L.pay && L.pay.last_sandbox && L.pay.last_sandbox.t) || 0, (s.payments && s.payments[0] && s.payments[0].t) || 0);
  const a = activity(live, now, { accepting, lastSb }), lane = a.lanes.find((l) => l.key === "sb"), on = a.kind === "sandbox";
  const cards = slotCards({ slots: st.slots, S, payments: s.payments, types: s.by_type, accepting, now });
  const lanes = jobLanes({ payments: s.payments, S, now });
  const [at, setAt] = useState(null);
  const read = (i) => (e) => { const r = e.currentTarget.getBoundingClientRect(); const j = jobAt(lanes[i].jobs, ((e.clientX - r.left) / r.width) * 100); setAt(j ? { os: lanes[i].os, key: j.key } : null); };
  const sel = at && lanes.find((l) => l.os === at.os).jobs.find((j) => j.key === at.key), ticks = [24, 18, 12, 6].map((h) => now - h * 3600);
  const n = lanes[0].n + lanes[1].n;
  return (
    <section className={"card mb lv" + (on ? " run" : "")} aria-label="Sandbox right now">
      <div className="lv-h"><div><div className="lv-big" aria-live="polite">{!L ? "Not live right now" : on ? a.head : accepting ? "Ready for a job" : "Not taking jobs"}</div>
        <div className="small muted">{!L ? "The live feed isn't connected. The rest is from the last 5-minute check." : on ? (S.phase === "draining" ? "Model answers are finishing first" : `Model jobs are paused until ${S.jobs > 1 ? "they're" : "it's"} done`) : st.detail && !accepting ? st.detail : lane ? lane.text.replace(/^Ready, no job now( · )?/, "").replace(/^last /, "Last job ") : ""}</div></div><Feed on={!!L} /></div>
      {cards.length ? <div className="lv-slots" style={{ "--n": cards.length }}>{cards.map((c) => (
        <div key={c.key} className={"lv-slot" + (c.on ? " on" : "")}><div className="lv-l"><i aria-hidden="true" />{c.name}<em>{c.on ? "Running" : ""}</em></div>
          <div className="lv-v">{c.big}</div><div className="lv-bar">{c.pct != null ? <i style={{ width: c.pct + "%" }} /> : null}</div><div className="small muted">{c.text}</div></div>))}</div> : null}
      <div className="lv-lanes">
        <div className="lv-lh"><span>Last 24 hours</span><span className="aside">{sel ? `${sel.type} · ${tm(sel.start)} to ${sel.now ? "now" : tm(sel.end)} · ${mins(sel.end - sel.start)}${sel.usd != null ? ` · ${usdSmart(sel.usd)}` : ""}` : `${plural(n, "job")} · ${usd(lanes[0].usd + lanes[1].usd)}`}</span></div>
        {lanes.map((l, i) => (
          <div className="lv-lane" key={l.os}><span>{l.name}</span>
            <div className="lv-track" role="img" aria-label={`${l.name}: ${plural(l.n, "job")} in the last 24 hours, ${usd(l.usd)}`} onPointerDown={read(i)} onPointerMove={read(i)} onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(null); }}>
              {l.jobs.map((j) => <i key={j.key} className={(j.now ? "now" : "") + (sel === j ? " sel" : "")} style={{ left: j.left + "%", width: `max(3px, ${j.width}%)` }} />)}</div>
            <b>{plural(l.n, "job")}<small>{usd(l.usd)}</small></b></div>))}
        <div className="lv-lane lv-ax" aria-hidden="true"><span /><div>{ticks.map((t) => <span key={t}>{hourName(new Date(t * 1000).getHours())}</span>)}<span>Now</span></div><b /></div>
      </div>
    </section>
  );
}

// What each type of job pays, when they come, and whether they were all paid.
export function SandboxPay({ s }) {
  const T = (s.by_type || []).filter((t) => t.jobs), H = s.by_hour || [], days = s.by_days, P = payCheck(s.pay_check, srvNow());
  if (!T.length) return null;
  const all = T.reduce((a, t) => a + t.usd, 0), best = T.length > 1 && T.every((t) => t.usd_per_hour) ? T.slice().sort((a, b) => b.usd_per_hour - a.usd_per_hour) : null;
  const tot = H.map((x) => x.macos + x.linux), top = tot.indexOf(Math.max(...tot));
  return (
    <div className="grid g2e">
      <div className="card"><h2><span>Pay by job type</span><span className="aside">last {plural(days, "day")}</span></h2>
        <div className="lv-types">{T.map((t) => (
          <div key={t.os} className="lv-type"><div className="lv-tr"><b>{osName(t.os)}</b><span className="num">{usd(t.usd)}</span></div>
            <div className="bar" style={{ height: 8 }}><div style={{ width: `${all > 0 ? Math.max(1, (t.usd / all) * 100) : 0}%`, background: "var(--sb)" }} /></div>
            <div className="lv-kv"><span><b>{num(t.jobs)}</b>jobs</span><span><b>{usdSmart(t.avg_usd)}</b>per job</span><span><b>{t.usd_per_hour != null ? usd(t.usd_per_hour) : "—"}</b>per hour</span><span><b>{t.mid_min != null ? mins(t.mid_min * 60) : "—"}</b>typical length</span></div></div>))}</div>
        {best && best[0].usd_per_hour > best[1].usd_per_hour * 1.1 ? <p className="card-foot">An hour of {osName(best[0].os)} work pays {((r) => (r >= 3 ? Math.round(r) : r.toFixed(1)))(best[0].usd_per_hour / best[1].usd_per_hour)} times an hour of {osName(best[1].os)}.</p> : null}
        {P ? <div className="lv-paid"><IDot cls={P.ok ? "ok" : "warn"} style={{ marginRight: 8 }} />{P.text}
          {P.ids.length ? <details><summary>Job IDs without a payment</summary>{P.ids.map((x) => <div key={x.id} className="mono">{dshort(x.t)} {tm(x.t)} · {x.id}</div>)}</details> : null}</div> : null}
      </div>
      <div className="card"><h2><span>Pay by hour of the day</span><span className="aside">an average day, last {plural(days, "day")}</span></h2>
        {H.length ? <><SimpleBars vals={tot} color="--sb" h={190} fmt={(v) => usd(v)} label="Average Sandbox pay for each hour of the day"
          ticks={[0, 6, 12, 18, 23].map((h) => [h, hourName(h)])} tip={(i) => <TipRows title={`${hourName(i)} to ${hourName((i + 1) % 24)}`} rows={[["--sb", "macOS", usdSmart(H[i].macos)], ["--sb", "Linux", usdSmart(H[i].linux)], [null, "Jobs", H[i].jobs]]} />} />
          <p className="card-foot">Busiest: {hourName(top)} to {hourName((top + 1) % 24)}, about {usd(tot[top])} a day.</p></> : <div className="empty">Not enough jobs yet.</div>}
      </div>
    </div>
  );
}

function Mini({ rows, fmt, label }) {
  if (!rows.length) return <div className="lv-mini empty">Its chart fills in as readings come.</div>;
  return <div className="lv-mini"><SimpleBars vals={rows.map((r) => r.v)} h={76} color="--rw" label={label} fmt={fmt} padL={44} steps={1}
    ticks={[[0, tm(rows[0].t)], [rows.length - 1, "Now"]]} tip={(i) => <TipRows title={tm(rows[i].t)} rows={[["--rw", label, fmt(rows[i].v)]]} />} /></div>;
}

export function MachineLive({ s, live }) {
  const now = useNow(false), L = freshLive(live, now), M = L && L.machine, v = machineView(M);
  const loaded = M && !M.error ? (M.warm || []).map((m) => MODEL_NAMES[m] || m) : null;
  const a = activity(live, now, { loaded, accepting: (s.sandbox || {}).accepting !== false }), hist = (s.power && s.power.history) || [], P = s.power || {};
  if (!v) return (
    <section className="card mb lv"><div className="lv-h"><div><div className="lv-big">Not live right now</div><div className="small muted">{L && M && M.error ? "This Mac's readings can't be read. The next try is in a few seconds." : "The live feed isn't connected. The rest is from the last 5-minute check."}</div></div><Feed on={false} /></div></section>);
  const D = driveRows(M.drives, s.disk_writes), up = M.connected_since ? now - M.connected_since : null;
  const conn = up == null ? "" : up >= 86400 ? `${Math.floor(up / 86400)} d ${Math.floor((up % 86400) / 3600)} h` : mins(up);
  const head = (name, x) => <div className="lv-l">{x && x.tone ? <IDot cls={x.tone} style={{ marginRight: 8 }} /> : null}{name}</div>;
  return (
    <section className={"card mb lv" + (a.kind === "sandbox" ? " run" : a.kind === "model" ? " run inf" : "")} aria-label="This Mac right now">
      <div className="lv-h"><div><div className="lv-big" aria-live="polite">{a.head || "This Mac"}</div>
        <div className="small muted">{M.connected ? `Connected to Darkbloom${conn ? ` for ${conn}` : ""}` : <span style={{ color: "var(--bad)" }}>Not connected to Darkbloom</span>} · {MAC.chip ? `${MAC.chip}, ` : ""}{M.cores} cores, {M.total_gb} GB</div></div><Feed on /></div>
      <div className="lv-gauges">
        <div className="lv-g">{head("Heat", v.heat)}{v.heat ? <><div className="lv-v">{v.heat.big}<small>{v.heat.unit}</small></div><div className="lv-bar"><i className={v.heat.tone} style={{ width: v.heat.pct + "%" }} /></div><div className="small muted">{[v.heat.note, v.heat.sub].filter(Boolean).join(" · ")}</div></> : <div className="empty">No reading.</div>}
          <Mini rows={dayOf(hist, "chip_c", now)} label="Chip heat" fmt={(x) => Math.round(x) + "°"} /></div>
        <div className="lv-g">{head("Power", null)}{v.power ? <><div className="lv-v">{v.power.big}<small>W</small></div><div className="lv-bar"><i style={{ width: Math.min(100, v.power.big / 2.5) + "%" }} /></div><div className="small muted">{P.cost_day != null && P.watts_avg24 != null ? `About ${usd(P.cost_day)} a day` : ""}</div></> : <div className="empty">No reading.</div>}
          <Mini rows={dayOf(hist, "mac_w", now)} label="Power" fmt={(x) => Math.round(x) + " W"} /></div>
        <div className="lv-g">{head("Memory", v.memory)}{v.memory ? <><div className="lv-v">{v.memory.big}<small>{v.memory.unit}</small></div><div className="lv-bar"><i className="inf" style={{ width: v.memory.model + "%" }} /><i style={{ width: v.memory.other + "%" }} /></div><div className="small muted">{v.memory.note}</div></> : <div className="empty">No reading.</div>}
          <div className="lv-rows">{v.chips.map(([k, x]) => <div key={k}><span>{k}</span><div className="lv-bar"><i className={k === "GPU" && a.kind === "model" ? "inf" : ""} style={{ width: Math.min(100, x) + "%" }} /></div><b>{Math.round(x)}%</b></div>)}
            {v.memory && v.memory.sub ? <div className="small muted lv-one">{v.memory.sub}</div> : null}</div></div>
        <div className="lv-g">{head("Drives", null)}<div className="lv-drives">{D.length ? D.map((d) => <div key={d.key}><div className="lv-tr"><b>{d.tone ? <IDot cls={d.tone} style={{ marginRight: 7 }} /> : null}{d.name}</b><span className="num">{d.val}</span></div><div className="lv-bar"><i className={d.tone} style={{ width: d.pct + "%" }} /></div><div className="small muted">{d.note}</div></div>) : <div className="empty">No reading yet.</div>}</div></div>
      </div>
      <div className="lv-foot"><span><b>{num(M.running)}</b> answering now{M.waiting ? `, ${num(M.waiting)} waiting` : ""}</span><span><b>{num(M.requests)}</b> jobs since Darkbloom started</span><span><b>{num(M.cancelled)}</b> ended early</span>{M.ups && M.ups.status ? <span><b>{M.ups.status === "On mains" ? "Mains power" : M.ups.status}</b>{M.ups.runtime_min != null ? ` · battery lasts ${M.ups.runtime_min} min` : ""}</span> : null}</div>
    </section>
  );
}

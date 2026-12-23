// The top of Home (2026-12-23): the Studio and the network as a live 3D scene, one screen tall. What it says comes from lib/room.js, the drawing from room/scene.js.
import { MAC } from "../lib/mac.js";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { usd, num, srvNow, mins, tm, ymdLocal } from "../lib/format.js";
import { useFile } from "../lib/data.js";
import { Details } from "../components/ui.jsx";
import { roomView, newPay, jobUsd } from "../lib/room.js";
import { createScene } from "../room/scene.js";

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const cents = (v) => (v == null ? "—" : v > 0 && v < 1 ? usd(v, 3) : usd(v));

// The drawing beside a close-up. Only for the two problems whose parts the dashboard really knows.
function diagram(a, m) {
  const T = 'font-family="ui-monospace,Menlo,monospace" font-size="8.6" letter-spacing=".7" fill="var(--dim)"', nm = esc(m.name.toUpperCase());
  if (a.id === "approved") return `<svg viewBox="0 0 236 84" aria-hidden="true"><g fill="none" stroke-width="1">
<rect x=".5" y="4.5" width="90" height="22" stroke="var(--dim)"/><rect x="145.5" y="4.5" width="90" height="22" stroke="var(--hot)"/>
<path d="M91 15.5h54" stroke="var(--hot)" stroke-dasharray="2 3"/><path d="M114 11.5l8 8m0-8l-8 8" stroke="var(--hot)" stroke-width="1.5"/>
${m.since != null ? '<path d="M0 62.5h236" stroke="var(--faint)"/><path d="M91.5 57v14M235.5 57v14" stroke="var(--ink)"/><path d="M92 62.5h143" stroke="var(--hot)" stroke-width="3"/>' : ""}</g>
<g ${T}><text x="45.5" y="18.5" text-anchor="middle" fill="var(--ink)">DARKBLOOM</text><text x="190.5" y="18.5" text-anchor="middle" fill="var(--hot)">${nm}</text><text x="118" y="38" text-anchor="middle" fill="var(--hot)">REFUSED</text>
${m.since != null ? `<text x="91.5" y="81" text-anchor="middle">LAST JOB</text><text x="236" y="81" text-anchor="end">NOW</text><text x="163.5" y="53" text-anchor="middle" fill="var(--hot)">NO JOBS ${esc(mins(m.since).toUpperCase())}</text>` : ""}</g></svg>`;
  if (a.id === "loaded") {
    const n = m.slots.length, w = n ? (102 - (n - 1) * 6) / n : 0;
    return `<svg viewBox="0 0 236 84" aria-hidden="true"><g fill="none" stroke-width="1">${m.slots.map((s, k) => `<rect x="${(0.5 + k * (w + 6)).toFixed(1)}" y="4.5" width="${w.toFixed(1)}" height="22" stroke="var(--faint)"/>`).join("")}
<rect x=".5" y="32.5" width="102" height="34" stroke="var(--hot)" stroke-dasharray="3 3"/></g>
<g ${T}>${m.slots.map((s, k) => `<text x="${(0.5 + k * (w + 6) + w / 2).toFixed(1)}" y="18.5" text-anchor="middle">${s.startsWith("mac") ? "MAC" : "LNX"}</text>`).join("")}
<text x="51.5" y="52.5" text-anchor="middle" fill="var(--hot)">EMPTY</text><text x="0" y="80">FROM ABOVE</text><text x="118" y="22">MODEL BAY</text><text x="118" y="33" fill="var(--hot)">NOTHING LOADED</text></g></svg>`;
  }
  return "";
}

const ringWords = (r, fresh) => (!r ? "" : r.busy != null ? `${num(r.busy)} of ${num(r.n)} Macs busy` : `${num(r.n)} Macs${fresh ? "" : " · not checked lately"}`);
const macWords = (m) => (m.words ? m.words : m.link === "unknown" ? "not heard from" : m.link === "down" ? "no jobs coming" : m.act === "sandbox" ? "running Sandbox" : m.model === "none" ? "no model loaded" : m.model === "paused" ? (m.act === "loading" ? "model reloading" : "model paused") : m.act === "model" ? "running model jobs" : "waiting for jobs");

export default function Room({ home, live }) {
  const sandbox = useFile("sandbox"), market = useFile("market");
  const [opened] = useState(() => Date.now());
  const [, tick] = useState(0);
  const running = !!(live && live.sandbox && live.sandbox.running);
  useEffect(() => { const id = setInterval(() => { if (!document.hidden) tick((x) => x + 1); }, running ? 1000 : 5000); return () => clearInterval(id); }, [running]);
  const nowS = srvNow(), v = roomView({ home, live, sandbox, market, nowS, today: ymdLocal(new Date()), waited: (Date.now() - opened) / 1000 });

  // ---- the camera: an overview, a part of the Studio, or one alert (by key, so it survives a refresh)
  const [cam, setCam] = useState("over"), [selKey, setSel] = useState(null);
  const sel = v.alerts.findIndex((a) => a.key === selKey), picked = sel >= 0 ? sel : null;
  const want = selKey && picked == null ? "over" : cam;      // the alert went away: back to the overview
  const root = useRef(null), stage = useRef(null), scene = useRef(null);
  useEffect(() => {
    const s = scene.current = createScene(root.current, stage.current, v.macs.length);
    return () => { scene.current = null; s.destroy(); };
  }, [v.macs.length]); // eslint-disable-line react-hooks/exhaustive-deps

  // ---- hand the scene what changed, only when it did
  const sceneView = { macs: v.macs, net: v.net, alerts: v.alerts.map((a) => ({ ...a, svg: diagram(a, v.macs[a.mac]) })) };
  const words = { ra: ringWords(v.net.model, v.net.fresh), rb: ringWords(v.net.sandbox, v.net.fresh), macs: v.macs.map(macWords) };
  const key = JSON.stringify([sceneView, words]);
  useEffect(() => { scene.current.set(sceneView, words); }, [key, v.macs.length]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { scene.current.look(want, picked, 0); }, [want, picked, v.macs.length]);
  const shape = [v.mode, v.alerts.map((a) => a.key).join(), v.ok.list.length].join("|");
  useLayoutEffect(() => { if (scene.current) scene.current.refit(); }, [shape]);

  // ---- a spark for each job as it is paid
  const seen = useRef(null), recent = live && live.pay && live.pay.ok ? live.pay.recent : null;
  useEffect(() => {
    if (!recent) return;
    const r = newPay(recent, seen.current); seen.current = r.seen;
    // pay can trail its job: with the link down, nothing should look like a new job arriving
    // several Macs: a model job lands on its own Mac; a Sandbox job on none, since nobody says whose it was
    const macOf = (j) => (j.mac ? v.macs.findIndex((m) => m.name === j.mac) : -1);
    if (r.jobs.length && v.macs[0].link === "ok") scene.current.jobs(r.jobs.filter((j) => !v.rowsMacs.length || macOf(j) >= 0).map((j) => ({ kind: j.kind, mac: Math.max(0, macOf(j)), label: j.usd > 0 ? "+" + jobUsd(j.usd) : "", slot: 1 + Math.max(0, v.macs[0].slots.findIndex((s) => j.name && j.name.toLowerCase().includes("linux") ? s.startsWith("Linux") : s.startsWith("macOS"))) })));
  }, [recent]); // eslint-disable-line react-hooks/exhaustive-deps

  const show = (c, k = null) => {
    setCam(c); setSel(k);
    if (window.innerWidth <= 1060) stage.current.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "center" });
  };
  const first = v.mode === "problem" ? v.alerts.find((a) => a.level === "bad") || v.alerts[0] : null;
  const age = v.asOf != null ? Math.max(0, nowS - v.asOf) : null;

  // ---- pay per hour
  const [hour, setHour] = useState(null);
  const at = v.hours.find((h) => h.t === hour) || v.hours[v.hours.length - 1];
  const strip = useMemo(() => v.hours, [JSON.stringify(v.hours)]); // eslint-disable-line react-hooks/exhaustive-deps
  const hourTxt = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric" });

  const legend = (
    <div className="rm-legend">
      <div className="short">Your Mac glows <b className="inf">purple</b> for model jobs, <b className="sb">green</b> for Sandbox. The rings are everyone's Macs: lit means busy. A spark to it is a job of yours, paid.</div>
      <div className="long"><i className="two" /><span>Your Mac glows <b className="inf">purple</b> for model jobs, <b className="sb">green</b> for Sandbox.</span></div>
      {v.net.model ? <div className="long"><i style={{ background: "var(--inf)" }} /><span>Inner ring: everyone's Macs with your model. Lit: busy.</span></div> : null}
      {v.net.sandbox ? <div className="long"><i style={{ background: "var(--sb)" }} /><span>Outer ring: everyone's Sandbox Macs. The empty pad is yours.</span></div> : null}
      <div className="long"><i style={{ background: "var(--ink)", borderRadius: "50%" }} /><span>A spark to your Mac: a job of yours, paid.</span></div>
      <div className="deco">Not data: positions, which Macs are lit (counts are real), other Macs' sparks, the hall.</div>
    </div>
  );
  return (
    <div className="room" ref={root} data-state={v.mode} data-many={v.alerts.length > 2 ? "" : undefined} data-multi={v.rowsMacs.length ? "" : undefined}>
      <div className="rm-stage" ref={stage} />
      {first ? (
        <div className="rm-alertbar" role="alert"><span className="rm-pulse" /><span className="big">{first.title}</span><span className="fix">{first.fix ? <><b>Fix:</b> {first.fix}</> : first.detail}</span>
          {first.cam ? <button onClick={() => show(first.cam, first.key)}>Show me</button> : null}</div>
      ) : null}

      <div className="rm-left">
        <section className="rm-card rm-glass rm-hero">
          <div className="rm-hd rm-hd0"><span className="rm-lbl">{MAC.name === "Studio" ? "Your Studio" : MAC.name} now</span><span className={"rm-feed" + (v.live ? "" : " off")}>{v.live ? `Live${age >= 10 ? ` · ${mins(age)} ago` : ""}` : age == null ? "No data" : `Not live · ${mins(age)} old`}</span></div>
          <div className="rm-now-h" aria-live="polite">{v.head}</div>{v.mode === "problem" || !v.act.lanes.length ? <div className="rm-now-s">{v.sub}</div> : null}
          {v.act.lanes.length ? <div className="rm-lanes">{v.act.lanes.map((l) => (
            <div key={l.key} className={`rm-lane ${l.key}${l.on ? " on" : ""}`}><i aria-hidden="true" /><b>{l.name}</b><em>{l.on ? "Running" : "Off"}</em><span>{l.text}</span></div>))}</div> : null}
          <div className="rm-lbl" style={{ marginTop: 18 }}>{v.rowsMacs.length ? "Today, all Macs" : "Today"}</div>
          <div className="rm-today">{usd(v.money.total)}</div>
          {v.money.share != null ? <div className="rm-split"><i style={{ width: v.money.share + "%", background: "var(--sb)" }} /><i style={{ width: 100 - v.money.share + "%", background: "var(--inf)" }} /></div> : null}
          {v.money.sandbox != null ? <div className="rm-splitl"><span className="rm-sq" style={{ background: "var(--sb)" }} /><span className="rm-num">{usd(v.money.sandbox)}</span> Sandbox &nbsp; <span className="rm-sq" style={{ background: "var(--inf)" }} /><span className="rm-num">{usd(v.money.models)}</span> models</div> : null}
          <div className="rm-now-s" style={{ marginTop: 6 }}>{v.money.note}</div>
        </section>
        <section className="rm-card rm-glass rm-money">
          <div className="rm-lbl">Money</div>
          <div className="rm-kv">{v.rows.flatMap(([k, val, hot]) => [<span key={k}>{k}</span>, <span key={k + "v"} className={hot ? "hot" : ""}>{val}</span>])}</div>
          {v.payoff ? <><div className="rm-prog"><i style={{ width: v.payoff.pct + "%" }} /></div><div className="rm-now-s">{v.payoff.text}</div></> : null}
        </section>
        <section className="rm-card rm-glass" id="rm-legend">
          <div className="rm-lbl">Reading the scene</div>
          {legend}
        </section>
      </div>

      <div className="rm-right">
        <section className="rm-card rm-glass" id="rm-alerts">
          <div className="rm-hd"><span className={"rm-lbl" + (v.mode === "problem" ? " rm-needs" : v.needs ? " rm-amber" : "")}>Needs you{v.needs ? ` · ${v.needs}` : ""}</span>{want !== "over" ? <button onClick={() => show("over")}>Overview</button> : null}</div>
          {v.alerts.map((a) => {
            const body = <><b>{a.title}</b>{a.detail ? <span className="d">{a.detail}</span> : null}{a.fix ? <span><em>Fix:</em> {a.fix}</span> : null}</>;
            return a.cam ? <button key={a.key} className={"rm-alert " + a.level} aria-pressed={a.key === selKey} onClick={() => show(a.cam, a.key)}>{body}<span className="go">{a.key === selKey ? "● shown in the scene" : "Show me →"}</span></button>
              : <div key={a.key} className={"rm-alert " + a.level}>{body}</div>;
          })}
          {!v.needs ? <><div className="rm-state">{v.ok.known ? "Nothing" : "Not known yet"}</div><div className="rm-now-s">{v.ok.text}</div>
            <ul className="rm-ok-list">{v.ok.list.map((x) => <li key={x}>{x}</li>)}</ul></> : null}
        </section>
        {v.rowsMacs.length ? (
          <section className="rm-card rm-glass" id="rm-macs">
            <div className="rm-lbl">Your Macs</div>
            <div className="rm-now-s" style={{ marginTop: 6 }}>{v.macsHead}</div>
            {v.rowsMacs.map((r) => <div key={r.key} className="rm-mrow" data-k={r.kind}><i /><b>{r.name}</b><span className={r.kind === "down" ? "rm-needs" : ""}>{r.words}</span></div>)}
          </section>) : null}
        {MAC.sandbox ? <Card id="rm-sbx" title={v.rowsMacs.length ? `Sandbox · ${MAC.name}` : "Sandbox"} run={v.act.lanes.some((l) => l.key === "sb" && l.on) ? "sb" : null} c={v.sbx} onShow={() => show("slots")} /> : null}
        <Card id="rm-mdl" title={v.rowsMacs.length ? `Model · ${MAC.name}` : "Model"} run={v.act.lanes.some((l) => l.key === "inf" && l.on) ? "inf" : null} c={v.mdl} onShow={() => show("core")} />
      </div>

      <footer className="rm-strip rm-glass">
        <div className="rm-strip-h"><span className="rm-lbl">Pay per hour · last 24 hours</span><Details className="rm-how" title="Reading the scene" side="top" body={legend}>How to read this ⓘ</Details>
          <span className="rm-read">{at ? `${at.now ? "This hour so far" : `${hourTxt(at.t)} to ${hourTxt(at.t + 3600)}`} · Sandbox ${usd(at.sb)} · models ${cents(at.inf)}${at.mark ? ` · ${at.mark.notes[0]}` : ""}` : "No pay data yet"}</span></div>
        <div className="rm-sg"><div className="rm-rowl"><span>Sandbox<br />to {usd(v.maxSb)}</span><span>Models<br />to {cents(v.maxInf)}</span></div>
          <Hours rows={strip} maxSb={v.maxSb} maxInf={v.maxInf} sel={at && at.t} onPick={setHour} label={hourTxt} />
          <span /><div className="rm-axis">{[0, 6, 12, 18].map((i) => strip[i] ? <span key={i}>{hourTxt(strip[i].t)}{i === 0 ? " " + new Date(strip[i].t * 1000).toLocaleDateString([], { weekday: "short" }) : ""}</span> : null)}{strip.length ? <span>{strip[strip.length - 1].now ? "Now" : hourTxt(strip[strip.length - 1].t)}</span> : null}</div></div>
      </footer>
    </div>
  );
}

function Card({ id, title, run, c, onShow }) {
  return (
    <section className="rm-card rm-glass" id={id} data-run={run || undefined}>
      <div className="rm-hd"><span className="rm-lbl">{title}</span><button onClick={onShow} aria-label={`Show the ${title} in the scene`}>Show</button></div>
      <div className={"rm-state" + (c.bad ? " rm-needs" : "")}>{c.state}</div>
      <div className="rm-kv">{c.rows.flatMap(([k, val]) => [<span key={k}>{k}</span>, <span key={k + "v"}>{val}</span>])}</div>
    </section>
  );
}

function Hours({ rows, maxSb, maxInf, sel, onPick, label }) {
  const pc = (v, m) => (m > 0 ? Math.max(0, Math.min(100, v / m * 100)) : 0) + "%";
  return (
    <div className="rm-hours">
      {rows.map((r) => (
        <button key={r.t} className={(r.now ? "cur" : "") + (r.t === sel ? " picked" : "")} onClick={() => onPick(r.now ? null : r.t)}
          aria-label={`${label(r.t)}: Sandbox ${usd(r.sb)}, models ${cents(r.inf)}${r.mark ? `. ${r.mark.notes.join(". ")}` : ""}`}>
          <span><i style={{ height: pc(r.sb, maxSb) }} /></span><span><i style={{ height: pc(r.inf, maxInf) }} /></span>
        </button>
      ))}
      {rows.map((r, i) => (r.mark && r.mark.label ? <div key={"m" + r.t} className={`rm-mark ${r.mark.tone}${i > rows.length * 0.75 ? " left" : ""}`} style={{ left: (i + 0.5) / rows.length * 100 + "%" }}><span>{r.mark.label}</span></div> : null))}
    </div>
  );
}

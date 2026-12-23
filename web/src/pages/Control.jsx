import { useScores } from "../lib/scores.js";
import { modelName, modelColor, usdSmart } from "../lib/format.js";
import { useState } from "react";
import { KpiRow } from "../components/Board.jsx";
import { controlTiles } from "../lib/tiles.js";
import { useFile } from "../lib/data.js";
import { num, tm, dshort, ago } from "../lib/format.js";
import { Dot, IDot, PageHeader, Badge, Banner } from "../components/ui.jsx";
import { ModelSelect } from "../components/ModelSelect.jsx";
import { MAC, here } from "../lib/mac.js";
import { servedModel } from "../lib/models.js";

// "Nov 16" over "9:53 PM": narrow enough for a phone row (the weekday made the table overflow)
const when = (t) => <>{new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" })}<div className="faint small">{new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}</div></>;

// The address the buttons work at, from settings.json
const HOST = (MAC.address || "").replace(/^https?:\/\//, "").replace(/\/.*$/, "");

export default function Control({ data: c, ctl, live: L }) {
  // Loaded model from the live feed (the 5-minute data said "nothing" for minutes after a
  // Sandbox job ended). (2026-11-16)
  const LN = L && L.status && L.status.now;
  const loadedText = !LN ? ((c.loaded || []).join(", ") || "—") : L.sandbox && L.sandbox.running ? "none while the Sandbox job runs" : (LN.model || []).join(", ") || "nothing";
  const { me, jobs: cjobs, act } = ctl;
  const bg = c.manager === "bloomgauge";
  const busy = me && (me.busy || cjobs.some((j) => !j.finished && /restart|switch/.test(j.action)));
  const lock = !me || bg || busy;
  const q = (c.quiet || [])[0];
  const sh = c.shadow || {};
  const sc = useScores();
  // The watchdog card reads the System page's file (every 5 minutes)
  const sys = useFile("system");
  const items = (me ? me.models : []).map((m) => ({ value: m, label: (c.models || {})[m] || m }));
  const [model, setModel] = useState(null);
  // opens on the model being served; Switch only lights up for a different one (2026-12-09)
  const served = servedModel(items, c.enabled);
  const sel = model && items.some((i) => i.value === model) ? model : served || (items[0] ? items[0].value : null);
  const jobs = me ? cjobs.slice(0, 6).map((j) => ({ at: tm(j.started), what: j.action, result: !j.finished ? "running…" : (j.ok ? "done" : "didn't work") + (j.output ? ": " + j.output.trim().split("\n").pop() : ""), live: !j.finished, ok: j.ok }))
    : (c.actions || []).slice(0, 6).map((a) => ({ at: a.at.slice(5, 16), what: a.what, result: a.result, ok: /^ok/.test(a.result) }));
  return (
    <>
      <PageHeader title="Control" sub={me ? null : <>Buttons work only {HOST ? <>at <a href={`${MAC.address.replace(/\/$/, "")}/#control`}>{HOST}</a> </> : null}on your own Tailscale devices. Here you can look but not change anything.</>}
        meta={<>{c.updated ? <span style={{ marginRight: 10 }}>Updated {ago(c.updated)}</span> : null}{me ? <Badge tone="ok" dot>Signed in as {me.user}</Badge> : <Badge dot>Read-only</Badge>}</>} />
      {/* What you can do first; the advice about models below it, as one card (2026-12-23) */}
      {bg ? <Banner level="warn" title="Our watchdog and buttons are off"><p>Darkbloom was handed to BloomGauge. Quit BloomGauge on {here("the Studio")}, then take control back.</p>
        <button className="b" disabled={!me} onClick={() => act("take_control")}>Take control back</button></Banner> : null}
      <div className="grid g3 ctl-row">
        <div className="card"><h2>Darkbloom</h2>
          <div className="list" style={{ marginBottom: 16 }}>
            <div className="row"><span className="k">Loaded</span><span className="v">{loadedText}</span></div>
            {/* Enabled only when it differs from loaded (they matched, and the picker shows it too, 2026-12-09) */}
            {((c.enabled || []).join(", ") || "—") !== loadedText ? <div className="row"><span className="k">Enabled</span><span className="v">{(c.enabled || []).join(", ") || "—"}</span></div> : null}
          </div>
          {/* picker and Switch on one row, Restart below (they wrapped unevenly, 2026-12-09) */}
          <div className="switch-row">
            <ModelSelect items={items} value={sel} onChange={setModel} disabled={lock || !items.length} />
            <button className="b primary" disabled={lock || !sel || sel === served} onClick={() => act("switch", { model: sel, label: (items.find((i) => i.value === sel) || {}).label || sel })}>Switch</button>
          </div>
          <div className="btns" style={{ marginTop: 8 }}>
            <button className="b" disabled={lock} onClick={() => act("restart")}>Restart</button>
            <button className="b" disabled={!me} onClick={() => act("refresh")}>Refresh data</button>
          </div>
        </div>
        <Watchdog wd={sys && sys.watchdog} bg={bg} ap={c.autopilot} />
        <div className="card"><h2>Quiet mode{q ? <Badge tone="info" dot sm>On</Badge> : <Badge sm>Off</Badge>}</h2>
          <p className="small muted" style={{ margin: "0 0 12px" }}>{q ? `On until ${tm(q.to)}${q.why ? " (" + q.why + ")" : ""}. Jobs that finish during quiet mode are your own use, not unpaid work.` : here("Turn it on while you use the Studio's models yourself, so those jobs aren't counted as unpaid.")}</p>
          <div className="btns">
            {[30, 60, 120].map((m) => <button key={m} className="b" disabled={!me} onClick={() => act("quiet", { minutes: m })}>{m < 60 ? m + " min" : m / 60 + " h"}</button>)}
            {q ? <button className="b" disabled={!me} onClick={() => act("quiet_off")}>End quiet</button> : null}
          </div>
        </div>
      </div>
      {jobs.length ? (
        <div className="card"><h2>Recent actions</h2><div className="list">
          {jobs.map((j, i) => (
            <div key={i} className="row" style={{ alignItems: "flex-start" }}>
              <span className="k" style={{ alignItems: "flex-start", color: "var(--text)" }}><Dot cls={j.live ? "info live" : j.ok ? "ok" : "bad"} style={{ marginTop: 7 }} /><span>{j.what}<div className="small muted" style={{ overflowWrap: "anywhere" }}>{j.result}</div></span></span>
              <span className="v small faint">{j.at}</span>
            </div>
          ))}
        </div></div>
      ) : null}
      <Advice c={c} sh={sh} sc={sc} serving={loadedText} />
    </>
  );
}

// Which choice earned more HERE (managerscore.py, 2026-11-30). Each model set is scored by this
// Studio's own pay against what an average Mac earned from its main model in the same hours, so
// busy and quiet hours compare fairly. Network figures alone said a second model adds pay; on this
// Studio Gemma + Inkling earned about half of Gemma alone.
const setName = (ms) => ms.map((m) => modelName(m)).join(" + ");
function ScoreCard({ ms }) {
  if (!ms || !ms.setups || !ms.setups.length) return null;
  const cmp = ms.compare || {};
  const top = Math.max(...ms.setups.map((s) => s.ratio || 0)) || 1;
  return (
    <div className="adv"><h3><span>Which choice earned more here</span><span className="aside">Last {ms.days} days, Sandbox hours left out</span></h3>
      {ms.combo ? <Banner level="warn" title="A second model is costing pay" style={{ marginBottom: 14 }}>
        {setName([ms.combo.main, ...(ms.combo.others || [])])}: {usdSmart(ms.combo.pay_h)}/h over {ms.combo.hours} model hours, where {modelName(ms.combo.main)} alone usually earns ~{usdSmart(ms.combo.expected_alone_h)}/h.</Banner> : null}
      <div className="scroll"><table className="tight"><tbody>
        <tr><th>Running</th><th className="n">Hours</th><th className="n">Pay / h</th><th className="n">vs an average Mac</th></tr>
        {ms.setups.filter((s) => s.hours >= 2).map((s) => (
          <tr key={s.models.join("|")}><td>{setName(s.models)}</td><td className="n">{num(s.hours)}</td><td className="n">{usdSmart(s.pay_h)}</td>
            <td className="n"><span className={s.ratio === top ? "strong" : ""}>{s.ratio != null ? s.ratio + "×" : "—"}</span></td></tr>
        ))}
      </tbody></table></div>
      {cmp.hours_differ ? (
        <div className="list" style={{ marginTop: 14 }}>
          <div className="row"><span className="k">Hours {here("the Studio")} ran something other than our pick, last {cmp.days} days</span><span className="v">{num(cmp.hours_differ)} of {num(cmp.hours_differ + cmp.hours_same)}</span></div>
          <div className="row"><span className="k">Earned in those hours</span><span className="v">{usdSmart(cmp.actual)}</span></div>
          <div className="row"><span className="k">Our pick, estimated at its own rate here</span><span className="v">{usdSmart(cmp.est_ours)} <span className={cmp.gain_ours >= 0 ? "small" : "small faint"}>({cmp.gain_ours >= 0 ? "+" : "−"}{usdSmart(Math.abs(cmp.gain_ours))})</span></span></div>
        </div>
      ) : <p className="small muted" style={{ marginTop: 12 }}>{here("The Studio")} ran exactly our pick in every scored hour of the last {cmp.days || 7} days.</p>}
      <p className="card-foot">"vs an average Mac": {here("this Studio")}'s pay divided by what an average Mac earned from the same main model in the same hours, which takes busy and quiet hours out of the comparison. Our pick's estimate uses its own measured rate here (needs 10+ hours). If a pair keeps earning well under the main model alone, you get an alert (dashboard, Bloom in #studio, and your phone).</p>
    </div>
  );
}

// The model advice as one card (2026-12-23): our pick, how often it was right, and what each choice
// earned here. Marked "Not reliable yet" while the pick keeps flipping (its two best
// models trade places every few hours) and few hours can score it. Only hours with two models side by side and no
// Sandbox job count: then each model's real pay is measured in the same hour.
function Advice({ c, sh, sc, serving }) {
  const p = sc && sc.picks;
  const models = p ? [...new Set(p.hours.flatMap((h) => Object.keys(h.pay)))] : [];
  const same = sh.pick_name && serving.includes(sh.pick_name);
  return (
    <div className="card" style={{ marginTop: 16 }}><h2><span style={{ display: "inline-flex", alignItems: "center", gap: 8 }}>Model advice <Badge tone="warn" sm>Not reliable yet</Badge></span><span className="aside">Never switches anything</span></h2>
      <p className="small muted" style={{ margin: "-6px 0 14px" }}>Our pick can change its mind from one hour to the next, and few hours can prove it right or wrong. Read it as a hint. Models are a small part of pay next to Sandbox.</p>
      <div className="grid g3" style={{ marginBottom: 14 }}>
        <div className="metric"><div className="lbl">Our pick</div><div className="val" style={{ fontSize: 19 }}>{sh.pick_name || "—"}</div><div className="note">{sh.why || ""}</div></div>
        <div className="metric"><div className="lbl">Serving now</div><div className="val" style={{ fontSize: 19 }}>{serving}</div><div className="note">{same ? "Same as our pick" : "Switch above if you want our pick"}</div></div>
        <div className="metric"><div className="lbl">Cost of a wrong pick</div><div className="val" style={{ fontSize: 19 }}>{p && p.scored ? usdSmart(p.cost_per_hour) + "/h" : "Not known"}</div>
          <div className="note">{p && p.scored ? `Average gap to the best model, which paid ${usdSmart(p.best_per_hour)}/h` : "No hour with two models side by side to score"}</div></div>
      </div>
      <details className="more"><summary>How the pick has done, and what each model earned here</summary>
        <div style={{ marginTop: 14 }}><KpiRow tiles={controlTiles(c, sc, { num, tm })} /></div>
      {p && p.hours.length ? (
        <div className="scroll" style={{ marginTop: 18 }}><table className="tight"><tbody>
          <tr><th>Hour</th><th className="hide-sm">Our pick</th>{models.map((m) => <th key={m} className="n"><span className="sw" style={{ background: `var(${modelColor(m)})` }} />{modelName(m).replace(/ \d+B$/, "")}</th>)}<th></th></tr>
          {p.hours.slice(0, 5).map((h) => (
            <tr key={h.t}><td className="nw">{new Date(h.t * 1000).toLocaleString([], { weekday: "short", hour: "numeric" })}</td><td className="hide-sm">{modelName(h.pick)}</td>
              {models.map((m) => <td key={m} className="n">{h.pay[m] != null ? <span className={m === h.best ? "strong" : "muted"}>{usdSmart(h.pay[m])}</span> : "—"}</td>)}
              <td className="n">{h.right ? <Badge tone="ok" sm>Right</Badge> : <Badge tone="warn" sm>Wrong</Badge>}</td></tr>
          ))}
        </tbody></table></div>
      ) : null}
        <ScoreCard ms={c.manager_score} />
      </details>
    </div>
  );
}

// What keeps Darkbloom earning while nobody looks: our watchdog's last decision and what it last did.
// It took over from BloomGauge on 2026-12-23. Autopilot shows only when it's on: Darkbloom then
// refuses model changes, so Switch fails.
function Watchdog({ wd, bg, ap }) {
  const o = (wd && wd.if_ours) || {}, last = (x) => (Array.isArray(x) && x.length ? x[x.length - 1].t : null);
  const at = (t) => (t ? `${dshort(t)}, ${tm(t)}` : "None on record");
  const state = !wd ? ["", "Not known"] : bg ? ["warn", "Off"] : o.restart ? ["warn", "Restarting Darkbloom"] : o.repair ? ["warn", "Reloading the model"] : ["ok", "Watching"];
  const auto = ap && ap.state && !["off", "disabled"].includes(ap.state);
  return (
    <div className="card"><h2>Watchdog<Badge tone={state[0]} dot sm>{state[1]}</Badge></h2>
      <p className="small muted" style={{ margin: "0 0 12px" }}>Restarts Darkbloom if paid jobs stop while other Macs are busy, and reloads the model you chose if it goes missing. It never changes your model.</p>
      <div className="list">
        {wd ? <div className="row stack-sm" style={{ alignItems: "flex-start" }}><span className="k" style={{ flex: "none" }}>Last check</span><span className="v" style={{ fontSize: 12.5 }}>{String(o.repair || o.why || "—").replace(/^(ok|skip|restart): /, "").replace(/^./, (x) => x.toUpperCase())}</span></div> : null}
        {wd ? <div className="row"><span className="k">Last restart</span><span className="v">{at(last(wd.restarts))}</span></div> : null}
        {wd ? <div className="row"><span className="k">Last reload</span><span className="v">{at(last(wd.repairs))}</span></div> : null}
        {auto ? <div className="row"><span className="k"><IDot cls="warn" />Darkbloom's Autopilot is on</span><span className="v small">Switch won't work</span></div> : null}
      </div>
    </div>
  );
}

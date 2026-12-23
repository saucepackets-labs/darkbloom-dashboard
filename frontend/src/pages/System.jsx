import { SettingsButton, useSettings } from "../components/SettingsForm.jsx";
import { pickMacs } from "../lib/macs.js";
import { useState } from "react";
import { Health } from "../components/Health.jsx";
import { KpiRow } from "../components/Board.jsx";
import { systemTiles, cacheLine } from "../lib/tiles.js";
import { ago } from "../lib/format.js";
import { usd, usdSmart, num, tm, dshort, mins } from "../lib/format.js";
import { MAC, drive, here } from "../lib/mac.js";
import { MachineLive } from "../components/LiveTop.jsx";
import { PageHeader, Banner } from "../components/ui.jsx";
import { updateWords } from "../lib/updates.js";
import { SimpleBars, TipRows } from "../components/Charts.jsx";

// SSD writes (diskwrites.py): GB per day for each drive and for Darkbloom's processes. SSDs wear
// with writes and the internal one can't be replaced. (2026-11-12)
const gbDay = (x) => x == null ? "—" : x >= 1000 ? (x / 1000).toFixed(2) + " TB/day" : Math.round(x) + " GB/day";
function DiskWrites({ w, pc }) {
  if (!w) return null;
  const p = w.per_day || {}, l = w.last24 || {};
  // External drives by the names in settings.json; one that isn't named there shows once it's written to.
  const ext = drive("external"), sb = drive("sandbox_ssd"), days = w.days || [];
  const showExt = !!ext || l.external > 0 || days.some((d) => d.external > 0), showSb = !!sb && "sandbox_ssd" in l;
  const extName = ext ? ext.name : "External", sbName = sb ? sb.name : "";
  const rows = [["Internal SSD", "internal", "can't be replaced"],
                ...(showExt ? [[ext ? `${ext.name} (external)` : "External drives", "external", ext ? ext.use : ""]] : []),
                ...(showSb ? [[`${sb.name} (external)`, "sandbox_ssd", sb.use]] : []),
                ["Darkbloom", "darkbloom", "all drives"], ...(MAC.sandbox ? [["Sandbox add-on", "darkbloom-sandbox", "VM disks, all drives"]] : [])];
  return (
    <div className="card"><h2><span>SSD writes</span><span className="aside">{w.hours >= 24 ? "last 24 h" : `last ${w.hours} h, per day`}</span></h2>
      <div className="list">
        {rows.map(([name, k, note]) => <div className="row" key={k}><span className="k"><span>{name}<div className="faint small">{note}</div></span></span>
          <span className="v"><b className="nw">{gbDay(p[k])}</b><div className="faint small nw">{num(l[k])} GB so far</div></span></div>)}
        {/* whether jobs actually read the prompt cache on the Cache SSD (2026-12-09) */}
        {pc ? <div className="row"><span className="k"><span>Prompt cache reads<div className="faint small">jobs served, last {pc.hours} h</div></span></span>
          <span className="v"><b className="nw">{pc.value}</b><div className="small nw" style={{ color: pc.tone === "warn" ? "var(--warn)" : "var(--faint)" }}>{pc.note}</div></span></div> : null}
      </div>
      {(w.days || []).length > 1 ? <div className="scroll" style={{ marginTop: 14 }}><table className="nowrap"><tbody>
        {/* GB in the header, not every cell, so a phone fits the row (2026-12-09) */}
        <tr><th>Day</th><th className="n">Internal GB</th>{showExt ? <th className="n">{extName.replace(/ SSD$/, "")} GB</th> : null}{showSb ? <th className="n">{sbName.replace(/ SSD$/, "")} GB</th> : null}<th className="n hide-sm">Darkbloom GB</th></tr>
        {w.days.slice().reverse().map((d) => <tr key={d.day}><td>{dshort(Date.parse(d.day + "T12:00:00") / 1000).replace(/^\w+, /, "")}</td><td className="n">{num(d.internal)}</td>{showExt ? <td className="n">{num(d.external)}</td> : null}{showSb ? <td className="n">{d.sandbox_ssd == null ? "—" : num(d.sandbox_ssd)}</td> : null}<td className="n hide-sm">{num(d.darkbloom)}</td></tr>)}
      </tbody></table></div> : null}
      <p className="card-foot">Each drive's own write counter (since the last restart) and each process's, read every 5 minutes. A restart resets the counters, so that stretch isn't counted.</p>
    </div>
  );
}

// The last 48 hours as one strip: stretches in the same state are one block, and a tap or a drag
// reads one out below (it was 550 hover-only slivers; 2026-12-23).
const STATE = { stopped: ["Stopped", "--bad"], sandbox: ["Sandbox job", "--sb"], unapproved: ["Not approved", "--warn"], empty: ["No model", "--rw"], models: ["Model jobs", "--inf"] };
const stateOf = (x) => (!x.running ? "stopped" : x.sandbox ? "sandbox" : !x.eligible ? "unapproved" : x.warm === 0 ? "empty" : "models");
function Timeline({ tl }) {
  const [at, setAt] = useState(null);
  if (!tl.length) return null;
  const t0 = tl[0].t, end = tl[tl.length - 1].t + 300, blocks = [];
  tl.forEach((x, i) => {
    const k = stateOf(x), to = tl[i + 1] ? tl[i + 1].t : end, b = blocks[blocks.length - 1];
    if (b && b.k === k) b.to = to; else blocks.push({ k, from: x.t, to });
  });
  const read = (e) => { const r = e.currentTarget.getBoundingClientRect(); const t = t0 + ((e.clientX - r.left) / r.width) * (end - t0); setAt(blocks.find((b) => t < b.to) || blocks[blocks.length - 1]); };
  const when = (t) => `${dshort(t)} ${tm(t)}`;
  return (
    <div className="card mb">
      <h2><span>Last 48 hours</span><span className="legend small">{["models", "sandbox", "empty", "unapproved", "stopped"].map((k) => <span key={k}><i style={{ background: `var(${STATE[k][1]})` }} />{STATE[k][0]}</span>)}</span></h2>
      <div className="strip read" role="img" aria-label={here("What the Studio was doing over the last 48 hours")} onPointerDown={read} onPointerMove={read} onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(null); }}>
        {blocks.map((b) => <div key={b.from} style={{ width: `${((b.to - b.from) / (end - t0)) * 100}%`, background: `var(${STATE[b.k][1]})` }} />)}
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 10, marginTop: 8 }} className="small faint"><span>{when(t0)}</span>
        {at ? <span style={{ color: "var(--text)", textAlign: "center" }}>{STATE[at.k][0]} · {when(at.from)} to {at.to >= end ? "now" : tm(at.to)} · {mins(at.to - at.from)}</span> : <span className="hide-sm">Point at or tap the strip to read a stretch</span>}<span>now</span></div>
    </div>
  );
}

// Pay by Darkbloom version: the newest 6 (25 rows made this the longest card on the page).
function Versions({ vs }) {
  const [all, setAll] = useState(false);
  const list = all ? vs : vs.slice(0, 6);
  return (
    <div className="card"><h2>Pay by Darkbloom version</h2>
      <div className="scroll"><table className="nowrap"><tbody><tr><th>Version</th><th>Since</th><th className="n hide-sm">Model jobs/h</th><th className="n">Pay/h</th><th className="n">Sandbox/h</th></tr>
        {list.map((v) => <tr key={v.v + v.from}><td>{v.v}{v.current ? <> <span className="faint small">· now</span></> : null}</td><td>{dshort(v.from)}</td><td className="n hide-sm">{num(v.jobs_per_hour)}</td><td className="n">{usdSmart(v.inference_per_free_hour)}</td><td className="n">{usdSmart(v.sandbox_per_hour)}</td></tr>)}
      </tbody></table></div>
      {vs.length > 6 ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setAll(!all)}>{all ? "Show fewer" : `Show all ${vs.length}`}</button> : null}
      <p className="card-foot">Pay/h is model-job pay per hour when no Sandbox job was running, so versions compare fairly. A version with only a day or two of data can swing with demand.</p></div>
  );
}

export default function System({ data: s, home, live }) {
  const [set, setSet] = useSettings();
  const up = updateWords(s.update);
  const tl = s.timeline || [];
  const hl = s.homelab || {}, helper = hl.helper, backups = Array.isArray(hl.backups) ? hl.backups : [], ups = MAC.addons.ups;
  // Power: this Mac's own draw (SMC) once there's an hour of it, else the whole UPS (2026-11-30).
  const studioPw = !!(s.power && s.power.source === "studio");
  const ph = (s.power && s.power.history || []).map((p) => ({ t: p.t, w: studioPw ? p.mac_w : p.w })).filter((p) => p.w != null);
  return (
    <>
      {/* A board like Home (2026-12-09, plans/2026-12-09-pages-as-boards.md) */}
      <PageHeader title="System" meta={<>{s.updated ? `Updated ${ago(s.updated)}` : null} <SettingsButton settings={set} onSaved={setSet} macs={pickMacs(live && live.pay && live.pay.totals, home)} all>Settings</SettingsButton></>} />
      {up && up.title ? <div className="banners"><Banner title={up.title}>
        <ul className="up-list">{s.update.changes.map((c, i) => <li key={i}>{c}</li>)}{up.more ? <li className="faint">{up.more}</li> : null}</ul>
        {s.update.own ? <p>The code on {MAC.name} has changes of its own, so <code>update.sh</code> won't install this over them. The guide's "Your own changes" says what to do.</p> : <p>To install it, run <code>~/darkbloom-dash/update.sh</code> on {MAC.name}, or ask your agent to. It's tested first, and Darkbloom keeps running.</p>}
      </Banner></div> : null}
      <MachineLive s={s} live={live} />
      <KpiRow tiles={systemTiles(s, live, { usd }).filter((t) => MAC.sandbox || t.key !== "sandbox").filter((t) => t.key !== "heat" || !(live && live.machine && live.machine.chip_temp_c != null))} />
      <Health L={live} s={s} />
      <Timeline tl={tl} />
      <div className="grid g2e">
        <Versions vs={s.versions || []} />
        <div className="card"><h2><span>Power</span><span className="aside">{studioPw || !ups ? "This Mac only" : "Everything on the UPS"}</span></h2>
          {ph.length >= 2 ? <SimpleBars vals={ph.map((p) => p.w)} h={120} color="--rw" label="Watts" fmt={(v) => Math.round(v) + " W"} padL={48}
            ticks={[[0, dshort(ph[0].t)], [ph.length - 1, "now"]]} tip={(i) => <TipRows title={`${dshort(ph[i].t)} ${tm(ph[i].t)}`} rows={[["--rw", "Power draw", `${Math.round(ph[i].w)} W`]]} />} />
            : <div className="empty">Power history starts now (every 5 min). A chart appears within the hour.</div>}
          <div className="list" style={{ marginTop: 8 }}>
            <div className="row"><span className="k">Right now</span><span className="v">{s.power && s.power.watts_now != null ? s.power.watts_now + " W" : "—"}</span></div>
            <div className="row"><span className="k">Electricity</span><span className="v">{s.power && s.power.watts_avg24 != null ? `${usd(s.power.cost_hour, 3)}/h · ${usd(s.power.cost_day)}/day` : "—"}</span></div>
            <div className="row"><span className="k">Pay after power, last 24 h</span><span className="v">{s.power && s.power.watts_avg24 != null ? usd(s.power.profit_hour_24h) + "/h" : "—"}</span></div>
            {studioPw && s.power.ups_watts_avg24 ? <div className="row"><span className="k">Whole UPS, for comparison</span><span className="v">{s.power.ups_watts_avg24} W <span className="faint small">· everything on its battery outlets</span></span></div> : null}
          </div>
          <p className="card-foot">{studioPw
            ? `This Mac's own draw from its power sensor (SMC total system power), every 5 minutes.${ups ? " The UPS figure also counts anything else on its battery outlets." : ""} The electricity price is under Settings, at the top.`
            : ups ? `From the UPS load reading (% of ${ups.max_watts || "?"} W), so it includes anything else on its battery outlets, until there's an hour of this Mac's own readings. The electricity price is under Settings, at the top.`
              : "From this Mac's power sensor, once there's an hour of readings. The electricity price is under Settings, at the top."}</p></div>
      </div>
      <div className="grid g2e">
        <DiskWrites w={s.disk_writes} pc={cacheLine(s.prompt_cache, num)} />
        <div className="card"><h2>{helper || backups.length ? "Helpers and backups" : "Darkbloom"}</h2><div className="list">
          {MAC.sandbox ? <div className="row"><span className="k">Sandbox add-on</span><span className="v">{(s.sandbox || {}).version || "—"} · {(s.sandbox || {}).state || "?"}</span></div> : null}
          {helper ? <div className="row"><span className="k">{helper.name}</span><span className="v">{helper.last ? `last visit ${helper.last.at.slice(11, 16)} · ${num(helper.today)} today` : "—"}</span></div> : null}
          {backups.map((b, i) => <div className="row" key={i}><span className="k">{b.name}</span><span className="v">{b.at ? `${b.at.slice(5, 16)} · ${b.size}` : "—"}</span></div>)}
          {up ? <div className="row"><span className="k">This dashboard</span><span className="v">{up.row}</span></div> : null}
          <div className="row"><span className="k">Autopilot</span><span className="v">{(s.autopilot || {}).state || "—"}</span></div>
          {MAC.addons.control ? <div className="row"><span className="k">Watchdog restarts</span><span className="v">{num(((s.watchdog || {}).restarts || []).length)} recent</span></div> : null}
        </div>
          <h2 style={{ marginTop: 24 }}>Recent events</h2><div className="list">
            {(s.events || []).length ? s.events.map((e, i) => <div className="row" key={e.t + "-" + i}><span className="k">{{ boot: `${MAC.name} started`, restart: "Darkbloom restarted", start: "Darkbloom started" }[e.kind] || e.kind}</span><span className="v small">{dshort(e.t)} {tm(e.t)}</span></div>) : <div className="empty">None.</div>}
          </div></div>
      </div>
    </>
  );
}

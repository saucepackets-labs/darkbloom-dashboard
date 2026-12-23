import { here } from "../lib/mac.js";
import { useMemo, useState } from "react";
import { usd, usdSmart, num, tm, ago, dshort, dayLabel, mins, plural, srvNow, ymdLocal, sandboxType } from "../lib/format.js";
import { KpiRow } from "../components/Board.jsx";
import { StackChart, SimpleBars, TipRows } from "../components/Charts.jsx";
import { sandboxTiles, sandboxDays } from "../lib/tiles.js";
import { SandboxLive, SandboxPay } from "../components/LiveTop.jsx";
import { sandboxShare } from "../lib/board.js";
import { groupChanges, chartMarks, inDayRows } from "../lib/events.js";
import { useFile, useNarrow } from "../lib/data.js";
import { IDot, SmallPill, PageHeader, Banner, Badge } from "../components/ui.jsx";

// Update check (changes.sh, 2026-11-12): did the whole chain come back after this update?
const LINK_NAMES = { version: "the new version", running: "Darkbloom running", connected: "the connection", authorized: "authorization", model: "a model", cache: "the SSD cache", sandbox: "Sandbox", paid: "first pay" };
function CheckLine({ k }) {
  if (!k) return null;
  const late = k.late ? " (started late)" : "";
  const [cls, text] =
    k.status === "passed" ? ["ok", `Update check passed at ${tm(k.at)}${late}`] :
    k.status === "checking" ? ["info", `Checking${k.broken.length ? ": " + k.broken.join("; ") : k.waiting.length ? ", waiting on " + k.waiting.map((w) => LINK_NAMES[w] || w).join(", ") : ""}${late}`] :
    k.status === "failed" ? ["warn", `Update check failed: ${k.broken.join("; ")}`] :
    k.status === "fixed" ? ["ok", `Check failed, then fixed at ${tm(k.at)}`] :
    k.status === "superseded" ? ["info", "Replaced by a newer update before the check finished"] :
    ["info", "Update check unclear"];
  return <div className="small" style={{ marginTop: 4 }}><IDot cls={cls} style={{ marginRight: 8, verticalAlign: 1 }} />{text}</div>;
}

// Change log (changes.sh): macOS / Darkbloom / add-on updates, re-enrollment, restarts and
// Sandbox and Darkbloom outages, each with CI jobs per day before and after, and update checks.
function ChangesCard({ s }) {
  const all = groupChanges(s.changes, mins);
  const [more, setMore] = useState(false);   // newest 3 unless asked (2026-12-09)
  if (!all.length) return null;
  const list = more ? all : all.slice(0, 3);
  const per = (n, days, perDay) => perDay != null ? `${perDay}/day` : days > 0 ? `${n} in ${days < 1 ? Math.round(days * 24) + " h" : days + " d"}` : "—";
  return (
    <div className="card mb"><h2>Changes</h2>
      <p className="small muted" style={{ margin: "0 0 14px" }}>Updates, restarts, Sandbox and Darkbloom outages, with CI jobs per day in the 3 days before and after each. Each update is checked end to end for an hour.</p>
      <div className="scroll"><table><tbody>
        <tr><th>Change</th><th className="n hide-sm">CI before</th><th className="n hide-sm">CI after</th></tr>
        {list.map((c, i) => (
          <tr key={c.t + c.kind + i}>
            <td style={{ overflowWrap: "anywhere" }}>{c.bad ? <IDot cls="warn" style={{ marginRight: 8, verticalAlign: 1 }} /> : null}<span style={{ fontWeight: 500 }}>{c.label}</span>
              <div className="small faint clamp3" title={c.detail || undefined}>{dshort(c.t)} · {tm(c.t)}{c.detail && !/^Sandbox (paused|resumed)/.test(c.detail) ? ` · ${c.detail}` : ""}</div>
              <CheckLine k={c.check} />
              <div className="small show-sm" style={{ marginTop: 4 }}>CI jobs: {per(c.before_jobs, c.before_days, c.before_per_day)} before → {per(c.after_jobs, c.after_days, c.after_per_day)} after</div></td>
            <td className="n nw hide-sm">{per(c.before_jobs, c.before_days, c.before_per_day)}</td>
            <td className="n nw hide-sm">{per(c.after_jobs, c.after_days, c.after_per_day)}</td>
          </tr>
        ))}
      </tbody></table></div>
      {all.length > 3 ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setMore(!more)}>{more ? "Show fewer" : `Show all ${all.length}`}</button> : null}
    </div>
  );
}

// Agent sessions (add-on 1.3+): what they pay per hour, and whether they hold the macOS slot.
function AgentCard({ s }) {
  const A = s.agent_summary, list = s.agent_sessions || [];
  if (!A || !A.sessions) return null;
  const b = A.blocks || {}, yes = b.yes || 0, no = b.no || 0;
  const live = list.find((x) => x.open);
  const verdict = yes ? ["bad", `Yes, in ${yes} of ${yes + no} checked`, "The macOS slot was taken while a session ran, so CI jobs couldn't land here."]
    : no ? ["ok", `No (${no} checked)`, "A macOS slot stayed free, or a CI job ran alongside."]
    : ["", "Not known yet", "The dashboard checks the Sandbox slots every 5 minutes while a session runs. The next session will answer it."];
  const maxR = Math.max(A.ci_usd_per_hour || 0, A.usd_per_hour || 0, 0.01);
  const bar = (label, v, color) => (
    <div><div className="lab"><span><span className="sw" style={{ background: color }} />{label}</span><b>{v == null ? "—" : usdSmart(v)}/h</b></div>
      <div className="bar" style={{ height: 10 }}><div style={{ width: `${Math.max(0.6, ((v || 0) / maxR) * 100)}%`, background: color }} /></div></div>
  );
  const line = [`${A.sessions} so far`, usd(A.usd), A.usd_per_hour != null && A.ci_usd_per_hour != null ? `${usdSmart(A.usd_per_hour)}/h against ${usdSmart(A.ci_usd_per_hour)}/h for CI jobs` : null,
    yes + no ? `blocked CI in ${yes} of ${yes + no} checked` : null].filter(Boolean).join(" · ");
  // Under 1% of Sandbox pay, so one line until it's opened (2026-12-23); open while one runs.
  return (
    <details className="card mb fold" open={!!live}><summary><span>Agent sessions</span><span className="aside">{line}</span></summary>
      {live ? <Banner level="info" title="One is running now"><p>Started {tm(live.start)} · {mins(srvNow() - live.start)} so far · model jobs paused</p></Banner> : null}
      <div className="grid g2" style={{ marginBottom: 6 }}>
        <div><div className="small muted">What they pay</div>
          <div className="big-compare" style={{ marginTop: 8 }}>
            {bar("Agent sessions", A.usd_per_hour, "var(--sb)")}
            {bar("CI jobs", A.ci_usd_per_hour, "var(--sb)")}
            {bar("Your model jobs", A.inference_usd_per_hour, "var(--inf)")}
          </div>
          <p className="small muted" style={{ margin: "10px 0 0" }}>{usd(A.usd)} for {mins(A.minutes * 60)} so far.</p></div>
        <div><div className="small muted">Do they block CI jobs?</div>
          <div style={{ margin: "10px 0 8px" }}><Badge tone={verdict[0]} dot>{verdict[1]}</Badge></div>
          <p className="small muted" style={{ margin: "0 0 8px" }}>{verdict[2]}</p>
          {A.expected_ci_usd ? <p className="small muted" style={{ margin: 0 }}>If they do: at your usual share of the network's macOS CI jobs, about <b>{usd(A.expected_ci_usd)}</b> of CI work would have come here while they ran.</p> : null}</div>
      </div>
      <div className="scroll"><table><tbody>
        <tr><th>Started</th><th className="n">Length</th><th className="n">Pay</th><th className="n hide-sm">Per hour</th><th>Slot held?</th><th className="n hide-sm">CI jobs expected</th></tr>
        {list.map((x, i) => (
          <tr key={(x.start || x.end || 0) + "-" + i}>
            <td>{x.start ? <><span className="nw">{dshort(x.start)}</span> <span className="nw">{tm(x.start)}</span></> : x.end ? <>{dshort(x.end)} · {tm(x.end)} <span className="faint">(ended)</span></> : "—"}{x.open ? <> <SmallPill>running</SmallPill></> : null}</td>
            <td className="n">{x.minutes != null ? mins(x.minutes * 60) : "—"}</td><td className="n">{usd(x.usd)}</td>
            <td className="n hide-sm">{x.usd_per_hour != null ? usdSmart(x.usd_per_hour) : "—"}</td>
            <td>{x.blocks === "yes" ? <Badge tone="bad" sm>Yes</Badge> : x.blocks === "no" ? <Badge tone="ok" sm>No</Badge> : <span className="faint">not checked</span>}</td>
            <td className="n hide-sm">{x.expected_ci_jobs != null ? `${x.expected_ci_jobs} (~${usd(x.expected_ci_usd)})` : "—"}</td>
          </tr>
        ))}
      </tbody></table></div>
      <p className="card-foot">Length runs from the last model job before a session to the model reload after it. "CI jobs expected" is the network's macOS CI jobs during the session times your usual share of them ({list[0] ? list[0].share_pct : "?"}%), so it's what blocking would cost, not a count of jobs missed.</p>
    </details>
  );
}

// You and the network, last 48 hours (moved from Network, 2026-12-23). Two charts, each on its own
// scale: on one scale this Studio's bars (a dozen an hour at most) vanish under the network's
// hundreds. Quiet hours that line up mean the network was quiet, not that Sandbox is broken here.
const VERDICT = { share: "so Sandbox is getting its share", under: "so a little under an even share", low: "so well under an even share: check Status above and Changes below", quiet: "so there was little work for anyone" };
function NetworkCard({ S }) {
  const sh = (S && S.hourly) || [];
  if (!sh.length) return null;
  const share = sandboxShare(S), top = (S.top_projects || [])[0];
  const when = (t) => new Date(t * 1000).toLocaleString([], { weekday: "short", hour: "numeric" });
  const ticks = sh.map((r, i) => [i, r]).filter(([i]) => (sh.length - 1 - i) % 12 === 0).map(([i, r]) => [i, i === sh.length - 1 ? "Now" : when(r.t)]);
  const tip = (i) => <TipRows title={when(sh[i].t)} rows={[["--rw", "Whole network", `${num(sh[i].jobs)} jobs`], ["--sb", here("This Studio"), `${plural(sh[i].ours_jobs || 0, "job")}${sh[i].ours_usd ? ` · ${usd(sh[i].ours_usd)}` : ""}`], [null, "Macs busy", `${num(sh[i].busy)} of ${num(sh[i].macs)}`]]} />;
  return (
    <div className="card mb"><h2><span>You and the network, last 48 hours</span><span className="aside">Sandbox jobs per hour</span></h2>
      <div className="small faint">Whole network ({num(S.macs_online)} Macs, {num(S.macs_busy)} busy now)</div>
      <SimpleBars vals={sh.map((r) => r.jobs || 0)} color="--rw" h={84} fmt={(v) => num(Math.round(v))} steps={2} tip={tip} label="Sandbox jobs per hour, whole network" />
      <div className="small faint" style={{ marginTop: 8 }}>{here("This Studio")}</div>
      <SimpleBars vals={sh.map((r) => r.ours_jobs || 0)} color="--sb" h={104} fmt={(v) => num(Math.round(v))} steps={2} ticks={ticks} tip={tip} minMax={4} label={here("Sandbox jobs per hour, this Studio")} />
      <p className="card-foot">{share ? <>Last 24 hours: the network ran {num(share.jobs)} jobs and you ran {num(share.ours)}. An even share across {num(share.macs)} Macs is {num(share.even)}, {VERDICT[share.verdict]}.</> : null}
        {top && S.jobs_24h ? <> {Math.round((top.jobs / S.jobs_24h) * 100)}% of the network's jobs ({num(top.jobs)}) came from one project, {top.repository}.</> : null}</p>
    </div>
  );
}

export default function Sandbox({ data: s, home, live: L }) {
  const payments = s.payments || [];
  const narrow = useNarrow();
  const today = ymdLocal(new Date());
  const [jobsAll, setJobsAll] = useState(false);
  const days = useMemo(() => sandboxDays(s.daily, today), [s.daily, today]);
  const marks = useMemo(() => chartMarks(groupChanges(s.changes, mins), inDayRows(days, ymdLocal), { gap: narrow ? 10 : 7, max: 3 }), [s.changes, days, narrow]);
  const mkt = useFile("market");   // the network's side, every 5 minutes
  return (
    <>
      {/* A board like Home (2026-12-09); is it working, then what it paid (2026-12-23) */}
      <PageHeader title="Sandbox" meta={s.updated ? `Updated ${ago(s.updated)}` : null} />
      <SandboxLive s={s} live={L} />
      <KpiRow tiles={sandboxTiles(s, home, L, { usd, usdSmart, num, day: dshort }, srvNow())}
        sparks={{ week: [days.slice(-14, -1).map((d) => d.total), "Sandbox pay per day, last 13 full days", "--sb"] }} />
      <SandboxPay s={s} />
      <NetworkCard S={mkt && mkt.whole && mkt.whole.sandbox} />
      <div className="grid g2">
        <div className="card"><h2><span>Per day</span><span className="aside">Sandbox pay, last {days.length} days</span></h2>
          <StackChart rows={days} h={190} label="Sandbox pay per day" marks={marks}
            title={(r) => `${dayLabel(r.day)} · ${plural(r.jobs, "job")} · ${r.busy_min >= 60 ? (r.busy_min / 60).toFixed(1) + " h" : r.busy_min + " min"} busy`}
            ticks={days.map((r, i) => [i, r]).filter(([i]) => i % 5 === (days.length - 1) % 5).map(([i, r]) => [i, dayLabel(r.day).replace(/^\w+, /, "")])} />
          <p className="card-foot">Dashed lines and dots are updates and outages from Changes below. Tap a bar to read them.</p>
        </div>
        <div className="card"><h2>Recent jobs</h2><div className="scroll"><table className="tight"><tbody>
          <tr><th>Finished</th><th>Type</th><th className="n">Length</th><th className="n">Pay</th></tr>
          {payments.length ? (jobsAll ? payments : payments.slice(0, 5)).map((p, i) => (
            <tr key={p.t + "-" + i}><td>{ymdLocal(new Date(p.t * 1000)) === today ? null : `${dshort(p.t)} · `}<span className="nw">{tm(p.t)}</span></td><td className="nw">{sandboxType(p.model)}</td><td className="n nw">{mins(p.busy)}</td><td className="n">{usd(p.usd)}</td></tr>
          )) : <tr><td colSpan={4} className="empty">No Sandbox jobs yet.</td></tr>}
        </tbody></table></div>
          {payments.length > 5 ? <button className="b sm" style={{ marginTop: 10 }} onClick={() => setJobsAll(!jobsAll)}>{jobsAll ? "Show fewer" : `Show all ${payments.length}`}</button> : null}
        </div>
      </div>
      <ChangesCard s={s} />
      <AgentCard s={s} />
    </>
  );
}

// Pieces of Home's one-screen board (2026-12-09): a dense panel, the status strip and the payout row.
import { Dot, Money, Details } from "./ui.jsx";
import { Spark } from "./Charts.jsx";
import { usdSmart } from "../lib/format.js";

export function Panel({ title, aside, children, className = "", tip }) {
  return (
    <section className={`panel ${className}`}>
      {/* the note opens from the header only, so it never covers a chart's own tooltip (review, 2026-12-09) */}
      {title ? <div className="panel-h">{tip ? <Details title={title} body={tip}>{title} ⓘ</Details> : <span>{title}</span>}{aside != null ? <span className="panel-aside">{aside}</span> : null}</div> : null}
      {children}
    </section>
  );
}

// activity: Home's [dot class, words, badge word]; live: [on, words]. Health is the header badge's
// job on every page, so the strip no longer repeats "All good" (2026-12-09).
// Our model pick is on Control only, until it can be relied on (2026-12-23).
export function StatusStrip({ activity, sub, live }) {
  return (
    <div className="panel status-strip">
      <span className="strip-main"><Dot cls={activity[0]} />{activity[1]}</span>
      {sub ? <span>{sub}</span> : null}
      <span className="strip-end"><Dot cls={live[0] ? "ok" : ""} />{live[1]}</span>
    </div>
  );
}

// a payout from over an hour ago (the last Sandbox one) also says the day (2026-12-09)
const hm = (t, old) => new Date(t * 1000).toLocaleString([], old ? { weekday: "short", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" });
export function Ticker({ items }) {
  if (!items.length) return <div className="ticker faint">No payouts in the last hour</div>;
  return (
    <div className="ticker">
      {items.map((x, i) => <span key={x.t + "-" + i} className="num"><span className="faint">{hm(x.t, x.old)}</span> {x.label} <b>+{usdSmart(x.usd)}</b></span>)}
    </div>
  );
}

// The row of number tiles (2026-12-09): Home's, shared with the other pages.
// tiles: {key, lbl, val, note, tone, more, bar}[]; note may be two lines; more opens on a tap or
// hover; bar draws a progress bar (percent) where the sparkline goes.
// sparks[key] = [values, label, color]; money[key] = a number shown with the animated Money.
export function KpiRow({ tiles, sparks = {}, money = {} }) {
  return (
    <div className="board-kpis" style={{ "--n": Math.min(6, Math.max(1, tiles.length)) }}>
      {tiles.map((k) => {
        const body = (
          <>
            <div className="panel-h"><span>{k.lbl}{k.more ? " ⓘ" : ""}</span></div>
            <div className="kpi-v">{k.tone ? <Dot cls={k.tone} /> : null}<span className="kpi-t">{money[k.key] != null ? <Money value={money[k.key]} /> : k.val}</span></div>
            {k.bar != null ? <div className="kpi-bar"><i style={{ width: `${Math.min(100, Math.max(1, k.bar))}%` }} /></div>
              : sparks[k.key] ? <Spark values={sparks[k.key][0]} label={sparks[k.key][1]} color={sparks[k.key][2]} /> : <div className="spark-gap" aria-hidden="true" />}
            <div className="kpi-n">{String(k.note || "").split("\n").map((l, i) => <div key={i}>{l}</div>)}</div>
          </>
        );
        return k.more ? <Details key={k.key} className="panel kpi" title={k.lbl} body={k.more}>{body}</Details>
          : <section key={k.key} className="panel kpi">{body}</section>;
      })}
    </div>
  );
}

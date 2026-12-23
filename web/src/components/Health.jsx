// Health grid (2026-12-09): one light per check. Shown on System; Home leaves it to the header badge (2026-12-09).
import { healthGrid } from "../lib/health.js";
import { quietLights } from "../lib/mac.js";
import { ageGrid } from "../lib/fresh.js";
import { useNarrow } from "../lib/data.js";
import { Details } from "./ui.jsx";
import { liveFlags } from "../App.jsx";
import { srvNow, ago } from "../lib/format.js";

// This Mac, live (like the console's machine card). Live feed only.
// Health (2026-12-09): one light per check from the live status (fresh within 60 s, as the
// header pill counts it), else the collector's 5-minute checks, said so in the corner.
// The checks the Health grid and the Checks card both show (2026-12-09: the card used to show the
// 5-minute list while the grid was live, so the two could differ).
export function liveChecks(L, s) {
  const S = L && L.status;
  const fresh = !!(S && S.why && srvNow() - S.at <= 60);
  // s (system.json) is null on Home: then only the live status counts.
  return { fresh, checks: (fresh ? S.why.checks : ((s && s.why) || {}).checks) || [], at: fresh ? S.at : s ? s.updated : null };
}

// A light opens its detail and fix on a tap or hover. On a phone the ones to look at come first,
// the healthy ones fold into one line (2026-12-23).
export function Health({ L, s }) {
  const narrow = useNarrow();
  const { fresh, checks, at } = liveChecks(L, s);
  // the header pill's live corrections, so the grid and the pill agree (review, 2026-12-09)
  const f = liveFlags(L);
  const g = ageGrid(healthGrid(checks, { sandboxRunning: f.sbLive, jobsBack: f.jobsOk }, quietLights()), fresh || !at ? 0 : srvNow() - at);
  const n = g.filter((x) => x.level === "warn" || x.level === "bad").length;
  const okN = g.filter((x) => x.level === "ok").length;
  // a count, not "All good": the header badge already says that on every page (2026-12-09)
  const aside = fresh ? (n ? `${n} to look at` : `${okN} of ${g.length} ok`) : s ? `Live status not connected: checks from ${at ? ago(at) : "an unknown time"}` : "Live status not connected";
  const light = (x) => (
    <Details key={x.key} className="metric light" title={x.title}
      body={[x.label, x.detail !== x.label ? x.detail : null, x.level !== "ok" && x.level !== "none" && x.fix ? `Fix: ${x.fix}` : null].filter(Boolean).join("\n")}>
      <div className="light-t"><span className={x.level === "none" ? "dot" : `dot ${x.level}`} />{x.title}</div>
      <div className="small muted" style={{ marginTop: 4 }}>{x.text}</div>
    </Details>
  );
  const look = g.filter((x) => x.level !== "ok"), ok = g.filter((x) => x.level === "ok");
  return (
    <div className="card mb">
      <h2><span>Health</span><span className="aside">{aside}</span></h2>
      {narrow ? (
        <>
          {look.length ? <div className="lights-grid">{look.map(light)}</div> : null}
          {ok.length ? <details className="more-ok" style={look.length ? { marginTop: 10 } : undefined}><summary><span className="dot ok" />{ok.length} ok<span className="faint"> · tap to list</span></summary><div className="lights-grid" style={{ marginTop: 10 }}>{ok.map(light)}</div></details> : null}
        </>
      ) : <div className="lights-grid">{g.map(light)}</div>}
      <p className="card-foot">One light per check, {fresh ? "from the live status (every few seconds)" : "from the collector's last check (every 5 minutes) while the live status is down"}. Tap a light for its detail and fix. Gray means nobody has checked lately. Demand is how busy your model is across the whole network: quiet is normal for a while and is never a fault.</p>
    </div>
  );
}

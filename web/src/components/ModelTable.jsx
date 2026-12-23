// Network's one "Models" table (2026-12-09): replaces "How busy each model is", "Model supply and
// demand", "What each model pays", "Expected pay on this Studio" and "Macs like yours".
// Rows come from lib/models.js modelRows(); click a column to sort.
import { here } from "../lib/mac.js";
import { useState } from "react";
import { Badge, Seg } from "./ui.jsx";
import { usdSmart, num, big, perM } from "../lib/format.js";
import { sortModelRows } from "../lib/models.js";

const STATUS = { needs_machines: ["Needs Macs", "bad"], balanced: ["Balanced", "ok"], crowded: ["Crowded", "warn"], insufficient_data: ["Not enough data", ""] };
const StatusPill = ({ st }) => { const x = STATUS[st] || [st, ""]; return <Badge tone={x[1] === "bad" ? "warn" : x[1] === "ok" ? "ok" : ""} dot sm>{x[0]}</Badge>; };
const LEVEL_TONE = { "Mostly idle": "", Quiet: "", Normal: "ok", Busy: "info", "Very busy": "info" };
// percent (0–100) as "32%", under 10 with one decimal
const pc = (v) => (v == null ? "—" : (v < 10 ? v.toFixed(1) : Math.round(v)) + "%");
const ph = (v) => (v == null ? "—" : `${usdSmart(v)}/h`);
const ttft = (v) => (v == null ? "—" : v >= 10000 ? Math.round(v / 1000) + " s" : v + " ms");
const dash = (v, f) => (v == null ? "—" : f(v));

// The last hour Darkbloom published demand for (it skips some), e.g. "7 PM: 8.6K · 26 turned away"
const hourOf = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric" });
const lastHourText = (h) => `${hourOf(h.t)}: ${big(h.requests)} · ${num(h.away)} turned away`;

const nowTitle = (r) => [
  r.loaded_now ? `${num(r.busy_macs)} of ${num(r.loaded_now)} Macs with it loaded are busy` : null,
  r.usual != null ? `usual ${pc(r.usual)} at this hour` : "not enough history yet",
  r.low != null && r.high != null ? `range ${pc(r.low)}–${pc(r.high)} this week` : null,
  r.ratio != null ? `${r.ratio < 10 ? r.ratio.toFixed(1) : Math.round(r.ratio)}× usual` : null,
].filter(Boolean).join(" · ");

// [header, sort key or null, cell, phone-visible]
const KEY_COLS = [
  ["Yield / Mac-h", "yield", (r) => <>{r.yield_h != null ? <b className="num">{ph(r.yield_h)}</b> : "—"}{r.yield_busy_h != null ? <div className="small faint">up to {ph(r.yield_busy_h)} busy</div> : null}</>, true],
  ["Busy, 24 h", "busy", (r) => <>{pc(r.busy_24h)}{r.isNew && r.hours_seen != null ? <div className="small faint">first {r.hours_seen} h</div> : null}</>, true],
  // the usual is visible text again, not only on hover (review, 2026-12-09)
  ["Busy now", "now", (r) => <span title={nowTitle(r)}>{pc(r.busy_now)}{r.level ? <div><Badge tone={LEVEL_TONE[r.level]} sm>{r.level}</Badge></div> : null}{r.usual != null ? <div className="small faint">usual {pc(r.usual)}</div> : null}{r.low != null && r.high != null ? <div className="small faint">week {pc(r.low)}–{pc(r.high)}</div> : null}</span>],
  ["Requests / h", "req", (r) => <>{dash(r.requests_h, big)}{r.hours_24 != null && r.hours_24 < 24 && r.requests_total != null ? <div className="small faint">{big(r.requests_total)} in {r.hours_24} h</div> : null}{r.last_hour ? <div className="small faint nw" title="The latest hour Darkbloom published, every turn-away reason counted">{lastHourText(r.last_hour)}</div> : null}</>],
  ["Macs", "macs", (r) => <span title={r.macs_now != null ? `${num(r.macs_now)} have it loaded now` : undefined}>{dash(r.machines, num)}</span>],
  ["Output / 1M", "out", (r) => dash(r.price_out, perM)],
  [here("On this Studio"), "est", (r) => <>{ph(r.est_h)}{r.est_h != null ? <div className="small faint">{[r.est_low != null && r.est_high != null ? `${usdSmart(r.est_low)}–${usdSmart(r.est_high)}` : null, r.est_conf].filter(Boolean).join(" · ")}</div> : null}</>],
];
const MORE_COLS = [
  ["Busy, 7 d", (r) => pc(r.busy_7d)],
  ["Active per warm Mac", (r) => dash(r.act_per_warm, (v) => v.toFixed(2))],
  ["Turned away", (r) => <>{dash(r.turned_away_pct, (v) => v + "%")}{r.turned_away_why && r.turned_away_pct >= 1 ? <div className="small faint">{r.turned_away_why}</div> : null}</>],
  ["Requests / Mac / day", (r) => dash(r.per_machine_day, num)],
  ["Pay / Mac / day", (r) => <>{dash(r.pay_mac_day, usdSmart)}{r.isNew && r.pay_mac_day != null ? <div className="small faint">not settled yet</div> : null}</>],
  ["First token", (r) => ttft(r.ttft_ms)],
  ["Input / 1M", (r) => dash(r.price_in, perM)],
  ["Cached / 1M", (r) => dash(r.price_cached, perM)],
  ["Macs like yours", (r) => r.peers_macs == null ? "—" : <>{num(r.peers_macs)} <span className="faint small">· {num(r.peers_serving)} busy</span></>],
];

export default function ModelTable({ rows }) {
  const [sort, setSort] = useState(["yield", "desc"]);
  const [cols, setCols] = useState("key");
  // models only on the price list go in a line under the table, not as rows of dashes (2026-12-09)
  const list = sortModelRows((rows || []).filter((r) => !r.priceOnly), sort[0], sort[1]);
  const priced = (rows || []).filter((r) => r.priceOnly && r.price_out != null);
  const click = (k) => setSort(([s, d]) => [k, s === k ? (d === "desc" ? "asc" : "desc") : "desc"]);
  return (
    <div className="card mb">
      <h2><span>Models</span><span className="aside">Click a column marked ⇅ to sort</span></h2>
      {/* hidden on phones: the extra columns are hide-sm, so the switch would do nothing there */}
      <div className="trend-ctl hide-sm" style={{ marginBottom: 10, justifyContent: "flex-end" }}><Seg value={cols} options={[["key", "Key columns"], ["all", "All columns"]]} onChange={setCols} label="Columns shown" /></div>
      {list.length ? (
        <div className="scroll"><table className="wide mtable"><thead>
          <tr><th scope="col">Model</th>
            {KEY_COLS.map(([h, k, , phone]) => (
              <th key={k} scope="col" className={"n" + (phone ? "" : " hide-sm")} aria-sort={sort[0] === k ? (sort[1] === "desc" ? "descending" : "ascending") : "none"}>
                <button type="button" className="sort-h" aria-label={`Sort by ${h}`} onClick={() => click(k)}>{h}<span aria-hidden="true" className={sort[0] === k ? "" : "faint"}>{sort[0] === k ? (sort[1] === "desc" ? " ▾" : " ▴") : " ⇅"}</span></button>
              </th>
            ))}
            {cols === "all" ? MORE_COLS.map(([h]) => <th key={h} scope="col" className="n hide-sm">{h}</th>) : null}
          </tr>
          </thead><tbody>
          {list.map((r) => (
            <tr key={r.key} className={r.yours ? "me" : ""}>
              <td title={r.ids.join(" · ")}>{r.name}{r.yours ? <> <span className="faint small">· loaded here</span></> : null}{r.isNew ? <> <Badge tone="info" sm>New</Badge></> : null}
                {r.status ? <div style={{ marginTop: 3 }}><StatusPill st={r.status} /></div> : null}{r.no_mac_7d != null ? <div className="small faint" title="Requests that found every Mac busy over the last 7 days, as Darkbloom's console shows it">{r.no_mac_7d}% found no free Mac, 7 d</div> : null}</td>
              {KEY_COLS.map(([h, k, cell, phone]) => <td key={k} className={"n" + (phone ? "" : " hide-sm")}>{cell(r)}</td>)}
              {cols === "all" ? MORE_COLS.map(([h, cell]) => <td key={h} className="n hide-sm">{cell(r)}</td>) : null}
            </tr>
          ))}
        </tbody></table></div>
      ) : <div className="empty">No model data yet.</div>}
      {priced.length ? <p className="small muted" style={{ marginTop: 10 }}>Also on the price list, no Macs serving it yet: {priced.map((r) => `${r.name} (${perM(r.price_out)} output)`).join(" · ")}</p> : null}
      <details className="card-foot how">
        <summary>How these are worked out</summary>
        <p><b>Yield</b> is what an average loaded Mac earned per hour on the model over the last 24 hours: its tokens at today's list price, divided by every hour a Mac had it loaded. "Up to" is the pay per Mac-hour in the hours Darkbloom published, when it left quiet hours out (new or ramping models).</p>
        <p><b>Busy</b> is the share of the Macs with a model loaded that are serving a request (Busy now: our sample every 5 minutes; Busy, 24 h: Darkbloom's own figure, counted the same way); the more busy, the more paid work to go round. It shows demand, not a promise of jobs. The badge on Busy now compares it with usual at this clock hour: quiet under 0.67×, busy over 1.5×, and mostly idle whenever under 3% of its Macs are busy. Hover it for the usual and this week's range.</p>
        <p>Status is Darkbloom's own, over the last 7 days, as on its console's Network page, with the share of requests that found every Mac busy. <b>Needs Macs</b>: requests are turned away because too few Macs serve it (some need 256 GB). <b>Crowded</b>: more Macs than work. The small line under Requests / h is the latest hour Darkbloom published (it skips some hours). Requests / h averages the hours Darkbloom has published, so a model with fewer hours (the small line) compares fairly. New: on the network under 24 hours. <b>Macs</b> is Darkbloom's 24-hour count of Macs serving the model; hover it for how many have it loaded right now.</p>
        <p>With All columns: <b>Active per warm Mac</b> is a live snapshot of requests in progress per loaded Mac; a model with short jobs can look busy and still pay little. <b>Requests / Mac / day</b> is requests served per Mac. <b>First token</b> is the network's current estimate of the wait before a reply starts. A new model's pay per Mac isn't settled yet.</p>
        <p><b>Prices</b> are what customers pay per 1M tokens, from Darkbloom's public price list (checked every 6 hours); a high price only matters if the model also gets requests. <b>On {here("this Studio")}</b> is the expected pay for model jobs here, with its range and how sure the estimate is; Sandbox pays separately and pauses these. <b>Loaded here</b> marks the model {here("this Studio")} has loaded now. Pay / Mac / day is Darkbloom's 7-day network figure. Macs like yours counts M5 Max Macs on the model.</p>
      </details>
    </div>
  );
}

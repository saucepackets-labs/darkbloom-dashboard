import { here } from "../lib/mac.js";
import { usd, usdSmart, num, big, ago } from "../lib/format.js";
import { useNarrow } from "../lib/data.js";
import { Metric, PageHeader } from "../components/ui.jsx";
import { OverlayBars, TipRows, LoadLines, SupplyScatter } from "../components/Charts.jsx";
import { useScores } from "../lib/scores.js";
import { modelName, modelColor } from "../lib/format.js";
import { IconWallet, IconTarget, IconUsers, IconTrend } from "../components/icons.jsx";
import WeekHeat from "../components/WeekHeat.jsx";
import ModelTable from "../components/ModelTable.jsx";
import { modelRows } from "../lib/models.js";

export default function Network({ data: m }) {
  const W = m.whole || {}, I = W.inference || {};
  const p = m.peers || {};
  const narrow = useNarrow();
  // The scatter's models; the Models table joins all five lists itself (2026-12-09).
  const models = (I.models || []).filter((x) => x.status !== "insufficient_data");
  const sc = useScores();
  const load = sc && sc.load ? sc.load.models : null;
  const rows = modelRows({ market: I.models, load, prices: m.prices, estimates: m.estimates, peers: p.by_model });
  const mine = (load || []).filter((x) => x.mine);
  const is = I.series || [];
  return (
    <>
      <PageHeader title="Network" sub="Model jobs across the whole Darkbloom network, from the same feeds as the console's Network stats page, and your share of it. Sandbox jobs across the network are on the Sandbox page." meta={W.updated ? `Updated ${ago(W.updated)}` : null} />

      <div className="grid g4">
        <Metric icon={IconUsers} lbl="Accounts earning, 24 h" val={num(I.accounts_24h)} note={`${num(p.count)} ${String(p.chip || "similar").replace("Apple ", "")} Macs · ${num(p.serving)} busy now`} />
        <Metric icon={IconTrend} lbl="Requests, 24 h" val={big(I.jobs_24h)} note={`${big(I.tokens_24h)} tokens`} />
        <Metric icon={IconWallet} lbl="Paid, 24 h" val={usd(I.paid_24h)} note={`${usd(I.work_24h)} for work · ${usd(I.rewards_24h)} rewards`} />
        <Metric icon={IconTarget} lbl="Your share, 24 h" val={I.share_24h != null ? I.share_24h + "%" : "—"} note={`${usdSmart(I.ours_24h)} of the work pay · ${I.jobs_share_24h ?? "—"}% of requests`} />
      </div>
      {m.busy_week ? (
        <div className="card mb"><h2><span>Busiest hours of the week</span><span className="aside">Share of Macs serving a request, all models, last {m.busy_week.days} days</span></h2>
          <WeekHeat grid={m.busy_week.pct} fmt={(v) => v.toFixed(1) + "% busy"} color="--inf" label="Network busy share by weekday and hour" />
          <p className="card-foot">From our own samples of the whole network every 5 minutes ({num(m.busy_week.samples)} so far), your local time. Brighter means more of the network's Macs are serving requests, so more paid work to go round.</p>
        </div>
      ) : null}
      <div className="card mb">
        <h2><span>Requests per 30 minutes, whole network, last 24 hours</span><span className="aside">Tap a bar for yours</span></h2>
        {is.length ? <OverlayBars rows={is} total="requests" part="ours" h={150} label="Requests per 30 minutes, whole network"
          fmt={(v) => v >= 1000 ? Math.round(v / 1000) + "K" : Math.round(v)}
          ticks={is.map((r, i) => [i, r]).filter(([i]) => i % 8 === 0).map(([i, r]) => [i, new Date(r.t * 1000).toLocaleTimeString([], { hour: "numeric" })])}
          tip={(r) => <TipRows title={new Date(r.t * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })} rows={[["--rw", "All Macs", `${num(r.requests)} requests`], ["--inf", "Yours", `${num(r.ours)} (${r.requests ? ((r.ours / r.requests) * 100).toFixed(1) : 0}%)`]]} />} /> : null}
      </div>

      {models.length ? (
        <div className="card mb"><h2><span>Where the work is: Macs vs busy, last 24 hours</span></h2>
          <SupplyScatter models={models} narrow={narrow} h={narrow ? 240 : 280} />
          <p className="card-foot">Each dot is a model. Left is fewer Macs loaded, up is a bigger share of them serving requests, over the last 24 hours. High dots have work waiting; low dots have more Macs than work, however many Macs they have. Colour is Darkbloom's status, as in the table below, and it follows how busy a model is. Tap a dot for its yield.</p>
        </div>
      ) : null}
      <ModelTable rows={rows} />
      {mine.length ? (
        <div className="card mb"><h2><span>Models {here("this Studio")} runs, busy share, last 24 hours</span>
          <span className="legend">{mine.map((x) => <span key={x.model}><i style={{ background: `var(${modelColor(x.model)})` }} />{modelName(x.model)}</span>)}<span className="faint">dashed: usual</span></span></h2>
          <LoadLines models={mine} label="Share of Macs busy per hour for your models, with the usual for each hour" />
        </div>
      ) : null}
    </>
  );
}

import { here } from "../lib/mac.js";
import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { dshort, tm, ago } from "../lib/format.js";
import { Md, SmallPill, PageHeader, Banner, Badge } from "../components/ui.jsx";
import { IconExternal } from "../components/icons.jsx";

const newsOpen = {}; // remembered across tab switches
const SbTag = () => <span style={{ marginLeft: 6 }}><SmallPill>Sandbox</SmallPill></span>;
const Item = ({ h, text }) => (
  <div className="row" style={{ alignItems: "flex-start" }}><span className="k" style={{ color: "var(--text)", alignItems: "flex-start" }}><span className={`dot ${h.sandbox ? "ok" : ""}`} style={{ marginTop: 7 }} /><span><Md t={text} />{h.sandbox ? <SbTag /> : null}</span></span></div>
);

// The extra changes slide open (motion height animation) instead of jumping the page.
function Release({ r, current }) {
  const [open, setOpenS] = useState(!!newsOpen[r.v]);
  const setOpen = (v) => { newsOpen[r.v] = v; setOpenS(v); };
  const all = r.highlights;
  return (
    <div className="card mb">
      <h2><span style={{ display: "inline-flex", alignItems: "center", gap: 8, fontSize: 15 }}>Darkbloom {r.v}{r.v === current ? <Badge tone="ok" dot sm>On {here("your Studio")}</Badge> : null}</span>
        <span className="aside">released {dshort(r.published)}{r.installed_at ? ` · installed here ${dshort(r.installed_at)} ${tm(r.installed_at)}` : ""}</span></h2>
      {all.length ? (
        <>
          <div className="list">{all.slice(0, 6).map((h, i) => <Item key={i} h={h} text={h.text} />)}</div>
          <AnimatePresence initial={false}>
            {open && all.length > 6 ? (
              <motion.div className="morewrap" key="more" initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }}
                transition={{ type: "spring", duration: 0.35, bounce: 0 }}>
                <div className="list" style={{ borderTop: "1px solid var(--line)" }}>{all.slice(6).map((h, i) => <Item key={i} h={h} text={h.text} />)}</div>
              </motion.div>
            ) : null}
          </AnimatePresence>
          {all.length > 6 ? <button className="b sm" onClick={() => setOpen(!open)} style={{ marginTop: 12 }}>{open ? "Show fewer" : `Show all ${all.length} changes`}</button> : null}
        </>
      ) : <div className="empty">No summary in the release notes.</div>}
      <div className="small" style={{ marginTop: 14 }}><a href={r.url} target="_blank" rel="noopener">Full release notes <IconExternal style={{ width: 12, height: 12, verticalAlign: -1 }} /></a>{r.sandbox_count ? <span className="faint"> · {r.sandbox_count} Sandbox or CI change{r.sandbox_count > 1 ? "s" : ""}</span> : null}</div>
    </div>
  );
}

export default function News({ data: n }) {
  const upToDate = n.current && n.latest && n.current === n.latest, known = n.current && n.latest;
  // Sandbox changes first: they touch most of the pay
  const up = [...(n.upcoming || [])].sort((x, y) => (y.sandbox ? 1 : 0) - (x.sandbox ? 1 : 0));
  const [allUp, setAllUp] = useState(false);
  const rels = (n.releases || []).filter((r) => r.highlights.length || r.installed_at);
  // your version, then what's coming, then the rest (2026-12-23)
  const mine = rels.find((r) => r.v === n.current), rest = rels.filter((r) => r !== mine), open = rest.slice(0, 2), older = rest.slice(2);
  return (
    <>
      {/* A board like Home (2026-12-09, plans/2026-12-09-pages-as-boards.md): your release and the next
          two in full, older ones folded, the links as one line. */}
      <PageHeader title="News" meta={n.updated ? `Updated ${ago(n.updated)}` : null} />
      <Banner level={upToDate ? "ok" : known ? "warn" : "info"} title={upToDate ? `You're on the latest version, ${n.current}` : known ? `Darkbloom ${n.latest} is out; you're on ${n.current}` : "Couldn't check for new releases"} style={{ marginBottom: 16 }}>
        <p>{upToDate ? "Darkbloom updates itself, so new versions install on their own." : known ? "Darkbloom updates itself, usually within a few hours of a release. Nothing to do." : `${n.current ? `You're on ${n.current}. ` : ""}The release list didn't load. It's tried again every few minutes.`}</p>
      </Banner>
      {mine ? <Release key={mine.v} r={mine} current={n.current} /> : null}
      <div className="card mb"><h2><span>Coming in the next release</span>{up.length ? <span className="aside">{up.length} change{up.length === 1 ? "" : "s"} waiting · merged, not released</span> : null}</h2>
        <div className="list">{up.length ? (allUp ? up : up.slice(0, 5)).map((u, i) => <Item key={i} h={u} text={u.topic} />) : <div className="empty">Nothing waiting right now.</div>}</div>
        {up.length > 5 ? <button className="b sm" style={{ marginTop: 12 }} onClick={() => setAllUp(!allUp)}>{allUp ? "Show fewer" : `Show all ${up.length}`}</button> : null}</div>
      {open.map((r) => <Release key={r.v} r={r} current={n.current} />)}
      {older.length ? (
        <div className="card mb"><h2><span>Older releases</span><span className="aside">{older.length}</span></h2>
          {older.map((r) => (
            <details key={r.v} className="older">
              <summary><b>{r.v}</b>{r.v === n.current ? <> <Badge tone="ok" dot sm>On {here("your Studio")}</Badge></> : null} <span className="faint">· {dshort(r.published)}{r.name && r.name !== r.v && r.name !== "v" + r.v ? ` · ${r.name}` : ""}{r.highlights.length ? ` · ${r.highlights.length} change${r.highlights.length === 1 ? "" : "s"}` : ""}</span></summary>
              {r.highlights.length ? <div className="list">{r.highlights.map((h, i) => <Item key={i} h={h} text={h.text} />)}</div> : <div className="empty">No summary in the release notes.</div>}
              <div className="small" style={{ margin: "8px 0 4px" }}><a href={r.url} target="_blank" rel="noopener">Full release notes <IconExternal style={{ width: 12, height: 12, verticalAlign: -1 }} /></a>{r.installed_at ? <span className="faint"> · installed here {dshort(r.installed_at)} {tm(r.installed_at)}</span> : null}{r.sandbox_count ? <span className="faint"> · {r.sandbox_count} Sandbox or CI change{r.sandbox_count > 1 ? "s" : ""}</span> : null}</div>
            </details>
          ))}
        </div>
      ) : null}
      <p className="small muted follow">Follow along: <a href="https://darkbloom.slack.com/" target="_blank" rel="noopener">Slack #sandbox</a> (announcements; turn on notifications in the phone app) · <a href="https://github.com/Layr-Labs/d-inference/releases" target="_blank" rel="noopener">GitHub releases</a> · <a href="https://console.darkbloom.dev/providers" target="_blank" rel="noopener">Console</a> · <a href="https://console.darkbloom.dev/stats" target="_blank" rel="noopener">Network stats</a></p>
    </>
  );
}

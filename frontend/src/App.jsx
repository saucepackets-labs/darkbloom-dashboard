import { useCallback, useEffect, useRef, useState } from "react";
import { Tabs } from "@base-ui/react/tabs";
import { Popover } from "@base-ui/react/popover";
import { toast } from "sonner";
import { usePageData, useLive, useHash, fetchMe, fetchJobs, postAction } from "./lib/data.js";
import { ago, srvNow, modelName } from "./lib/format.js";
import { activity, reloading } from "./lib/activity.js";
import { offlineStatus } from "./lib/fresh.js";
import { PageSkeleton, Banner, PageGuard } from "./components/ui.jsx";
import { IconChevronDown, IconChevronRight } from "./components/icons.jsx";
import { MAC, pageOn, here } from "./lib/mac.js";
import { useConfirm } from "./components/Confirm.jsx";
import Home from "./pages/Home.jsx";
import Earnings from "./pages/Earnings.jsx";
import Sandbox from "./pages/Sandbox.jsx";
import Control from "./pages/Control.jsx";
import Network from "./pages/Network.jsx";
import System from "./pages/System.jsx";
import News from "./pages/News.jsx";

const ALL_PAGES = [
  ["home", "Home", <><path d="M3 11l9-8 9 8" /><path d="M5 10v10h14V10" /></>, Home],
  ["earnings", "Earnings", <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />, Earnings],
  ["sandbox", "Sandbox", <><rect x="3" y="4" width="18" height="16" rx="2" /><path d="M7 9l3 3-3 3M12 15h5" /></>, Sandbox],
  ["control", "Control", <><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" /><circle cx="16" cy="6" r="2" /><circle cx="10" cy="12" r="2" /><circle cx="18" cy="18" r="2" /></>, Control],
  ["market", "Network", <><path d="M3 17l6-6 4 4 8-8" /><path d="M15 7h6v6" /></>, Network],
  ["system", "System", <><rect x="4" y="4" width="16" height="16" rx="3" /><path d="M9 9h6v6H9z" /></>, System],
  ["news", "News", <><path d="M5 4h11a2 2 0 0 1 2 2v13a1 1 0 0 0 2 0V8" /><path d="M4 4v15a1 1 0 0 0 1 1h14" /><path d="M8 8h6M8 12h6M8 16h4" /></>, News],
];
// Sandbox and Control show only where the Mac has them (settings.json).
const PAGES = ALL_PAGES.filter((p) => pageOn(p[0]));

export const SB_EXPLAINS = ["loaded", "approved", "switch", "jobs"];

// Live status from the stream (the checks rerun on fresh Darkbloom and Sandbox status every
// 15 s) laid over the 5-minute home data: pill, problems and "Right now". Older than a minute
// counts as gone, and the 5-minute data shows as before. (2026-11-12)
// Since 2026-11-16 the status is live only: without a fresh live view the page says it is
// connecting instead of showing the 5-minute verdict, which could be minutes behind. Since
// 2026-12-23 the problems that verdict knew about stay on screen meanwhile; only "fine" waits for
// the live view (lib/fresh.js).
function withLive(h, L, waited) {
  const S = L && L.status;
  if (!h) return h;
  if (!S || srvNow() - S.at > 60) return { ...h, ...offlineStatus(h, srvNow(), waited, !!(L && srvNow() - L.now < 90)), live_at: null };
  return { ...h, pill: S.pill, problems: S.problems, now: { ...h.now, ...S.now }, live_at: S.status_at || S.at };
}

// Status pill: the latest verdict (live when the stream is on, else the 5-minute one),
// corrected by the live feed (a Sandbox job explains an unloaded model; jobs coming back after
// a reload clear the "no jobs" warning).
// What the live feed says that the last verdict may not know yet: a Sandbox job running, or jobs
// back after a reload. Shared with the System page's health grid (2026-12-09).
export function liveFlags(L) {
  const liveFresh = !!(L && srvNow() - L.now < 90);
  const sbLive = !!(liveFresh && L.sandbox && L.sandbox.running);
  const jobsOk = !!(liveFresh && !sbLive && (L.now - L.last_job_at < 120 || (L.sandbox && L.sandbox.model_loaded_at && L.now - L.sandbox.model_loaded_at < 600) || reloading(L)));
  return { liveFresh, sbLive, jobsOk };
}

function pillFor(h, L) {
  if (!h) return { cls: "stale", text: "Loading", problems: [], stale: false, liveFresh: false, updated: srvNow() };
  const stale = srvNow() - h.updated > 15 * 60;
  const { liveFresh, sbLive, jobsOk } = liveFlags(L);
  const probs = h.problems || [];
  const real = probs.filter((c) => !(sbLive && SB_EXPLAINS.includes(c.id)) && !(jobsOk && c.id === "jobs"));
  const worst = real.find((c) => c.level === "bad") || real[0];
  const override = sbLive || (jobsOk && probs.some((c) => c.id === "jobs"));
  // Health only (2026-11-16): what's running is said once, in Home's "Right now".
  const pl = !override ? h.pill : worst ? { level: worst.level, text: worst.label } : { level: "ok", text: "All good" };
  const isLive = !!h.live_at;
  const old = stale && (!isLive || pl.level === "ok");   // a live problem outranks old history
  const text = old ? `Data is ${ago(h.updated).replace(" ago", "")} old` : pl.text;   // the pulsing dot says it's live
  return { cls: (old ? "stale" : pl.level) + (isLive && !stale ? " live" : ""), text, stale, problems: real, liveFresh: !!liveFresh, live: isLive,
           checkedAt: h.live_at, updated: h.updated, title: stale ? here("The collector hasn't run lately. Check the Studio.") : text };
}

const CONFIRMS = {
  restart: { title: "Restart Darkbloom?", body: "Jobs in progress finish first; it's back in a minute or two.", action: "Restart" },
  take_control: { title: "Take control back?", body: here("Quit BloomGauge on the Studio first. Our watchdog and the Switch and Restart buttons turn on."), action: "Take control" },
};
const LABELS = { restart: "Restarting Darkbloom", switch: "Switching model", quiet: "Turning on quiet mode", quiet_off: "Ending quiet mode", refresh: "Refreshing data", take_control: "Taking control back" };

// Signed-in user and action jobs. Each action gets a Sonner toast that starts as "loading"
// and turns into success or failure when the job finishes (polled every 4 s meanwhile).
function useControl(refreshData) {
  const [me, setMe] = useState(null);
  const [jobs, setJobs] = useState([]);
  const [ready, setReady] = useState(false);
  const pending = useRef({});
  const poll = useRef(null);
  const confirm = useConfirm();
  const reload = useCallback(async () => {
    const m = await fetchMe();
    const j = m ? await fetchJobs() : [];
    setMe(m); setJobs(j); setReady(true);
    // A job the server no longer lists (it keeps the last 15) can't be followed: say it was sent.
    const ids = new Set(j.map((x) => x.id));
    for (const [id, tid] of Object.entries(pending.current)) if (!ids.has(id)) { delete pending.current[id]; toast.success(here("Sent to the Studio"), { id: tid }); }
    for (const job of j) {
      const tid = pending.current[job.id];
      if (tid == null || !job.finished) continue;
      delete pending.current[job.id];
      const last = (job.output || "").trim().split("\n").pop();
      if (job.ok) toast.success(`${job.action}: done`, { id: tid, description: last || undefined });
      else toast.error(`${job.action}: didn't work`, { id: tid, description: last || undefined, duration: 10000 });
      refreshData();
    }
    clearTimeout(poll.current);
    if (m && j.some((x) => !x.finished)) poll.current = setTimeout(reload, 4000);
  }, [refreshData]);
  useEffect(() => { reload(); return () => clearTimeout(poll.current); }, [reload]);
  // One failed /api/me (the server restarting) used to leave Control read-only until a reload.
  useEffect(() => {
    if (!ready || me) return undefined;
    const again = () => { if (!document.hidden) reload(); };
    const id = setInterval(again, 60000);
    document.addEventListener("visibilitychange", again);
    return () => { clearInterval(id); document.removeEventListener("visibilitychange", again); };
  }, [ready, me, reload]);

  const act = useCallback(async (action, extra) => {
    const spec = action === "switch" ? { title: `Switch to ${extra.label}?`, body: "Darkbloom drains running jobs, then loads the model. Model jobs pause for a few minutes.", action: "Switch" } : CONFIRMS[action];
    if (spec && !(await confirm(spec))) return;
    const tid = toast.loading(action === "quiet" ? `Quiet mode for ${extra.minutes < 60 ? extra.minutes + " min" : extra.minutes / 60 + " h"}` : LABELS[action] || action);
    try {
      const job = await postAction(action, action === "switch" ? { model: extra.model } : extra);
      if (job && job.id) pending.current[job.id] = tid; else toast.success("Done", { id: tid });
    } catch (e) {
      toast.error(e instanceof TypeError ? here("Couldn't reach the Studio") : e.message, { id: tid, duration: 10000 });
    }
    reload();
  }, [confirm, reload]);
  return { me, jobs, ready, act };
}

// Header status: the pill opens a popover with what's wrong (or that all is well), when the
// data was collected, and whether the live feed is connected.
function StatusPopover({ pill, failed }) {
  if (failed) return <span className="pill stale"><span className="pt">Can't reach {here("the Studio")}</span></span>;
  return (
    <Popover.Root>
      <Popover.Trigger className={`pill ${pill.cls}`} aria-label={`Status: ${pill.text}`}>
        <span className="pt">{pill.text}</span><IconChevronDown />
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Positioner className="pop-pos" side="bottom" align="end" sideOffset={8} collisionPadding={12}>
          <Popover.Popup className="pop">
            <Popover.Title render={<h4 />}>{MAC.name} status<span className={`badge ${pill.cls} dotted sm`}>{pill.stale ? "Stale" : pill.problems.length ? `${pill.problems.length} to look at` : "All good"}</span></Popover.Title>
            {pill.stale ? <Banner level="warn" title="The data is out of date"><p>The collector hasn't run lately. Check {here("the Studio")}.</p></Banner> : null}
            <div className="list">
              {pill.problems.length ? pill.problems.map((c, i) => (
                <div className="row" key={(c.id || "") + i} style={{ alignItems: "flex-start" }}>
                  <span className="k strong" style={{ alignItems: "flex-start" }}><span className={`dot ${c.level}`} style={{ marginTop: 7 }} /><span>{c.label}{c.fix ? <div className="small muted">{c.fix}</div> : null}</span></span>
                </div>
              )) : pill.stale ? null : <div className="row"><span className="k strong"><span className="dot ok" />Earning normally, nothing needs you</span></div>}
            </div>
            <div className="foot"><span>{pill.live ? <>Live, checked {ago(pill.checkedAt)} · history {ago(pill.updated)}</> : <>Data {ago(pill.updated)} · live feed {pill.liveFresh ? "on" : "off"}</>}</span><a href="#system" onClick={() => document.activeElement && document.activeElement.blur()}>All checks <IconChevronRight style={{ width: 12, height: 12, verticalAlign: -2 }} /></a></div>
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}

export default function App() {
  let page = useHash();
  if (!PAGES.some((p) => p[0] === page)) page = "home";   // "#room", the Control Room's old address, too
  const P = PAGES.find((p) => p[0] === page);
  const { data, error, refresh } = usePageData(page);
  const live = useLive();
  const ctl = useControl(refresh);
  const [waited, setWaited] = useState(0);
  useEffect(() => { const id = setTimeout(() => setWaited(20), 20000); return () => clearTimeout(id); }, []);
  const home = withLive(page === "home" ? data[0] : data[1], live, waited);
  const pageData = page === "home" ? home : data[0];
  const pill = pillFor(home, live);
  const st = home && home.live_at ? home.now : null;
  const act = activity(live, srvNow(), { loaded: st && Array.isArray(st.model) ? st.model.map(modelName) : null });
  useEffect(() => { document.title = MAC.name + " · " + P[1]; }, [P]);

  const Page = P[3];
  const ready = pageData && home;
  const go = (v) => { if (v !== page) location.hash = v; };
  return (
    <>
      <header className="app" data-health={pill.cls.split(" ")[0]}>
        <a className="brand" href="#home"><i aria-hidden="true" /><b>{MAC.name}</b><span className="hw">{MAC.hardware}</span></a>
        <span className={`act ${act.kind}`} title={act.lanes.filter((l) => l.on).map((l) => `${l.name}: ${l.text}`).join("\n") || undefined}><i aria-hidden="true" /><span className="act-k">Running</span><b>{act.word}</b></span>
        <Tabs.Root className="tabs-root" value={page} onValueChange={go}>
          <Tabs.List className="tabs" aria-label="Sections">
            {PAGES.map((p) => <Tabs.Tab key={p[0]} value={p[0]}>{p[1]}</Tabs.Tab>)}
            <Tabs.Indicator className="ind" />
          </Tabs.List>
        </Tabs.Root>
        <StatusPopover pill={pill} failed={!home && error} />
      </header>
      <main className="wrap">
        {ready ? <PageGuard key={page}><Page data={pageData} home={home} live={live} ctl={ctl} /></PageGuard> : error ? (
          <Banner level="warn" title="Couldn't load this page"><p>{here("The Studio")} didn't answer, or the data isn't there yet. It refreshes every 5 minutes.</p></Banner>
        ) : <PageSkeleton />}
      </main>
      <nav className="bottom" aria-label="Sections">
        {PAGES.map((p) => (
          <a key={p[0]} href={`#${p[0]}`} className={p[0] === page ? "on" : ""} aria-current={p[0] === page ? "page" : undefined}><svg viewBox="0 0 24 24">{p[2]}</svg>{p[1]}</a>
        ))}
      </nav>
    </>
  );
}

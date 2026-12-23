import { clock, srvNow } from "./format.js";
import { useEffect, useRef, useState, useSyncExternalStore, useCallback } from "react";

// The 5-minute data files are written by pages.sh into the web folder's data/ (2026-11-12;
// v2/data until v1 and v2 were removed).
const DATA = "/data/";   // the dashboard is at "/" since 2026-12-09
const cache = {};
export const cached = (p) => cache[p] && cache[p].data;

export async function load(p, force) {
  const c = cache[p];
  if (!force && c && Date.now() - c.at < 30000) return c.data;
  const r = await fetch(`${DATA}${p}.json?_=${Date.now()}`, { cache: "no-store" });
  if (!r.ok) throw new Error("no data");
  const data = await r.json();
  cache[p] = { at: Date.now(), data };
  return data;
}

const isJson = (r) => r.ok && (r.headers.get("content-type") || "").includes("json");

// Page data plus home (the status pill and live overlays need it on every tab).
// Reloads as soon as the server says the collector wrote new files (the "pages" event on the
// live stream), every 60 s as a fallback while the tab is visible, and when it comes back into view.
export function usePageData(page) {
  const files = page === "control" ? ["control", "home"] : page === "home" || page === "room" ? ["home"] : [page, "home"];
  const key = files.join(",");
  const [state, setState] = useState(() => ({ key, data: files.map(cached), error: null }));
  const run = useCallback(async (force) => {
    try {
      const data = await Promise.all(files.map((f) => load(f, force)));
      setState({ key, data, error: null });
    } catch (e) {
      console.warn("data load failed", e);
      setState((s) => ({ key, data: s.key === key ? s.data : files.map(cached), error: e }));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => {
    run(false);
    const iv = setInterval(() => { if (!document.hidden) run(true); }, 60000);
    const vis = () => { if (!document.hidden) run(true); };
    const fresh = () => run(true);
    document.addEventListener("visibilitychange", vis);
    window.addEventListener("studio-pages", fresh);
    return () => { clearInterval(iv); document.removeEventListener("visibilitychange", vis); window.removeEventListener("studio-pages", fresh); };
  }, [run]);
  const data = state.key === key ? state.data : files.map(cached);
  // A stable function: a new one each render made useControl reload /api/me and /api/jobs after
  // every render, without end (found 2026-11-12).
  const refresh = useCallback(() => run(true), [run]);
  return { data, error: state.key === key ? state.error : null, refresh };
}

// Another page's 5-minute file (Home reads the Sandbox and Network ones, Control the System one).
// undefined: not loaded yet; null: couldn't be read. Refreshed every 5 minutes, as it is written.
export function useFile(name) {
  const [d, setD] = useState(() => cached(name));
  useEffect(() => {
    let alive = true;
    const get = () => load(name).then((v) => { if (alive) setD(v); }, () => { if (alive) setD((o) => o || null); });
    get(); const id = setInterval(get, 300000);
    return () => { alive = false; clearInterval(id); };
  }, [name]);
  return d;
}

// Phone width, the same breakpoint .hide-sm uses.
export function useNarrow() {
  const q = "(max-width: 640px)";
  const [n, setN] = useState(() => window.matchMedia(q).matches);
  useEffect(() => { const m = window.matchMedia(q); const f = () => setN(m.matches); m.addEventListener("change", f); return () => m.removeEventListener("change", f); }, []);
  return n;
}

// Live feed. The server streams a fresh view every few seconds (/api/stream, Server-Sent
// Events): pay, the Sandbox right now, machine health, and `status` (the checks rerun on fresh
// Darkbloom and Sandbox status). Whenever the stream isn't delivering, the page asks /api/live
// every 15 s (30 s when that fails, 60 s when hidden). One failed check keeps the last answer
// for 2 minutes. (2026-11-12)
// The browser gives up on an EventSource for good after one error response (a 502 while the
// server restarts, a Tailscale hiccup), so the page reopens it itself with a growing wait, and
// reopens it when it goes quiet for 30 s. Before this, a tab open across a server restart froze
// with no updates at all. (2026-11-13)
export function useLive() {
  const [live, setLive] = useState(null);
  const last = useRef(null);
  useEffect(() => {
    let timer, retry, guard, es, dead = false, streaming = false, gotAt = 0, wait = 5000;
    // A view more than a minute old is not "live" (one sent from before a long gap): ignore it
    // and keep showing the 5-minute data with its own age. (2026-11-16)
    const take = (L) => {
      if (L && typeof L.sent === "number") clock.skew = Date.now() / 1000 - L.sent;
      if (L && !(srvNow() - L.now < 60)) L = null;
      if (!L && last.current && srvNow() - last.current.now < 120) L = last.current;
      last.current = L; setLive(L);
    };
    const tick = async () => {
      clearTimeout(timer);
      if (streaming) return;
      let L = null;
      try { const r = await fetch("/api/live", { cache: "no-store" }); if (isJson(r)) L = await r.json(); } catch (e) { /* offline or plain address */ }
      if (dead || streaming) return;
      take(L);
      clearTimeout(timer);
      timer = setTimeout(tick, document.hidden ? 60000 : L ? 15000 : 30000);
    };
    const fallBack = () => { if (streaming) { streaming = false; tick(); } };
    const open = () => {
      clearTimeout(retry);
      if (dead || typeof EventSource === "undefined") return;
      if (es) es.close();
      const me = es = new EventSource("/api/stream");
      me.addEventListener("live", (e) => {
        if (me !== es) return;
        streaming = true; gotAt = Date.now(); wait = 5000; clearTimeout(timer);
        try { take(JSON.parse(e.data)); } catch (err) { /* ignore a bad event */ }
      });
      me.addEventListener("pages", () => window.dispatchEvent(new Event("studio-pages")));
      me.onerror = () => {
        if (me !== es) return;
        fallBack();      // keep data coming by polling while the stream is down
        if (me.readyState === 2) {      // closed for good: reopen later, waiting longer each time
          es = null; me.close();
          retry = setTimeout(open, document.hidden ? Math.max(wait, 60000) : wait);
          wait = Math.min(wait * 2, 120000);
        }
      };
    };
    // Quiet for 30 s (a proxy or a sleeping phone dropped it without an error): start over.
    guard = setInterval(() => {
      if (document.hidden || !streaming || Date.now() - gotAt < 30000) return;
      fallBack(); open();
    }, 10000);
    open();
    tick();      // the first answer right away; the stream takes over when it connects
    const vis = () => {
      if (document.hidden) return;
      if (!streaming) tick();
      if (!es || Date.now() - gotAt > 30000) { wait = 5000; open(); }
    };
    document.addEventListener("visibilitychange", vis);
    return () => { dead = true; clearTimeout(timer); clearTimeout(retry); clearInterval(guard); if (es) es.close(); document.removeEventListener("visibilitychange", vis); };
  }, []);
  return live;
}

// Control server session: who is signed in (Tailscale login) and the recent action jobs.
export async function fetchMe() {
  try { const r = await fetch("/api/me", { cache: "no-store" }); return isJson(r) ? await r.json() : null; } catch (e) { return null; }
}
export async function fetchJobs() {
  try { const r = await fetch("/api/jobs", { cache: "no-store" }); return isJson(r) ? ((await r.json()).jobs || []) : []; } catch (e) { return []; }
}
export async function postAction(action, extra) {
  const r = await fetch("/api/action", { method: "POST", headers: { "Content-Type": "application/json", "X-Studio-Control": "1" }, body: JSON.stringify({ action, ...(extra || {}) }) });
  let j = {};
  try { j = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error(j.error || "That didn't work");
  return j.job;
}

// Names and prices anyone who may open the dashboard can change (SettingsForm.jsx).
export async function fetchSettings() {
  try { const r = await fetch("/api/settings", { cache: "no-store" }); return isJson(r) ? await r.json() : null; } catch (e) { return null; }
}
export async function saveSettings(body) {
  const r = await fetch("/api/settings", { method: "POST", headers: { "Content-Type": "application/json", "X-Studio-Control": "1" }, body: JSON.stringify(body) });
  let j = {};
  try { j = await r.json(); } catch (e) { /* not JSON */ }
  if (!r.ok) throw new Error(j.error || "That didn't work. Nothing was saved.");
  return j;
}

export const cssv = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

export function useHash() {
  const get = () => (location.hash.replace("#", "") || "home").split("?")[0];
  const [h, setH] = useState(get);
  useEffect(() => {
    const on = () => { window.scrollTo(0, 0); setH(get()); };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return h;
}

export function useVisible() {
  const [v, setV] = useState(() => !document.hidden);
  useEffect(() => { const on = () => setV(!document.hidden); document.addEventListener("visibilitychange", on); return () => document.removeEventListener("visibilitychange", on); }, []);
  return v;
}

// /api/scores (2026-11-17): load vs usual for every model, and how often our pick was right.
// Its inputs change every 5 minutes, so one fetch a minute is plenty; all pages share it.
import { useEffect, useState } from "react";

let cache = null;
const subs = new Set();
let timer = null;
async function get() {
  try {
    const r = await fetch("/api/scores", { cache: "no-store" });
    if (r.ok && (r.headers.get("content-type") || "").includes("json")) { cache = await r.json(); subs.forEach((f) => f(cache)); }
  } catch (e) { /* plain address or offline: keep the last one */ }
}
export function useScores() {
  const [v, setV] = useState(cache);
  useEffect(() => {
    subs.add(setV);
    if (!timer) { get(); timer = setInterval(get, 60000); }
    return () => { subs.delete(setV); if (!subs.size) { clearInterval(timer); timer = null; } };
  }, []);
  return v;
}

// The live panels at the top of the Sandbox and System pages (2026-12-23). Pure.
import { MAC, drive } from "./mac.js";
import { mins, sandboxType } from "./format.js";
const fin = (v) => typeof v === "number" && Number.isFinite(v);
export const osName = (os) => (os === "linux" ? "Linux" : "macOS");
export const osOf = (model) => (/linux/.test(String(model || "")) ? "linux" : "macos");

// 0:07, 6:40, 1:02:09
export function clock(s) {
  const n = Math.max(0, Math.floor(s)), h = Math.floor(n / 3600), m = Math.floor((n % 3600) / 60), p = (x) => String(x).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(n % 60)}` : `${m}:${p(n % 60)}`;
}

// The jobs running now. An older server sends only the newest one and a count.
function running(S) {
  if (!S || !S.running) return [];
  if (Array.isArray(S.list)) return S.list;
  return S.starting && S.phase ? [] : [{ os: osOf(S.profile), agent: S.kind === "agent", since: S.starting ? null : S.since }];
}

// One card per slot, macOS first: what runs there and for how long, or when that type last had a job.
// S: the live Sandbox, or null (then a card says nothing about now).
export function slotCards({ slots, S, payments, types, accepting = true, now }) {
  const out = [], jobs = running(S);
  for (const os of ["macos", "linux"]) {
    const n = slots && slots[os] && fin(slots[os].total) ? slots[os].total : 0, mine = jobs.filter((j) => j.os === os);
    const last = (payments || []).find((p) => p && osOf(p.model) === os), type = (types || []).find((t) => t && t.os === os);
    for (let i = 0; i < Math.max(n, mine.length); i++) {
      const c = { key: os + i, name: osName(os) + (Math.max(n, mine.length) > 1 ? ` ${i + 1}` : ""), on: false, big: "Free", text: "", pct: null }, j = mine[i];
      if (!S) Object.assign(c, { big: "—", text: "Not live" });
      else if (j) {
        c.on = true;
        c.big = j.since ? clock(now - j.since) : "Starting";
        const mid = !j.agent && type && fin(type.mid_min) && type.mid_min > 0 ? type.mid_min * 60 : null;
        c.text = j.agent ? "Agent session" : !j.since ? "Its machine is starting up" : mid ? `Half finish within ${mins(mid)}` : "Running a job";
        if (mid && j.since) c.pct = Math.min(100, Math.max(2, ((now - j.since) / mid) * 100));
      } else if (!accepting) Object.assign(c, { big: "Paused", text: "Not taking jobs" });
      else c.text = last ? `Last ${osName(os)} job ${mins(Math.max(0, now - last.t))} ago` : "No jobs yet";
      out.push(c);
    }
  }
  return out;
}

// The last 24 hours, one lane per job type: when each paid job ran, and what runs now up to the edge.
export function jobLanes({ payments, S, now, hours = 24 }) {
  const from = now - hours * 3600, at = (t) => ((Math.min(now, Math.max(from, t)) - from) / (now - from)) * 100;
  const lanes = { macos: [], linux: [] };
  for (const p of payments || []) {
    if (!p || !fin(p.t) || p.t <= from || p.t > now + 300) continue;
    const start = p.t - (fin(p.busy) ? p.busy : 60);
    lanes[osOf(p.model)].push({ key: "p" + p.t + lanes[osOf(p.model)].length, start, end: p.t, usd: p.usd, type: sandboxType(p.model), left: at(start), width: at(p.t) - at(start) });
  }
  for (const [i, j] of running(S).entries()) if (j.since && lanes[j.os]) lanes[j.os].push({ key: "now" + i, start: j.since, end: now, now: true, type: j.agent ? "Agent session" : osName(j.os), left: at(j.since), width: 100 - at(j.since) });
  return ["macos", "linux"].map((os) => ({ os, name: osName(os), jobs: lanes[os].sort((a, b) => a.start - b.start),
    usd: lanes[os].reduce((a, j) => a + (fin(j.usd) ? j.usd : 0), 0), n: lanes[os].filter((j) => !j.now).length }));
}
// The job nearest to a point on the strip (0 to 100), when one is close.
export function jobAt(jobs, x) {
  let best = null, d = 1.5;
  for (const j of jobs) { const k = x < j.left ? j.left - x : x > j.left + j.width ? x - j.left - j.width : 0; if (k < d) { d = k; best = j; } }
  return best;
}

// One line on whether finished jobs were paid (sandbox-pay.json), or null when it isn't known.
export function payCheck(p, now) {
  if (!p || !fin(p.at) || now - p.at > 3600 || !p.checked_7d) return null;
  const c = p.checked_7d, u = p.unpaid_7d || 0;
  return { ok: u < 2 || u < 0.02 * c,   // a lost payment now and then is Darkbloom's normal
     text: `${u ? `${c - u} of ${c}` : `All ${c}`} jobs of the last 7 days were paid`, ids: (p.unpaid || []).filter((x) => x && x.t > now - 7 * 86400) };
}

// Names of the external drives come from settings.json (lib/mac.js); these stand in without them.
const DRIVE = { internal: ["Internal", "Darkbloom, models, macOS"], external: ["External drive", ""], sandbox_ssd: ["Sandbox drive", "Sandbox disks"] };
export const gb = (x) => (!fin(x) ? "—" : x >= 995 ? (x / 1000).toFixed(x >= 9950 ? 0 : 1) + " TB" : Math.round(x) + " GB");
export function driveRows(drives, writes, mac = MAC) {
  const w = (writes && writes.per_day) || {};
  return (drives || []).filter((d) => d && DRIVE[d.key]).map((d) => {
    const own = drive(d.key, mac), [name, use] = own ? [own.name, own.use || ""] : DRIVE[d.key];
    if (d.missing || !(d.total_gb > 0) || !fin(d.free_gb)) return { key: d.key, name, tone: "warn", val: "Not connected", note: use, pct: 0 };
    const pct = Math.round((1 - d.free_gb / d.total_gb) * 100);
    return { key: d.key, name, tone: d.free_gb < d.total_gb * 0.1 ? "warn" : "", val: `${gb(d.free_gb)} free`, note: `of ${gb(d.total_gb)}${fin(w[d.key]) ? ` · writes ${gb(w[d.key])} a day` : ""}`, pct };
  });
}

// Heat, memory and power for System's live panel. Each: {big, unit, note, pct, tone}; null when not measured.
// Heat is a warning only when macOS says so, or near the chip's own limit (about 100 °C).
export function machineView(M) {
  if (!M || M.error) return null;
  const hot = (M.thermal && M.thermal !== "Nominal") || M.chip_temp_c >= 98;
  const model = fin(M.gpu_active_gb) ? M.gpu_active_gb + (fin(M.gpu_cache_gb) ? M.gpu_cache_gb : 0) : null, used = M.mem_used_gb, tot = M.total_gb;
  const dark = fin(model) && fin(used) ? Math.min(model, used) : null;
  return {
    heat: fin(M.chip_temp_c) ? { big: Math.round(M.chip_temp_c), unit: "°C", tone: hot ? "warn" : "", pct: Math.min(100, Math.max(2, ((M.chip_temp_c - 20) / 80) * 100)),
      note: hot ? (M.thermal && M.thermal !== "Nominal" ? `macOS: ${M.thermal.toLowerCase()}` : "Close to the chip's limit") : "Normal", sub: fin(M.ssd_temp_c) ? `SSD ${Math.round(M.ssd_temp_c)} °C` : "" } : null,
    memory: fin(used) && tot > 0 ? { big: Math.round(used), unit: `of ${tot} GB`, tone: M.mem_pct > 90 ? "warn" : "", model: dark == null ? 0 : (dark / tot) * 100, other: ((used - (dark || 0)) / tot) * 100,
      note: dark ? `Model ${Math.round(dark)} GB · the rest ${Math.round(used - dark)} GB` : "", sub: fin(M.free_for_load_gb) ? `${Math.round(M.free_for_load_gb)} GB free to load` : "" } : null,
    power: fin(M.power_w) ? { big: Math.round(M.power_w), unit: "W" } : null,
    chips: [["GPU", M.gpu_pct], ["CPU", M.cpu_pct]].filter(([, v]) => fin(v)),
  };
}
// The last 24 hours of a reading from the power history, for a small chart. Needs an hour of it.
export const dayOf = (rows, k, now) => { const v = (rows || []).filter((r) => r && r.t > now - 86400 && fin(r[k])); return v.length >= 3 ? v.map((r) => ({ t: r.t, v: r[k] })) : []; };

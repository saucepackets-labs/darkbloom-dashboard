// Formatting helpers, same output as v2.
export const usd = (n, d) => n == null ? "—" : (n < 0 ? "−$" : "$") + Math.abs(Number(n)).toLocaleString(undefined, { minimumFractionDigits: d ?? 2, maximumFractionDigits: d ?? 2 });
export const usdSmart = (n) => n == null ? "—" : Math.abs(n) >= 1 ? usd(n) : Math.abs(n) >= 0.01 ? usd(n, 3) : n === 0 ? "$0" : Math.abs(n) < 0.0001 ? (n < 0 ? "−" : "") + "<$0.0001" : usd(n, 4);
export const num = (n) => n == null ? "—" : Number(n).toLocaleString();
// Price per 1M tokens: 2 decimals from $1, 3 from 1¢, else 4 (shared by Network and Earnings, 2026-12-09).
export const perM = (v) => v == null ? "—" : v >= 1 ? "$" + v.toFixed(2) : v >= 0.01 ? "$" + v.toFixed(3) : "$" + v.toFixed(4);
// Pay per hour while serving, from server.py (per_hour: null until 30 minutes of serving).
export const perHour = (v) => v == null ? null : usdSmart(v) + "/h";
export const pct = (n) => n == null ? "—" : Math.round(n) + "%";
export const tm = (t) => new Date(t * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
export const dshort = (t) => new Date(t * 1000).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
export const dayLabel = (s) => { const [y, m, d] = s.split("-").map(Number); return new Date(y, m - 1, d).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }); };
// The Studio's clock, from this device's: the live feed stamps each update with the server's
// time (sent), and the difference is kept here. Every age on the page is measured against the
// Studio's clock, so a phone whose clock is off still shows live data. (2026-11-16)
export const clock = { skew: 0 };
export const srvNow = () => Date.now() / 1000 - clock.skew;
export const ago = (t) => { const s = srvNow() - t; return s < 90 ? "just now" : s < 3600 ? Math.round(s / 60) + " min ago" : s < 86400 ? Math.round(s / 3600) + " h ago" : Math.round(s / 86400) + " d ago"; };
// 45 s, 4.4 min, 38 min, 2.5 h, 47 h, 3 d: short enough for a phone row at any length.
export const mins = (s) => s == null ? "—" : s < 90 ? Math.round(s) + " s" : s < 5400 ? (s / 60).toFixed(s < 600 ? 1 : 0) + " min" : s < 172800 ? (s / 3600).toFixed(s < 36000 ? 1 : 0) + " h" : Math.round(s / 86400) + " d";
// "1 job", "2 jobs", "1,284,000 jobs"
export const plural = (n, word) => `${num(n)} ${word}${Number(n) === 1 ? "" : "s"}`;
export const hourName = (h) => new Date(2000, 0, 1, h).toLocaleTimeString([], { hour: "numeric" });
export const big = (n) => n == null ? "—" : n >= 1e9 ? (n / 1e9).toFixed(2) + "B" : n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e4 ? (n / 1e3).toFixed(1) + "K" : num(n);
export function niceStep(x) { if (!(x > 0)) return 1; const p = Math.pow(10, Math.floor(Math.log10(x))); const f = x / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p; }
export function axisMoney(v, step) { return v === 0 ? "$0" : step >= 1 ? "$" + Math.round(v) : step >= 0.1 ? "$" + v.toFixed(1) : step >= 0.01 ? "$" + v.toFixed(2) : "$" + v.toFixed(3); }
export function ymdLocal(t) { const d = t instanceof Date ? t : new Date(t * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; }
export const SRC = { inference: ["Model jobs", "--inf"], sandbox: ["Sandbox", "--sb"], reward: ["Base rewards", "--rw"] };
export const STACK = ["inference", "sandbox", "reward"];
export const MODEL_NAMES = { "gemma-4-26b-qat-4bit": "Gemma 4 26B", "nvidia-nemotron-3.5-super": "Nemotron 3.5 Super", "EigenLabs/Qwen3.8-27B-4bit-mtp": "Qwen 3.8 27B", "Qwen3.5-9B": "Qwen 3.5 9B", "gpt-oss-20b": "gpt-oss 20B", "thinkingmachines/Inkling-2-Mini": "Inkling 2 Mini", "qwen4-35b-a3b": "Qwen 4 35B" };
// Each model's own name and color (2026-11-17). The color follows the model, never its rank,
// so Gemma is always purple and Qwen always amber wherever they appear.
// Sandbox jobs come as "sandbox:macos-arm64-8cpu-16gb" or "sandbox:mac-c8-m16" (agent sessions):
// "macOS · 8 CPU", "Linux · 4 CPU", "Agent session · 8 CPU" (2026-12-23).
export const sandboxType = (m) => {
  const s = String(m || "").replace(/^sandbox:?/, "");
  const agent = s.match(/^mac-c(\d+)/), cpu = agent || s.match(/(\d+)cpu/);
  const kind = agent ? "Agent session" : /^linux/.test(s) ? "Linux" : /^mac/.test(s) ? "macOS" : "Sandbox job";
  return kind + (cpu ? ` · ${cpu[1]} CPU` : "");
};
export const modelName = (m) => MODEL_NAMES[m] || (/^sandbox/.test(m || "") ? "Sandbox · " + sandboxType(m) : m === "base_reward" ? "Base reward" : String(m || "").replace(/^.*\//, ""));
const MODEL_COLOR = { "gemma-4-26b-qat-4bit": "--inf", "EigenLabs/Qwen3.8-27B-4bit-mtp": "--m2", "nvidia-nemotron-3.5-super": "--m3" };
export const modelColor = (m) => MODEL_COLOR[m] || (/^sandbox/.test(m || "") ? "--sb" : m === "base_reward" ? "--rw" : "--m4");
// Short names as the live status gives them ("gemma-4-26b-qat-4bit", "Qwen3.8-27B-4bit-mtp")
// matched back to the full model id.
export const sameModel = (full, shown) => full === shown || String(full).replace(/^.*\//, "") === String(shown).replace(/^.*\//, "") || modelName(full) === shown;

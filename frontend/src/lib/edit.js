// The Settings form (2026-12-23): what each box starts with, and what to send. Pure. Only what
// changed is sent, so a value someone else just changed isn't put back.
import { parsePrice } from "./payoff.js";

const text = (v) => (v == null ? "" : String(v));
const price = (v) => (v > 0 ? String(v) : "");

// One row per box: [section, key, label, hint, start value, placeholder]. macs: pickMacs()'s, or null.
export function fields(S, macs, all = true) {
  const many = !!macs, b = S.benchmark || {};
  const F = [
    { sec: "Payoff and power", key: "studio_price", kind: "price", label: many ? "What all your Macs cost together" : "What your Mac cost", hint: "Empty turns Payoff off.", start: price(S.studio_price) },
    { sec: "Payoff and power", key: "second_mac_price", kind: "price", label: "Price of the next Mac", hint: "Empty hides that line.", start: price(S.second_mac_price) },
    { sec: "Payoff and power", key: "kwh_rate", kind: "price", label: "Electricity, per kWh", hint: "In dollars, like 0.15.", start: text(S.kwh_rate) },
  ];
  if (!all) return F;
  const others = many ? macs.macs.filter((m) => !m.local && /^mac-\d+$/.test(m.key)) : [];
  return [
    { sec: "Names", key: "name", kind: "name", label: "This Mac", hint: "Shown at the top of every page.", start: text(S.name), ph: S.found_name },
    ...others.map((m) => ({ sec: "Names", key: `macs.${m.key}`, kind: "name", label: m.hardware ? `Other Mac, ${m.hardware}` : "Other Mac", start: text((S.macs || {})[m.key]), ph: m.name })),
    ...Object.entries(S.drives || {}).map(([k, n]) => ({ sec: "Names", key: `drives.${k}`, kind: "name", label: k === "external" ? "External drive" : "Sandbox drive", start: text(n) })),
    ...F,
    { sec: "Comparisons", key: "leaderboard_name", kind: "name", label: "Your name on Darkbloom's leaderboard", hint: "Follows your rank on Earnings.", start: text(S.leaderboard_name) },
    { sec: "Comparisons", key: "leaderboard_label", kind: "name", label: "What to call you there", start: text(S.leaderboard_label), ph: "You" },
    { sec: "Comparisons", key: "benchmark.usd_per_hour", kind: "price", label: "Benchmark, pay per hour", hint: "Home compares your model pay with it. Empty hides it.", start: price(b.usd_per_hour) },
    { sec: "Comparisons", key: "benchmark.label", kind: "name", most: 80, label: "What the benchmark is", start: text(b.label) },
  ];
}

export const startValues = (F) => Object.fromEntries(F.map((f) => [f.key, f.start]));

// {body} to send, or {error, key} for the first box that can't be used.
export function changes(F, vals) {
  const body = {}, val = {};
  for (const f of F) {
    const v = f.kind === "price" ? parsePrice(vals[f.key]) : vals[f.key].trim();
    if (v == null) return { key: f.key, error: "Enter a number, like 4000 or 0.15." };
    if (f.key === "kwh_rate" && !vals[f.key].trim()) return { key: f.key, error: "Enter what a kWh costs you, or 0." };
    if (f.key === "kwh_rate" && v >= 10) return { key: f.key, error: "That's in dollars, so 15 cents is 0.15." };
    if (f.key.startsWith("drives.") && !v) return { key: f.key, error: "A drive needs a name." };
    val[f.key] = v;
    if (vals[f.key].trim() === f.start.trim()) continue;
    const [top, sub] = f.key.split(".");
    if (top === "benchmark") body.benchmark = null;
    else if (sub) (body[top] = body[top] || {})[sub] = v;
    else body[top] = v;
  }
  if ("benchmark" in body) body.benchmark = { usd_per_hour: val["benchmark.usd_per_hour"], label: val["benchmark.label"] };
  return { body };
}

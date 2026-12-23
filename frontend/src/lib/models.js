// Network's one "Models" table (2026-12-09, plans/2026-12-09-network-model-table.md): the five model
// lists joined into one row per model, and sorted. Pure.
import { modelName } from "./format.js";

const num = (v) => (typeof v === "number" && Number.isFinite(v) ? v : null);
const pct = (v) => (num(v) == null ? null : Math.round(v * 1000) / 10);   // 0–1 share → percent, 1 place
const arr = (a) => (Array.isArray(a) ? a.filter((x) => x && typeof x.model === "string") : []);

// The row a source item belongs to: same id, else same name, else the one row whose id extends it
// (or that it extends) by "-…"; two such rows means it's neither (gemma-4-26b vs -8bit / -qat-4bit).
// A list names each model once, so a row that already has an item from the same list is never a
// match (with no scores, the market's gemma-4-26b and gemma-4-26b-8bit merged by prefix).
function findRow(rows, id, name, kind, byIdOnly) {
  const hit = rows.find((r) => r.ids.includes(id));
  if (hit || byIdOnly) return hit || null;
  const open = rows.filter((r) => !r.src[kind]);
  if (name) { const n = open.find((r) => r.names.includes(name)); if (n) return n; }
  const pre = open.filter((r) => r.ids.some((x) => x.startsWith(id + "-") || id.startsWith(x + "-")));
  return pre.length === 1 ? pre[0] : null;
}

export function modelRows({ market, load, prices, estimates, peers } = {}) {
  const rows = [];
  const take = (list, kind, byIdOnly = false) => {
    for (const it of arr(list)) {
      let r = findRow(rows, it.model, it.name, kind, byIdOnly);
      if (!r) { r = { ids: [], names: [], src: {} }; rows.push(r); }
      if (!r.ids.includes(it.model)) r.ids.push(it.model);
      if (it.name && !r.names.includes(it.name)) r.names.push(it.name);
      if (kind === "prices") (r.src.prices = r.src.prices || []).push(it);
      else if (!r.src[kind]) r.src[kind] = it;
    }
  };
  take(load, "load"); take(market, "market"); take(estimates, "est"); take(peers, "peer"); take(prices, "prices", true);

  return rows.map(({ ids, src }) => {
    const L = src.load || {}, M = src.market || {}, E = src.est || {}, P = src.peer || {};
    // The served id names the row: scores, else this Studio's estimate or peers, and the market's
    // id (sometimes an alias, e.g. gemma-4-26b for gemma-4-26b-qat-4bit) only as a last resort.
    const key = (src.load || src.est || src.peer || src.market || {}).model || ids[0];
    const ps = src.prices || [];
    // two prices on one row: the row's own id, else the one with a pay figure (review, 2026-12-09)
    const pr = ps.find((x) => x.model === key) || ps.find((x) => num(x.pay_mac_day) != null) || ps[0] || {};
    return {
      key, ids,
      priceOnly: !src.load && !src.market && !src.est && !src.peer,   // on the price list only: no Macs serve it
      name: L.name || M.name || E.name || P.name || modelName(key),
      // "yours" = loaded on this Studio now: the estimate's flag, else scores' "mine", else the market's.
      yours: !!(src.est ? E.loaded : src.load ? L.mine : M.yours),
      // New to the network: scores' hours seen; the market's hours count published hours in the
      // window, not age, so they're only the fallback without scores (review, 2026-12-09).
      isNew: src.load ? num(L.hours_seen) != null && L.hours_seen < 24 : num(M.hours) != null && M.hours < 24,
      hours_seen: num(L.hours_seen), hours_24: num(M.hours), requests_total: num(M.requests), macs_now: num(L.macs), busy_macs: num(L.busy), loaded_now: num(L.loaded),
      // Darkbloom's 7-day status, as its console shows it, else the 24-hour one (2026-12-09)
      status: M.status_7d || M.status || null, no_mac_7d: num(M.no_mac_7d_pct), last_hour: M.last_hour || null,
      yield_h: num(M.yield_h), yield_busy_h: num(M.yield_busy_h),
      busy_24h: num(M.busy_pct) ?? pct(L.avg_24h), busy_7d: pct(L.avg_7d),
      busy_now: pct(L.now), usual: pct(L.usual), low: pct(L.low), high: pct(L.high), level: L.level || null, ratio: num(L.ratio),
      requests_h: num(M.per_hour) ?? num(M.requests), machines: num(M.machines) ?? num(L.macs),
      act_per_warm: num(M.act_per_warm), turned_away_pct: num(M.turned_away_pct), turned_away_why: M.turned_away_why || null,
      per_machine_day: num(M.per_machine_day), ttft_ms: num(M.ttft_ms),
      price_in: num(pr.input), price_out: num(pr.output), price_cached: num(pr.cache_read),
      pay_mac_day: num(L.pay) ?? num(pr.pay_mac_day),
      est_h: num(E.usd_per_hour), est_low: num(E.low), est_high: num(E.high), est_conf: E.confidence || null, est_source: E.source || null,
      peers_macs: num(P.macs), peers_serving: num(P.serving),
    };
  });
}

export const SORT_FIELD = { yield: "yield_h", busy: "busy_24h", now: "busy_now", req: "requests_h", macs: "machines", out: "price_out", est: "est_h" };

// Highest first for "desc"; rows without the figure stay last either way.
export function sortModelRows(rows, key, dir = "desc") {
  const f = SORT_FIELD[key] || "yield_h", s = dir === "asc" ? 1 : -1;
  return (rows || []).slice().sort((a, b) => {
    const x = a[f], y = b[f];
    if (x == null || y == null) return (x == null) - (y == null);
    return (x - y) * s;
  });
}

// Control's model picker: the one model being served (enabled shows names, as control.json gives
// them), or null for none or a pair. The picker opens on it; Switch needs a different pick.
export function servedModel(items, enabled) {
  const on = (enabled || []);
  if (on.length !== 1) return null;
  const it = (items || []).find((i) => i.label === on[0] || i.value === on[0]);
  return it ? it.value : null;
}

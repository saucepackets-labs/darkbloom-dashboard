// When the Studio pays for itself, as a range (2026-12-23): this week's pace and the 30-day pace
// side by side, because one good week can halve the answer (Dec 23: 13 months at the week's pace,
// 26 at the month's). Pure; payoff is home.json's.
const fin = (v) => typeof v === "number" && Number.isFinite(v);
export const span = (d) => (d > 3650 ? "over 10 years" : d > 730 ? `${Math.round(d / 365)} years` : d >= 45 ? `${Math.round(d / 30)} months` : `${Math.round(d)} day${Math.round(d) === 1 ? "" : "s"}`);

// "13 to 26 months"; "11 months to 3 years" when the units differ; one figure when both agree.
export function spanRange(a, b) {
  const ds = [a, b].filter((d) => fin(d) && d > 0).sort((x, y) => x - y);
  if (!ds.length) return null;
  // near the 2-year line both in months, so "13 to 26 months" and not "13 months to 2 years"
  const s = (d) => (ds.length === 2 && d > 730 && d <= 1095 && ds[0] <= 730 && ds[0] >= 45 ? `${Math.round(d / 30)} months` : span(d));
  const [x, y] = [s(ds[0]), s(ds[ds.length - 1])];
  if (x === y) return x;
  const [n1, u1] = x.split(" "), u2 = y.split(" ").pop();
  return u1 === u2 && /^\d/.test(x) && /^\d/.test(y) ? `${n1} to ${y}` : `${x} to ${y}`;
}

// The Payoff panel's rows. balance: USD now, or null. next: the next Mac's price.
export function payoffRows(payoff, next, balance) {
  const P = payoff || {}, p = P.pace || {}, era = P.sandbox_era || {};
  const left = fin(P.price) && fin(P.earned) ? Math.max(0, P.price - P.earned) : null;
  const rows = [["week", "At this week's pace", p.per_day_7d], ["month", "At the 30-day pace", p.per_day_30d], ["era", "Since Sandbox started", era.per_day]]
    .filter(([, , v]) => fin(v)).map(([key, label, per]) => ({ key, label, per, days: left == null || !(per > 0) ? null : left / per }));
  const toGo = fin(next) && next > 0 ? Math.max(0, next - (fin(balance) ? balance : 0)) : null;
  const at = (v) => (toGo != null && fin(v) && v > 0 ? toGo / v : null);
  return { left, rows, next: toGo == null ? null : { price: next, balance: fin(balance) ? balance : null, pct: fin(balance) && next > 0 ? (balance / next) * 100 : null, range: spanRange(at(p.per_day_7d), at(p.per_day_30d)) } };
}

// How the week compares with the one before, when that changes how to read the range.
export function paceNote(weekPct) {
  if (!fin(weekPct)) return null;
  const x = 1 + weekPct / 100;
  if (weekPct >= 50) return `This week paid ${x.toFixed(1)} times the week before, so read the first row as the best case.`;
  if (weekPct <= -33) return `This week paid ${Math.round(x * 100)}% of the week before, so read the first row as the worst case.`;
  return null;
}

// A price as typed ("$5,090.50"): a number, 0 for an empty box (off), null when it isn't one.
export function parsePrice(text) {
  const t = String(text).trim();
  if (!t) return 0;
  const m = /^\$?\s*(\d[\d,]*(\.\d*)?|\.\d+)$/.exec(t);
  return m ? Number(m[1].replace(/,/g, "")) : null;
}

// home.json's payoff at the price saved now: the pages are only rebuilt every 5 minutes.
export function withGoals(P, G) {
  if (!P || !G) return P;
  const price = G.studio_price > 0 ? G.studio_price : null;
  return { ...P, price, pct: price && fin(P.earned) ? Math.round((P.earned / price) * 1000) / 10 : null };
}

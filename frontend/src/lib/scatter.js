// Points for the crowded-vs-open chart on the Network page (2026-12-09).
// x = Macs loaded, y = busy %, kind = Darkbloom's status. Labels: yours and the top 3 by yield
// (narrow, a phone: yours only).
export const KIND_LABEL = { open: "Needs Macs", ok: "Balanced", crowded: "Crowded" };
const KIND = { needs_machines: "open", balanced: "ok", crowded: "crowded" };

// The x axis runs from 1 to the next power of 10 above the most Macs.
export const scatterXMax = (ps) => 10 ** Math.max(1, Math.ceil(Math.log10(Math.max(1, ...ps.map((p) => p.x)))));

export function scatterPoints(models, { narrow = false } = {}) {
  const ps = (models || [])
    .filter((m) => m && m.status !== "insufficient_data" && Number.isFinite(m.machines) && m.machines > 0 && Number.isFinite(m.busy_pct))
    // A status the page doesn't know is "other": a small gray dot, not the Crowded ring (2026-12-09).
    .map((m) => ({ name: m.name, x: m.machines, y: m.busy_pct, status: m.status, kind: KIND[m.status] || "other",
      yours: !!m.yours, yield_h: Number.isFinite(m.yield_h) ? m.yield_h : null, label: !!m.yours }));
  if (!narrow) ps.filter((p) => p.yield_h != null).sort((a, b) => b.yield_h - a.yield_h).slice(0, 3).forEach((p) => { p.label = true; });
  // Which side of the dot a name goes, from the names actually shown: left near the right edge,
  // right near the left edge (it would run under the axis), else left only when another shown name
  // sits just to its right at about the same height (within half a decade of Macs and 8 points of
  // busy; equal Mac counts split by order).
  const lx = Math.log10(scatterXMax(ps));
  const lab = ps.filter((p) => p.label);
  ps.forEach((p) => {
    const f = Math.log10(p.x) / lx;
    const crowded = lab.some((q) => q !== p && (q.x > p.x || (q.x === p.x && lab.indexOf(q) > lab.indexOf(p)))
      && Math.log10(q.x / p.x) < 0.5 && Math.abs(q.y - p.y) < 8);
    p.side = f < 0.15 ? "right" : f > 0.75 ? "left" : crowded ? "left" : "right";
  });
  return ps;
}

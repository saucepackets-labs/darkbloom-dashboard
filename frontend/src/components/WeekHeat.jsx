import { useState } from "react";
import { hourName } from "../lib/format.js";

// Weekday x hour heatmap (2026-11-30): rows Mon..Sun, columns 0..23 local hours. `grid` is 7
// rows of 24 numbers (or null for no data), Monday first, as patterns.py builds it. One color,
// light to dark by value (sequential), so it reads the same in light and dark mode. Point at
// or tap a cell and the line below reads it out; the strongest slot is also named under the chart for screen readers.
const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function WeekHeat({ grid, fmt, color = "--inf", label }) {
  const [at, setAt] = useState(null);   // the cell being read: [day, hour]
  if (!Array.isArray(grid) || grid.length !== 7) return null;
  const vals = grid.flat().filter((v) => typeof v === "number");
  if (!vals.length) return <div className="empty">Not enough data yet.</div>;
  // Scaled from the lowest to the highest value (not from zero): the network's busy share only
  // moves between about 5% and 9%, and from zero every cell looked the same.
  const max = Math.max(...vals), min = Math.min(...vals), span = max - min || 1;
  let best = null;
  grid.forEach((row, d) => row.forEach((v, h) => { if (typeof v === "number" && (!best || v > best.v)) best = { d, h, v }; }));
  const cell = (v) => typeof v !== "number" ? "var(--card-2)"
    : `color-mix(in srgb, var(${color}) ${Math.round(10 + 90 * ((v - min) / span))}%, var(--card-2))`;
  const slot = (d, h, v) => `${DAYS[d]} ${hourName(h)}–${hourName((h + 1) % 24)}: ${typeof v === "number" ? fmt(v) : "no data"}`;
  return (
    <div role="img" aria-label={`${label}. Highest: ${DAYS[best.d]} ${hourName(best.h)}, ${fmt(best.v)}.`}>
      <div onPointerLeave={(e) => { if (e.pointerType === "mouse") setAt(null); }} style={{ display: "grid", gridTemplateColumns: "34px repeat(24, minmax(0, 1fr))", gap: 2, alignItems: "center" }}>
        <span />
        {Array.from({ length: 24 }, (_, h) => (
          <span key={h} className="faint" style={{ fontSize: 10.5, textAlign: "left", whiteSpace: "nowrap", overflow: "visible" }}>
            {h % 6 === 0 ? hourName(h) : ""}
          </span>
        ))}
        {grid.map((row, d) => [
          <span key={"l" + d} className="faint small">{DAYS[d]}</span>,
          ...row.map((v, h) => (
            <span key={d + "-" + h} onPointerEnter={() => setAt([d, h])} onClick={() => setAt([d, h])}
              style={{ height: 18, borderRadius: 3, background: cell(v), boxShadow: at && at[0] === d && at[1] === h ? "0 0 0 1.5px var(--text)" : undefined }} />
          )),
        ])}
      </div>
      <div className="small muted" style={{ marginTop: 8 }}>{at ? <><b style={{ color: "var(--text)", fontWeight: 500 }}>{slot(at[0], at[1], grid[at[0]][at[1]])}</b> · </> : null}Highest: {DAYS[best.d]} {hourName(best.h)}–{hourName((best.h + 1) % 24)}, {fmt(best.v)}</div>
    </div>
  );
}

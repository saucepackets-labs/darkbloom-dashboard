// The dashboard's own updates in words (2026-12-23). u: system.json's update (updates.py). Pure.
import { ago, plural } from "./format.js";

// {row, title, more}: title only when there's something to install. Null when nothing is known.
export function updateWords(u) {
  if (!u) return null;
  const n = Number.isFinite(u.count) ? u.count : 0, list = Array.isArray(u.changes) ? u.changes : [];
  const when = u.checked ? `checked ${ago(u.checked)}` : null;
  const own = u.own ? " · has its own changes" : "";
  if (n > 0) return { row: "Update available" + own, title: "Dashboard update available", more: n > list.length ? `and ${plural(n - list.length, "earlier change")}` : null };
  if (u.failing) return { row: `Couldn't check for updates${u.checked ? ` · last ${when}` : ""}`, title: null, more: null };
  return { row: ["Up to date", when].filter(Boolean).join(" · ") + own, title: null, more: null };
}

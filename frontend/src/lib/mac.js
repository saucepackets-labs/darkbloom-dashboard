// Which Mac this dashboard is for, and which add-ons are on (settings.py, for_page). The server
// writes it into the page, so the header and tabs are right from the first paint. Without it (the
// tests, a plain file preview) nothing optional shows. (2026-12-23)
export const NONE = { name: "Studio", chip: "", hardware: "", address: null, sandbox: true, leaderboardLabel: "You", drives: [],
  addons: { control: false, ups: false, backups: false, helper: false } };

export function readMac(text) {
  try {
    const m = JSON.parse(text);
    if (!m || typeof m !== "object" || Array.isArray(m)) return NONE;
    return { ...NONE, ...m, drives: Array.isArray(m.drives) ? m.drives : [], addons: { ...NONE.addons, ...(m.addons || {}) } };
  } catch { return NONE; }
}

const el = typeof document === "undefined" ? null : document.querySelector('meta[name="dash"]');
export const MAC = readMac(el && el.content);

// Words written for "the Studio", with this Mac's own name when that isn't it.
export const here = (text, mac = MAC) => (mac.name === "Studio" ? text : text.replace(/\b([Tt]he|[Tt]his|[Yy]our) Studio\b/g, () => mac.name));

// Pages that need something this Mac doesn't have.
export const pageOn = (id, mac = MAC) => (id === "sandbox" ? !!mac.sandbox : id === "control" ? !!mac.addons.control : true);

// Status lights that can't have a reading here; one still shows if its check ever speaks up.
export const quietLights = (mac = MAC) => [!mac.sandbox && "sandbox", !mac.addons.ups && "power", !mac.addons.control && "manager",
  !mac.drives.some((d) => d.key === "external") && "storage"].filter(Boolean);

export const drive = (key, mac = MAC) => mac.drives.find((d) => d.key === key) || null;

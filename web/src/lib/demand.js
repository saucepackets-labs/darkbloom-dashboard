// The network-demand strip under Home's 24-hour pay chart (2026-12-09): for each pay hour, how busy
// the model that earned it was across the whole network (share of its Macs serving, from /api/scores).
const pct = (v) => (Number.isFinite(v) ? Math.round(v * 1000) / 10 : null);

// A load model for a pay id or short name: exact id, then a variant either way ("gemma-4-26b" ↔
// "gemma-4-26b-qat-4bit"), then the short name ("Qwen 4 35B", as Home holds the loaded model).
function findModel(loadModels, key) {
  if (!key) return null;
  return loadModels.find((m) => m.model === key)
    || variant(loadModels, key)
    || loadModels.find((m) => m.name === key) || null;
}
// A variant match only when it's the only one: "gemma-4" fits 26B and 31B alike, and picking one
// would show the wrong model's demand.
function variant(loadModels, key) {
  const c = loadModels.filter((m) => m.model.startsWith(key + "-") || key.startsWith(m.model + "-"));
  return c.length === 1 ? c[0] : null;
}

// The model you earned most from in an hour, or null when no model paid.
function topModel(models) {
  let best = null, usd = -1;
  for (const [id, v] of Object.entries(models || {})) {
    if (v && (v.jobs > 0 || v.usd > 0) && (v.usd || 0) > usd) { best = id; usd = v.usd || 0; }
  }
  return best;
}

export function demandRows(payRows, loadModels, loadedNow) {
  if (!Array.isArray(loadModels) || !loadModels.length || !Array.isArray(payRows) || !payRows.length) return [];
  // Rows from before the live feed connects have no per-model pay; wait for it rather than give
  // every hour the model loaded now.
  if (!payRows.some((r) => r && r.models && typeof r.models === "object")) return [];
  const own = payRows.map((r) => topModel(r && r.models));
  // Hours with no model pay take the nearest earlier hour's model, else the nearest later one,
  // else the model loaded now.
  const ids = own.slice();
  for (let i = 1; i < ids.length; i++) if (!ids[i]) ids[i] = ids[i - 1];
  for (let i = ids.length - 2; i >= 0; i--) if (!ids[i]) ids[i] = ids[i + 1];
  return payRows.map((r, i) => {
    const m = findModel(loadModels, ids[i] || loadedNow);
    // Only this hour's own reading: a missing hour or a null load is "no reading", never borrowed.
    const d = m && Array.isArray(m.day) ? m.day.find((x) => x && x.t === r.t) : null;
    return { t: r.t, model: m ? m.model : ids[i] || null, name: m ? m.name || null : null,
      busy: d ? pct(d.load) : null, usual: d ? pct(d.usual) : null };
  });
}

// The strip's tooltip line for a row: [model, reading]. The current hour is still filling.
export function demandTip(r, isNow) {
  const name = r.name || "No model";
  if (r.busy == null) return [name, isNow ? "No reading yet this hour" : "No reading"];
  if (isNow) return [name, `${Math.round(r.busy)}% busy so far`];
  return [name, `${Math.round(r.busy)}% busy${r.usual != null ? ` · usual ${Math.round(r.usual)}%` : ""}`];
}

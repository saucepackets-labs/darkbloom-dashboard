// Pay per day for the Earnings chart (2026-12-23). byDay: {"YYYY-MM-DD": {key: [usd, jobs]}}, key
// sandbox, base_reward, __models or a model id. Pure.
const addDays = (ymd, n) => { const [y, m, d] = ymd.split("-").map(Number); return new Date(Date.UTC(y, m - 1, d + n)).toISOString().slice(0, 10); };
const row = (day, by) => {
  const o = { day, sandbox: 0, inference: 0, reward: 0, sandbox_jobs: 0, inference_jobs: 0 };
  for (const [k, v] of Object.entries(by || {})) {
    const s = k === "sandbox" ? "sandbox" : k === "base_reward" ? "reward" : "inference";
    o[s] += v[0] || 0;
    if (s !== "reward") o[s + "_jobs"] += v[1] || 0;
  }
  return { ...o, total: o.sandbox + o.inference + o.reward };
};
// The last n days ending today, each with the average of the 7 whole days up to it. No average for
// today (a part day would drag it down) or before there are 7 days of history.
export function dayRows(byDay, today, n = 30) {
  const first = Object.keys(byDay || {}).sort()[0];
  if (!first) return [];
  const start = [addDays(today, 1 - n), first].sort()[1];
  const total = (d) => row(d, byDay[d]).total;
  const out = [];
  for (let d = start; d <= today; d = addDays(d, 1)) {
    let avg = null;
    if (d !== today && addDays(d, -6) >= first) { avg = 0; for (let i = 0; i < 7; i++) avg += total(addDays(d, -i)) / 7; }
    out.push({ ...row(d, byDay[d]), avg });
  }
  return out;
}

// One table for every source: Sandbox as one row, then each model, most paid this week first.
// models: the live per-model totals (or []); totals: earnings.json totals.by_model (all time);
// week: Sandbox and rewards over the last 7 days. idle: nothing in the last 7 days.
export function sourceRows(models, byModel, week) {
  const ms = Array.isArray(models) ? models : [], all = Array.isArray(byModel) ? byModel : [], w = week || {};
  const sb = all.filter((m) => m.source === "sandbox"), sum = (xs, k) => xs.reduce((a, x) => a + (x[k] || 0), 0);
  const part = (re) => sum(sb.filter((m) => re.test(m.model)), "usd");
  const rows = [];
  if (sb.length || w.sandbox) rows.push({ key: "sandbox", week: w.sandbox ?? null, weekJobs: w.sandbox_jobs ?? null, usd: sum(sb, "usd"), jobs: sum(sb, "jobs"),
    parts: [["macOS", part(/^sandbox:macos/)], ["Linux", part(/^sandbox:linux/)], ["agent sessions", part(/^sandbox:mac-/)]].filter(([, v]) => v > 0) });
  for (const m of ms) rows.push({ key: m.model, model: m, week: m.last7.usd, weekJobs: m.last7.jobs, usd: m.all.usd, jobs: m.all.jobs });
  for (const m of all) if (m.source !== "sandbox" && !ms.some((x) => x.model === m.model))
    rows.push({ key: m.model, week: m.source === "reward" ? w.reward ?? null : ms.length ? 0 : null, weekJobs: null, usd: m.usd, jobs: m.jobs });
  rows.sort((a, b) => (b.week ?? 0) - (a.week ?? 0) || b.usd - a.usd);
  return rows.map((r) => ({ ...r, idle: r.week != null && !(r.week > 0) }));
}

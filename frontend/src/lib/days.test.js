import { test } from "node:test";
import assert from "node:assert/strict";
import { dayRows, sourceRows } from "./days.js";

test("test_day_rows_split_and_average", () => {
  const by = Object.fromEntries(Array.from({ length: 10 }, (_, i) => [`2026-12-${String(i + 1).padStart(2, "0")}`, { sandbox: [i, 2], qwen: [1, 5], base_reward: [0.5, 1] }]));
  const r = dayRows(by, "2026-12-10", 5);
  assert.deepEqual(r.map((x) => x.day), ["2026-12-06", "2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]);
  assert.deepEqual([r[0].sandbox, r[0].inference, r[0].reward, r[0].total, r[0].inference_jobs], [5, 1, 0.5, 6.5, 5]);
  assert.equal(r[0].avg, null);                      // only 6 days of history
  assert.equal(r[1].avg.toFixed(3), "4.500");        // days 1-7: mean Sandbox 3, plus 1.5
  assert.equal(r[4].avg, null);                      // today is a part day
  assert.equal(dayRows(by, "2026-12-10", 30).length, 10);
  assert.deepEqual(dayRows({}, "2026-12-10"), []);
  assert.equal(dayRows({ "2026-12-01": { sandbox: [1, 1] } }, "2026-12-03").length, 3);   // a day without pay still shows
});
test("test_source_rows_merge_and_fold", () => {
  const M = (model, w, a) => ({ model, last7: { usd: w, jobs: w ? 9 : 0 }, all: { usd: a, jobs: 100 } });
  const all = [{ model: "sandbox:macos-arm64-8cpu", usd: 50, jobs: 5, source: "sandbox" }, { model: "sandbox:linux-arm64-4cpu", usd: 20, jobs: 50, source: "sandbox" }, { model: "sandbox:mac-c8-m16", usd: 3, jobs: 1, source: "sandbox" },
    { model: "qwen", usd: 19, jobs: 1, source: "inference" }, { model: "gemma", usd: 60, jobs: 1, source: "inference" }, { model: "base_reward", usd: 0.1, jobs: 53, source: "reward" }];
  const r = sourceRows([M("qwen", 9, 19), M("gemma", 0, 60)], all, { sandbox: 73, sandbox_jobs: 565, reward: 0 });
  assert.deepEqual(r.map((x) => [x.key, x.idle]), [["sandbox", false], ["qwen", false], ["gemma", true], ["base_reward", true]]);
  assert.deepEqual([r[0].usd, r[0].jobs], [73, 56]);
  assert.deepEqual(r[0].parts, [["macOS", 50], ["Linux", 20], ["agent sessions", 3]]);
  // live totals missing: all-time figures only, and nothing is called idle
  const off = sourceRows([], all, { sandbox: 73 });
  assert.equal(off.find((x) => x.key === "gemma").idle, false);
  assert.deepEqual(sourceRows(null, null, null), []);
});

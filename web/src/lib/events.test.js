import { test } from "node:test";
import assert from "node:assert/strict";
import { groupChanges, chartMarks, inTimeRows, inDayRows, changeLabel } from "./events.js";
const mins = (s) => Math.round(s / 60) + " min";

test("test_outage_and_update_group", () => {
  const g = groupChanges([{ t: 9000, kind: "darkbloom", from: "0.11.1", to: "0.11.2" }, { t: 1600, kind: "network_up" }, { t: 1000, kind: "network_down", to: "503" }], mins);
  assert.deepEqual(g.map((x) => [x.label, x.bad]), [["Darkbloom 0.11.1 → 0.11.2", false], ["Darkbloom outage · back after 10 min", false]]);
  assert.deepEqual(groupChanges(null, mins), []);
  assert.equal(changeLabel({ kind: "some_new_kind" }), "Some new kind");
});
test("test_marks_by_day", () => {
  const rows = Array.from({ length: 10 }, (_, i) => ({ day: "d" + i }));
  const ev = [{ t: 9, kind: "darkbloom", to: "2", label: "b" }, { t: 9, kind: "darkbloom", to: "1", label: "a" }, { t: 8, kind: "paused", label: "p" }, { t: 7, kind: "network_down", to: "503", label: "o" }, { t: 1, kind: "macos", to: "27.3", label: "m" }, { t: 50, kind: "restart", label: "off the chart" }];
  const m = chartMarks(ev, inDayRows(rows, (t) => "d" + t));
  assert.deepEqual(m.map((x) => [x.i, x.tone, x.label]), [[1, "update", "macOS 27.3"], [7, "bad", null], [9, "update", "2"]]);   // day 7 is too close to day 9 for words
  assert.deepEqual(m[2].notes, ["b", "a"]);
});
test("test_marks_in_time_rows", () => {
  const at = inTimeRows([{ t: 100 }, { t: 200 }, { t: 300 }], 400);
  assert.deepEqual([at(50), at(100), at(299), at(399), at(400)], [-1, 0, 1, 2, -1]);
});

import { test } from "node:test";
import assert from "node:assert/strict";
import { spanRange, payoffRows, paceNote } from "./payoff.js";

test("test_span_range", () => {
  assert.equal(spanRange(387, 793), "13 to 26 months");
  assert.equal(spanRange(793, 387), "13 to 26 months");
  assert.equal(spanRange(390, 385), "13 months");
  assert.equal(spanRange(400, 2200), "13 months to 6 years");
  assert.equal(spanRange(20, 60), "20 days to 2 months");
  assert.equal(spanRange(800, null), "2 years");
  assert.equal(spanRange(null, 0), null);
  assert.equal(spanRange(5000, 9000), "over 10 years");
  assert.equal(spanRange(900, 9000), "2 years to over 10 years");
});
test("test_payoff_rows_and_next_mac", () => {
  const r = payoffRows({ price: 4000, earned: 400, pace: { per_day_7d: 10, per_day_30d: 5 }, sandbox_era: { per_day: 8 } }, 4000, 100);
  assert.equal(r.left.toFixed(2), "3600.00");
  assert.deepEqual(r.rows.map((x) => [x.key, Math.round(x.days)]), [["week", 360], ["month", 720], ["era", 450]]);
  assert.deepEqual([r.next.range, r.next.pct.toFixed(1)], ["13 to 26 months", "2.5"]);
  const none = payoffRows(null, null, null);
  assert.deepEqual([none.left, none.rows, none.next], [null, [], null]);
  assert.equal(payoffRows({ price: 100, earned: 5, pace: { per_day_7d: 0 } }, 100, null).rows[0].days, null);
});
test("test_pace_note", () => {
  assert.match(paceNote(233), /3\.3 times/);
  assert.match(paceNote(-60), /40% of the week before/);
  assert.equal(paceNote(10), null);
  assert.equal(paceNote(null), null);
});

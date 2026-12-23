import { test } from "node:test";
import assert from "node:assert/strict";
import { fields, startValues, changes } from "./edit.js";

const S = { studio_price: 5090, second_mac_price: 0, kwh_rate: 0.15, name: "Studio", found_name: "Mac Studio", leaderboard_name: null, leaderboard_label: "You",
  benchmark: { usd_per_hour: 0.085, label: "Best" }, macs: { "mac-2": "Rack" }, drives: { external: "Vault" } };
const M = { macs: [{ key: "mac-1", name: "Studio", local: true }, { key: "mac-2", name: "Rack", hardware: "M5 Max" }, { key: "mac-3", name: "M4 Max 64 GB" }] };
const edit = (o, F = fields(S, M)) => changes(F, { ...startValues(F), ...o });

test("nothing changed sends nothing", () => assert.deepEqual(edit({}), { body: {} }));
test("only what changed is sent", () => {
  assert.deepEqual(edit({ studio_price: "$10,180", "macs.mac-3": " Shed ", "drives.external": "Big" }).body, { studio_price: 10180, macs: { "mac-3": "Shed" }, drives: { external: "Big" } });
  assert.deepEqual(edit({ studio_price: "", name: "" }).body, { studio_price: 0, name: "" });
  assert.deepEqual(edit({ "benchmark.usd_per_hour": "0.1" }).body, { benchmark: { usd_per_hour: 0.1, label: "Best" } });
});
test("a box that can't be used is named", () => {
  assert.equal(edit({ studio_price: "lots" }).key, "studio_price");
  assert.equal(edit({ kwh_rate: "15" }).key, "kwh_rate");
  assert.equal(edit({ kwh_rate: " " }).key, "kwh_rate");
  assert.equal(edit({ "drives.external": "" }).key, "drives.external");
});
test("the boxes fit the setup", () => {
  const keys = (m, all) => fields(S, m, all).map((f) => f.key);
  assert.deepEqual(keys(M, false), ["studio_price", "second_mac_price", "kwh_rate"]);
  assert.ok(keys(M).includes("macs.mac-2") && !keys(M).includes("macs.mac-1"));
  assert.ok(!keys(null).some((k) => k.startsWith("macs.")));
  assert.equal(fields(S, M, false)[0].label, "What all your Macs cost together");
  assert.equal(fields({ kwh_rate: 0.15 }, null).find((f) => f.key === "studio_price").start, "");
});

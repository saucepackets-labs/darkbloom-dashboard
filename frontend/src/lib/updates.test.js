import { test } from "node:test";
import assert from "node:assert/strict";
import { updateWords } from "./updates.js";

const at = Date.now() / 1000 - 7200;
test("an update is announced, with what isn't listed counted", () => {
  const w = updateWords({ checked: at, failing: false, count: 10, changes: ["a", "b"] });
  assert.deepEqual([w.row, w.title, w.more], ["Update available", "Dashboard update available", "and 8 earlier changes"]);
  assert.equal(updateWords({ checked: at, failing: true, count: 1, changes: ["a"] }).title, "Dashboard update available");
  assert.equal(updateWords({ checked: at, failing: false, count: 1, changes: ["a"] }).more, null);
});
test("nothing new, not reachable, not known", () => {
  assert.match(updateWords({ checked: at, failing: false, count: 0, changes: [] }).row, /^Up to date · checked /);
  assert.match(updateWords({ checked: at, failing: true, count: 0, changes: [] }).row, /^Couldn't check for updates · last checked /);
  assert.equal(updateWords({ checked: null, failing: true, count: 0, changes: [] }).row, "Couldn't check for updates");
  assert.equal(updateWords({ checked: null, failing: false, count: 0, changes: [], own: true }).row, "Up to date · has its own changes");
  assert.equal(updateWords(undefined), null);
});

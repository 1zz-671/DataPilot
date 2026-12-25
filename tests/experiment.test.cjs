const test = require("node:test");
const assert = require("node:assert/strict");
const { summarizeChanges } = require("../src/datapilot/web/experiment.js");

test("weighted accuracy is computed over examples, not per-run averages", () => {
  const pairs = [
    { counts: { 修复: 8, 回退: 1, 仍失败: 2, 持续通过: 64 } },
    { counts: { 修复: 2, 回退: 1, 仍失败: 1, 持续通过: 26 } },
  ];
  const { n, before, after, totals, delta } = summarizeChanges(pairs);
  assert.deepEqual([n, before, after], [105, 92, 100]);
  assert.equal(delta, (8 * 100) / 105);
  assert.equal(totals.回退, 2);
});
test("no completed pairs do not imply zero improvement", () => {
  assert.equal(summarizeChanges([]).delta, null);
});

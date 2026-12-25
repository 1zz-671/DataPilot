const test = require("node:test");
const assert = require("node:assert/strict");
const { toolStats, concordance } = require("../src/datapilot/web/quality.js");

test("tool denominators exclude unavailable controls and missing references", () => {
  const sample = (decision, args_ok) => ({ audit: { decision, args_ok, eligible: true } });
  const s = toolStats([
    sample("命中", true),
    sample("命中", false),
    sample("命中", null),
    sample("漏调"),
    sample("误调"),
    sample("误调"),
    sample("无需调用"),
    { audit: { eligible: false } },
  ]);
  assert.deepEqual(s.precision, [3, 5]);
  assert.deepEqual(s.recall, [3, 4]);
  assert.deepEqual(s.params, [1, 2]);
  assert.equal(s.excluded, 1);
});

test("Cohen's kappa counts only matched, decisive labels", () => {
  const p = "通过",
    f = "失败";
  const stats = concordance([
    [p, p],
    [p, p],
    [p, f],
    [f, p],
    [f, f],
    [f, f],
    [p, undefined],
    ["不确定", f],
  ]);
  assert.deepEqual(stats.matrix, [2, 1, 1, 2]);
  assert.equal(stats.kappa, 1 / 3);
  assert.equal(stats.missing, 1);
  assert.equal(stats.uncertain, 1);
  assert.equal(stats.n, 6);
  assert.equal(stats.agree, 4);
});

test("undefined kappa is distinct from zero and negative agreement", () => {
  const p = "通过",
    f = "失败";
  assert.equal(concordance([]).kappa, null);
  assert.equal(concordance([[p, p]]).kappa, null);
  assert.equal(
    concordance([
      [f, p],
      [p, f],
    ]).kappa,
    -1,
  );
  assert.equal(
    concordance([
      [p, p],
      [f, p],
    ]).kappa,
    0,
  );
});

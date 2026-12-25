function summarizeChanges(pairs) {
  const totals = { 修复: 0, 回退: 0, 仍失败: 0, 持续通过: 0 };
  for (const p of pairs) for (const key in totals) totals[key] += p.counts[key];
  const before = totals.持续通过 + totals.回退,
    after = totals.持续通过 + totals.修复;
  const n = before + totals.修复 + totals.仍失败;
  return { totals, before, after, n, delta: n ? ((after - before) * 100) / n : null };
}
if (typeof module !== "undefined") module.exports = { summarizeChanges };
const expTransitions = ["回退", "仍失败", "修复", "持续通过"];
const expColors = ["#ef7957", "#e6a331", "#0db097", "#4982f7"];
const expPct = (n, d) => (d ? ((n * 100) / d).toFixed(1) + "%" : "—");
const points = (delta) => (delta === null ? "—" : (delta > 0 ? "+" : "") + delta.toFixed(1) + " 个百分点");
function expSelection() {
  const pairs = data.experiment.pairs.filter(
    (p) => (!f.expSuite || p.suite === f.expSuite) && (!f.expModel || p.provider === f.expModel),
  );
  const changes = pairs
    .flatMap((p) => {
      const base = getRun(p.base),
        candidate = getRun(p.candidate);
      return p.rows
        .filter((c) => !f.transition || c.change === f.transition)
        .map((c) => ({
          ...c,
          suite: p.suite,
          provider: p.provider,
          base: p.base,
          candidate: p.candidate,
          old: base.rows.find((x) => x.id === c.id),
          next: candidate.rows.find((x) => x.id === c.id),
        }));
    })
    .sort((a, b) => expTransitions.indexOf(a.change) - expTransitions.indexOf(b.change));
  return { pairs, changes, stats: summarizeChanges(pairs) };
}
function expBar(pairs, provider) {
  const xs = pairs.filter((p) => p.provider === provider);
  if (!xs.length) return "";
  const { before, after, n } = summarizeChanges(xs);
  const line = (num, cls) =>
    `<div class="barline"><div><i class="${cls}" style="width:${(100 * num) / n}%"></i></div><b>${expPct(num, n)}</b></div>`;
  return `<div class="model-bars"><b>${models[provider]}</b><div>${line(before, "old-bar")}${line(after, "new-bar")}</div></div>`;
}
function expSpend(pairs, field) {
  const list = pairs.map((p) => getRun(p[field]));
  const tokens = list.every((x) => x.usage) ? fmt(list.reduce((a, r) => a + r.usage.total, 0)) : "—";
  return `<b>${tokens}</b> Token · ${cost(list)}`;
}
function experimentPage() {
  const { pairs, changes, stats: s } = expSelection(),
    exp = data.experiment;
  const heading = title(
    button("exp-prompts", "对比提示词", "", "btn"),
    "suite-v0.3 → suite-v1.2　·　同模型、同题集、同判分规则",
  );
  const scope = `<div class="scope tools">${select("expSuite", { "": "全部题集", dev: "开发集", test: "留出测试集" }, f.expSuite, "实验题集")}${select("expModel", { "": "全部模型", ...models }, f.expModel, "实验模型")}${button("exp-reset", "重置筛选")}<small>已配对 ${pairs.length} / ${(f.expSuite ? 1 : 2) * (f.expModel ? 1 : 3)} 个批次</small></div>`;
  const errors = exp.errors.map((e) => `<p class="danger">${esc(e.id)} · ${esc(e.reason)}</p>`).join("");
  if (!s.n)
    return (
      heading + scope + errors + empty("暂无完整的配对记录。请核对本机实验归档，或查看 README 中的实验说明。")
    );
  const cards = qualityKpis([
    ["基线正确率", expPct(s.before, s.n), s.before + " / " + s.n + " 通过"],
    ["候选正确率", expPct(s.after, s.n), points(s.delta)],
    ["回退记录", s.totals.回退, "原先通过，候选失败"],
    ["修复记录", s.totals.修复, "仍失败 " + s.totals.仍失败 + " 条"],
  ]);
  const head = `<div class="exp-charts"><section class="card"><div class="section"><h2>模型正确率</h2><div class="legend">${dot("#b7c8ee")}基线 ${dot("#396fff")}候选</div></div>
 <div class="model-list">${Object.keys(models)
   .map((p) => expBar(pairs, p))
   .join("")}</div></section>
 <section class="card"><div class="section"><h2>逐题变化</h2>${button("exp-transition", "查看全部")}</div>
 <div class="change-list">${expTransitions.map((v, i) => button("exp-transition", dot(expColors[i]) + `<span>${v}</span><b>${s.totals[v]}</b><small>${expPct(s.totals[v], s.n)}</small>` + icon("next"), v, "change-row " + (f.transition === v ? "chosen" : ""))).join("")}</div>
 </section></div>`;
  const modelPairs = pairs
    .slice()
    .sort((a, b) => a.suite.localeCompare(b.suite) || a.provider.localeCompare(b.provider));
  const report = `<section class="card exp-runs"><div class="section"><h2>分批次复测</h2><small>温度 0 · 退款检查开启</small></div>
 ${table(
   ["模型", "题集", "基线 → 候选", "修复", "回退", "仍失败", "配对检验 p", "操作"],
   modelPairs.map((p) => [
     models[p.provider],
     sets[p.suite],
     p.before + " → " + p.after + " / " + p.rows.length,
     p.counts.修复,
     p.counts.回退 ? tag(p.counts.回退, "bad") : "0",
     p.counts.仍失败,
     p.p.toFixed(3),
     button("exp-history", "逐题对比", p.candidate),
   ]),
 )}
 <div class="exp-cost"><div>基线　${expSpend(pairs, "base")}</div><div>候选　${expSpend(pairs, "candidate")}</div></div></section>
 <small class="exp-note">按归档用量估算费用。p 为单模型、单题集的双侧精确 McNemar 检验结果，未做多重比较校正。开发集用于调优，留出集曾在旧版分析中查看。</small>`;
  const detail = `<section class="card" id="exp-list"><div class="section tools"><h2>变更明细</h2>${select("transition", { "": "全部变化", ...dict(expTransitions) }, f.transition, "变化类型")}<small>${changes.length} 条</small></div>
 ${table(
   ["变化", "问题", "模型", "题集", "基线", "候选", "操作"],
   changes.map((c) => [
     tag(c.change, c.change === "回退" ? "bad" : c.change === "修复" ? "good" : ""),
     button("exp-diff", esc(c.id) + " · " + esc(c.old.question), c.candidate + "/" + c.id, "link question"),
     models[c.provider],
     sets[c.suite],
     verdict(c.old),
     verdict(c.next),
     button("exp-diff", "查看差异", c.candidate + "/" + c.id),
   ]),
 )}</section>`;
  return heading + scope + errors + cards + head + report + detail;
}
async function expDiff(key) {
  const [candidate, id] = key.split("/");
  const p = data.experiment.pairs.find((r) => r.candidate === candidate);
  const [a, b] = await Promise.all([api("runs/" + p.base), api("runs/" + candidate)]);
  const version = (title, run, report) => {
    const r = report.cases.find((x) => x.id === id),
      row = getRun(run).rows.find((x) => x.id === id);
    return `<div><h3>${title}　${verdict(r)}</h3><small>${esc(row.audit.reason)}</small>${pre(r.model_response || "无有效回答")}${r.guard ? tag("退款检查干预") : ""}
  ${pre(r.result?.data?.length ? r.result.data : r.result?.message || r.validation_errors || r.verdict)}${button("detail", "查看执行轨迹", run + "/" + id)}</div>`;
  };
  const x = a.cases.find((x) => x.id === id);
  show(
    models[p.provider] + " · " + sets[p.suite] + " · " + id,
    `<h3>${esc(x.question)}</h3>${x.history?.length ? pre(x.history) : ""}<small>预期行为 · ${esc(actions[x.expected_action])}　${esc(x.expected_metric_or_reason)} ${esc(x.expected_month)}</small><div class="split">${version("基线", p.base, a)}${version("候选", candidate, b)}</div>`,
    true,
  );
}
function exportExperiment() {
  const { pairs, changes, stats } = expSelection();
  download(
    {
      baseline: "suite-v0.3",
      version: data.experiment.version,
      prompt_hash: data.experiment.prompt_hash,
      stats,
      filters: { model: f.expModel, suite: f.expSuite, transition: f.transition },
      batches: pairs.map(({ rows, ...p }) => ({
        ...p,
        baseUsage: getRun(p.base).usage,
        candidateUsage: getRun(p.candidate).usage,
      })),
      changes,
    },
    "v1.2-regression",
  );
}

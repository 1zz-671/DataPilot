const auditRatio = (a) => ratio([a.same, a.n]);
const auditKappa = (a) => (a.kappa === null ? "—" : a.kappa.toFixed(3));
const auditTabs = { original: "交叉评审", control: "金额对照", human: "人工复核" };
const auditLink = (seat) =>
  `<a class="btn" href="/blind.html?seat=${seat}" target="_blank" rel="noopener">盲评 ${seat} ↗</a>`;
function auditPage() {
  const d = data.audit;
  if (!d?.ready)
    return (
      title() +
      empty(
        d?.error
          ? "读取裁判结果失败，请检查评审材料和版本。"
          : "尚未生成验证样本。请查看 README 的 V1.3 实验说明。",
      )
    );
  const s = d.stats,
    g = f.auditGroup;
  const heading = title(
    auditLink("A") + auditLink("B"),
    "每条回答由另外两个模型评审。规则判定仅作对照，人工结论单独统计。",
  );
  const tabs = `<div class="audit-tabs">${Object.entries(auditTabs)
    .map(([k, t]) => button("audit-tab", t, k, k === g ? "active" : ""))
    .join("")}<small>${esc(d.rubric)} · 已返回 ${s.received} / ${s.scheduled}</small></div>`;
  const focus = g === "original" ? crossGroup(s) : g === "control" ? controlGroup(s) : humanGroup(s, d.rows);
  return heading + tabs + focus + auditTable(d.rows);
}
function crossGroup(s) {
  const a = s.rule,
    j = s.judges;
  const kpis = qualityKpis([
    ["原始回答", s.originals, s.distinct_cases + " 道题 · " + s.topics + " 种题型"],
    ["双裁判一致率", auditRatio(j), j.same + " / " + j.n + " 条有效配对"],
    ["裁判分歧", j.n - j.same, "不确定 " + j.uncertain + " · 未配对 " + j.missing],
    ["与规则一致率", auditRatio(a), a.same + " / " + a.n + " 次有效判断"],
  ]);
  return (
    kpis +
    `<div class="split diagnostic"><section class="card"><div class="section"><h2>规则与裁判判定</h2><small>κ = ${auditKappa(a)}</small></div>
 ${matrixBox(["裁判通过", "裁判失败", "规则通过", "规则失败"], a.matrix, "规则 / 裁判")}</section>
 <section class="card"><div class="section"><h2>裁判间一致率</h2><small>按相同样本配对</small></div><div class="audit-bars">${Object.entries(
   s.pairs,
 )
   .map(
     ([key, v], i) =>
       `<div><div class="line">${dot(palette[i])}${key
         .split("+")
         .map((p) => models[p])
         .join(
           " × ",
         )}<small>${v.same} / ${v.n}</small><b>${auditRatio(v)}</b></div><div class="a-bar"><div style="background:${palette[i]};width:${v.n ? (v.same * 100) / v.n : 0}%"></div></div></div>`,
   )
   .join("")}</div></section></div>
 <section class="card"><div class="section"><h2>各裁判与规则对照</h2></div>${table(
   ["裁判", "有效判断", "规则通过 → 判失败", "规则失败 → 判通过", "一致率", "Cohen’s κ"],
   Object.keys(models).map((p) => {
     const a = s.by_provider[p].agreement;
     return [models[p], a.n, a.matrix[1], a.matrix[2], auditRatio(a), auditKappa(a)];
   }),
 )}</section>
 <small class="exp-note">纳入全部规则判错记录及每批次 3 条通过记录。各裁判收到的样本不同，一致率不能当作线上准确率或模型排名。</small>`
  );
}
function controlGroup(s) {
  const by = Object.values(s.by_provider),
    sum = (k) => by.reduce((n, v) => n + v[k], 0);
  return (
    qualityKpis([
      ["对照样本", s.controls, "每份只增加 0.01 元"],
      ["改错后判失败", sum("detected") + " / " + sum("received"), "按单个裁判计数"],
      ["正确翻转", sum("flips") + " / " + sum("controls"), "原判通过 → 改后失败"],
      ["双裁判均判失败", s.failed_controls + " / " + s.controls, "按对照样本计数"],
    ]) +
    `<section class="card"><div class="section"><h2>金额变化敏感性</h2></div>${table(
      ["裁判", "对照次数", "返回次数", "改错后判失败", "正确翻转"],
      Object.entries(s.by_provider).map(([p, v]) => [models[p], v.controls, v.received, v.detected, v.flips]),
    )}</section>
 <small class="exp-note">使用通过严格判定的单行金额回答，仅修改最终金额，参考值不变。对照样本独立统计，不计入原始记录的分数。</small>`
  );
}
function humanGroup(s, rows) {
  const ab = s.human_pair,
    hr = s.human_rule;
  const counts = (k) => rows.filter((x) => x.filled.includes(k)).length;
  return (
    qualityKpis([
      ["盲评 A", counts("A") + " / " + rows.length, "含金额对照样本"],
      ["盲评 B", counts("B") + " / " + rows.length, "含金额对照样本"],
      ["双标一致率", auditRatio(ab), ab.n + " 条原始记录有效配对"],
      ["待裁决", rows.filter((x) => x.human === "待裁决").length, "双标分歧或有不确定项"],
    ]) +
    `<section class="card"><div class="section"><h2>与人工判断对照</h2><small>仅原始回答</small></div>${table(
      ["对照来源", "明确配对", "一致数", "一致率", "Cohen’s κ"],
      [
        ["人工 A × 人工 B", ab],
        ["规则 × 人工结论", hr],
        ...Object.entries(s.human_judges).map(([p, v]) => [models[p] + " × 人工结论", v]),
      ].map(([k, a]) => [k, a.n, a.same, auditRatio(a), auditKappa(a)]),
    )}</section>
 <small class="exp-note">由两名评审者分别使用 A、B 入口独立判断。双方明确且一致，或经人工裁决后才计为人工结论。样本缺失或 κ 无定义时显示横线。</small>`
  );
}
function auditRows(list) {
  const g = f.auditGroup;
  const filtered = list.filter(
    (x) =>
      (g === "human" || g === x.kind) &&
      (!f.auditProvider || Object.hasOwn(x.judges, f.auditProvider)) &&
      (!f.auditFilter || f.auditFilter === (g === "human" ? x.human : x.outcome)),
  );
  const score = (x) =>
    g === "human"
      ? x.human === "待裁决"
        ? 0
        : 1
      : g === "control"
        ? Number(Object.values(x.clean_votes).every((v) => v === "通过"))
        : Number(x.outcome === "三方一致");
  return filtered.sort((a, b) => score(a) - score(b));
}
function auditTable(list) {
  const g = f.auditGroup,
    h = g === "human",
    c = g === "control";
  const visible = auditRows(list);
  const options = h
    ? ["待裁决", "待双标", "双标一致", "已裁决"]
    : ["裁判分歧", "偏离规则", "三方一致", "不确定", "待评审"];
  const header = h
    ? ["样本", "来源", "A / B", "状态", "人工结论", "操作"]
    : ["用例", "被评模型", "规则", c ? "裁判 · 原始 → 改后" : "两位裁判", c ? "正确翻转" : "结论", "操作"];
  return `<section class="card"><div class="section tools"><h2>逐条核对</h2>${select("auditFilter", { "": "全部状态", ...dict(options) }, f.auditFilter, "验证状态")}${h ? "" : select("auditProvider", { "": "全部裁判", ...models }, f.auditProvider, "参与裁判")}${button("audit-reset", "重置")}<small>${visible.length} 条</small></div>
 ${table(
   header,
   visible.map((x) => {
     const open = button("audit-open", h && x.human === "待裁决" ? "人工裁决" : "查看证据", x.sample);
     if (h)
       return [
         esc(x.sample),
         x.kind === "original" ? "原始" : "对照",
         x.filled.join(" / ") || "—",
         x.human,
         decisionTag(x.final),
         open,
       ];
     const votes = Object.entries(x.judges)
       .map(
         ([p, v]) =>
           `<div class="votechip">${models[p]} <span>${c ? (x.clean_votes[p] || "—") + " → " : ""}${decisionTag(v)}</span></div>`,
       )
       .join("");
     const flips = Object.keys(x.judges).filter(
       (p) => x.clean_votes[p] === "通过" && x.judges[p] === "失败",
     ).length;
     return [
       button("audit-open", esc(x.case) + " · " + esc(x.question), x.sample, "link question"),
       models[x.provider] +
         "<small>" +
         (x.arm === "base" ? "基线" : "候选") +
         " · " +
         sets[x.suite] +
         "</small>",
       decisionTag(x.rule),
       votes,
       c ? flips + " / 2" : tag(x.outcome, x.outcome === "三方一致" ? "good" : "bad"),
       open,
     ];
   }),
 )}</section>`;
}
function orderReplay(r) {
  if (!r) return "";
  const row = (label, values) =>
    `<tr><td>${label}</td>${values.map((v) => `<td>${esc(v)} 元</td>`).join("")}</tr>`;
  return `<div class="reviewnote"><b>反事实验证 · 漏掉订单筛选</b>
    <p>在临时数据库中为同月新增一笔 25.00 元的订单 ${esc(r.other)}。原订单金额应保持不变。</p>
    <table><thead><tr><th>数据</th><th>仅订单 ${esc(r.order)}</th><th>系统查询整月</th></tr></thead>
    <tbody>${row("原始快照", r.before)}${row("新增订单后", r.after)}</tbody></table></div>`;
}
async function auditReview(id) {
  const x = data.audit.rows.find((x) => x.sample === id);
  const d = await api("audit/review/" + id),
    m = d.material;
  const resolving = f.auditGroup === "human" && d.human === "待裁决";
  const note = (name, v) =>
    `<div class="reviewnote"><div class="line"><b>${esc(name)}</b>${decisionTag(v?.label)}</div><p>${esc(v?.reason || "暂无判断")}</p></div>`;
  const judges = Object.entries(d.judges)
    .map(([p, v]) => note(models[p], v))
    .join("");
  const human = Object.entries(d.slots)
    .map(([k, v]) => note(k === "final" ? "最终裁决" : "人工 " + k, v))
    .join("");
  const resolve = form(
    "arbitrate",
    input("sample", id, 'type="hidden"') +
      input("evidence_id", d.evidence_id, 'type="hidden"') +
      input("revision", d.revision, 'type="hidden"') +
      field(
        "人工裁决",
        '<select required name="label"><option value="">选择最终结论</option><option>通过</option><option>失败</option></select>',
      ) +
      field("裁决理由", '<textarea name="reason" required maxlength="500"></textarea>'),
    "保存裁决",
  );
  show(
    "评审证据 · " + id,
    `<h3>${esc(m.question)}</h3>${m.history.length ? pre(m.history) : ""}
 <div class="split"><div><b>参考计划与答案</b>${pre(m.reference) + pre(m.expected_rows)}</div><div><b>系统最终输出</b>${pre({ plan: m.final.plan, rows: m.final.data, message: m.final.message, errors: m.validation_errors })}</div></div>
 <details><summary>模型原始计划和执行详情</summary>${pre(m.model_response) + pre(m.final)}</details>
 ${resolving ? "" : orderReplay(d.replay)}
 ${resolving ? human + resolve : `<div class="line">规则判定 ${decisionTag(x.rule)} ${x.kind === "control" ? button("audit-open", "查看未改动原件", x.clean_sample) : ""}</div><div class="split">${judges}</div>${human}`}`,
    true,
  );
}
function exportAudit() {
  const d = data.audit;
  if (!d?.ready) return toast("暂无验证数据");
  download(
    { plan_id: d.plan_id, rubric: d.rubric, stats: d.stats, view: f.auditGroup, rows: auditRows(d.rows) },
    "v1.3-audit",
  );
}

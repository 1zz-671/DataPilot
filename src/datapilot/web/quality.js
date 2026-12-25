// No DOM dependency for the two metric calculators. Also exercised by node --test.
function toolStats(rows) {
  const decisions = { 命中: 0, 漏调: 0, 误调: 0, 无需调用: 0 };
  let exact = 0,
    checked = 0,
    corrected = 0,
    excluded = 0;
  for (const { audit: a } of rows) {
    if (!a.eligible) {
      excluded++;
      continue;
    }
    decisions[a.decision]++;
    if (typeof a.args_ok === "boolean") {
      checked++;
      exact += Number(a.args_ok);
    }
    corrected += Number(a.corrected);
  }
  const hit = decisions.命中;
  return {
    decisions,
    precision: [hit, hit + decisions.误调],
    recall: [hit, hit + decisions.漏调],
    params: [exact, checked],
    corrected,
    excluded,
  };
}
function concordance(pairs) {
  // Matrix order: pass/pass, pass/fail, fail/pass, fail/fail.
  const matrix = [0, 0, 0, 0];
  let uncertain = 0,
    missing = 0;
  for (const [a, b] of pairs) {
    if (!a || !b) {
      missing++;
      continue;
    }
    if (a === "不确定" || b === "不确定") {
      uncertain++;
      continue;
    }
    matrix[Number(a === "失败") * 2 + Number(b === "失败")]++;
  }
  const [a, b, c, d] = matrix,
    n = a + b + c + d;
  const expected = (a + b) * (a + c) + (c + d) * (b + d);
  return {
    matrix,
    n,
    agree: a + d,
    missing,
    uncertain,
    kappa: n * n === expected ? null : ((a + d) * n - expected) / (n * n - expected),
  };
}
if (typeof module !== "undefined") module.exports = { toolStats, concordance };

const qualityRows = () => flatten(f.scope ? [getRun(f.scope)] : batches());
const ratio = ([n, d]) => (d ? ((n * 100) / d).toFixed(1) + "%" : "—");
const fraction = ([n, d]) => n + " / " + d;
const scopeBar = () =>
  `<div class="scope tools">${select("scope", { "": "总览标准批次", ...runOptions(complete()) }, f.scope, "分析范围")}${f.scope ? "" : filters()}${button("quality-clear", "重置筛选")}</div>`;
const qualityCard = (label, value, note, style, symbol) =>
  `<section class="card kpi c${style}"><div class="line"><span class="chip">${icon(symbol)}</span>${label}</div><strong>${value}</strong><small>${note}</small></section>`;
const qualityKpis = (arr) =>
  `<div class="metrics quality-kpis">${arr.map((args, i) => qualityCard(...args, i, ["trace", "ok", "errors", "agreement"][i])).join("")}</div>`;
const matrixBox = (labels, counts, space, action = false) =>
  `<div class="matrix" aria-label="${esc(space)}"><small>${esc(space)}</small><b>${labels[0]}</b><b>${labels[1]}</b>${[
    0, 1,
  ]
    .map(
      (i) =>
        `<b>${labels[i + 2]}</b>` +
        [0, 1]
          .map((j) => {
            const n = i * 2 + j;
            const title = action
              ? ["命中", "漏调", "误调", "无需调用"][n]
              : ["均通过", "有分歧", "有分歧", "均失败"][n];
            const inner = `<strong>${counts[n]}</strong><span>${title}</span>`;
            const cls = "matrixcell " + (i === j ? "match" : "miss");
            return action
              ? button("quality-filter", inner, title, cls)
              : `<div class="${cls}">${inner}</div>`;
          })
          .join(""),
    )
    .join("")}</div>`;
function traceRows(rows) {
  return rows
    .filter(
      (x) => (!f.decision || x.audit.decision === f.decision) && (!f.cause || x.audit.cause === f.cause),
    )
    .sort(
      (a, b) => Number(pass(a)) - Number(pass(b)) || Number(b.audit.corrected) - Number(a.audit.corrected),
    );
}
function toolPage() {
  const rows = qualityRows(),
    s = toolStats(rows);
  const causes = {};
  for (const x of rows)
    if (!pass(x) && x.audit.eligible) causes[x.audit.cause] = (causes[x.audit.cause] || 0) + 1;
  const total = Object.values(causes).reduce((a, b) => a + b, 0);
  const visible = traceRows(rows);
  return (
    title(
      button("quality-center", "进入评审中心" + icon("next"), "", "btn"),
      "按最终行为判断是否应查库。点击矩阵或原因查看对应记录。",
    ) +
    scopeBar() +
    qualityKpis([
      ["调用精确率", ratio(s.precision), fraction(s.precision) + " 次调用符合预期"],
      ["调用召回率", ratio(s.recall), fraction(s.recall) + " 次预期调用已执行"],
      ["参数完全一致率", ratio(s.params), fraction(s.params) + " 次参数完全匹配"],
      ["规则纠正", s.corrected, "由失败改判通过的记录"],
    ]) +
    `<div class="split diagnostic"><section class="card"><div class="section"><h2>SQL 调用矩阵</h2><small>有效 ${rows.length - s.excluded} 条</small></div>
 ${matrixBox(["已查询", "未查询", "应查询", "不应查询"], Object.values(s.decisions), "预期 / 实际", true)}
 </section><section class="card"><div class="section"><h2>失败归因</h2><small>共 ${total} 条</small></div>
 <div class="causes">${
   Object.entries(causes)
     .sort((a, b) => b[1] - a[1])
     .map(([k, n], i) =>
       button(
         "quality-cause",
         `<span>${esc(k)}</span><i><em style="background:${palette[i % 6]};width:${(100 * n) / total}%"></em></i><b>${n}</b>`,
         k,
         "causebar",
       ),
     )
     .join("") || empty("暂无可归因的失败记录")
 }</div></section></div>
 <section class="card"><div class="section tools"><h2>执行轨迹</h2>${select("decision", { "": "全部调用", ...dict(Object.keys(s.decisions)) }, f.decision, "调用决策")}${select("cause", { "": "全部归因", ...dict(rows.map((x) => x.audit.cause)) }, f.cause, "归因类型")}<small>${visible.length} 条</small></div>
 ${table(
   ["用例", "模型", "调用决策", "自动归因", "业务判定"],
   visible.map((x) => [
     question(x),
     models[x.run.provider],
     tag(x.audit.decision, ["漏调", "误调"].includes(x.audit.decision) ? "bad" : ""),
     esc(x.audit.cause) + `<small>${esc(x.audit.reason)}</small>`,
     verdict(x),
   ]),
 )}</section>
 <small class="foot">参数核对涵盖月份、指标、地区、订单号、分组与排名。资料不足的记录不参加参数统计。诊断性查询单独展示。</small>`
  );
}
function tracePanel(item, r, key) {
  const x = r.rows.find((x) => x.id === item.id),
    a = x.audit;
  const events = item.tool_calls || [];
  const rows = [
    ["模型计划", item.failure_stage === "format" ? "格式错误" : item.model_response ? "已返回" : "无回答"],
    ["退款检查", item.guard ? "已干预" : r.guard_enabled ? "未干预" : "未启用"],
    ["最终工具", item.result?.sql ? "SQL 查询" : "未查询"],
    ["业务判定", item.verdict],
  ];
  return `<section class="traceBox"><div class="section"><b>执行轨迹 · ${a.origin}</b>${tag(a.cause, pass(x) ? "good" : "bad")}</div>
 <div class="pipeline">${rows.map(([k, v]) => `<div><small>${k}</small><b>${esc(v)}</b></div>`).join(icon("next"))}</div>
 <p>${esc(a.reason)}${a.diff.map((d) => `<br>${esc(d.field)}　预期 ${esc(d.expected ?? "无")}　实际 ${esc(d.actual ?? "无")}`).join("")}</p>
 ${events.map((t) => `<details><summary>${t.purpose === "final" ? "最终查询" : "诊断性查询 · 不计入调用矩阵"} · ${t.rows} 行 · ${t.elapsed_ms ?? "—"} ms</summary>${pre(t.sql) + pre(t.params)}</details>`).join("")}
 ${a.eligible && r.status === "complete" ? `<div class="tools">${button("quality-label", "人工标注", key)}${button("quality-judge", "模型裁判", key)}${button("quality-notes", "查看评审记录", key)}</div>` : ""}</section>`;
}

const pairNames = {
  rules: "业务判定 × 严格判定",
  humans: "人工 A × 人工 B",
  ruleA: "业务判定 × 人工 A",
  ruleB: "业务判定 × 人工 B",
  judgeA: "模型裁判 × 人工 A",
  judgeB: "模型裁判 × 人工 B",
  judgeRule: "模型裁判 × 业务判定",
};
function assessmentRows() {
  return qualityRows()
    .filter((x) => x.audit.eligible)
    .map((x) => {
      const slots = validSlots(reviewKey(x), x.evidence_id);
      const rule = pass(x) ? "通过" : "失败",
        strict = x.strict === "通过" ? "通过" : "失败";
      const a = slots.A?.label,
        b = slots.B?.label,
        j = slots["judge_" + f.judge]?.label;
      const pair = {
        rules: [rule, strict],
        humans: [a, b],
        ruleA: [rule, a],
        ruleB: [rule, b],
        judgeA: [j, a],
        judgeB: [j, b],
        judgeRule: [j, rule],
      }[f.pair];
      const status = pair.some((v) => !v)
        ? "未配对"
        : pair.includes("不确定")
          ? "不确定"
          : pair[0] === pair[1]
            ? "一致"
            : "分歧";
      return { ...x, slots, pair, status };
    });
}
function validSlots(key, id) {
  return Object.fromEntries(
    Object.entries(data.assessments?.[key] || {}).filter(([, v]) => v.evidence_id === id),
  );
}
const decisionTag = (v) => (v ? tag(v, v === "通过" ? "good" : v === "失败" ? "bad" : "") : "—");
function visibleReviews(rows) {
  if (f.annotator)
    return rows.filter((x) => !f.mode || f.mode === (x.slots[f.annotator] ? "已标注" : "待标注"))
      .sort((a, b) => a.sample.localeCompare(b.sample));
  const order = ["分歧", "不确定", "未配对", "一致"];
  return rows
    .filter((x) => !f.mode || x.status === f.mode)
    .sort((a, b) => order.indexOf(a.status) - order.indexOf(b.status) || Number(pass(a)) - Number(pass(b)));
}
function reviewPage() {
  const heading =
    title(
      select(
        "annotator",
        { "": "一致性分析", A: "标注模式 · A", B: "标注模式 · B" },
        f.annotator,
        "评审模式",
      ),
      "对同一条评测记录独立给出判断。标注模式下隐藏已有结论。",
    ) + scopeBar();
  const xs = assessmentRows(),
    rows = visibleReviews(xs);
  if (f.annotator)
    return (
      heading +
      `<section class="card"><div class="section tools"><h2>标注员 ${f.annotator}</h2>${select("mode", { "": "全部进度", ...dict(["待标注", "已标注"]) }, f.mode, "进度")}<small>${rows.length} 条 · 本地双人标注，切换角色后请交给另一位评审者</small></div>
 ${table(
   ["样本", "用例", "题型", "进度", "操作"],
   rows.map((x) => [
     esc(x.sample),
     esc(x.id) + " · " + esc(x.question),
     esc(x.topic),
     x.slots[f.annotator] ? "已标注" : "待标注",
     button("quality-label", "查看材料并标注", reviewKey(x)),
   ]),
 )}</section>`
    );
  const s = concordance(xs.map((x) => x.pair)),
    hasJudge = f.pair.startsWith("judge");
  const [left, right] = pairNames[f.pair].split(" × ");
  return (
    heading +
    `<div class="tools scope">${select("pair", pairNames, f.pair, "比对来源")}${hasJudge ? select("judge", models, f.judge, "裁判模型") : ""}
 <small>${f.pair === "rules" ? "当前比较两套自动判分规则。切换来源可核对人工或模型评审。" : hasJudge ? "只统计所选裁判服务的结果。同源模型可能存在偏差。" : "A 和 B 为两个本地标注席位。"}</small></div>` +
    qualityKpis([
      ["有效配对", s.n, "共 " + xs.length + " 条 · 未配对 " + s.missing],
      ["一致率", ratio([s.agree, s.n]), s.agree + " 条判断相同"],
      ["分歧记录", s.n - s.agree, "另有 " + s.uncertain + " 条不确定"],
      [
        "Cohen’s κ",
        s.kappa === null ? "—" : s.kappa.toFixed(3),
        s.kappa === null ? "样本不足或边际无变化" : "已扣除随机一致",
      ],
    ]) +
    `<div class="split diagnostic"><section class="card"><div class="section"><h2>判定交叉表</h2><small>行 · ${left}　列 · ${right}</small></div>
 ${matrixBox(["通过", "失败", "通过", "失败"], s.matrix, "行 / 列")}</section>
 <section class="card"><div class="section"><h2>评审进度</h2><small>共 ${xs.length} 条</small></div><div class="causes">
 ${[["A", "人工 A"], ["B", "人工 B"], ...Object.entries(models).map(([p, name]) => ["judge_" + p, name])]
   .map(([slot, name], i) => {
     const n = xs.filter((x) => x.slots[slot]).length;
     return `<div class="causebar"><span>${name}</span><i><em style="background:${palette[i]};width:${(100 * n) / (xs.length || 1)}%"></em></i><b>${n}</b></div>`;
   })
   .join("")}</div></section></div>
 <section class="card"><div class="section tools"><h2>逐条复核</h2>${select("mode", { "": "全部结果", ...dict(["分歧", "一致", "未配对", "不确定"]) }, f.mode, "评审状态")}<small>${rows.length} 条</small></div>
 ${table(
   ["用例", "被评模型", left, right, "结论", "操作"],
   rows.map((x) => [
     question(x),
     models[x.run.provider],
     decisionTag(x.pair[0]),
     decisionTag(x.pair[1]),
     x.status === "分歧" ? tag(x.status, "bad") : x.status,
     button("quality-label", "标注", reviewKey(x)) +
       button("quality-judge", "裁判", reviewKey(x)) +
       button("quality-notes", "记录", reviewKey(x)),
   ]),
 )}</section>`
  );
}
const hiddenContext = (key, id) =>
  input("key", key, 'type="hidden"') + input("evidence_id", id, 'type="hidden"');
async function openLabel(key) {
  const { material: m, evidence_id: id } = await api("quality/" + key);
  const reviewer = f.annotator || "A";
  show(
    "人工标注 · " + key.split("/")[1] + (f.annotator ? " · " + rowByKey(key).sample : ""),
    `<h3>${esc(m.question)}</h3>
 ${m.history.length ? pre(m.history) : ""}
 <div class="split"><div><b>参考计划和预期值</b>${pre(m.reference) + pre(m.expected_rows)}</div>
 <div><b>系统最终结果</b>${pre(m.final)}</div></div>
 <details><summary>查看模型原始计划</summary>${pre(m.model_response || "无原始回答")}</details>
 ${form(
   "annotation",
   hiddenContext(key, id) +
     (f.annotator
       ? input("reviewer", reviewer, 'type="hidden"') + "<b>当前标注员 " + reviewer + "</b>"
       : field("标注员", select("reviewer", { A: "人工 A", B: "人工 B" }, reviewer, "标注员"))) +
     field(
       "结论",
       `<select name="label" required><option value="">请选择判断</option><option>通过</option><option>失败</option><option>不确定</option></select>`,
     ) +
     field(
       "依据",
       `<textarea name="reason" required maxlength="500" placeholder="指出具体的指标、筛选条件或结果差异"></textarea>`,
     ) +
     "<small>请独立判断系统最终行为。再次保存会更新该席位的原标注。</small>",
   "保存标注",
 )}`,
    true,
  );
}
function rowByKey(key) {
  const [runId, id] = key.split("/"),
    run = getRun(runId);
  return { ...run.rows.find((x) => x.id === id), run };
}
function notes(key) {
  const x = rowByKey(key);
  const saved = validSlots(key, x.evidence_id);
  const names = {
    A: "人工 A",
    B: "人工 B",
    ...Object.fromEntries(Object.entries(models).map(([p, n]) => ["judge_" + p, n + " 裁判"])),
  };
  show(
    "评审记录 · " + x.id,
    `<h3>${esc(x.question)}</h3>
 <div class="tools">业务判定 ${verdict(x)} 严格判定 ${verdict({ verdict: x.strict })}</div>
 ${
   Object.entries(saved)
     .map(
       ([k, v]) =>
         `<div class="reviewnote"><div class="line"><b>${esc(names[k])}</b>${decisionTag(v.label)}</div><p>${esc(v.reason)}</p><small>${esc(new Date(v.at).toLocaleString())} ${v.model ? " · " + esc(v.model) + " · " + esc(v.rubric) + " · " + (v.tokens ?? "—") + " Token" : ""}</small></div>`,
     )
     .join("") || empty("暂无独立评审结果")
 }
 <div class="tools">${button("quality-label", "人工标注", key, "btn")}${button("quality-judge", "模型裁判", key, "btn")}</div>`,
  );
}
async function openJudge(key) {
  const x = rowByKey(key);
  const { material, evidence_id: id } = await api("quality/" + key);
  const initial = f.pair.startsWith("judge") ? f.judge : x.run.provider === "deepseek" ? "qwen" : "deepseek";
  const choices = Object.fromEntries(
    Object.entries(models).map(([p, name]) => [
      p,
      name + (p === x.run.provider ? "（同源，注意自评偏差）" : ""),
    ]),
  );
  const existing = validSlots(key, id);
  show(
    "模型裁判 · " + x.id,
    `<h3>${esc(x.question)}</h3><p>按 business-v1 评审最终行为。不会发送已有分数、分析笔记、标注结论或被评模型名称。</p>
 <details><summary>查看将发送的评测材料</summary>${pre(material)}</details>
 ${form(
   "judge-request",
   hiddenContext(key, id) +
     field("裁判模型", select("provider", choices, initial, "裁判模型")) +
     "<small>最多 1 次请求，相同材料、模型及评分标准命中缓存时为 0 次。</small>" +
     Object.keys(models)
       .filter((p) => existing["judge_" + p])
       .map((p) => tag(models[p] + " 已有记录"))
       .join("") +
     '<label class="check danger"><input type="checkbox" name="confirm" required>同意把上述材料发给所选服务，可能产生费用</label>',
   "提交单题评审",
 )}`,
  );
}
async function submitAssessment(id, v) {
  const { key, ...body } = v;
  if (id === "annotation") {
    await api("quality/" + key + "/labels", body);
    return "已保存人工 " + body.reviewer + " 的标注";
  }
  const result = await api("quality/" + key + "/judge", { ...body, confirm: body.confirm === "on" });
  f.judge = body.provider;
  return (result.cached ? "复用已保存结果" : "已保存裁判结果") + " · " + result.label;
}
function exportQuality() {
  if (page === "trace") {
    const rows = qualityRows();
    download(
      {
        scope: toolStats(rows),
        filters: { cause: f.cause, decision: f.decision },
        records: traceRows(rows).map((x) => ({ ...x, run: x.run.id })),
      },
      page,
    );
  } else {
    const rows = assessmentRows();
    if (f.annotator) {
      download(
        visibleReviews(rows).map((x) => ({
            sample: x.sample,
          id: x.id,
          question: x.question,
          annotation: x.slots[f.annotator],
        })),
        "labels-" + f.annotator,
      );
      return;
    }
    download(
      {
        comparison: pairNames[f.pair],
        judge: f.pair.startsWith("judge") ? f.judge : null,
        scope: concordance(rows.map((x) => x.pair)),
        filter: f.mode,
        records: visibleReviews(rows).map((x) => ({ ...x, run: x.run.id })),
      },
      page,
    );
  }
}

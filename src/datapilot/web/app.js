const $ = (s) => document.querySelector(s);
const root = $("#root"),
  modal = $("#modal");
const esc = (v) =>
  String(v ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
const paths = {
  audit: "M12 2 4 5v6c0 5 4 9 8 11 4-2 8-6 8-11V5L12 2ZM8 12l3 3 5-6",
  experiment: "M8 3h8m-6 0v6L4 19q-1 2 2 2h12q3 0 2-2L14 9V3M8 13h8",
  trace: "M3 4h6v6H3zM15 14h6v6h-6zM9 7h6a3 3 0 0 1 3 3v4M3 17h7m-3-3 3 3-3 3",
  agreement: "M3 6h18M12 3v17m-5 0h10M6 6l-4 9h8L6 6zm12 0-4 9h8l-4-9z",
  home: "M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z",
  jobs: "M9 5H5v16h14V5h-4M9 3h6v4H9zM9 12h6m-6 4h4",
  cases: "m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5",
  errors: "M10 3h4l8 15-1 2H3l-1-2zM12 9v4m0 3v.3",
  prompts: "M9 7 4 12l5 5m6-10 5 5-5 5M14 3l-4 18",
  history: "M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l3 2",
  docs: "M5 2h9l5 5v15H5zM14 2v6h5M9 12h6m-6 4h4",
  refresh: "M20 10A8 8 0 0 0 5 7L3 10m0-6v6h6m-5 4a8 8 0 0 0 15 3l2-3m0 6v-6h-6",
  export: "M12 3v12m5-5-5 5-5-5M4 15v5h16v-5",
  new: "M12 4v16M4 12h16",
  ok: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6",
  time: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2",
  next: "m9 6 6 6-6 6",
  close: "m6 6 12 12M18 6 6 18",
  bars: "M5 20V9m7 11V4m7 16v-7",
};
const icon = (name) =>
  `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[name]}"/></svg>`;
const pages = {
  home: "评测总览",
  jobs: "评测任务",
  cases: "用例管理",
  experiment: "优化实验",
  audit: "裁判验证",
  errors: "失败分析",
  trace: "工具调用",
  agreement: "评审中心",
  prompts: "提示词版本",
  history: "实验历史",
};
const models = { deepseek: "DeepSeek", doubao: "豆包", qwen: "通义千问" };
const sets = { dev: "开发集", test: "留出测试集", custom: "自定义", legacy: "早期题集", challenge: "挑战集" };
const colors = { deepseek: "#396fff", doubao: "#15b8a1", qwen: "#9573ef" };
const palette = ["#396fff", "#9280f6", "#18b8a5", "#ffae49", "#ef7386", "#89aada"];
const statuses = {
  stopping: "停止中",
  running: "运行中",
  complete: "已完成",
  cancelled: "已取消",
  failed: "已中止",
  interrupted: "意外中断",
};
const actions = { query: "查询", clarify: "澄清", unsupported: "不支持" };
const topics = (xs) => [...new Set(xs.map((x) => x.topic))];
const dict = (xs) => Object.fromEntries(xs.map((x) => [x, x]));
const fmt = (n) => n.toLocaleString("zh-CN");
const pass = (x) => x.verdict === "通过";
const pct = (xs) => (xs.length ? (100 * xs.filter(pass).length) / xs.length : 0);
const rate = (xs) => (xs.length ? pct(xs).toFixed(1) + "%" : "—");
function median(xs) {
  const v = xs.map((x) => x.ms).sort((a, b) => a - b),
    n = v.length;
  return n ? fmt(Math.round((v[Math.floor((n - 1) / 2)] + v[Math.floor(n / 2)]) / 2)) : "—";
}
let data,
  page,
  poll,
  toastTimer,
  revision = 0;
const f = {
  auditGroup: "original",
  auditFilter: "",
  auditProvider: "",
  expSuite: "",
  expModel: "",
  transition: "",
  scope: "",
  decision: "",
  cause: "",
  pair: "rules",
  judge: "deepseek",
  mode: "",
  annotator: "",
  suite: "",
  provider: "",
  verdict: "",
  review: "",
  run: "",
  caseSet: "",
  topic: "",
  search: "",
  left: "baseline",
  right: "suite-v0.3",
  base: "",
  candidate: "",
};
const select = (key, obj, current = f[key], label = "筛选") =>
  `<select name="${key}" aria-label="${label}">${Object.entries(obj)
    .map(([k, v]) => `<option value="${esc(k)}" ${k === current ? "selected" : ""}>${esc(v)}</option>`)
    .join("")}</select>`;
const button = (action, text, value = "", cls = "link") =>
  `<button type="button" class="${cls}" data-do="${action}" data-value="${esc(value)}">${text}</button>`;
const title = (tools = "", tip = "") =>
  `<div class="title"><div><h1>${pages[page]}</h1>${tip ? `<small>${tip}</small>` : ""}</div><div class="tools">${tools}</div></div>`;
const empty = (msg) => `<div class="empty">${msg}</div>`;
const tag = (value, type = "") => `<span class="tag ${type}">${esc(value)}</span>`;
const verdict = (x) => tag(x.verdict, pass(x) ? "good" : "bad");
const table = (headers, rows) =>
  rows.length
    ? `<div class="scroll"><table><thead><tr>${headers.map((x) => `<th>${x}</th>`).join("")}</tr></thead><tbody>${rows.map((cells) => `<tr>${cells.map((x) => `<td>${x}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`
    : empty("暂无符合条件的记录");
function toast(msg) {
  clearTimeout(toastTimer);
  const el = $("#toast");
  (modal.open ? modal : document.body).append(el);
  el.textContent = msg;
  el.className = "shown";
  toastTimer = setTimeout(() => (el.className = ""), 3600);
}
async function api(path, body, method = body ? "POST" : "GET") {
  const res = await fetch("/api/" + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const value = await res.json();
  if (!res.ok)
    throw Error(typeof value.detail === "string" ? value.detail : value.detail?.[0]?.msg || "请求失败");
  return value;
}
async function sync() {
  const seq = ++revision;
  clearTimeout(poll);
  try {
    const [next, audit] = await Promise.all([api("workspace"), api("audit").catch(() => ({ error: true }))]);
    next.audit = audit;
    if (seq !== revision) return;
    data = next;
    render();
    if (data.runs.some((r) => ["running", "stopping"].includes(r.status))) poll = setTimeout(sync, 1800);
  } catch (e) {
    toast(e.message);
    if (!data) root.innerHTML = empty("读取工作区失败，请刷新重试");
  }
}
const getRun = (id) => data.runs.find((r) => r.id === id);
const complete = () => data.runs.filter((r) => r.status === "complete");
const date = (r) => r.id.replace(/^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)Z.*/, "$1-$2-$3 $4:$5:$6 UTC");
const runName = (r) => r.name || models[r.provider] + " · " + sets[r.suite] + " · " + r.prompt;
const runOptions = (runs) =>
  Object.fromEntries(runs.map((r) => [r.id, runName(r) + " / " + date(r).slice(5, 19)]));
function batches() {
  const seen = new Map();
  return data.runs.filter((r) => {
    if (!r.matched || (f.suite && r.suite !== f.suite) || (f.provider && r.provider !== f.provider))
      return false;
    // Do not aggregate scores across different model versions from one provider.
    const version = JSON.stringify([r.model, [...new Set(r.rows.map((x) => x.served))].sort()]);
    if (!seen.has(r.provider)) seen.set(r.provider, { version, sets: new Set() });
    const selected = seen.get(r.provider);
    if (selected.version !== version || selected.sets.has(r.suite)) return false;
    selected.sets.add(r.suite);
    return true;
  });
}
const flatten = (rs) => rs.flatMap((run) => run.rows.map((x) => ({ ...x, run })));
const filters = () =>
  select("suite", { "": "全部题集", dev: sets.dev, test: sets.test }, f.suite, "选择题集") +
  select("provider", { "": "全部模型", ...models }, f.provider, "选择模型");
const dot = (color) => `<span class="dot" style="background:${color}"></span>`;
function kpi(label, num, note, symbol, i, values, unit = "") {
  const max = Math.max(...values, 1);
  return `<div class="card kpi c${i}"><div class="line"><span class="chip">${icon(symbol)}</span>${label}</div><strong>${num}<em>${unit}</em></strong><small>${note}</small>
 <div class="minis" title="按下方六类题目顺序统计各类${label}">${values.map((v) => `<i style="height:${Math.max(4, (100 * v) / max)}%"></i>`).join("")}</div></div>`;
}
function bars(groups, ps) {
  return `<section class="card chart"><div class="section"><h2>各类用例正确率</h2><div class="legend">${ps.map((p) => dot(colors[p]) + models[p]).join("")}</div></div>
 <div class="plot">${[100, 75, 50, 25, 0].map((n) => `<div class="grid" style="bottom:${n}%"><span>${n}%</span></div>`).join("")}
 ${groups
   .map(
     ([topic, xs]) =>
       `<div class="group">${ps
         .map((p) => {
           const subset = xs.filter((x) => x.run.provider === p);
           return `<div class="bar" style="height:${pct(subset)}%;background:${colors[p]}" title="${esc(topic)} · ${models[p]} ${rate(subset)}（${subset.filter(pass).length}/${subset.length}）"></div>`;
         })
         .join("")}<span>${esc(topic)}</span></div>`,
   )
   .join("")}</div></section>`;
}
function donut(bad) {
  const types = [...new Set(bad.map((x) => x.verdict))]
    .map((v) => [v, bad.filter((x) => x.verdict === v).length])
    .sort((a, b) => b[1] - a[1]);
  let angle = 0;
  const stops = types.map(
    ([, n], i) =>
      `${palette[i % 6]} ${angle}deg ${(angle += (360 * n) / bad.length) - 1.6}deg,white 0 ${angle}deg`,
  );
  return `<section class="card chart"><div class="section"><h2>失败原因分布</h2>${button("fail", "查看全部" + icon("next"))}</div>
 <div class="breakdown"><div class="ring" style="background:${bad.length ? "conic-gradient(" + stops.join(",") + ")" : "#edf1f6"}"><div><strong>${bad.length}</strong><small>失败记录</small></div></div>
 <div class="reasons">${types.map(([v, n], i) => button("fail", dot(palette[i % 6]) + esc(v) + "<b>" + n + "</b>", v, "reason")).join("") || "全部通过"}</div></div></section>`;
}
function cost(rs) {
  if (rs.some((r) => !r.usage?.cost)) return "—";
  const amounts = [0, 1].map((i) => rs.reduce((n, r) => n + Number(r.usage.cost[i]), 0).toFixed(3));
  return "¥" + [...new Set(amounts)].join("–");
}
function home() {
  const rs = batches(),
    xs = flatten(rs),
    bad = xs.filter((x) => !pass(x));
  const heading = title(filters());
  if (!xs.length) return heading + empty("当前筛选下暂无完整的标准评测，请先运行 suite-v0.3 题集。");
  const ps = Object.keys(models).filter((p) => rs.some((r) => r.provider === p));
  const groups = topics(data.cases.filter((c) => c.suite !== "custom"))
    .map((t) => [t, xs.filter((x) => x.topic === t)])
    .filter(([, v]) => v.length);
  const series = (fn) => groups.map(([, v]) => fn(v));
  const rows = ps.map((p) => {
    const ys = xs.filter((x) => x.run.provider === p),
      runs = rs.filter((r) => r.provider === p);
    return [
      `<div class="line"><span class="logo" style="background:${colors[p]}">${models[p] === "豆包" ? "豆" : p === "qwen" ? "Q" : "D"}</span><div><b>${models[p]}</b><small>${esc([...new Set(runs.map((r) => r.model))].join(" / "))}</small></div></div>`,
      ...["dev", "test"].map((s) => {
        const v = ys.filter((y) => y.run.suite === s);
        return v.length ? v.filter(pass).length + " / " + v.length : "—";
      }),
      `<div class="line"><b>${rate(ys)}</b><div class="meter"><div style="width:${pct(ys)}%;background:${colors[p]}"></div></div></div>`,
      median(ys) + " ms",
      runs.every((r) => r.usage) ? fmt(runs.reduce((n, r) => n + r.usage.total, 0)) : "—",
      cost(runs),
      button("model", "查看失败", p),
    ];
  });
  return (
    heading +
    `<div class="metrics">
 ${kpi(
   "评测记录",
   fmt(xs.length),
   ps.length + " 个模型 · " + new Set(xs.map((x) => x.id)).size + " 道用例",
   "cases",
   0,
   series((v) => v.length),
 )}
 ${kpi("业务正确率", pct(xs).toFixed(1), "通过 " + xs.filter(pass).length + " 条", "ok", 1, series(pct), "%")}
 ${kpi(
   "失败记录",
   bad.length,
   "涉及 " + new Set(bad.map((x) => x.id)).size + " 道用例",
   "errors",
   2,
   series((v) => v.filter((x) => !pass(x)).length),
 )}
 ${kpi(
   "中位耗时",
   median(xs),
   "单题端到端耗时",
   "time",
   3,
   series((v) => Number(median(v).replaceAll(",", ""))),
   "ms",
 )}
 </div><div class="charts">${bars(groups, ps)}${donut(bad)}</div>
 <section class="card"><div class="section"><h2>模型表现对比</h2><small>最新完整批次 · suite-v0.3</small></div>${table(["模型", "开发集", "留出测试集", "业务正确率", "中位耗时", "总 Token", "预估费用", "操作"], rows)}</section>
 <small class="foot">仅统计标准题集的完整在线实验。悬停柱形查看通过数，费用根据归档用量估算。</small>`
  );
}

const reviewKey = (x) => x.run.id + "/" + x.id;
const getReview = (x) => data.reviews[reviewKey(x)] || { state: "待分析", note: "" };
const reviews = dict(["待分析", "已定位", "已解决"]);
const question = (x, r = x.run) =>
  button("detail", esc(x.id) + " · " + esc(x.question), r.id + "/" + x.id, "link question");
const search = () =>
  `<form id="search" class="tools"><input name="term" aria-label="搜索用例" placeholder="搜索编号或问题" value="${esc(f.search)}"><button class="btn">搜索</button></form>`;
function failures() {
  const runs = f.run ? [getRun(f.run)] : batches();
  const failed = flatten(runs).filter((x) => !pass(x));
  const xs = failed.filter(
    (x) => (!f.verdict || x.verdict === f.verdict) && (!f.review || getReview(x).state === f.review),
  );
  return (
    title(button("reset", "重置筛选", "", "btn"), "点击问题查看执行过程，记录原因和处理进度。") +
    `<section class="card"><div class="section tools">${select("run", { "": "总览标准批次", ...runOptions(data.runs) }, f.run, "实验范围")}${f.run ? "" : filters()}
 ${select("verdict", { "": "所有原因", ...dict(failed.map((x) => x.verdict)) }, f.verdict, "失败原因")}${select("review", { "": "所有状态", ...reviews }, f.review, "处理状态")}<small>${xs.length} 条</small></div>
 ${table(
   ["用例", "模型", "题集", "类型", "失败原因", "处理状态"],
   xs.map((x) => [
     question(x),
     models[x.run.provider],
     sets[x.run.suite],
     esc(x.topic),
     verdict(x),
     tag(getReview(x).state, getReview(x).state === "已解决" ? "good" : ""),
   ]),
 )}</section>`
  );
}
function visibleCases() {
  return data.cases.filter(
    (c) =>
      (!f.caseSet || c.suite === f.caseSet) &&
      (!f.topic || c.topic === f.topic) &&
      (c.key + c.question).toLowerCase().includes(f.search.toLowerCase()),
  );
}
function cases() {
  const xs = visibleCases();
  return (
    title(button("edit", icon("new") + "添加用例", "", "btn"), "内置用例只读，自定义用例独立保存。") +
    `<section class="card"><div class="section tools">${search()}${select("caseSet", { "": "全部题集", dev: sets.dev, test: sets.test, custom: "自定义" }, f.caseSet, "用例题集")}
 ${select("topic", { "": "全部类型", ...dict(topics(data.cases)) }, f.topic, "用例类型")}${button("clear", "重置")}<small>${xs.length} 道</small></div>${table(
   ["编号", "问题", "题集", "类型", "预期行为", "操作"],
   xs.map((c) => [
     esc(c.key),
     button("case", esc(c.question), c.key, "link question"),
     sets[c.suite],
     esc(c.topic),
     tag(actions[c.status]),
     c.suite === "custom"
       ? button("edit", "编辑", c.key) + button("remove", "删除", c.key, "link danger")
       : button("case", "详情", c.key),
   ]),
 )}</section>`
  );
}
function jobs() {
  return (
    title("", "包含命令行归档与本地任务。回放复用原回答，只重新执行和判分。") +
    `<section class="card">${table(
      ["任务名称 / 时间", "方式", "提示词", "进度", "正确率", "状态", "操作"],
      data.runs.map((r) => [
        `<b>${esc(runName(r))}</b><small>${date(r)}</small>`,
        r.kind === "online" ? "在线" : "离线回放",
        esc(r.prompt),
        r.rows.length + " / " + r.planned,
        rate(r.rows),
        tag(statuses[r.status], r.status === "complete" ? "good" : r.status === "running" ? "" : "bad") +
          (r.error ? `<small>${esc(r.error)}</small>` : ""),
        button("run", "详情", r.id) +
          (r.status === "running"
            ? button("cancel", "停止", r.id, "link danger")
            : r.status === "complete"
              ? button("replay", "回放", r.id)
              : ""),
      ]),
    )}</section>`
  );
}
function prompts() {
  const names = dict(Object.keys(data.prompts));
  const panel = (key, other, label) => {
    const v = data.prompts[f[key]],
      lines = v.split("\n"),
      right = data.prompts[f[other]].split("\n");
    const runs = complete().filter((r) => r.prompt === f[key] && r.kind === "online");
    return `<section class="card"><div class="section"><b>${label}</b>${select(key, names, f[key], label)}</div><div class="pad">
 <small>${v.length} 字符 · ${runs.length} 个在线实验</small><pre class="diff">${lines.map((line, i) => (right[i] === line ? esc(line) : `<mark>${esc(line)}</mark>`)).join("\n")}</pre>
 ${runs.map((r) => button("run", esc(runName(r)) + " · " + rate(r.rows), r.id, "link block")).join("")}
 </div></section>`;
  };
  return (
    title(
      button("version", icon("new") + "创建新版本", "", "btn"),
      "按行标记差异。保存新版本后，可在新建在线评测时选用。",
    ) + `<div class="split">${panel("left", "right", "基准版本")}${panel("right", "left", "候选版本")}</div>`
  );
}
function history() {
  const runs = complete();
  if (runs.length < 2) return title() + empty("至少需要两个已完成的实验");
  const candidate = runs.find((r) => r.id === f.candidate) || runs[0];
  const base =
    runs.find((r) => r.id === f.base) ||
    runs.find((r) => r.id === data.experiment.pairs.find((p) => p.candidate === candidate.id)?.base) ||
    runs.find((r) => r.id === candidate.source) ||
    runs.find((r) => r !== candidate && r.suite === candidate.suite) ||
    runs[1];
  f.base = base.id;
  f.candidate = candidate.id;
  const pairs = candidate.rows
    .map((x) => [base.rows.find((b) => b.id === x.id && b.signature === x.signature), x])
    .filter(([b]) => b);
  const improved = pairs.filter(([b, x]) => !pass(b) && pass(x)).length,
    regressed = pairs.filter(([b, x]) => pass(b) && !pass(x)).length;
  const opts = runOptions(runs);
  return (
    title(button("swap", "交换实验", "", "btn"), "只比较编号、问题、上下文与预期一致的用例。") +
    `<section class="card"><div class="section tools">基准 ${select("base", opts, f.base, "基准实验")} 候选 ${select("candidate", opts, f.candidate, "候选实验")}</div>
 <div class="pad tools"><b>共同用例 ${pairs.length} 道</b>${tag("修复 " + improved, "good")}${tag("回退 " + regressed, "bad")}${tag("正确率 " + rate(pairs.map((p) => p[0])) + " → " + rate(pairs.map((p) => p[1])))}<small>未配对 · 基准 ${base.rows.length - pairs.length} / 候选 ${candidate.rows.length - pairs.length}</small></div>
 ${table(
   ["用例", "基准结果", "候选结果", "变化", "查看回答"],
   pairs
     .sort(([a, b], [c, d]) => Number(pass(c) !== pass(d)) - Number(pass(a) !== pass(b)))
     .map(([b, x]) => [
       question(x, candidate),
       verdict(b),
       verdict(x),
       pass(b) === pass(x) ? "持平" : pass(x) ? tag("修复", "good") : tag("回退", "bad"),
       button("detail", "基准", base.id + "/" + b.id) + button("detail", "候选", candidate.id + "/" + x.id),
     ]),
 )}</section>`
  );
}
function render() {
  page = Object.hasOwn(pages, location.hash.slice(1)) ? location.hash.slice(1) : "home";
  $("#here").textContent = pages[page];
  $("#nav").innerHTML = Object.entries(pages)
    .map(
      ([k, v], i) =>
        (i === 0 ? "<small>评测管理</small>" : i === 3 ? "<small>分析与优化</small>" : "") +
        `<a class="${page === k ? "active" : ""}" href="#${k}">${icon(k)}${v}</a>`,
    )
    .join("");
  if (data)
    root.innerHTML = {
      home,
      jobs,
      cases,
      experiment: experimentPage,
      audit: auditPage,
      errors: failures,
      trace: toolPage,
      agreement: reviewPage,
      prompts,
      history,
    }[page]();
}
function go(key) {
  modal.close();
  document.body.classList.remove("open");
  location.hash = key;
  render();
  window.scrollTo(0, 0);
}
function show(heading, html, wide = false) {
  document.body.append($("#toast"));
  modal.className = wide ? "wide" : "";
  modal.innerHTML = `<div class="section"><h2>${esc(heading)}</h2><button aria-label="关闭" data-do="close">${icon("close")}</button></div><div class="pad">${html}</div>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}
const pre = (v) => `<pre>${esc(typeof v === "string" ? v : JSON.stringify(v, null, 2))}</pre>`;
const field = (label, control) => `<label>${label}${control}</label>`;
const input = (name, v = "", opts = "required") => `<input name="${name}" value="${esc(v)}" ${opts}>`;
const submit = (text) => `<div class="end"><button class="btn primary" type="submit">${text}</button></div>`;
const form = (id, body, text) => `<form id="${id}">${body}${submit(text)}</form>`;
function runDetail(r) {
  show(
    runName(r),
    `<small>${esc(r.model)} · ${sets[r.suite]} · ${esc(r.prompt)} · 退款检查${r.guard_enabled ? "开启" : "关闭"} · ${date(r)}</small>
 <div class="tools summary">${tag(statuses[r.status])}${tag("正确率 " + rate(r.rows), "good")}${button("badRun", "分析失败", r.id)}${r.status === "complete" ? button("replay", "离线回放", r.id) : ""}${r.source ? button("compare", "与来源对比", r.id) : ""}${button("download", "导出详情", r.id)}</div>
 ${table(
   ["用例", "结论", r.kind === "online" ? "端到端耗时" : "回放耗时"],
   r.rows.map((x) => [question(x, r), verdict(x), x.ms + " ms"]),
 )}`,
    true,
  );
}
async function detail(value) {
  const [key, id] = value.split("/"),
    r = getRun(key);
  const item = (await api("runs/" + key)).cases.find((x) => x.id === id);
  const rev = getReview({ ...item, run: r });
  const result = item.result;
  show(
    "用例详情 · " + id,
    `<div class="line">${verdict(item)}<small>${esc(runName(r))} · ${item.total_ms} ms</small></div>
   <h3>${esc(item.question)}</h3>${item.history?.length ? pre(item.history) : ""}
   ${tracePanel(item, r, value)}
 <div class="split"><div><b>参考答案</b>${pre({ 行为: actions[item.expected_action], 指标或原因: item.expected_metric_or_reason, 月份: item.expected_month, 分组: item.expected_group, 结果: item.expected_rows })}</div>
 <div><b>实际执行</b>${pre(result ? { 计划: result.plan, 结果: result.data, 说明: result.message } : item.validation_errors || item.verdict)}</div></div>
 <b>模型原始回答</b>${pre(item.model_response || "未返回内容")}
 ${item.guard ? tag(item.guard) + " " + tag("检查前 · " + (item.raw_score?.verdict || "未知")) : ""}${result?.sql ? "<h3>实际 SQL</h3>" + pre(result.sql) + pre(result.params) : ""}
 ${item.reference_sql ? "<h3>参考 SQL</h3>" + pre(item.reference_sql) : ""}
 <small>严格判定 · ${esc(item.strict_verdict || item.verdict)}</small>
 ${pass(item) ? "" : form("review", input("key", value, 'type="hidden"') + field("处理状态", select("state", reviews, rev.state, "处理状态")) + field("分析记录", `<textarea name="note" maxlength="2000" placeholder="记录根因、修复方案、复测结果">${esc(rev.note)}</textarea>`), "保存分析")}`,
    true,
  );
}

function editCase(c = {}) {
  show(
    c.key ? "编辑用例" : "添加用例",
    form(
      "editor",
      input("key", c.key, 'type="hidden"') +
        field("问题", input("question", c.question, 'maxlength="500" required')) +
        `<div class="split">${field("类型", input("topic", c.topic || "自定义", 'maxlength="32" required'))}${field("预期行为", select("action", actions, c.status, "预期行为"))}</div><div id="plan"></div>
 <small>按本地执行器生成预期值，请人工核对。时间基准为 ${esc(data.as_of)}。</small>`,
      "保存用例",
    ),
  );
  planFields(c);
}
function planFields(c = {}) {
  const act = $("[name=action]").value;
  $("#plan").innerHTML =
    act === "query"
      ? `<div class="split">
 ${field("指标", select("metric", { sales: "销售额", count: "订单数", net: "净额", refund: "退款额", average: "客单价" }, c.metric, "指标"))}
 ${field("月份", input("month", c.month || "2026-09", 'type="month" required'))}
 ${field("分组", select("group", { all: "合计", category: "品类", day: "日期", region: "地区" }, c.group, "分组"))}
 ${field("地区（选填）", input("region", c.region, 'maxlength="20"'))}
 ${field("订单号（选填）", input("order_id", c.order_id, 'type="number" min="1"'))}
 ${field("排名（选填）", input("top", c.top, 'type="number" min="1" max="100"'))}
 </div><small>净额与退款仅支持汇总。排名仅支持按地区或品类分组的销售额。</small>`
      : field(
          "原因",
          select(
            "reason",
            act === "clarify"
              ? { month: "月份不明", refund_period: "退款周期不明" }
              : { scope: "超出范围", profit: "缺少成本", store: "缺少门店" },
            c.metric,
            "原因",
          ),
        );
}
function newJob(source) {
  const replay = complete().length > 0;
  show(
    "新建评测",
    form(
      "job",
      field(
        "任务名称",
        input(
          "name",
          source ? "回放 · " + runName(getRun(source)).slice(0, 70) : "",
          'maxlength="80" placeholder="例如：退款口径回归验证" required',
        ),
      ) +
        field(
          "评测方式",
          select(
            "kind",
            replay
              ? { replay: "离线回放 · 无需 API", online: "在线调用 · 按使用量计费" }
              : { online: "在线调用 · 按使用量计费" },
            replay ? "replay" : "online",
            "评测方式",
          ),
        ) +
        `<div id="config"></div><label class="check"><input name="guard" type="checkbox" checked>启用退款时间检查</label><div id="pick"></div>`,
      "开始评测",
    ),
  );
  jobConfig(source);
}
function jobConfig(source) {
  $("#config").innerHTML =
    $("[name=kind]").value === "online"
      ? field("模型", select("provider", models, "qwen", "模型")) +
        field("提示词", select("version", dict(Object.keys(data.prompts)), "suite-v0.3", "提示词")) +
        field("题集", select("suite", { dev: sets.dev, test: sets.test, custom: "自定义" }, "dev", "题集"))
      : field("来源实验", select("source", runOptions(complete()), source, "来源实验")) +
        "<small>复用已保存的回答，格式错误原样保留。更换提示词需在线调用。</small>";
  picker();
}
function picker() {
  const source = getRun($("#job [name=source]")?.value);
  const xs = source ? source.rows : data.cases.filter((c) => c.suite === $("#job [name=suite]").value);
  $("#pick").innerHTML =
    `<div class="tools"><b>选择用例</b>${button("all", "全选")}${button("none", "清空")}${source ? button("failed", "仅失败") : ""}</div>
 <div class="picker">${xs.map((x) => `<label class="check"><input type="checkbox" name="ids" value="${esc(x.id || x.key)}" data-bad="${!pass(x)}" checked>${esc(x.id || x.key)} · ${esc(x.question)}</label>`).join("") || empty("请先添加自定义用例")}</div>
 <b id="count"></b>${source ? "" : '<label class="check danger"><input required type="checkbox" name="consent">确认向所选服务发送问题、上下文和提示词，可能产生费用</label>'}`;
  count();
}
function count() {
  const n = modal.querySelectorAll("[name=ids]:checked").length;
  const online = $("#job [name=kind]").value === "online";
  $("#count").textContent = `已选 ${n} 道 · 预计 ${online ? n : 0} 次 API 请求`;
  $("#job [type=submit]").disabled = n === 0;
}
function download(value, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
  a.download = "datapilot-" + name + ".json";
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function exportPage() {
  if (page === "audit") return exportAudit();
  if (page === "experiment") return exportExperiment();
  if (page === "trace" || page === "agreement") return exportQuality();
  let content = { runs: data.runs };
  if (page === "home")
    content = { runs: batches(), suite: f.suite, provider: f.provider, accuracy: rate(flatten(batches())) };
  if (page === "cases") content = visibleCases();
  if (page === "errors")
    content = flatten(f.run ? [getRun(f.run)] : batches())
      .filter(
        (x) =>
          !pass(x) &&
          (!f.verdict || x.verdict === f.verdict) &&
          (!f.review || getReview(x).state === f.review),
      )
      .map((x) => ({ ...x, run: x.run.id, review: getReview(x) }));
  if (page === "prompts") content = { [f.left]: data.prompts[f.left], [f.right]: data.prompts[f.right] };
  if (page === "history") content = { base: getRun(f.base), candidate: getRun(f.candidate) };
  download(content, page);
}
async function click(a, v) {
  const c = data?.cases.find((c) => c.key === v);
  switch (a) {
    case "audit-open":
      return auditReview(v);
    case "audit-tab":
      f.auditGroup = v;
      f.auditFilter = f.auditProvider = "";
      render();
      break;
    case "audit-reset":
      f.auditFilter = f.auditProvider = "";
      render();
      break;
    case "exp-prompts":
      f.left = "suite-v0.3";
      f.right = data.experiment.version;
      go("prompts");
      break;
    case "exp-history":
      f.candidate = v;
      f.base = data.experiment.pairs.find((p) => p.candidate === v).base;
      go("history");
      break;
    case "exp-reset":
      f.expModel = f.expSuite = f.transition = "";
      render();
      break;
    case "exp-transition":
      f.transition = v;
      render();
      $("#exp-list").scrollIntoView({ block: "start" });
      break;
    case "exp-diff":
      await expDiff(v);
      break;
    case "quality-filter":
      f.decision = v;
      f.cause = "";
      render();
      break;
    case "quality-center":
      go("agreement");
      break;
    case "quality-cause":
      f.cause = v;
      f.decision = "";
      render();
      break;
    case "quality-label":
      return openLabel(v);
    case "quality-judge":
      return openJudge(v);
    case "quality-notes":
      return notes(v);
    case "quality-clear":
      Object.assign(f, {
        scope: "",
        suite: "",
        provider: "",
        decision: "",
        cause: "",
        mode: "",
        annotator: "",
      });
      render();
      break;
    case "menu":
      document.body.classList.toggle("open");
      break;
    case "close":
      modal.close();
      break;
    case "refresh":
      await sync();
      break;
    case "export":
      exportPage();
      break;
    case "download":
      download({ summary: getRun(v), ...(await api("runs/" + v)) }, v);
      break;
    case "new":
      newJob();
      break;
    case "replay":
      newJob(v);
      break;
    case "detail":
      await detail(v);
      break;
    case "run":
      runDetail(getRun(v));
      break;
    case "cancel":
      await api("jobs/" + v + "/cancel", {});
      await sync();
      toast("当前用例结束后停止");
      break;
    case "fail":
    case "model":
    case "badRun":
    case "reset":
      if (a === "reset") f.suite = f.provider = "";
      if (a === "model") f.provider = v;
      f.run = a === "badRun" ? v : "";
      f.review = "";
      f.verdict = a === "fail" ? v : "";
      go("errors");
      break;
    case "clear":
      f.search = f.topic = f.caseSet = "";
      render();
      break;
    case "case":
      show(
        "用例 · " + v,
        `<h3>${esc(c.question)}</h3>${tag(sets[c.suite])} ${tag(c.topic)} ${tag(actions[c.status])}
 ${c.history.length ? pre(c.history) : ""}<h3>参考计划与结果</h3>${pre({ 指标或原因: c.metric, ...(c.status === "query" ? { 月份: c.month, 分组: c.group, 地区: c.region, 订单号: c.order_id, 排名: c.top } : {}), 预期: c.expected })}
 ${c.reference ? "<b>参考 SQL</b>" + pre(c.reference) : ""}${c.suite === "custom" ? button("edit", "编辑", v) : ""}`,
      );
      break;
    case "edit":
      editCase(c);
      break;
    case "remove":
      show(
        "删除自定义用例",
        `<p>确定删除「${esc(c.question)}」？已完成的实验仍保留快照。</p>${button("delete", "确认删除", v, "btn danger")}`,
      );
      break;
    case "delete":
      await api("cases/" + v, null, "DELETE");
      modal.close();
      f.topic = "";
      await sync();
      break;
    case "version":
      show(
        "创建提示词版本",
        form(
          "version",
          field("新版本名称", input("name", "", 'maxlength="48" required placeholder="如 refund-v4"')) +
            field(
              "提示词内容",
              `<textarea rows="14" name="text" maxlength="16000" required>${esc(data.prompts[f.right])}</textarea>`,
            ),
          "保存新版本",
        ),
      );
      break;
    case "swap":
      [f.base, f.candidate] = [f.candidate, f.base];
      render();
      break;
    case "compare":
      f.base = getRun(v).source;
      f.candidate = v;
      go("history");
      break;
    case "all":
    case "none":
    case "failed":
      modal
        .querySelectorAll("[name=ids]")
        .forEach((x) => (x.checked = a === "all" || (a === "failed" && x.dataset.bad === "true")));
      count();
      break;
  }
}
document.addEventListener("click", (e) => {
  if (e.target.closest("nav a")) document.body.classList.remove("open");
  const b = e.target.closest("[data-do]");
  if (!b) return;
  e.preventDefault();
  click(b.dataset.do, b.dataset.value).catch((err) => toast(err.message));
});
root.addEventListener("change", (e) => {
  if (e.target.tagName !== "SELECT") return;
  const k = e.target.name;
  f[k] = e.target.value;
  if (["suite", "provider", "scope"].includes(k)) f.cause = f.decision = "";
  if (["pair", "annotator", "judge"].includes(k)) f.mode = "";
  if (["run", "suite", "provider"].includes(k)) f.verdict = "";
  render();
});
modal.addEventListener("change", (e) => {
  const k = e.target.name;
  if (k === "action") planFields();
  if (k === "kind") jobConfig();
  if (["source", "suite"].includes(k)) picker();
  if (k === "ids") count();
});
document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target,
    values = new FormData(form),
    v = Object.fromEntries(values);
  if (form.id === "search") {
    f.search = v.term.trim();
    render();
    return;
  }
  const submit = form.querySelector("[type=submit]");
  submit.disabled = true;
  let msg = "保存成功";
  try {
    if (form.id === "arbitrate") {
      const { sample, ...body } = v;
      await api("audit/resolve/" + sample, body);
      msg = "已保存人工裁决";
    } else if (form.id === "annotation" || form.id === "judge-request") {
      msg = await submitAssessment(form.id, v);
    } else if (form.id === "editor") {
      const { key, question, topic, ...plan } = v;
      for (const k of ["top", "order_id", "region"]) {
        if (!plan[k]) delete plan[k];
        else if (k !== "region") plan[k] = Number(plan[k]);
      }
      await api("cases", { key: key || null, question, topic, plan });
      f.caseSet = "custom";
      f.search = f.topic = "";
    } else if (form.id === "review") await api("reviews/" + v.key, { state: v.state, note: v.note });
    else if (form.id === "version") {
      await api("prompts", v);
      f.left = f.right;
      f.right = v.name;
    } else if (form.id === "job") {
      const ids = values.getAll("ids");
      if (!ids.length) throw Error("请至少选择一道题");
      delete v.consent;
      await api("jobs", { ...v, ids, guard: !!v.guard });
      f.base = f.candidate = "";
      msg = "评测任务已创建";
      go("jobs");
    }
    modal.close();
    await sync();
    toast(msg);
  } catch (err) {
    toast(err.message);
  } finally {
    submit.disabled = false;
  }
});
modal.addEventListener("close", () => document.body.append($("#toast")));
for (const id of ["docs", "refresh", "export", "new"]) $("#" + id).insertAdjacentHTML("afterbegin", icon(id));
window.addEventListener("hashchange", () => {
  modal.close();
  render();
  window.scrollTo(0, 0);
});
render();
sync();

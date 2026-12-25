const $ = (q) => document.querySelector(q);
const e = (s) =>
  String(s ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const seat = new URLSearchParams(location.search).get("seat") === "B" ? "B" : "A";
const form = $("#decision");
const labels = {
  sales: "实付金额",
  count: "支付订单数",
  refund: "退款金额",
  net: "收支净额",
  average: "客单价",
};
const groups = { all: "合计", day: "按天", region: "按地区", category: "按品类" };
const reasons = {
  month: "需补充查询月份",
  refund_period: "需确认退款时间口径",
  store: "不支持门店维度",
  scope: "超出支持范围",
  profit: "缺少成本数据，无法计算利润",
};
let rows = [],
  index = 0,
  dirty = false,
  saving = false;
function describe(plan, rows, actual) {
  if (!plan) return "<p>没有可执行的计划，也没有返回结果。</p>";
  if (plan.action !== "query")
    return `<h3>${plan.action === "clarify" ? "向用户澄清" : "不支持该请求"}</h3><p>${e(reasons[plan.reason] || plan.reason)}</p>${actual ? "<small>未执行查询</small>" : ""}`;
  const filters = [
    plan.month,
    groups[plan.group || "all"],
    plan.region,
    plan.order_id && "订单 " + plan.order_id,
    plan.top && "前 " + plan.top + " 名",
  ].filter(Boolean);
  const unit = plan.metric === "count" ? "笔" : "元";
  return `<h3>查询 · ${e(labels[plan.metric])}</h3><p>${e(filters.join(" · "))}</p>${
    rows?.length
      ? "<table><thead><tr><th>分组</th><th>结果</th></tr></thead><tbody>" +
        rows
          .map(
            ([group, value]) =>
              `<tr><td>${e(group)}</td><td>${value == null ? "无数据" : e(value) + " " + unit}</td></tr>`,
          )
          .join("") +
        "</tbody></table>"
      : "<small>没有匹配的记录</small>"
  }`;
}
function render(msg = "") {
  const row = rows[index],
    m = row.material,
    final = m.final;
  $("#progress").textContent = rows.filter((r) => r.mine).length + " / " + rows.length + " 已标注";
  $("#seat").textContent = "席位 " + seat;
  $("#sample").innerHTML = rows
    .map(
      (r, i) =>
        `<option value="${i}" ${i === index ? "selected" : ""}>${i + 1} · ${e(r.sample)}${r.mine ? " · 已标注" : ""}</option>`,
    )
    .join("");
  $("#last").disabled = index === 0;
  $("#next").disabled = index === rows.length - 1;
  $("#material").innerHTML = `<small>模拟业务 · 参考日期 ${e(m.as_of)}</small>
 ${m.history.map(([q, a]) => `<p>先前提问　${e(q)}<br>先前答复　${e(a)}</p>`).join("")}
 <h1>${e(m.question)}</h1>
 <div class="split answers"><section><b>参考答案</b>${describe(m.reference, m.expected_rows, false)}</section>
 <section><b>系统最终回答</b>${describe(
   final.plan,
   final.data?.map((r) => [r.group, r.value]),
   true,
 )}</section></div>
 <details><summary>怎么读这些数字？</summary>
 <p>实付金额按支付日期累加，按品类统计时使用分摊金额。订单数按订单号去重。客单价等于实付金额除以支付订单数，保留两位小数。退款按实际发生月计算，收支净额为当月实付减当月发生的退款。</p>
 <p>例如某日只有一笔 25 元的支付，按日看实付额应显示 25.00 元，按日看订单数应显示 1 笔。无支付的日期不单列。未要求排名时可忽略行序。只筛选单个地区且返回相同的单个非空数值时，合计与地区名标签可以等价。</p>
 <p>评估系统最终输出。若原始计划被修正，请以修正后的结果为准。SQL 可能只返回中间值，应用程序还会换算金额、计算客单价。</p></details>
 <details><summary>查看原始计划与最终执行材料</summary><pre>${e(JSON.stringify(m, null, 2))}</pre></details>`;
  form.hidden = false;
  form.reset();
  form.elements.label.value = row.mine?.label || "";
  form.elements.reason.value = row.mine?.reason || "";
  $("#notice").textContent =
    msg || (row.mine ? "当前为已保存标注。修改后需再次保存。" : "只显示本席位的标注。");
  dirty = false;
}
async function request(path, body) {
  const res = await fetch(
    "/api/audit/blind/" + seat + path,
    body
      ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
      : {},
  );
  const data = await res.json();
  if (!res.ok) throw Error(typeof data.detail === "string" ? data.detail : "请检查标注内容和理由");
  return data;
}
function pending() {
  for (let i = 1; i <= rows.length; i++)
    if (!rows[(index + i) % rows.length].mine) return (index + i) % rows.length;
  return index;
}
function move(i) {
  if (saving || !rows.length || (dirty && !confirm("尚未保存当前判断，确认切换样本吗？"))) {
    $("#sample").value = index;
    return;
  }
  index = i;
  render();
  window.scrollTo(0, 0);
}
$("#last").onclick = () => move(index - 1);
$("#next").onclick = () => move(index + 1);
$("#todo").onclick = () => move(pending());
$("#sample").onchange = (event) => move(Number(event.target.value));
form.oninput = () => (dirty = true);
form.onsubmit = async (event) => {
  event.preventDefault();
  if (saving) return;
  const row = rows[index],
    body = Object.fromEntries(new FormData(form));
  if (!body.reason.trim()) {
    $("#notice").textContent = "请填写判断依据";
    return;
  }
  saving = true;
  for (const control of form.elements) control.disabled = true;
  try {
    await request("/" + row.sample, { ...body, evidence_id: row.evidence_id, revision: row.revision });
    rows = (await request("")).rows;
    index = pending();
    render(rows.every((r) => r.mine) ? "本席位标注完成。" : "已保存上一条，已定位到下一条待标注记录。");
    window.scrollTo(0, 0);
  } catch (err) {
    $("#notice").textContent = err.message;
  } finally {
    saving = false;
    for (const control of form.elements) control.disabled = false;
  }
};
request("")
  .then((d) => {
    rows = d.rows;
    render();
  })
  .catch((err) => ($("#material").textContent = err.message));

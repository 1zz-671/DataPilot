"""Run a reproducible plan + execution evaluation on the local synthetic snapshot."""
import argparse
import json
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

import httpx
from pydantic import ValidationError

from datapilot.benchmark import SUITES, fingerprint
from datapilot.cases import AS_OF, CASES, CHALLENGE, Case
from datapilot.config import MODELS, get_settings, provider_settings
from datapilot.engine import demo_db, execute
from datapilot.planner import DEFINITIONS, MESSAGES, Plan, check_refund_period, rule_plan

BASELINE_PROMPT = f"""你是电商数据查询规划器。上海日期为 {AS_OF}。只输出符合 schema 的 JSON 对象。
指标定义 {json.dumps(DEFINITIONS, ensure_ascii=False)}
销售额默认支付销售额。只支持单个自然月。退款和净额只支持汇总或指定订单。
净额未说明退款时间口径时要澄清。地区名保留中文。仅返回必要字段。
query 提供 metric、month（YYYY-MM）及问题要求的分组或筛选。
clarify 只填 action 和 reason（month 或 refund_period）。
unsupported 只填 action 和 reason（profit、store 或 scope）。
{json.dumps(Plan.model_json_schema(), ensure_ascii=False)}"""

PROMPT = f"""把电商问题转成单个 JSON 计划。上海日期 {AS_OF}，上个月按自然月推算。
按下面的优先级分类，命中就停止，澄清和不支持时仅输出 action 与 reason。
1. 涉及门店、店铺字段一律输出 {{"action":"unsupported","reason":"store"}}。
利润缺成本，返回 unsupported / profit。缺月份，返回 clarify / month。
2. 涉及净额、净收入、净销售额、实付减退款时，默认输出 {{"action":"clarify","reason":"refund_period"}}。
要改成 query，必须在问题里找到直接修饰退款动作的时间证据（如“当期退回”“期间发生的退款”）。
只有报表月份或订单号仍然必须澄清。不能推断用户选择了哪种口径。
若用户明确要按原订单归属追踪跨月退款，输出 unsupported / scope。
若明确扣掉同期发生的退款，才用 query / net。指定订单时必须将订单编号作为整数 order_id。
3. 单独问退款额用 refund。支付销售额用 sales，订单量用 count，客单价用 average。
4. query 必须给出 metric、month（YYYY-MM）。只支持单个自然月。指定一个地区用 region 筛选，
汇总时 group 为 all。仅按多个地区、类别或日期分别列出时使用 region、category 或 day 分组。
退款和净额只支持汇总或指定订单。其他范围外问题用 unsupported / scope。省略无关字段。
{json.dumps(Plan.model_json_schema(), ensure_ascii=False)}"""

SUITE_PROMPT = (
    PROMPT
    + """
在多轮问题中，按用户最后一次更正更新条件，保留仍然有效的筛选和时间。只输出最后一轮计划。
地区用简写，如广东。当前月按已入库快照计算，日期按上海时间。无匹配记录也应生成查询计划。
仅支持实际记录，不支持预测、跨月比较、客户维度和多指标。排名仅支持实付销售额最高的地区或品类。
澄清月份必须用 month。退款额指退款发生月，缺少净额口径才问 refund_period。
不得在未明确要求时加分组。独立提问中用户未指定月份时不得默认当月。"""
)

# Fault injection: the common one-to-many join mistake, for testing the evaluator itself.
BAD_JOIN = """SELECT sum(o.paid_cents - coalesce(r.cents,0))
FROM orders o LEFT JOIN refunds r ON r.order_id=o.id
    AND r.refunded_at >= :start AND r.refunded_at < :end
WHERE o.paid_at >= :start AND o.paid_at < :end
    AND (:target IS NULL OR o.id=:target)"""


def model_config_error(settings):
    if not settings.model_name:
        return "请在 .env 中填写 DATAPILOT_MODEL_NAME。"
    if not settings.model_url:
        return "请在 .env 中填写 DATAPILOT_MODEL_URL。百炼还需要同一地域的 DATAPILOT_MODEL_API_KEY。"
    try:
        url = httpx.URL(settings.model_url)
    except httpx.InvalidURL:
        return "模型地址格式错误。"
    if not url.host or url.userinfo or "{workspaceid}" in settings.model_url.lower():
        return "请使用控制台中实际的完整模型地址，替换 WorkspaceId 占位符。"
    if url.scheme != "https" and not (
        url.scheme == "http" and url.host in ("localhost", "127.0.0.1", "::1")
    ):
        return "远程模型地址请使用 HTTPS。"
    if url.host.endswith(".aliyuncs.com"):
        if not url.path.endswith("/chat/completions"):
            return "百炼模型地址应以 /chat/completions 结尾。"
        if not settings.model_api_key or not settings.model_api_key.get_secret_value().strip():
            return "请在本地 .env 中填写 DATAPILOT_MODEL_API_KEY。"
    return None


def model_response(client, settings, case, prompt):
    headers = {}
    if settings.model_api_key:
        headers["Authorization"] = "Bearer " + settings.model_api_key.get_secret_value()
    messages = [{"role": "system", "content": prompt}]
    for question, answer in case.history:
        messages.extend(
            [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]
        )
    messages.append({"role": "user", "content": case.question})
    payload = {
        "model": settings.model_name,
        "temperature": 0,
        "messages": messages,
        "response_format": {"type": "json_object"},
    }
    if settings.model_name.startswith(("qwen-plus", "deepseek-v4")) and httpx.URL(
        settings.model_url
    ).host.endswith(".aliyuncs.com"):
        payload["enable_thinking"] = False
    if httpx.URL(settings.model_url).host == "ark.cn-beijing.volces.com":
        payload["thinking"] = {"type": "disabled"}
    response = client.post(settings.model_url, headers=headers, json=payload)
    response.raise_for_status()
    return response.json()


def compare_rows(case, actual):
    if case.top:
        return case.expected == actual
    return sorted(case.expected) == sorted(actual)


def validate_references(db, cases=None):
    for case in cases if cases is not None else CASES + CHALLENGE:
        if case.reference:
            rows = [
                (
                    label,
                    value
                    if case.metric == "count" or value is None
                    else str(Decimal(value).scaleb(-2)),
                )
                for label, value in db.execute(case.reference)
            ]
            if not compare_rows(case, rows):
                raise ValueError(f"{case.key} 人工答案与参考 SQL 不一致 {rows}")


def grade(case: Case, result: dict):
    if result["status"] != case.status:
        return "行为不符"
    plan = result["plan"]
    if case.status != "query":
        if plan.get("reason") != case.metric or result["sql"] or result["data"]:
            return "原因或行为错误"
        return "通过"
    if result["truncated"]:
        return "结果截断"
    if plan["month"] != case.month or plan["metric"] != case.metric:
        return "月份或指标错误"
    if plan.get("order_id") != case.order_id:
        return "订单筛选错误"
    if plan.get("region") != case.region:
        return "地区筛选错误"
    if plan.get("top") != case.top:
        return "排序限制错误"
    actual = [(row["group"], row["value"]) for row in result["data"]]
    if not compare_rows(case, actual):
        return "结果错误"
    return "通过" if plan["group"] == case.group else "分组不符"


def score_result(case, result):
    """Keep strict scoring and allow one observed label variant for a filtered scalar."""
    strict = grade(case, result)
    score = {"strict_verdict": strict, "verdict": strict}
    if (
        strict == "结果错误"
        and case.group == "all"
        and case.region
        and not case.top
        and result["plan"]["group"] == "region"
        and len(case.expected) == 1
        and case.expected[0][0] == "合计"
        and case.expected[0][1] is not None
        and result["data"] == [{"group": case.region, "value": case.expected[0][1]}]
    ):
        score.update(verdict="通过", note="单地区数值相同，组名与合计标签不同")
    return score


def evaluate_plan(case, record, plan, guard=True):
    record["tool_calls"] = []

    def execute_step(step, purpose):
        result = execute(step)
        if result.get("sql"):
            record["tool_calls"].append(
                dict(
                    name="sqlite.query",
                    purpose=purpose,
                    plan=result["plan"],
                    sql=result["sql"],
                    params=result["params"],
                    status=result["status"],
                    rows=len(result["data"]),
                    elapsed_ms=result.get("elapsed_ms"),
                )
            )
        return result

    if guard:
        checked = check_refund_period(case.question, plan, date.fromisoformat(AS_OF))
        if checked != plan:
            record["raw_score"] = score_result(case, execute_step(plan, "diagnostic"))
            record["original_plan"] = plan.model_dump(exclude_none=True)
            record["guard"] = "退款时间缺失或不在支持范围"
            plan = checked
    record["result"] = execute_step(plan, "final")
    if record["result"]["status"] == "error":
        record["failure_stage"] = "execution"
        record["verdict"] = record["result"]["message"]
    else:
        record.update(score_result(case, record["result"]))
        if record["verdict"] != "通过":
            record["failure_stage"] = "answer"


def run_case(case, client, settings, prompt=PROMPT, guard=True):
    record = dict(
        id=case.key,
        question=case.question,
        history=case.history,
        topic=case.topic,
        expected_month=case.month if case.status == "query" else None,
        expected_group=case.group if case.status == "query" else None,
        expected_action=case.status,
        expected_metric_or_reason=case.metric,
        expected_rows=case.expected,
        reference_sql=case.reference,
    )
    started = monotonic()
    try:
        if client is None:
            plan = rule_plan(case.question, date.fromisoformat(AS_OF))
        else:
            response = model_response(client, settings, case, prompt)
            if not isinstance(response, dict):
                raise ValueError("Invalid response")
            record["served_model"] = response.get("model")
            record["response_id"] = response.get("id")
            record["usage"] = response.get("usage")
            choice = response["choices"][0]
            raw = choice["message"]["content"]
            if not isinstance(raw, str):
                raise ValueError("Missing model content")
            record["model_response"] = raw
            record["finish_reason"] = choice.get("finish_reason")
            plan = Plan.model_validate_json(raw)
    except httpx.HTTPStatusError as error:
        record["failure_stage"] = "service"
        record["verdict"] = f"HTTP {error.response.status_code}"
        try:
            code = error.response.json()["error"]["code"]
        except (ValueError, KeyError, TypeError):
            code = None
        if code in (
            "ModelNotOpen",
            "InvalidEndpointOrModel.NotFound",
            "InvalidParameter",
            "AuthenticationError",
            "AccessDenied",
            "InvalidEndpointOrModel",
        ):
            record["service_code"] = code
            record["verdict"] += f" ({code})"
    except httpx.RequestError as error:
        record["failure_stage"] = "service"
        record["verdict"] = type(error).__name__
    except (ValueError, KeyError, IndexError, TypeError) as error:
        if client is None:
            raise
        record["failure_stage"] = "format"
        if isinstance(error, ValidationError):
            record["validation_errors"] = [
                {"field": list(item["loc"]), "type": item["type"]} for item in error.errors()
            ]
        record["verdict"] = "模型响应格式错误"
    else:
        evaluate_plan(case, record, plan, guard)
    record.setdefault("strict_verdict", record["verdict"])
    record["total_ms"] = round((monotonic() - started) * 1000, 2)
    return record


def fault_check(db):
    checks = []
    for key, target in [("R02", None), ("R03", 2)]:
        case = next(c for c in CASES if c.key == key)
        params = dict(start="2026-09-01", end="2026-10-01", target=target)
        cents = db.execute(BAD_JOIN, params).fetchone()[0]
        wrong = str(Decimal(cents).scaleb(-2))
        checks.append(
            dict(
                id=key,
                params=params,
                actual=wrong,
                expected=case.expected[0][1],
                detected=not compare_rows(case, [("合计", wrong)]),
            )
        )
    return checks


def markdown(report):
    records = report["cases"]
    lines = [
        "# DataPilot 订单问数评测",
        "",
        f"规划器 **{report['planner']}** · 模拟数据 · 上海日期 {AS_OF} · 金额单位为元",
        "",
    ]
    if report["mode"] == "rules":
        lines += ["本次运行使用本地规则模板，分数仅表示固定用例的回归结果。", ""]
    else:
        lines += [f"运行编号 `{report['run_id']}`，计划 {report['planned']} 题，已记录 {len(records)} 题。", ""]
        retried = sum(bool(r.get("activation_errors")) for r in records)
        if retried:
            lines += [f"本份报告有 {retried} 道题记录了开通状态重试，每题只计一次。", ""]
        if report["mode"] == "smoke":
            lines += ["单题连通性检查，仅验证模型、计划解析和数据库执行。", ""]
        if report.get("stop_reason"):
            lines += [report["stop_reason"], ""]
        if report.get("guard_enabled"):
            changed = [r["id"] for r in records if "guard" in r]
            lines += [f"退款口径检查已启用，调整的题目为 {', '.join(changed) or '无'}。分数反映检查后的系统输出。", ""]
        stages = {"service": "请求失败", "format": "格式错误", "execution": "执行失败", "answer": "答案偏差"}
        for stage, label in stages.items():
            affected = [r["id"] for r in records if r.get("failure_stage") == stage]
            if affected:
                lines.append(f"- {label} {', '.join(affected)}")
        lines += ["", "以下分母为已请求题数，包含请求失败。", ""]
    lines += ["| 类型 | 严格匹配 | 业务正确 |", "|---|---:|---:|"]
    for action, title in [("query", "查数"), ("clarify", "澄清"), ("unsupported", "范围外"), (None, "合计")]:
        subset = [r for r in records if action is None or r["expected_action"] == action]
        if not subset:
            continue
        passed = sum(r["verdict"] == "通过" for r in subset)
        strict = sum(r.get("strict_verdict", r["verdict"]) == "通过" for r in subset)
        lines.append(f"| {title} | {strict}/{len(subset)} | {passed}/{len(subset)} |")
    if report.get("suite"):
        lines += [
            "",
            f"## 分场景结果 · {report['suite']}",
            "",
            "| 场景 | 原始计划业务正确 | 系统业务正确 |",
            "|---|---:|---:|",
        ]
        topics = sorted({r["topic"] for r in records})
        for topic in topics + ["合计"]:
            group = [r for r in records if topic == "合计" or r["topic"] == topic]
            raw = sum(r.get("raw_score", r)["verdict"] == "通过" for r in group)
            passed = sum(r["verdict"] == "通过" for r in group)
            lines.append(f"| {topic} | {raw}/{len(group)} | {passed}/{len(group)} |")
    lines += ["", "## 逐题核对", "", "| 编号 | 问题 | 预期 | 实际 | 判定 |", "|---|---|---|---|---|"]
    for r in records:
        result = r.get("result", {})
        expected = "、".join(f"{k} {v}" for k, v in r["expected_rows"]) or MESSAGES.get(
            r["expected_metric_or_reason"], "空结果集"
        )
        actual = "、".join(
            f"{x['group']} {x['value']}" for x in result.get("data", [])
        ) or result.get("message", "空结果集" if result.get("status") == "query" else "—")
        verdict = r.get("note", r["verdict"])
        context = "".join(f"问：{q}<br>答：{a}<br>" for q, a in r.get("history", ()))
        lines.append(
            f"| {r['id']} | {context}{r['question']} | {expected} | {actual} | {verdict} |"
        )
    if report["mode"] == "smoke":
        return "\n".join(lines) + "\n"
    lines += ["", "## 故障注入实验", "", "单独执行预先构造的错误关联 SQL，验证评测器能否识别错误。此实验独立于规划器成绩。", ""]
    for check in report["faults"]:
        outcome = "检出" if check["detected"] else "漏检"
        lines.append(f"- {check['id']} 错误关联得到 {check['actual']}，期望 {check['expected']}，{outcome}。")
    lines += [
        "",
        "订单 2 支付 100 元，分两次退款 10 元和 15 元。直接关联会把支付额计两次。"
        "只筛本月支付订单还会漏掉 8 月订单在 9 月退的 5 元。净额查询分别按支付时间和退款时间取数后汇总。",
        "",
        "```sql",
        BAD_JOIN,
        "```",
        "",
    ]
    return "\n".join(lines)


def save_report(report):
    directory = Path("outputs")
    directory.mkdir(exist_ok=True)
    files = {
        "json": json.dumps(report, ensure_ascii=False, indent=2),
        "md": markdown(report),
    }
    if report["mode"] != "rules":
        archive = directory / "runs" / report["run_id"]
        archive.mkdir(parents=True)
        for extension, content in files.items():
            (archive / f"report.{extension}").write_text(content, encoding="utf-8")
        print(f"本次记录 {archive}")
    for extension, content in files.items():
        path = directory / f"{report['mode']}.{extension}"
        temporary = directory / f".{uuid4().hex}.tmp"
        try:
            temporary.write_text(content, encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def resume_prefix(report, cases, model, prompt, guard):
    records = report["cases"]
    if (
        not records
        or len(records) > len(cases)
        or report.get("dataset_id") != fingerprint(cases)
        or report.get("planner") != model
        or report.get("as_of") != AS_OF
        or report.get("system_prompt") != prompt
        or report.get("temperature") != 0
        or report.get("guard_enabled") != guard
        or records[-1].get("failure_stage") != "service"
        or any(r.get("failure_stage") == "service" for r in records[:-1])
        or any(r["id"] != c.key for r, c in zip(records, cases))
    ):
        raise ValueError("只能续跑相同配置下因服务错误中断的题集")
    return records[:-1]


def run_after_activation(case, client, settings, prompt, guard):
    """Retry only rejected requests during Ark activation, keeping successful timing separate."""
    rejected = []
    for delay in (0, 1, 1, 2, 2, 3, 5, 8):
        if delay:
            print(f"{case.key} 方舟暂时返回 {rejected[-1]}，{delay} 秒后重试", flush=True)
            sleep(delay)
        record = run_case(case, client, settings, prompt, guard)
        if record.get("service_code") not in ("ModelNotOpen", "InvalidEndpointOrModel.NotFound"):
            break
        rejected.append(record["service_code"])
    if rejected:
        record["activation_errors"] = rejected
    return record


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--wait-activation", action="store_true", help="豆包刚开通时短暂等待权限同步")
    parser.add_argument("--resume", action="store_true", help="从上次服务中断的题目继续")
    parser.add_argument("--provider", choices=MODELS, help="在单独的报告中评测指定模型")
    parser.add_argument("--suite", choices=SUITES, help="运行 V0.3 开发集或留出测试集")
    parser.add_argument("--model", action="store_true", help="调用已配置的 Chat Completions 模型")
    parser.add_argument("--smoke", action="store_true", help="仅请求 Q01 一次，检查模型配置")
    parser.add_argument("--challenge", action="store_true", help="只测六个新增的退款问题")
    parser.add_argument("--baseline", action="store_true", help="使用原版提示词")
    parser.add_argument("--raw", action="store_true", help="只评测模型计划，关闭退款口径检查")
    args = parser.parse_args(argv)
    if args.wait_activation and args.provider != "doubao":
        parser.error("--wait-activation 仅适用于豆包")
    settings = get_settings()
    use_model = args.model or args.smoke
    if args.provider:
        if not use_model:
            parser.error("--provider 需要 --model 或 --smoke")
        try:
            settings = provider_settings(settings, args.provider)
        except ValueError as exc:
            parser.error(str(exc))
    if (args.challenge or args.baseline) and (not args.model or args.smoke):
        parser.error("--challenge 和 --baseline 需搭配 --model，不能与 --smoke 一起使用")
    prompt = BASELINE_PROMPT if args.baseline else PROMPT
    if args.suite:
        if not args.model or args.smoke or args.challenge or args.baseline:
            parser.error("--suite 需配合 --model 单独运行")
        prompt = SUITE_PROMPT
    if use_model:
        error = model_config_error(settings)
        if error:
            parser.error(error)
    mode = "model" if use_model else "rules"
    cases = CHALLENGE if args.challenge else CASES
    if args.suite:
        cases = SUITES[args.suite]
        mode = f"model.{args.suite}"
    if args.challenge:
        mode = "model.challenge"
    if args.baseline:
        mode += ".baseline"
    if args.smoke:
        mode = "smoke"
        cases = CASES[:1]
    if args.provider:
        mode = f"{mode}.{args.provider}"
        if args.raw:
            mode += ".raw"
    with closing(demo_db()) as db:
        validate_references(db, cases)
        faults = [] if args.smoke else fault_check(db)
    records = []
    if args.resume:
        if not args.suite:
            parser.error("--resume 需要指定 --suite")
        try:
            previous = json.loads((Path("outputs") / f"{mode}.json").read_text(encoding="utf-8"))
            records = resume_prefix(previous, cases, settings.model_name, prompt, not args.raw)
        except (OSError, KeyError, ValueError) as error:
            parser.error(str(error))
        print(f"复用 {len(records)} 道已完成题目")
    stop_reason = None
    started = datetime.now(timezone.utc)
    with httpx.Client(timeout=30) as client:
        runner = run_after_activation if args.wait_activation else run_case
        for case in cases[len(records) :]:
            record = runner(
                case, client if use_model else None, settings, prompt, guard=not args.raw
            )
            records.append(record)
            print(record["id"], record["verdict"], flush=True)
            if record.get("failure_stage") == "service":
                stop_reason = "请求失败，已停止后续调用。请核对地址、Key、服务额度和网络。"
                if args.provider == "doubao" and record.get("service_code") in (
                    "InvalidEndpointOrModel.NotFound",
                    "ModelNotOpen",
                ):
                    stop_reason = (
                        "请确认方舟北京项目已开通所选模型且允许此 Key 调用，或在 DATAPILOT_ARK_MODEL 中配置可用的模型或接入点 ID。"
                    )
                print(stop_reason)
                break
    report = dict(
        mode=mode,
        planner=settings.model_name if use_model else "rules-v1",
        as_of=AS_OF,
        cases=records,
        fault_sql=BAD_JOIN,
        faults=faults,
    )
    if args.suite:
        report.update(suite=args.suite, dataset_id=fingerprint(cases))
    if args.resume:
        report["resumed_from"] = previous["run_id"]
    if args.provider:
        report.update(provider=args.provider)
    if use_model:
        report.update(
            run_id=f"{started:%Y%m%dT%H%M%SZ}-{mode}-{uuid4().hex[:8]}",
            planned=len(cases),
            stop_reason=stop_reason,
            temperature=0,
            system_prompt=prompt,
            prompt_version="suite-v0.3"
            if args.suite
            else ("baseline" if args.baseline else "clarify-v3"),
            guard_enabled=not args.raw,
        )
    save_report(report)
    passed = sum(r["verdict"] == "通过" for r in records)
    print(f"{mode} {passed}/{len(records)} | outputs/{mode}.md")
    return int(passed != len(records) or not all(c["detected"] for c in faults))


if __name__ == "__main__":
    raise SystemExit(main())

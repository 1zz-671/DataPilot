"""Compare completed, matched runs offline. Never opens a network connection."""
import argparse
from collections import Counter
from decimal import Decimal
import json
from math import ceil
from pathlib import Path
from statistics import median
from uuid import uuid4

from datapilot.benchmark import SUITES
from datapilot.config import MODELS
from datapilot.evaluate import SUITE_PROMPT
from datapilot.replay import replay

# Beijing public text rates per million tokens: fresh input, cached input, output.
# DeepSeek has off-peak and peak rates. Report both scenarios.
RATES = {
    "qwen": ("0.8", "0.16", "2"),
    "deepseek": ("1", "0.02", "4"),
    "doubao": ("0.6", "0.12", "3.6"),
}
OUTPUTS = Path("outputs")


def load_run(provider, suite):
    path = OUTPUTS / f"model.{suite}.{provider}.json"
    if provider == "qwen" and not path.exists():
        path = OUTPUTS / f"model.{suite}.json"
    report = json.loads(path.read_text(encoding="utf-8"))
    model = report.get("planner", "")
    ark = (
        provider == "doubao"
        and report.get("provider") == "doubao"
        and model.startswith(("doubao-seed-", "ep-"))
    )
    if (
        (not ark and model != MODELS[provider])
        or report.get("suite") != suite
        or report.get("temperature") != 0
        or report.get("system_prompt") != SUITE_PROMPT
        or report.get("guard_enabled") is not True
        or report.get("stop_reason")
    ):
        raise ValueError(f"{path} 模型、题集、提示词、参数或完成状态不符")
    # Replay verifies the dataset fingerprint, complete ID set and dialogue history.
    scores = {row[0]: row[1:4] for row in replay(report)}
    rows = {}
    for rec in report["cases"]:
        key = rec["id"]
        strict, raw, system = scores[key]
        if system != rec["verdict"] or rec.get("failure_stage") == "service":
            raise ValueError(f"{path} {key} 复评不一致或请求失败")
        plan = rec.get("result", {}).get("plan", {})
        rows[key] = dict(
            raw=raw,
            strict=strict,
            system=system,
            ms=rec["total_ms"],
            plan=plan,
            usage=rec.get("usage"),
            retried=bool(rec.get("activation_errors")),
            stage=rec.get("failure_stage"),
            served=rec.get("served_model"),
            guard=bool(rec.get("guard")),
        )
    return report["run_id"], model, rows


def usage_summary(provider, rows):
    usage = [r["usage"] for r in rows]
    if not all(
        isinstance(u, dict)
        and all(
            type(u.get(k)) is int and u[k] >= 0
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        )
        for u in usage
    ):
        return None
    prompts = sum(u["prompt_tokens"] for u in usage)
    outputs = sum(u["completion_tokens"] for u in usage)
    total = sum(u["total_tokens"] for u in usage)
    result = dict(input=prompts, output=outputs, total=total, cached=None, cost=None)
    hits = [(u.get("prompt_tokens_details") or {}).get("cached_tokens") for u in usage]
    if any(type(h) is not int or not 0 <= h <= u["prompt_tokens"] for h, u in zip(hits, usage)):
        return result
    cached = result["cached"] = sum(hits)
    if provider == "doubao":
        served = {row.get("served") for row in rows}
        if served == {"doubao-seed-2-1-lite-260915"}:
            rates = ("0.8", "0.16", "2.7")
        elif served == {MODELS["doubao"]}:
            rates = RATES["doubao"]
        else:
            return result
    else:
        rates = RATES[provider]
    if any(u["prompt_tokens"] > 32000 for u in usage):
        return result
    fresh_rate, cache_rate, output_rate = map(Decimal, rates)
    low = (
        (prompts - cached) * fresh_rate + cached * cache_rate + outputs * output_rate
    ) / 1_000_000
    high = low * 2 if provider == "deepseek" else low
    result["cost"] = [str(low), str(high)]
    return result


def summarize(provider, records):
    rows = list(records.values())
    times = sorted(r["ms"] for r in rows)
    return dict(
        n=len(rows),
        passed=sum(r["system"] == "通过" for r in rows),
        raw=sum(r["raw"] == "通过" for r in rows),
        strict=sum(r["strict"] == "通过" for r in rows),
        median_ms=median(times),
        p95_ms=times[ceil(len(times) * 0.95) - 1],
        usage=usage_summary(provider, rows),
        errors=dict(Counter(r["system"] for r in rows if r["system"] != "通过")),
        served_models=sorted({r["served"] for r in rows if r["served"]}),
        retried=sum(bool(r.get("retried")) for r in rows),
    )


def compare(providers):
    if len(set(providers)) != len(providers) or len(providers) < 2:
        raise ValueError("至少选择两个不同的模型")
    results = {}
    for provider in providers:
        summaries, archives, records = {}, {}, {}
        model = None
        for suite in SUITES:
            run, current, data = load_run(provider, suite)
            if model and model != current:
                raise ValueError("开发集和留出集使用了不同的模型或接入点")
            model = current
            archives[suite] = run
            summaries[suite] = summarize(provider, data)
            records.update(data)
        summaries["all"] = summarize(provider, records)
        if provider == "doubao" and len(summaries["all"]["served_models"]) > 1:
            raise ValueError("豆包两个题集返回的模型版本不一致")
        if model.startswith("ep-"):
            model = "豆包自定义接入点"
        results[provider] = dict(model=model, runs=archives, metrics=summaries, records=records)
    return results


def price_text(usage):
    if not usage or not usage["cost"]:
        return "缺计费数据"
    low, high = usage["cost"]
    if low == high:
        return f"{Decimal(low):.5f}"
    return f"{Decimal(low):.5f}–{Decimal(high):.5f}"


def render(results):
    lines = [
        "# DataPilot V0.4 · 同题对比",
        "",
        "每题只计首次收到的模型回答。原始计划按业务口径评分，系统结果包含退款检查。开发集与留出集分别统计，耗时与用量汇总全部 105 题。",
        "",
        "| 模型 | 开发集原始 | 开发集系统 | 留出集原始 | 留出集系统 |",
        "|---|---:|---:|---:|---:|",
    ]
    for provider, result in results.items():
        cells = [
            f"{m[key]}/{m['n']}"
            for m in (result["metrics"][s] for s in SUITES)
            for key in ("raw", "passed")
        ]
        lines.append(f"| {result['model']} | " + " | ".join(cells) + " |")
    lines += [
        "",
        "## 耗时与计费估算",
        "",
        "| 模型 | 中位耗时 ms | P95 ms | 输入 | 其中缓存命中 | 输出 | 总 token | 估算元 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for provider, result in results.items():
        metrics = result["metrics"]["all"]
        usage = metrics["usage"]
        cells = [
            str(usage[k]) if usage and usage[k] is not None else "—"
            for k in ("input", "cached", "output", "total")
        ]
        lines.append(
            f"| {result['model']} | {metrics['median_ms']:.0f} | {metrics['p95_ms']:.0f} | "
            + " | ".join(cells)
            + f" | {price_text(usage)} |"
        )
    lines += [
        "",
        "耗时从发起有效请求到本地评分结束，包含网络与数据库执行，不含开通期间被拒绝的请求和重试等待。P95 取升序第 100 条。各模型分批运行，时间和缓存条件可能不同。",
        "按北京地域文本公开价和响应中的缓存命中量估算，未扣除赠送额度或优惠。DeepSeek 区间分别按全部闲时和全部忙时估算。缺少缓存量时保留用量，费用留空。",
        "",
        "价格来源为[千问](https://help.aliyun.com/zh/model-studio/qwen-plus)、[DeepSeek](https://help.aliyun.com/zh/model-studio/deepseek-v4-1-flash)和[火山方舟](https://docs.volcengine.com/docs/ark/model-pricing)。",
        "",
    ]
    for suite, title in (("dev", "开发集"), ("test", "留出集")):
        cases = SUITES[suite]
        lines += [
            f"## {title}分场景表现",
            "",
            "| 场景 | " + " | ".join(results) + " |",
            "|---|" + "---:|" * len(results),
        ]
        for topic in sorted({case.topic for case in cases}):
            ids = [c.key for c in cases if c.topic == topic]
            scores = [
                sum(r["records"][key]["system"] == "通过" for key in ids) for r in results.values()
            ]
            lines.append(f"| {topic} | " + " | ".join(f"{n}/{len(ids)}" for n in scores) + " |")
        lines += ["", f"### {title}错误分布", ""]
        for provider, result in results.items():
            errors = result["metrics"][suite]["errors"]
            desc = "、".join(f"{k} {v} 题" for k, v in errors.items()) or "全部通过"
            lines.append(f"- {provider}　{desc}")
        lines += [
            "",
            "| 题号 | 问题 | " + " | ".join(results) + " |",
            "|---|---|" + "---|" * len(results),
        ]
        for case in cases:
            outcomes = [r["records"][case.key]["system"] for r in results.values()]
            if any(x != "通过" for x in outcomes):
                lines.append(f"| {case.key} | {case.question} | " + " | ".join(outcomes) + " |")
        lines.append("")
    lines += ["## 共同失败的留出题", ""]
    shared = [
        case
        for case in SUITES["test"]
        if all(result["records"][case.key]["system"] != "通过" for result in results.values())
    ]
    if not shared:
        lines += ["没有共同失败的留出题。", ""]
    for case in shared:
        lines += [
            f"**{case.key}**　{case.question}",
            "",
            f"预期行为为 `{case.status}`，指标或原因 `{case.metric}`，订单筛选 `{case.order_id}`。",
            "",
        ]
        for provider, result in results.items():
            row = result["records"][case.key]
            plan = json.dumps(row["plan"], ensure_ascii=False)
            lines.append(f"- {provider}　{row['system']}　`{plan}`")
        lines.append("")
    lines += ["## 运行归档", ""]
    for provider, result in results.items():
        retried = result["metrics"]["all"]["retried"]
        if retried:
            lines.append(f"- {provider} 最终归档中有 {retried} 道题记录了开通状态重试，中断批次另存。")
        lines.append(f"- {provider}　" + "、".join(result["runs"].values()))
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线比较已归档的完整开发集与测试集")
    parser.add_argument("providers", nargs="+", choices=MODELS)
    args = parser.parse_args(argv)
    try:
        results = compare(args.providers)
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    for extension, content in [
        ("json", json.dumps(results, ensure_ascii=False, indent=2)),
        ("md", render(results)),
    ]:
        path = OUTPUTS / f"comparison.{extension}"
        temporary = OUTPUTS / f".{uuid4().hex}.tmp"
        try:
            temporary.write_text(content, encoding="utf-8")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        print(path)


if __name__ == "__main__":
    main()

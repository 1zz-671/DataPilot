"""Compare fixed V1.2 pairs. No requests, guessing of missing outcomes, or score changes."""
from collections import Counter
from math import comb

from datapilot.benchmark import SUITES, fingerprint
from datapilot.candidate import VERSION, CANDIDATE
from datapilot.cases import AS_OF
from datapilot.quality import digest

LABELS = {(False, True): "修复", (True, False): "回退", (False, False): "仍失败", (True, True): "持续通过"}


def paired_p(fixed, lost):
    """Exact two-sided McNemar test. Compute per model and split only."""
    n = fixed + lost
    if not n:
        return 1.0
    return min(1.0, 2 * sum(comb(n, k) for k in range(min(fixed, lost) + 1)) / (2**n))


def validate_pair(base, after, old, new):
    suite = after.get("suite")
    if not old["matched"] or after.get("baseline_hash") != digest(base):
        raise ValueError("原始基线已变化")
    if (
        suite not in SUITES
        or after.get("system_prompt") != CANDIDATE
        or after.get("prompt_version") != VERSION
        or new["kind"] != "online"
        or after.get("stop_reason")
        or new["status"] != "complete"
    ):
        raise ValueError("候选不是已完成的固定版本在线实验")
    if (
        new["provider"] != old["provider"]
        or base["planner"] != after["planner"]
        or {r["served"] for r in old["rows"]} != {r["served"] for r in new["rows"]}
    ):
        raise ValueError("请求模型或服务返回的模型不一致")
    if (
        after.get("temperature") != 0
        or after.get("guard_enabled") is not True
        or after.get("as_of") != AS_OF
        or base.get("as_of") != AS_OF
        or old["suite"] != suite
        or after.get("dataset_id") != fingerprint(SUITES[suite])
    ):
        raise ValueError("题集或评测参数不一致")
    expected = {c.key for c in SUITES[suite]}
    for report, summary in ((base, old), (after, new)):
        if (
            len(summary["rows"]) != len(expected)
            or summary["planned"] != len(expected)
            or {x["id"] for x in summary["rows"]} != expected
            or any(c.get("failure_stage") == "service" for c in report["cases"])
        ):
            raise ValueError("记录不完整或包含请求失败")


def compare_pair(base, after, old, new):
    validate_pair(base, after, old, new)
    baseline = {x["id"]: x for x in old["rows"]}
    rows = []
    for x in new["rows"]:
        b = baseline[x["id"]]
        if b["signature"] != x["signature"]:
            raise ValueError(f"{x['id']} 题目、上下文或预期不一致")
        change = LABELS[b["verdict"] == "通过", x["verdict"] == "通过"]
        rows.append(dict(id=x["id"], change=change))
    counts = Counter(x["change"] for x in rows)
    return dict(
        base=old["id"],
        candidate=new["id"],
        provider=new["provider"],
        suite=new["suite"],
        before=counts["持续通过"] + counts["回退"],
        after=counts["持续通过"] + counts["修复"],
        counts={k: counts[k] for k in LABELS.values()},
        rows=rows,
        p=paired_p(counts["修复"], counts["回退"]),
    )


def comparison_index(reports, summaries):
    raw = {r["run_id"]: r for r in reports}
    index = {r["id"]: r for r in summaries}
    pairs = []
    errors = []
    seen = set()
    for report in reports:
        if not report.get("baseline_id") or report.get("prompt_version") != VERSION:
            continue
        key = report["run_id"]
        origin = report["baseline_id"]
        try:
            if origin not in raw:
                raise ValueError("缺少原始基线")
            pair = compare_pair(raw[origin], report, index[origin], index[key])
            group = (pair["provider"], pair["suite"])
            if group in seen:
                raise ValueError("该模型题集已有较新配对，跳过重复批次")
            seen.add(group)
            pairs.append(pair)
        except ValueError as exc:
            errors.append({"id": key, "reason": str(exc)})
    return dict(pairs=pairs, errors=errors, version=VERSION, prompt_hash=digest(CANDIDATE))

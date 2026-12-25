"""Replay complete model runs against the same cases, without sending requests."""
import argparse
import json
from contextlib import closing
from pathlib import Path

from datapilot.benchmark import SUITES, fingerprint
from datapilot.cases import AS_OF, CASES, CHALLENGE
from datapilot.engine import demo_db
from datapilot.evaluate import evaluate_plan, validate_references
from datapilot.planner import Plan


def replay(report):
    suite = report.get("suite")
    selected = SUITES[suite] if suite else CASES + CHALLENGE
    cases = {case.key: case for case in selected}
    records = report["cases"]
    ids = {r["id"] for r in records}
    if suite and (ids != cases.keys() or report.get("dataset_id") != fingerprint(selected)):
        raise ValueError("数据或题库版本与归档不一致")
    if (
        report.get("as_of") != AS_OF
        or len(records) != report.get("planned")
        or len(ids) != len(records)
        or report.get("mode") == "rules"
    ):
        raise ValueError("需要业务日期一致且完整的模型报告")
    for record in records:
        case = cases.get(record["id"])
        history = tuple(tuple(turn) for turn in record.get("history", ()))
        if not case or case.question != record["question"] or case.history != history:
            raise ValueError("题库与归档问题不一致")
        if record.get("failure_stage") in ("format", "service"):
            yield case.key, record["verdict"], record["verdict"], record["verdict"], "原请求失败"
            continue
        plan = Plan.model_validate_json(record["model_response"])
        raw, system = {}, {}
        evaluate_plan(case, raw, plan, guard=False)
        evaluate_plan(case, system, plan)
        yield (
            case.key,
            raw.get("strict_verdict", raw["verdict"]),
            raw["verdict"],
            system["verdict"],
            system.get("guard", raw.get("note", "")),
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("reports", type=Path, nargs="+")
    args = parser.parse_args()
    with closing(demo_db()) as db:
        validate_references(db)
    lines = ["# DataPilot 离线复评", "", "同一份模型响应依次核对严格结果、业务答案和加入退款口径检查后的系统结果。", ""]
    for path in args.reports:
        report = json.loads(path.read_text(encoding="utf-8"))
        rows = list(replay(report))
        totals = [sum(row[i] == "通过" for row in rows) for i in (1, 2, 3)]
        summary = (
            f"严格 {totals[0]}/{len(rows)} · 业务 {totals[1]}/{len(rows)} · 系统 {totals[2]}/{len(rows)}"
        )
        print(report["run_id"], summary)
        lines += [
            f"## {report['run_id']}",
            "",
            summary,
            "",
            "| 题号 | 模型严格 | 模型业务 | 系统业务 | 差异 |",
            "|---|---|---|---|---|",
        ]
        lines.extend("| " + " | ".join(row) + " |" for row in rows)
        lines.append("")
    output = Path("outputs/replay.md")
    output.parent.mkdir(exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()

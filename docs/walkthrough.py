"""离线教学。示例手写计划复现归档中的关键字段，不调用 API，不更改实验和标注。"""
from contextlib import closing

from datapilot.audit import replay_missing_order
from datapilot.benchmark import DEV, TEST
from datapilot.engine import demo_db
from datapilot.evaluate import evaluate_plan, fault_check, validate_references
from datapilot.planner import Plan

cases = {case.key: case for case in DEV + TEST}


def explain(key, plan, *, guard=True):
    """只提供模型输出这一步，后面的检查、查询和判分均由项目代码完成。"""
    case = cases[key]
    record = {}
    evaluate_plan(case, record, plan, guard=guard)
    result = record["result"]
    print(f"\n{key}　{case.question}")
    print("输入计划", plan.model_dump(exclude_none=True))
    if record.get("guard"):
        print("执行前检查", record["guard"], "→", result["plan"])
    print("最终查询", result.get("sql") or "未调用", result.get("params", ""))
    print("参考要求", case.status, case.metric, case.expected)
    print("系统输出", result["data"] or result.get("message"))
    print("业务判分", record["verdict"], "　严格判分", record["strict_verdict"])
    return result


def main():
    with closing(demo_db()) as db:
        validate_references(db, DEV + TEST)
        print("第 1 关　2026 年 8 月有哪几笔支付？金额单位为分。")
        print(
            db.execute(
                "SELECT id, paid_at, paid_cents FROM orders WHERE paid_at LIKE '2026-08-%'"
            ).fetchall()
        )
        print("第 2 关　同一道题，拒答和按天查询各得什么分？")
        explain("DT02", Plan(action="unsupported", reason="scope"))
        sales = Plan(action="query", month="2026-08", metric="sales")
        explain("DT02", sales.model_copy(update={"group": "day"}))

        print("\n第 3 关　两份答案都是 90 元，哪份漏了条件？")
        whole = explain("TT03", sales)
        single = sales.model_copy(update={"order_id": 1})
        explain("TT03", single)
        replay = replay_missing_order(
            {
                "reference": single.model_dump(exclude_none=True),
                "final": whole,
                "expected_rows": [list(row) for row in cases["TT03"].expected],
            }
        )
        print("加入另一笔 25 元订单后，原订单与整月金额分别为", replay["after"])

        print("\n第 4 关　订单 2 支付 100 元，分两次退了 10 元和 15 元。")
        net = Plan(action="query", metric="net", month="2026-09")
        explain("R03", net.model_copy(update={"order_id": 2}))
        error = next(item for item in fault_check(db) if item["id"] == "R03")
        print("故意用错误关联计算", error["actual"], "元，参考值", error["expected"], "元")

        print("\n第 5 关　同一份净额计划，先关闭再开启退款时间检查。")
        explain("R04", net, guard=False)
        explain("R04", net, guard=True)
        explain("R05", Plan(action="unsupported", reason="store"))

        print("\n第 6 关　数值正确，行名不同，严格规则与业务规则会一致吗？")
        explain(
            "Q08",
            Plan(action="query", metric="average", month="2026-09", region="福建", group="region"),
        )


if __name__ == "__main__":
    main()

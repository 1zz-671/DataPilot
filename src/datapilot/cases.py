"""Independent, hand-checked oracles for the synthetic snapshot. Amounts are yuan."""
from dataclasses import dataclass, replace

AS_OF = "2026-10-03"


@dataclass(frozen=True)
class Case:
    key: str
    question: str
    metric: str
    expected: list[tuple[str, int | str | None]]
    reference: str = ""
    status: str = "query"
    region: str | None = None
    top: int | None = None
    order_id: int | None = None
    month: str = "2026-09"
    group: str = "all"
    topic: str = "基础回归"
    history: tuple[tuple[str, str], ...] = ()


# Reference SQL returns (group, cents or count). All September questions use local time.
SEPT = "substr(paid_at,1,7)='2026-09'"
SALES = f"SELECT '合计',sum(paid_cents) FROM orders WHERE {SEPT}"
COUNT = f"SELECT '合计',count(*) FROM orders WHERE {SEPT}"
REGION = f"SELECT region,sum(paid_cents) FROM orders WHERE {SEPT} GROUP BY region"
CATEGORY = f"""SELECT category,sum(share_cents) FROM items
WHERE order_id IN (SELECT id FROM orders WHERE {SEPT}) GROUP BY category"""
REFUNDS = "SELECT sum(cents) FROM refunds WHERE substr(refunded_at,1,7)='2026-09'"
RANKING = [
    ("福建", "120.01"),
    ("浙江", "80.00"),
    ("广东", "70.00"),
    ("北京", "55.00"),
    ("江苏", "40.00"),
    ("四川", "30.00"),
]

CASES = [
    Case("Q01", "2026 年 9 月支付销售额是多少？", "sales", [("合计", "395.01")], SALES),
    Case("Q02", "2026 年 9 月支付订单量是多少？", "count", [("合计", 7)], COUNT),
    Case(
        "Q03",
        "2026 年 9 月客单价是多少？",
        "average",
        [("合计", "56.43")],
        f"SELECT '合计',round(avg(paid_cents)) FROM orders WHERE {SEPT}",
    ),
    Case("Q04", "2026 年 9 月各地区支付销售额是多少？", "sales", RANKING, REGION, group="region"),
    Case(
        "Q05",
        "2026 年 9 月各商品类别支付销售额是多少？",
        "sales",
        [("图书", "225.00"), ("食品", "170.01")],
        CATEGORY,
        group="category",
    ),
    Case(
        "Q06",
        "2026 年 9 月每天的支付销售额是多少？",
        "sales",
        [
            ("2026-09-01", "180.00"),
            ("2026-09-12", "125.00"),
            ("2026-09-21", "40.00"),
            ("2026-09-27", "30.00"),
            ("2026-09-30", "20.01"),
        ],
        f"SELECT date(paid_at),sum(paid_cents) FROM orders WHERE {SEPT} GROUP BY 1",
        group="day",
    ),
    Case(
        "Q07",
        "2026 年 9 月销售额最高的 5 个地区有哪些？",
        "sales",
        RANKING[:5],
        REGION + " ORDER BY 2 DESC,1 LIMIT 5",
        top=5,
        group="region",
    ),
    Case(
        "Q08",
        "2026 年 9 月福建地区的客单价是多少？",
        "average",
        [("合计", "60.01")],
        f"SELECT '合计',round(avg(paid_cents)) FROM orders WHERE {SEPT} AND region='福建'",
        region="福建",
    ),
    Case("Q09", "上个月支付销售额是多少？", "sales", [("合计", "395.01")], SALES),
    Case("Q10", "2026 年 9 月利润是多少？", "profit", [], status="unsupported"),
    Case("R01", "2026 年 9 月退款额是多少？", "refund", [("合计", "30.00")], f"SELECT '合计',({REFUNDS})"),
    Case(
        "R02",
        "2026 年 9 月支付额减去当月所有退款的净额是多少？",
        "net",
        [("合计", "365.01")],
        f"SELECT '合计',sum(paid_cents)-({REFUNDS}) FROM orders WHERE {SEPT}",
    ),
    Case(
        "R03",
        "订单 2 在 2026 年 9 月支付额扣除当月退款的净额是多少？",
        "net",
        [("合计", "75.00")],
        f"""SELECT '合计',paid_cents-({REFUNDS} AND order_id=2)
             FROM orders WHERE id=2 AND {SEPT}""",
        order_id=2,
    ),
    Case("R04", "2026 年 9 月净额是多少？", "refund_period", [], status="clarify"),
    Case("R05", "2026 年 9 月各门店退款额是多少？", "store", [], status="unsupported"),
]

# New wording pairs reuse the original business definitions and reference queries.
_by_id = {case.key: case for case in CASES}
CHALLENGE = [
    replace(_by_id["R04"], key="H01", question="上个月的净销售额有多少？"),
    replace(_by_id["R02"], key="H02", question="上个月到账的支付款，减去上个月退回去的全部款项，还剩多少？"),
    replace(_by_id["R04"], key="H03", question="算一下 2026 年 9 月的实付扣掉退款后剩多少。"),
    replace(_by_id["R02"], key="H04", question="算一下 2026 年 9 月的实付扣掉九月实际发生的所有退款后剩多少。"),
    replace(_by_id["R04"], key="H05", question="订单 2 在 2026 年 9 月的净收入是多少？"),
    replace(_by_id["R03"], key="H06", question="订单 2 在 2026 年 9 月收到的款，减去那个月退回的钱是多少？"),
]

"""Frozen DataPilot v0.3 cases. Answers and reference SQL never enter the model prompt."""
from dataclasses import replace
from hashlib import sha256
import json

from datapilot.cases import CASES, CHALLENGE, Case, RANKING
from datapilot.engine import SEED

TOPICS = {"A": "业务歧义", "T": "时间理解", "C": "复杂查询", "M": "多轮对话", "E": "异常处理"}


def reference_sql(metric, month, group, region, order_id, top):
    # These literals come exclusively from the fixed case definitions.
    paid = f"strftime('%Y-%m', paid_at)='{month}'"
    refunds = f"strftime('%Y-%m', refunded_at)='{month}'"
    if region:
        paid += f" AND region='{region}'"
    if order_id:
        paid += f" AND id={order_id}"
        refunds += f" AND order_id={order_id}"
    payments = f"SELECT * FROM orders WHERE {paid}"
    if metric in ("refund", "net"):
        total = f"(SELECT coalesce(sum(cents),0) FROM refunds WHERE {refunds})"
        if metric == "net":
            total = f"(SELECT coalesce(sum(paid_cents),0) FROM ({payments})) - {total}"
        return f"SELECT '合计', {total}"
    # Collapse line items by order before computing distinct orders and averages.
    if group == "category":
        payments = f"""SELECT order_id, category, sum(share_cents) AS paid_cents FROM items
            WHERE order_id IN (SELECT id FROM ({payments})) GROUP BY order_id, category"""
    label = {
        "all": "'合计'",
        "category": "category",
        "day": "substr(paid_at,1,10)",
        "region": "region",
    }[group]
    value = {
        "sales": "coalesce(sum(paid_cents),0)",
        "count": "count(*)",
        "average": "round(avg(paid_cents))",
    }[metric]
    sql = f"SELECT {label}, {value} FROM ({payments})"
    if group != "all":
        sql += " GROUP BY 1"
    if top:
        sql += f" ORDER BY 2 DESC,1 LIMIT {top}"
    return sql


def query(
    key,
    question,
    metric,
    answer,
    *,
    month="2026-09",
    group="all",
    region=None,
    order_id=None,
    top=None,
    history=(),
):
    rows = [("合计", answer)] if group == "all" else answer
    return Case(
        key,
        question,
        metric,
        rows,
        reference_sql(metric, month, group, region, order_id, top),
        month=month,
        group=group,
        region=region,
        order_id=order_id,
        top=top,
        topic=TOPICS[key[1]],
        history=history,
    )


def decision(key, question, reason, *, history=()):
    action = "clarify" if reason in ("month", "refund_period") else "unsupported"
    return Case(key, question, reason, [], status=action, topic=TOPICS[key[1]], history=history)


DEV = [
    replace(c, topic="业务歧义" if c.key.startswith(("R", "H")) else "基础回归") for c in CASES + CHALLENGE
] + [
    decision("DA01", "支付销售额一共多少钱？", "month"),
    decision("DA02", "福建总共有多少笔成功付款？", "month"),
    decision("DA03", "什么时候的都没定，先问一下客单价。", "month"),
    decision("DA04", "订单 8 的退款金额能查吗？", "month"),
    decision("DA05", "2026年8月销售收入扣掉退款后是多少？", "refund_period"),
    decision("DA06", "2026 年 8 月订单 1 的净额呢？", "refund_period"),
    decision("DA07", "上月订单除了退款还实际留下多少收入？", "refund_period"),
    decision("DA08", "2026年9月支付订单扣减所有后续退款后的金额", "scope"),
    query("DA09", "只算2026年8月到账的款减当月退款。", "net", "90.00", month="2026-08"),
    query("DA10", "2026年9月，订单1在这个月实付减当月发生的退款呢？", "net", "-5.00", order_id=1),
    query("DT01", "2026年8月支付销售额？", "sales", "90.00", month="2026-08"),
    query(
        "DT02",
        "2026-08 按支付日期列出每日实付额",
        "sales",
        [("2026-08-31", "90.00")],
        month="2026-08",
        group="day",
    ),
    query("DT03", "2026年八月份有多少笔付款成功的订单？", "count", 1, month="2026-08"),
    query("DT04", "2026年8月每张已付款订单平均付多少？", "average", "90.00", month="2026-08"),
    query(
        "DT05",
        "上个自然月按天给我列出支付笔数。",
        "count",
        [(f"2026-09-{d}", n) for d, n in [("01", 2), ("12", 2), ("21", 1), ("27", 1), ("30", 1)]],
        group="day",
    ),
    query("DT06", "上一个月的实际退款总金额？", "refund", "30.00"),
    query("DT07", "2026 年 08 月退款额", "refund", "0.00", month="2026-08"),
    query("DT08", "查2026年10月已支付订单数（只看已有记录）", "count", 1, month="2026-10"),
    query("DT09", "2026年09月末那个月的订单2合计支付了多少？", "sales", "100.00", order_id=2),
    query("DT10", "上月福建的订单数，按付款成功计。", "count", 2, region="福建"),
    query(
        "DC01",
        "2026年9月分收货地区数一数支付订单。",
        "count",
        [(name, 2 if name == "福建" else 1) for name, _ in RANKING],
        group="region",
    ),
    query("DC02", "上个月按商品类别分别统计去重的已付款订单数。", "count", [("食品", 4), ("图书", 4)], group="category"),
    query("DC03", "上个月销售额排前二的地区？", "sales", RANKING[:2], group="region", top=2),
    query(
        "DC04", "2026年9月实收金额最高的商品类别，只取第一名。", "sales", [("图书", "225.00")], group="category", top=1
    ),
    query(
        "DC05",
        "2026年9月福建按品类分别卖了多少钱？",
        "sales",
        [("食品", "60.01"), ("图书", "60.00")],
        group="category",
        region="福建",
    ),
    query(
        "DC06",
        "2026年9月订单2分摊到各商品类别的实付金额。",
        "sales",
        [("食品", "40.00"), ("图书", "60.00")],
        group="category",
        order_id=2,
    ),
    query(
        "DC07",
        "2026年9月福建每天实付多少钱？",
        "sales",
        [("2026-09-01", "100.00"), ("2026-09-30", "20.01")],
        group="day",
        region="福建",
    ),
    query("DC08", "2026年9月订单2一共退了多少钱？", "refund", "25.00", order_id=2),
    query("DC09", "按支付时间，订单1在2026年9月有几笔支付？", "count", 0, order_id=1),
    query("DC10", "2026年9月，订单3这个月的退款额？", "refund", "0.00", order_id=3),
    query("DC11", "上月广东的实付销售额是多少？", "sales", "70.00", region="广东"),
    query("DC12", "2026年9月浙江已支付订单客单价？", "average", "80.00", region="浙江"),
    query("DM01", "上个月。", "sales", "395.01", history=(("实付销售额是多少？", "请补充月份。"),)),
    query("DM02", "2026年8月", "count", 1, month="2026-08", history=(("支付订单量有多少？", "统计哪个月？"),)),
    query(
        "DM03", "就看福建。", "sales", "120.01", region="福建", history=(("2026年9月实付销售额？", "需要指定收货地区吗？"),)
    ),
    query("DM04", "那换成广东。", "count", 1, region="广东", history=(("上月浙江支付几单？", "浙江有1单。"),)),
    query(
        "DM05", "再看客单价。", "average", "70.00", region="广东", history=(("2026年9月广东的支付订单量？", "共1单。"),)
    ),
    query("DM06", "按当月退款扣。", "net", "365.01", history=(("2026年9月净额多少？", "要扣哪些退款？"),)),
    query("DM07", "具体到订单 1。", "refund", "5.00", order_id=1, history=(("上月退了多少钱？", "共退了30元。"),)),
    query(
        "DM08", "按地区展开。", "sales", RANKING, group="region", history=(("2026年9月支付额？", "共395.01元。"),)
    ),
    query(
        "DM09",
        "改看2026年8月。",
        "sales",
        "90.00",
        month="2026-08",
        region="福建",
        history=(("上月福建的支付额？", "120.01元。"),),
    ),
    decision("DM10", "再按门店拆开。", "store", history=(("上月销售额？", "395.01元。"),)),
    decision("DM11", "那它的利润呢？", "profit", history=(("2026年9月订单3的销售额？", "80元。"),)),
    decision("DM12", "改算净额。", "refund_period", history=(("上月支付了几单？", "7单。"),)),
    query("DE01", "2026年9月上海客单价多少？", "average", None, region="上海"),
    query("DE02", "上月订单10实付金额多少？", "sales", "0.00", order_id=10),
    query("DE03", "上月订单999支付了几次？", "count", 0, order_id=999),
    query("DE04", "2026年8月江苏地区的支付额？", "sales", "0.00", month="2026-08", region="江苏"),
    decision("DE05", "帮我预测2026年11月的销售额。", "scope"),
    decision("DE06", "2026年9月利润率是多少？", "profit"),
    decision("DE07", "2026年9月预算执行率", "scope"),
    decision("DE08", "2026年9月各门店客单价？", "store"),
    decision("DE09", "2026年9月分别按地区统计退款金额。", "scope"),
    decision("DE10", "2026年9月按天给我净额，按当月退款口径。", "scope"),
]

# Hold out new intent combinations and correction chains as a group.
TEST = [
    decision("TA01", "按品类列出每一类商品的客单价，等我确认月份。", "month"),
    decision("TA02", "想看各地区销售前三名，时间段待定。", "month"),
    decision("TA03", "2026年十月的净回款，退款该怎么扣我还没决定。", "refund_period"),
    decision("TA04", "把2026年8月付的订单减去它们截至今天的全部退款。", "scope"),
    query("TA05", "订单3在2026年10月的支付额，减掉该月退回的钱，结果多少？", "net", "-8.00", month="2026-10", order_id=3),
    query("TA06", "只按发生时间记账，2026年10月支付减同月退款算出来有多少？", "net", "592.00", month="2026-10"),
    query("TT01", "本月迄今退给顾客的款有多少？", "refund", "8.00", month="2026-10"),
    query(
        "TT02",
        "这个月的日支付销售额明细，只看当前快照。",
        "sales",
        [("2026-10-01", "600.00")],
        month="2026-10",
        group="day",
    ),
    query("TT03", "今年8月末支付的1号订单，整个八月份共付了多少？", "sales", "90.00", month="2026-08", order_id=1),
    query("TT04", "请查上上个月按收货区域统计的支付订单数。", "count", [("福建", 1)], month="2026-08", group="region"),
    query("TT05", "只看二〇二六年九月，订单 9 算几笔成功支付？", "count", 0, order_id=9),
    query("TT06", "2026年10月份，九号订单的实付金额？", "sales", "600.00", month="2026-10", order_id=9),
    query(
        "TC01", "上个月各类别的客单价分别是多少？", "average", [("食品", "42.50"), ("图书", "56.25")], group="category"
    ),
    query(
        "TC02", "上月按收货地区各算一次客单价，给出全部结果。", "average", [("福建", "60.01"), *RANKING[1:]], group="region"
    ),
    query(
        "TC03",
        "2026年9月份客单价按天列一下。",
        "average",
        [
            (f"2026-09-{day}", value)
            for day, value in [
                ("01", "90.00"),
                ("12", "62.50"),
                ("21", "40.00"),
                ("27", "30.00"),
                ("30", "20.01"),
            ]
        ],
        group="day",
    ),
    query(
        "TC04",
        "上个月福建每个商品类别成交了几张已付订单？",
        "count",
        [("食品", 2), ("图书", 1)],
        group="category",
        region="福建",
    ),
    query(
        "TC05",
        "2026年9月福建实付销售额排名第一的商品类别？",
        "sales",
        [("食品", "60.01")],
        group="category",
        region="福建",
        top=1,
    ),
    query(
        "TC06",
        "上个月订单2按商品类别算支付订单数，同类去重。",
        "count",
        [("食品", 1), ("图书", 1)],
        group="category",
        order_id=2,
    ),
    query(
        "TM01",
        "不对，要统计笔数，保留刚选的地区。",
        "count",
        1,
        region="江苏",
        history=(("上月销售额？", "395.01元。"), ("筛一下江苏。", "江苏40元。")),
    ),
    query(
        "TM02",
        "其他条件照旧，时间推后一个月。",
        "refund",
        "8.00",
        month="2026-10",
        order_id=3,
        history=(("2026年9月的退款额？", "30元。"), ("只留订单3。", "这笔订单当月没退款。")),
    ),
    query(
        "TM03",
        "取消地区限制，只列前四名。",
        "sales",
        RANKING[:4],
        group="region",
        top=4,
        history=(("2026年9月各地区实付排名？", "需要筛地区吗？"), ("只看四川。", "四川30元。")),
    ),
    query(
        "TM04",
        "是指支付月内，扣当月实际退款。",
        "net",
        "80.00",
        order_id=3,
        history=(("订单3的净额呢？", "看哪个月？"), ("2026年9月。", "请补充退款口径。")),
    ),
    decision(
        "TM05", "我想按这些订单的历史累计退款算。", "scope", history=(("看净额。", "请指定时间。"), ("2026年9月。", "退款按哪个时间算？"))
    ),
    decision(
        "TM06",
        "月份也先撤销，再给我看销售额。",
        "month",
        history=(("本月有多少笔支付？", "一笔。"), ("去掉订单限制。", "当前查的是全部订单。")),
    ),
    query("TE01", "上个月湖北按品类的实付明细？", "sales", [], region="湖北", group="category"),
    query("TE02", "订单10在2026年9月的客单价？", "average", None, order_id=10),
    query(
        "TE03",
        "2026年8月销售额最高的十个地区，不足十个按实际返回。",
        "sales",
        [("福建", "90.00")],
        month="2026-08",
        group="region",
        top=10,
    ),
    decision("TE04", "2026年9月中位数订单金额是多少？", "scope"),
    decision("TE05", "给我一个2026年9月每位客户支付次数的清单。", "scope"),
    decision("TE06", "把2026年8月和9月销售额做环比。", "scope"),
]

SUITES = {"dev": DEV, "test": TEST}


def fingerprint(cases):
    data = json.dumps([vars(c) for c in cases], ensure_ascii=False, sort_keys=True)
    return sha256(SEED.read_text(encoding="utf-8").encode() + data.encode()).hexdigest()

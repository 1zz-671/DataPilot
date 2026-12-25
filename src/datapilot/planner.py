"""Translate questions to bounded plans. SQL is generated only by the query engine."""
import re
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFINITIONS = {
    "sales": "支付时间在区间内的实付金额，按类别统计时用明细分摊金额。",
    "count": "按支付时间统计去重订单数。",
    "average": "支付销售额除以支付订单量，四舍五入到分。",
    "refund": "按退款发生时间统计成功退款，包含以前月份的订单。",
    "net": "本月支付销售额减本月发生的全部退款，按各自发生时间统计。",
}
MESSAGES = {
    "profit": "缺少成本数据，暂不支持利润。",
    "store": "数据集中缺少门店字段，无法按门店查询。",
    "refund_period": "请确认按当月发生的退款，还是按当月支付订单的后续退款计算？",
    "month": "请补充单个自然月，例如 2026 年 9 月。",
    "scope": "仅支持单月支付指标、退款额与当月收支净额，请检查筛选与分组条件。",
}


class Plan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    action: Literal["query", "clarify", "unsupported"]
    metric: Literal["sales", "count", "average", "refund", "net"] | None = None
    month: str | None = Field(None, pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
    group: Literal["all", "region", "category", "day"] = "all"
    region: str | None = Field(None, min_length=1, max_length=20)
    order_id: int | None = Field(None, ge=1, le=2147483647)
    top: int | None = Field(None, ge=1, le=100)
    reason: Literal["profit", "store", "refund_period", "month", "scope"] | None = None

    @model_validator(mode="after")
    def validate_scope(self):
        if self.action != "query":
            allowed = (
                ("month", "refund_period")
                if self.action == "clarify"
                else ("profit", "store", "scope")
            )
            if (
                self.reason not in allowed
                or self.metric
                or self.month
                or self.group != "all"
                or self.region
                or self.order_id
                or self.top
            ):
                raise ValueError("invalid non-query plan")
            return self
        if not self.month or not self.metric or self.reason:
            raise ValueError("query requires month and metric")
        if self.metric in ("refund", "net") and (self.group != "all" or self.region):
            raise ValueError("refund queries support totals only")
        if self.top and (self.group not in ("category", "region") or self.metric != "sales"):
            raise ValueError("ranking requires grouped sales")
        return self


def check_refund_period(question: str, plan: Plan, as_of: date) -> Plan:
    """Allow monthly net only with evidence tying refunds to the same month."""
    if plan.metric != "net":
        return plan
    text = re.sub(r"\s+", "", question)
    if re.search(r"跨月|累计退款|后续退款|不限时间|历史退款", text):
        return Plan(action="unsupported", reason="scope")
    year, month = map(int, plan.month.split("-"))
    month_name = "一二三四五六七八九"
    chinese = month_name[month - 1] if month < 10 else ("十", "十一", "十二")[month - 10]
    periods = ["当月", "该月", "同月", "同期", "那个月", "当期"]
    previous = as_of.replace(day=1) - timedelta(days=1)
    if (previous.year, previous.month) == (year, month):
        periods.extend(["上个月", "上月"])
    periods.append(rf"(?<![\d年十])(?:{year}年)?(?:{month:02d}|{month}|{chinese})月")
    period = "(?:" + "|".join(periods) + ")"
    refund = r"(?:退款|退回|退还|退的款)"
    evidence = period + r"(?:内|的|实际|发生|所有|全部|成功|支付给客户)*" + refund
    if re.search(evidence, text) or re.search(refund + r"(?:发生|退回)?(?:在|于)" + period, text):
        return plan
    return Plan(action="clarify", reason="refund_period")


def rule_plan(question: str, as_of: date) -> Plan:
    text = re.sub(r"\s+", "", question).rstrip("？?")
    if "利润" in text:
        return Plan(action="unsupported", reason="profit")
    if "门店" in text:
        return Plan(action="unsupported", reason="store")
    order = re.match(r"订单([1-9]\d{0,8})在", text)
    if order:
        text = text[order.end() :]
    period = re.match(r"(20\d{2})年(1[0-2]|0?[1-9])月", text)
    if text.startswith("上个月"):
        month = (as_of.replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        text = text[3:]
    elif period:
        month = f"{period[1]}-{int(period[2]):02d}"
        text = text[period.end() :]
    else:
        return Plan(action="clarify", reason="month")

    params = dict(month=month, order_id=int(order[1]) if order else None)
    text = text.removesuffix("是多少").removesuffix("多少")
    if text == "净额":
        return Plan(action="clarify", reason="refund_period")
    if text in ("支付额减去当月所有退款的净额", "支付额扣除当月退款的净额", "退款额"):
        return Plan(action="query", metric="refund" if text == "退款额" else "net", **params)
    ranking = re.fullmatch(r"(?:支付)?销售额最高的([1-9]\d?|100)个地区(?:有哪些)?", text)
    if ranking:
        return Plan(action="query", metric="sales", group="region", top=int(ranking[1]), **params)

    group = "all"
    region = None
    for prefix, dimension in (("各地区", "region"), ("各商品类别", "category"), ("每天", "day")):
        if text.startswith(prefix):
            group = dimension
            text = text[len(prefix) :].removeprefix("的")
            break
    else:
        match = re.match(r"(福建|浙江|广东|北京|江苏|四川)地区的?", text)
        if match:
            region = match[1]
            text = text[match.end() :]
    metric = {"支付销售额": "sales", "支付订单量": "count", "客单价": "average"}.get(text)
    if not metric:
        return Plan(action="unsupported", reason="scope")
    return Plan(action="query", metric=metric, group=group, region=region, **params)

import logging
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from time import monotonic
from uuid import uuid4

from datapilot.config import get_settings
from datapilot.planner import DEFINITIONS, MESSAGES, Plan

SEED = Path(__file__).with_name("seed.sql")
SNAPSHOT = "2026-10-02T00:00:00+08:00"
logger = logging.getLogger(__name__)


def demo_db():
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SEED.read_text(encoding="utf-8"))
        db.execute("PRAGMA query_only=ON")
        return db
    except Exception:
        db.close()
        raise


def build_query(plan: Plan):
    start = date.fromisoformat(plan.month + "-01")
    end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    params = {"start": start.isoformat(), "end": end.isoformat()}
    paid = "paid_at >= :start AND paid_at < :end"
    refunded = "refunded_at >= :start AND refunded_at < :end"
    if plan.order_id:
        params["order_id"] = plan.order_id
        paid += " AND o.id = :order_id"
        refunded += " AND order_id = :order_id"
    if plan.metric in ("net", "refund"):
        # Aggregate the two event streams independently, including prior-month orders.
        events = f"SELECT cents FROM refunds WHERE {refunded}"
        if plan.metric == "net":
            events = f"""SELECT paid_cents AS cents FROM orders o WHERE {paid}
                UNION ALL SELECT -cents FROM refunds WHERE {refunded}"""
        return f"SELECT '合计', coalesce(sum(cents),0), 1 FROM ({events})", params

    if plan.region:
        params["region"] = plan.region
        paid += " AND region = :region"
    source = "orders o"
    amount = "o.paid_cents"
    if plan.group == "category":
        source += " JOIN items i ON i.order_id = o.id"
        amount = "i.share_cents"
    dimension = {"all": "'合计'", "region": "region", "category": "category", "day": "date(paid_at)"}[
        plan.group
    ]
    sql = f"""SELECT {dimension}, coalesce(sum({amount}),0), count(DISTINCT o.id)
              FROM {source} WHERE {paid}"""
    if plan.group != "all":
        sql += " GROUP BY 1"
        if plan.top:
            params["top"] = plan.top
            sql += " ORDER BY 2 DESC, 1 LIMIT :top"
        else:
            sql += " ORDER BY 1"
    return sql, params


def display_value(metric, cents, count):
    if metric == "count":
        return count
    value = Decimal(cents) / 100
    if metric == "average":
        if not count:
            return None
        value /= count
    return str(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def execute(plan: Plan):
    result = dict(
        request_id=uuid4().hex,
        status=plan.action,
        plan=plan.model_dump(exclude_none=True),
        data=[],
        sql=None,
        truncated=False,
        warnings=[],
        data_updated_at=SNAPSHOT,
    )
    if plan.action != "query":
        result["message"] = MESSAGES[plan.reason]
        return result
    settings = get_settings()
    sql, params = build_query(plan)
    result.update(
        sql=sql,
        params=params,
        metric=dict(name=plan.metric, version="demo-v1", definition=DEFINITIONS[plan.metric]),
        time_range=dict(
            start=params["start"], end_exclusive=params["end"], timezone="Asia/Shanghai"
        ),
    )
    started = monotonic()
    try:
        with closing(demo_db()) as db:
            deadline = monotonic() + settings.query_timeout_seconds
            db.set_progress_handler(lambda: int(monotonic() >= deadline), 100)
            rows = db.execute(sql, params).fetchmany(settings.query_max_rows + 1)
        result["truncated"] = len(rows) > settings.query_max_rows
        if result["truncated"]:
            result["warnings"].append("已达到返回行数上限，结果已截断。")
        if not rows or rows[0][2] == 0:
            result["warnings"].append("没有匹配的支付订单。")
        if params["start"] < "2026-08-01" or params["end"] > "2026-10-01":
            result["warnings"].append("该月超出演示数据的完整月份范围，结果仅反映模拟记录。")
        result["data"] = [
            {"group": label, "value": display_value(plan.metric, cents, count)}
            for label, cents, count in rows[: settings.query_max_rows]
        ]
    except sqlite3.Error as error:
        result["status"] = "error"
        result["message"] = (
            "查询超时"
            if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_INTERRUPT
            else "数据库执行失败"
        )
    result["elapsed_ms"] = round((monotonic() - started) * 1000, 2)
    logger.info(
        "request_id=%s status=%s elapsed_ms=%s",
        result["request_id"],
        result["status"],
        result["elapsed_ms"],
    )
    return result

from contextlib import closing
import sqlite3
from dataclasses import replace
import json

import httpx
import pytest

from datapilot.benchmark import DEV, TEST, fingerprint
from datapilot.config import Settings
from datapilot.engine import SEED, build_query, demo_db, execute
from datapilot.evaluate import SUITE_PROMPT, grade, run_case, validate_references
from datapilot.planner import Plan
from datapilot.replay import replay


def test_splits_and_gold_answers():
    all_cases = DEV + TEST
    assert (len(DEV), len(TEST)) == (75, 30)
    assert len({c.key for c in all_cases}) == len(all_cases)
    assert len({(c.history, c.question) for c in all_cases}) == len(all_cases)
    assert all(len(case.history) == 2 for case in TEST if case.topic == "多轮对话")
    with closing(demo_db()) as db:
        validate_references(db, all_cases)
    for case in all_cases:
        if case.status == "query":
            assert case.reference
            plan = Plan(
                action="query",
                metric=case.metric,
                month=case.month,
                region=case.region,
                top=case.top,
                order_id=case.order_id,
                group=case.group,
            )
        else:
            plan = Plan(action=case.status, reason=case.metric)
        assert grade(case, execute(plan)) == "通过", case.key


def test_group_and_month_are_checked_for_empty_queries():
    case = next(c for c in TEST if c.key == "TE01")
    plan = Plan(
        action="query", month=case.month, metric=case.metric, region=case.region, group="day"
    )
    assert grade(case, execute(plan)) == "分组不符"
    assert grade(case, execute(plan.model_copy(update={"month": "2026-08"}))) == "月份或指标错误"


def test_missing_order_filter_can_hide_behind_a_matching_total():
    case = next(c for c in TEST if c.key == "TT03")
    unfiltered = Plan(action="query", metric="sales", month="2026-08")
    filtered = unfiltered.model_copy(update={"order_id": 1})
    result = execute(unfiltered)
    assert result["data"] == execute(filtered)["data"]
    assert grade(case, result) == "订单筛选错误"

    # Change only the disposable fixture. The frozen benchmark remains reproducible.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SEED.read_text(encoding="utf-8"))
        db.execute("INSERT INTO orders VALUES (11,'2026-08-15 12:00:00','北京',2500)")
        db.execute("INSERT INTO items VALUES (11,'食品',2500)")
        assert db.execute(*build_query(filtered)).fetchone()[1] == 9000
        assert db.execute(*build_query(unfiltered)).fetchone()[1] == 11500


def test_suite_messages_and_replay():
    settings = Settings(_env_file=None, model_name="mock", model_url="https://example.invalid")
    records = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        assert messages[0]["content"] == SUITE_PROMPT
        assert messages[-1] == {"role": "user", "content": case.question}
        assert len(messages) == len(case.history) * 2 + 2
        for index, (question, answer) in enumerate(case.history):
            assert messages[2 * index + 1 : 2 * index + 3] == [
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer},
            ]
        assert "reference_sql" not in request.content.decode()
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"action":"clarify","reason":"month"}'}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        for case in TEST:
            records.append(run_case(case, client, settings, SUITE_PROMPT))
    report = dict(
        suite="test",
        dataset_id=fingerprint(TEST),
        planned=len(TEST),
        as_of="2026-10-03",
        cases=records,
    )
    assert len(list(replay(report))) == len(TEST)
    modified = [replace(TEST[0], question="另一道题"), *TEST[1:]]
    with pytest.raises(ValueError, match="版本"):
        list(replay(dict(report, dataset_id=fingerprint(modified))))
    records[0]["history"] = [["先前的问题", "先前的回答"]]
    with pytest.raises(ValueError, match="不一致"):
        list(replay(report))

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from datapilot import evaluate
from datapilot.cases import AS_OF, CASES
from datapilot.config import Settings, get_settings
from datapilot.engine import demo_db, execute
from datapilot.evaluate import fault_check, grade, run_case, validate_references
from datapilot.main import app
from datapilot.planner import Plan, check_refund_period, rule_plan
from datapilot.replay import replay


def analyze(question):
    return execute(rule_plan(question, date.fromisoformat(AS_OF)))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case.key)
def test_rules(case):
    assert grade(case, analyze(case.question)) == "通过"


def test_oracles_and_negative_controls():
    with closing(demo_db()) as db:
        validate_references(db)
        checks = fault_check(db)
        assert all(check["detected"] for check in checks)
        assert [check["actual"] for check in checks] == ["470.01", "175.00"]
        assert not db.execute(
            """
            SELECT id FROM orders o JOIN items i ON o.id=i.order_id
            GROUP BY id HAVING sum(share_cents) <> paid_cents
        """
        ).fetchall()
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM orders")


def test_api_and_year_boundary():
    with TestClient(app) as client:
        assert client.get("/health").json() == {"status": "ok"}
        result = client.post("/analyze", json={"question": CASES[3].question}).json()
        assert grade(CASES[3], result) == "通过"
        assert client.post("/analyze", json={"question": ""}).status_code == 422
    plan = rule_plan("上个月客单价是多少？", date(2027, 1, 1))
    result = execute(plan)
    assert result["time_range"]["start"] == "2026-12-01"
    assert result["time_range"]["end_exclusive"] == "2027-01-01"
    assert result["data"][0]["value"] is None
    assert result["warnings"]


def test_truncation_and_rank_order(monkeypatch):
    ranking = CASES[6]
    result = analyze(ranking.question)
    result["data"].reverse()
    assert grade(ranking, result) == "结果错误"
    monkeypatch.setattr(get_settings(), "query_max_rows", 2)
    assert grade(ranking, analyze(ranking.question)) == "结果截断"


def test_category_count_and_missing_month():
    result = analyze("2026年9月各商品类别支付订单量是多少")
    assert {row["group"]: row["value"] for row in result["data"]} == {"图书": 4, "食品": 4}
    missing = analyze("查一下支付订单量")
    assert missing["status"] == "clarify" and missing["sql"] is None


def test_equivalent_single_region_does_not_hide_other_errors():
    case = next(c for c in CASES if c.key == "Q08")
    plan = Plan(action="query", month="2026-09", metric="average", region="福建", group="region")
    result = execute(plan)
    score = evaluate.score_result(case, result)
    assert score["strict_verdict"] == "结果错误" and score["verdict"] == "通过"
    for rows in (
        [],
        result["data"] * 2,
        [{"group": "浙江", "value": "60.01"}],
        [{"group": "福建", "value": "60.00"}],
    ):
        assert evaluate.score_result(case, dict(result, data=rows))["verdict"] == "结果错误"
    result["plan"]["region"] = "浙江"
    assert evaluate.score_result(case, result)["verdict"] == "地区筛选错误"


def test_empty_region_group_is_not_a_null_total():
    case = next(c for c in CASES if c.key == "Q08")
    empty = replace(case, region="上海", expected=[("合计", None)])
    plan = Plan(action="query", month="2026-09", metric="average", region="上海")
    assert evaluate.score_result(empty, execute(plan))["verdict"] == "通过"
    grouped = execute(plan.model_copy(update={"group": "region"}))
    assert grouped["data"] == []
    assert evaluate.score_result(empty, grouped)["verdict"] == "结果错误"


@pytest.mark.parametrize(
    "phrase, action",
    [
        ("9月净额", "clarify"),
        ("订单8九月净销售额", "clarify"),
        ("9月扣除8月退款后", "clarify"),
        ("9月扣除去年9月退款后", "clarify"),
        ("9月实付减当月全部退款", "query"),
        ("上个月实付减上个月退回的钱", "query"),
        ("9月扣除九月实际发生的所有退款", "query"),
        ("扣除2026年9月的退款", "query"),
        ("支付订单减去后续退款", "unsupported"),
    ],
)
def test_refund_evidence(phrase, action):
    plan = Plan(action="query", metric="net", month="2026-09", order_id=8)
    result = check_refund_period(phrase, plan, date.fromisoformat(AS_OF))
    assert result.action == action
    if action == "query":
        assert result == plan


def test_replay_retains_raw_failure_and_identifies_guard():
    case = next(c for c in CASES if c.key == "R04")
    response = Plan(action="query", metric="net", month="2026-09").model_dump_json()
    report = dict(
        as_of=AS_OF,
        planned=1,
        mode="model",
        cases=[dict(id=case.key, question=case.question, model_response=response)],
    )
    (row,) = replay(report)
    assert row[1:4] == ("行为不符", "行为不符", "通过")
    report["planned"] = 2
    with pytest.raises(ValueError):
        list(replay(report))


@pytest.mark.parametrize(
    "content,verdict",
    [
        ('{"action":"query","metric":"sales","month":"2026-09"}', "通过"),
        ('{"action":"query","metric":"sales","month":"2026-08"}', "月份或指标错误"),
        ('{"action":"query","metric":"sales","month":"2026-09","sql":"SELECT 1"}', "模型响应格式错误"),
        ("bad json", "模型响应格式错误"),
        (None, "ReadTimeout"),
    ],
)
def test_model_via_mock_transport(content, verdict):
    def respond(request):
        body = json.loads(request.content)
        assert body["messages"][-1]["content"] == CASES[0].question
        assert "395.01" not in request.content.decode()
        if content is None:
            raise httpx.ReadTimeout("timeout")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    settings = Settings(
        _env_file=None, model_url="https://example.invalid/chat/completions", model_name="mock"
    )
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert run_case(CASES[0], client, settings)["verdict"] == verdict


@pytest.fixture
def qwen(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    settings = Settings(
        _env_file=None,
        model_url="https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
        model_name="qwen-plus",
        model_api_key="local-test-value",
    )
    monkeypatch.setattr(evaluate, "get_settings", lambda: settings)
    return settings


@pytest.mark.parametrize("suffix", ["", "/", "/chat/completions"])
def test_bailian_base_url(suffix):
    base = "https://demo.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"
    settings = Settings(_env_file=None, model_url=base + suffix)
    assert settings.model_url == base + "/chat/completions"


def test_missing_bailian_config(qwen):
    qwen.model_api_key = None
    assert "API_KEY" in evaluate.model_config_error(qwen)
    qwen.model_url = qwen.model_url.replace("demo", "{WorkspaceId}")
    assert "WorkspaceId" in evaluate.model_config_error(qwen)


def test_ark_activation_retries_only_rejected_requests(monkeypatch):
    delays = []
    monkeypatch.setattr(evaluate, "sleep", delays.append)
    answers = iter(
        [{"service_code": "ModelNotOpen"}, {"verdict": "通过"}, {"service_code": "AccessDenied"}]
    )
    monkeypatch.setattr(evaluate, "run_case", lambda *args: next(answers))
    result = evaluate.run_after_activation(CASES[0], None, None, "prompt", True)
    assert result == {"verdict": "通过", "activation_errors": ["ModelNotOpen"]}
    assert evaluate.run_after_activation(CASES[1], None, None, "prompt", True) == {
        "service_code": "AccessDenied"
    }
    assert delays == [1]


def test_resume_reuses_even_incorrect_answers_and_rejects_different_model():
    records = [{"id": "Q01", "verdict": "结果错误"}, {"id": "Q02", "failure_stage": "service"}]
    report = dict(
        cases=records,
        dataset_id=evaluate.fingerprint(CASES),
        planner="mock",
        as_of=AS_OF,
        system_prompt="p",
        temperature=0,
        guard_enabled=True,
    )
    assert evaluate.resume_prefix(report, CASES, "mock", "p", True) == records[:1]
    with pytest.raises(ValueError):
        evaluate.resume_prefix(report, CASES, "other", "p", True)
    with pytest.raises(ValueError):
        evaluate.resume_prefix(report, CASES, "mock", "new", True)


def test_smoke_preserves_run_history(qwen, monkeypatch, tmp_path):
    requests = []

    def respond(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer local-test-value"
        assert json.loads(request.content)["enable_thinking"] is False
        return httpx.Response(
            200,
            json={
                "model": "qwen-plus-mock",
                "id": "mock-response-id",
                "usage": {"total_tokens": 123},
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {"action": "query", "metric": "sales", "month": "2026-09"}
                            )
                        }
                    }
                ],
            },
        )

    monkeypatch.setattr(
        httpx.HTTPTransport, "handle_request", lambda self, request: respond(request)
    )
    for _ in range(2):
        assert evaluate.main(["--smoke"]) == 0
    assert len(requests) == 2
    outputs = tmp_path / "outputs"
    assert not (outputs / "model.json").exists()
    assert len(list(outputs.glob("runs/*/report.json"))) == 2
    raw = (outputs / "smoke.json").read_text(encoding="utf-8")
    assert "local-test-value" not in raw
    record = json.loads(raw)["cases"][0]
    assert record["usage"]["total_tokens"] == 123
    assert record["served_model"] == "qwen-plus-mock"
    assert record["result"]["data"][0]["value"] == "395.01"


def test_model_batch_stops_after_auth_error(qwen, monkeypatch, tmp_path):
    def unauthorized(self, request):
        return httpx.Response(401)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", unauthorized)
    assert evaluate.main(["--model"]) == 1
    report = json.loads((tmp_path / "outputs/model.json").read_text(encoding="utf-8"))
    assert len(report["cases"]) == 1
    assert report["planned"] == 15
    assert report["cases"][0]["failure_stage"] == "service"
    assert report["cases"][0]["verdict"] == "HTTP 401"
    assert report["stop_reason"]


def test_model_batch_isolates_failures(qwen, monkeypatch, tmp_path):
    def respond(self, request):
        question = json.loads(request.content)["messages"][-1]["content"]
        plan = rule_plan(question, date.fromisoformat(AS_OF))
        if question == CASES[1].question:
            plan.month = "2026-08"
        content = plan.model_dump_json() if question != CASES[2].question else "{}"
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    assert evaluate.main(["--model"]) == 1
    report = json.loads((tmp_path / "outputs/model.json").read_text(encoding="utf-8"))
    assert len(report["cases"]) == 15
    assert report["cases"][1]["failure_stage"] == "answer"
    assert report["cases"][2]["failure_stage"] == "format"
    assert report["cases"][2]["validation_errors"]
    assert report["cases"][-1]["verdict"] == "通过"

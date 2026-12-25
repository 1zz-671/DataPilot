"""Reproducible assessment tests with an isolated archive and an in-memory judge."""
import json
import httpx
import pytest
from fastapi.testclient import TestClient

from datapilot import quality_api, workspace as ws
from datapilot.config import Settings
from datapilot.main import app
from datapilot.planner import Plan
from datapilot.quality import diagnose, reference

URL = "/api/quality/sample/Q01"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROOT", tmp_path / "workspace")
    monkeypatch.setattr(ws, "ARCHIVES", tmp_path / "runs")
    monkeypatch.setattr(
        ws,
        "get_settings",
        lambda: Settings(
            _env_file=None,
            model_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
            model_api_key="test-only",
        ),
    )

    def offline(*args):
        raise AssertionError("unexpected external call")

    monkeypatch.setattr(quality_api, "model_response", offline)
    c = ws.builtins["Q01"]
    row = ws.run_case(c, None, None)
    row.update(
        model_response=json.dumps(row["result"]["plan"]),
        served_model="private-example",
        response_id="trace-example",
        note="do not pass this",
        total_ms=10,
    )
    ws.write(
        ws.ARCHIVES / "sample" / "report.json",
        dict(
            mode="model",
            run_id="sample",
            suite="dev",
            dataset_id=ws.suites["dev"],
            planner="qwen-plus",
            cases=[row],
        ),
    )
    with TestClient(app) as client:
        yield client


def test_unbiased_material_and_isolated_labels(client):
    data = client.get(URL).json()
    prompt = json.dumps(data["material"])
    for token in (
        "verdict",
        "private-example",
        "trace-example",
        "do not pass this",
        "test-only",
        "elapsed_ms",
    ):
        assert token not in prompt
    assert data["material"]["reference"]["month"] == "2026-09"
    assert data["material"]["final"]["data"][0]["value"] == "395.01"
    body = dict(evidence_id=data["evidence_id"], reviewer="A", label="通过", reason="金额符合")
    assert client.post(URL + "/labels", json=body).status_code == 200
    assert (
        client.post(URL + "/labels", json={**body, "reviewer": "B", "label": "不确定"}).status_code
        == 200
    )
    assert client.get(URL).json() == data
    state = client.get("/api/workspace").json()
    labels = state["assessments"]["sample/Q01"]
    assert labels["A"]["label"] == "通过" and labels["B"]["label"] == "不确定"
    assert state["runs"][0]["rows"][0]["verdict"] == "通过"
    assert state["runs"][0]["rows"][0]["evidence_id"] == data["evidence_id"]
    for change in ({"reviewer": "C"}, {"reason": "  "}, {"label": "x"}):
        assert client.post(URL + "/labels", json={**body, **change}).status_code == 422
    assert client.post(URL + "/labels", json={**body, "evidence_id": "old"}).status_code == 409


def test_judge_confirmation_contract_and_cache(client, monkeypatch):
    seen = []

    def fake(client, settings, case, prompt):
        seen.append((settings.model_name, json.loads(case.question), prompt))
        content = json.dumps({"label": "通过", "reason": "金额为 395.01"})
        return {
            "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
            "usage": {"total_tokens": 520},
        }

    monkeypatch.setattr(quality_api, "model_response", fake)
    data = client.get(URL).json()
    query = {"provider": "deepseek", "evidence_id": data["evidence_id"]}
    assert client.post(URL + "/judge", json=query).status_code == 422
    assert client.post(URL + "/judge", json={**query, "confirm": False}).status_code == 422
    query["confirm"] = True
    assert client.post(URL + "/judge", json={**query, "evidence_id": "old"}).status_code == 409
    assert seen == []
    initial = client.post(URL + "/judge", json=query).json()
    assert not initial["cached"] and initial["tokens"] == 520
    assert client.post(URL + "/judge", json=query).json()["cached"]
    assert len(seen) == 1 and seen[0][1] == data["material"]
    assert not client.post(URL + "/judge", json={**query, "provider": "qwen"}).json()["cached"]
    assert len(seen) == 2
    assert client.get(URL).json() == data
    assert "test-only" not in client.get("/api/workspace").text


@pytest.mark.parametrize(
    "invalid", [None, "not json", '{"label":"通过"}', '{"label":"OK","reason":"test"}']
)
def test_judge_error_is_not_a_negative_label(client, monkeypatch, invalid):
    def fake(*args):
        if invalid is None:
            raise httpx.ReadTimeout("private-error")
        return {"choices": [{"message": {"content": invalid}}]}

    monkeypatch.setattr(quality_api, "model_response", fake)
    response = client.post(
        URL + "/judge",
        json={
            "confirm": True,
            "provider": "qwen",
            "evidence_id": client.get(URL).json()["evidence_id"],
        },
    )
    assert response.status_code == 502 and "private-error" not in response.text
    assert client.get("/api/workspace").json()["assessments"] == {}


def test_guard_diagnostic_queries_are_not_final_tool_calls():
    c = ws.builtins["R04"]
    row = {
        "question": c.question,
        "expected_action": c.status,
        "expected_metric_or_reason": c.metric,
    }
    plan = Plan(action="query", metric="net", month="2026-09")
    ws.evaluate_plan(c, row, plan, True)
    assert [t["purpose"] for t in row["tool_calls"]] == ["diagnostic"]
    audit = diagnose(row, c)
    assert audit["corrected"] and audit["decision"] == "无需调用"
    raw = ws.offline(c, {**row, "id": c.key, "model_response": plan.model_dump_json()}, False)
    assert diagnose(raw, c)["decision"] == "误调"
    assert raw["tool_calls"][0]["purpose"] == "final"


def test_argument_mismatch_and_unknown_origin(client):
    row = client.get("/api/runs/sample").json()["cases"][0]
    c = ws.builtins["Q01"]
    assert diagnose(row, c)["args_ok"]
    assert diagnose(row, None)["args_ok"] is None
    row["result"]["plan"]["order_id"] = 7
    del row["tool_calls"]
    result = diagnose(row, c)
    assert result["origin"] == "归档还原" and not result["args_ok"]
    assert result["diff"] == [{"field": "订单号", "expected": None, "actual": 7}]
    row["question"] = "已变更的题目"
    assert "order_id" not in reference(row, c)


def test_missing_and_invalid_tool_calls():
    row = {
        "expected_action": "query",
        "verdict": "模型响应格式错误",
        "failure_stage": "format",
        "model_response": '{"action":"query","metric":"net"}',
    }
    result = diagnose(row)
    assert result["decision"] == "漏调" and result["reason"] == "查询缺少月份"
    row["model_response"] = '{"action":"query","month":"2026-09","metric":"net","group":"day"}'
    assert "只支持合计" in diagnose(row)["reason"]
    assert not diagnose({**row, "failure_stage": "service"})["eligible"]

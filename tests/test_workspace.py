"""Local dashboard integration tests. Never use live model services or user files."""
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient
import pytest

from datapilot import evaluate, workspace as ws
from datapilot.config import Settings
from datapilot.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROOT", tmp_path / "workspace")
    monkeypatch.setattr(ws, "ARCHIVES", tmp_path / "runs")
    monkeypatch.setattr(ws, "active", {})
    settings = Settings(
        _env_file=None,
        model_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model_api_key="test-fixture-only",
    )
    monkeypatch.setattr(ws, "get_settings", lambda: settings)

    def no_network(*args):
        raise AssertionError("Unexpected model request")

    monkeypatch.setattr(evaluate, "model_response", no_network)
    with TestClient(app) as client:
        yield client


def wait_for(client, key):
    deadline = monotonic() + 6
    while monotonic() < deadline:
        runs = client.get("/api/workspace").json()["runs"]
        r = next(r for r in runs if r["id"] == key)
        if r["status"] not in ("running", "stopping"):
            return r
        sleep(0.03)
    raise AssertionError("Job timed out")


def submit(client, **kw):
    response = client.post("/api/jobs", json={"name": "test", **kw})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def test_workspace_assets_and_version(client):
    assert "DataPilot" in client.get("/").text
    for asset in ("/style.css", "/app.js", "/experiment.js", "/experiment.css"):
        assert client.get(asset).status_code == 200
    state = client.get("/api/workspace").json()
    assert len(state["cases"]) == 105 and state["runs"] == []
    assert client.get("/openapi.json").json()["info"]["version"] == "1.3.0"
    assert client.get("/.env").status_code == 404
    assert (
        client.post("/api/jobs", json={}, headers={"origin": "https://example.com"}).status_code
        == 403
    )


def test_case_crud_and_versions(client):
    body = {
        "question": "本月销售额",
        "topic": "销售",
        "plan": {"action": "query", "metric": "sales", "month": "2026-09"},
    }
    c = client.post("/api/cases", json=body).json()
    assert c["expected"] == [["合计", "395.01"]]
    key = c["key"]
    changed = client.post(
        "/api/cases", json={**body, "key": key, "plan": {"action": "clarify", "reason": "month"}}
    )
    assert changed.json()["status"] == "clarify"
    assert client.post("/api/cases", json={**body, "key": "Q01"}).status_code == 409
    assert client.delete("/api/cases/Q01").status_code == 404
    assert client.delete("/api/cases/" + key).status_code == 200
    version = {"name": "refund-v4", "text": "明示退款时间"}
    assert client.post("/api/prompts", json=version).status_code == 200
    assert client.post("/api/prompts", json=version).status_code == 409
    assert client.post("/api/prompts", json={**version, "name": "suite-v0.3"}).status_code == 409
    assert client.get("/api/workspace").json()["prompts"]["refund-v4"] == version["text"]


def test_model_job_snapshot_survives_edits_and_replay(client, monkeypatch):
    plan = {"action": "query", "metric": "sales", "month": "2026-09"}
    case = client.post(
        "/api/cases", json={"question": "9月支付金额", "topic": "核对", "plan": plan}
    ).json()
    received = []

    def fake_response(client, settings, c, prompt):
        received.append((settings.model_name, c.key, prompt))
        return {
            "choices": [
                {"message": {"content": '{"action":"query","metric":"sales","month":"2026-09"}'}}
            ]
        }

    monkeypatch.setattr(evaluate, "model_response", fake_response)
    key = submit(client, kind="online", suite="custom", ids=[case["key"]])
    run = wait_for(client, key)
    assert run["status"] == "complete" and not run["matched"]
    assert run["rows"][0]["topic"] == "核对"
    assert run["rows"][0]["verdict"] == "通过"
    assert client.delete("/api/cases/" + case["key"]).is_success
    replay = wait_for(client, submit(client, kind="replay", source=key))
    assert replay["status"] == "complete" and replay["usage"] is None
    assert replay["rows"][0]["signature"] == run["rows"][0]["signature"]
    assert received == [("qwen-plus", case["key"], ws.SUITE_PROMPT)]
    assert "test-fixture-only" not in client.get("/api/runs/" + key).text


def test_guard_ablation_and_reviews(client):
    case = ws.builtins["R04"]
    row = dict(
        id=case.key,
        question=case.question,
        history=[],
        expected_action=case.status,
        expected_metric_or_reason=case.metric,
        expected_rows=[],
        total_ms=100,
        model_response='{"action":"query","metric":"net","month":"2026-09"}',
        verdict="通过",
    )
    report = dict(
        run_id="example",
        mode="model",
        planner="qwen-plus",
        guard_enabled=True,
        suite="dev",
        dataset_id=ws.suites["dev"],
        system_prompt=ws.SUITE_PROMPT,
        prompt_version="suite-v0.3",
        temperature=0,
        cases=[row],
    )
    path = ws.ARCHIVES / "example" / "report.json"
    ws.write(path, report)
    before = path.read_bytes()
    assert not client.get("/api/workspace").json()["runs"][0]["matched"]
    replay = wait_for(client, submit(client, kind="replay", source="example", guard=False))
    assert replay["rows"][0]["verdict"] == "行为不符"
    key = replay["id"]
    review = {"state": "已定位", "note": "退款月份缺失"}
    assert client.post(f"/api/reviews/{key}/R04", json=review).is_success
    assert client.get("/api/workspace").json()["reviews"][key + "/R04"] == review
    assert client.post(f"/api/reviews/{key}/BAD", json=review).status_code == 404
    restored = wait_for(client, submit(client, kind="replay", source=key))
    assert restored["rows"][0]["verdict"] == "通过"
    assert restored["rows"][0]["guard"] and not restored["matched"]
    assert before == path.read_bytes()
    ws.write(path, {**report, "dataset_id": "changed"})
    assert (
        client.post("/api/jobs", json=dict(name="run", kind="replay", source="example")).status_code
        == 409
    )


def test_concurrent_and_cancel(client, monkeypatch):
    started, finish = Event(), Event()

    def fake(*args):
        started.set()
        assert finish.wait(5)
        return {"choices": [{"message": {"content": "wrong format"}}]}

    monkeypatch.setattr(evaluate, "model_response", fake)
    key = submit(client, kind="online", ids=["Q01", "Q02"])
    try:
        assert started.wait(3)
        assert client.post("/api/jobs", json=dict(kind="online", name="next")).status_code == 409
        assert client.post(f"/api/jobs/{key}/cancel").is_success
        assert client.get("/api/workspace").json()["runs"][0]["status"] == "stopping"
    finally:
        finish.set()
    run = wait_for(client, key)
    assert run["status"] == "cancelled" and len(run["rows"]) == 1
    assert client.post(f"/api/jobs/{key}/cancel").status_code == 409


def test_format_replay_and_changed_snapshot(client, monkeypatch):
    monkeypatch.setattr(
        evaluate, "model_response", lambda *args: {"choices": [{"message": {"content": "invalid"}}]}
    )
    key = submit(client, kind="online", ids=["Q01"])
    original = wait_for(client, key)
    replay = wait_for(client, submit(client, kind="replay", source=key))
    assert original["rows"][0]["verdict"] == replay["rows"][0]["verdict"] == "模型响应格式错误"
    path = ws.ROOT / "jobs" / (key + ".json")
    report = ws.read(path)
    report["snapshot"][0]["question"] = "changed"
    ws.write(path, report)
    assert (
        client.post("/api/jobs", json=dict(kind="replay", source=key, name="test")).status_code
        == 409
    )

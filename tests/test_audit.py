"""Frozen judge audit. All writes use pytest temp directories and fake responses."""
from copy import deepcopy
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from datapilot import audit, workspace as ws
from datapilot.audit_metrics import agreement, summarize
from datapilot.main import app
from datapilot.quality import JUDGE_PROMPT, RUBRIC, digest


@pytest.fixture
def study(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROOT", tmp_path / "workspace")
    monkeypatch.setattr(ws, "ARCHIVES", tmp_path / "runs")
    monkeypatch.setattr(ws, "get_settings", lambda: None)
    monkeypatch.setattr(ws, "provider_settings", lambda _, p: SimpleNamespace(model_name=p))
    monkeypatch.setattr(ws, "model_config_error", lambda _: None)

    def no_call(*args):
        raise AssertionError("unexpected external call")

    monkeypatch.setattr(audit, "model_response", no_call)
    cases = [ws.builtins[k] for k in ("Q01", "Q02", "Q03", "Q08")]
    raw = [ws.run_case(c, None, None) for c in cases]
    raw[-1]["verdict"] = "行为不符"
    report = dict(
        run_id="demo", provider="qwen", suite="dev", dataset_id=ws.suites["dev"], cases=raw
    )
    selected = audit.sample_run(report, "base", audit.Counter())
    plan = dict(
        version=audit.VERSION, rubric=RUBRIC, rubric_hash=digest(JUDGE_PROMPT), rows=selected
    )
    audit.save_plan(plan)
    return plan


def test_frozen_sampling_and_controls(study):
    rows = study["rows"]
    assert len(rows) == 5 and all(r["judges"] == ["deepseek", "doubao"] for r in rows)
    control = next(r for r in rows if r["kind"] == "control")
    original = next(r for r in rows if r["kind"] == "original" and r["case"] == control["case"])
    assert original["rule"] == "通过" and control["rule"] == "失败"
    actual = control["material"]["final"]["data"][0]["value"]
    expected = original["material"]["final"]["data"][0]["value"]
    assert audit.Decimal(actual) - audit.Decimal(expected) == audit.Decimal("0.01")
    assert original["material"]["expected_rows"] == control["material"]["expected_rows"]
    assert original["evidence_id"] != control["evidence_id"]
    corrupted = deepcopy(study)
    corrupted["rows"][0]["judges"] = ["qwen", "doubao"]
    with pytest.raises(ValueError):
        audit.validate_plan(corrupted)
    with pytest.raises(ValueError):
        audit.save_plan(corrupted)


def test_spend_limit_resume_and_no_verdict_leakage(study, monkeypatch):
    calls = []

    def fake(client, config, case, prompt):
        m = json.loads(case.question)
        assert prompt == JUDGE_PROMPT
        assert not set(m) & {
            "rule",
            "verdict",
            "provider",
            "sample",
            "judges",
            "kind",
            "arm",
            "slots",
        }
        calls.append(config.model_name)
        return {"choices": [{"message": {"content": '{"label":"失败","reason":"测试"}'}}]}

    monkeypatch.setattr(audit, "model_response", fake)
    with pytest.raises(ValueError):
        audit.run(study, 9)
    assert not calls
    audit.run(study, 10)
    audit.run(study, 0)
    assert len(calls) == 10 and set(calls) == {"deepseek", "doubao"}
    stats = summarize(study, audit.read_votes(study))
    assert stats["rule"]["n"] == 8
    assert stats["failed_controls"] == 1 and stats["by_provider"]["deepseek"]["flips"] == 0


def test_incomplete_response_not_counted(study, monkeypatch):
    monkeypatch.setattr(
        audit, "model_response", lambda *args: {"choices": [{"message": {"content": "oops"}}]}
    )
    with pytest.raises(RuntimeError):
        audit.run(study, 10)
    assert audit.read_votes(study) == {}
    assert summarize(study, {})["rule"]["missing"] == 8


def test_masked_seats_and_adjudication(study):
    client = TestClient(app)
    prefix = "/api/audit"
    first = client.get(prefix + "/blind/A").json()["rows"][0]
    sid = first["sample"]
    body = {
        "evidence_id": first["evidence_id"],
        "revision": first["revision"],
        "label": "不确定",
        "reason": "私人标注理由",
    }
    assert client.post(prefix + "/blind/A/" + sid, json=body).is_success
    assert client.post(prefix + "/blind/A/" + sid, json=body).status_code == 409
    other = client.get(prefix + "/blind/B")
    assert "私人标注理由" not in other.text
    assert all(
        set(r) == {"sample", "material", "evidence_id", "mine", "revision"}
        for r in other.json()["rows"]
    )
    assert client.post(prefix + "/resolve/" + sid, json=body).status_code == 409
    assert client.post(
        prefix + "/blind/B/" + sid, json={**body, "label": "通过", "reason": "符合要求"}
    ).is_success
    review = client.get(prefix + "/review/" + sid).json()
    assert review["human"] == "待裁决"
    final = {**body, "revision": review["revision"], "label": "失败", "reason": "复核依据"}
    assert client.post(prefix + "/resolve/" + sid, json=final).is_success
    assert client.post(prefix + "/resolve/" + sid, json=final).status_code == 409
    assert client.get(prefix + "/review/" + sid).json()["human"] == "已裁决"
    updated = client.get(prefix + "/blind/A").json()["rows"][0]
    assert client.post(
        prefix + "/blind/A/" + sid, json={**body, "revision": updated["revision"], "label": "通过"}
    ).is_success
    reviewed = client.get(prefix + "/review/" + sid).json()
    assert "final" not in reviewed["slots"] and reviewed["human"] == "双标一致"
    assert client.get(prefix + "/blind/C").status_code == 422
    assert client.get(prefix + "/review/unknown").status_code == 404
    assert client.get(prefix, headers={"origin": "https://example.org"}).status_code == 403
    assert client.get(prefix).json()["stats"]["human_pair"]["n"] == 1


def test_agreement_counts_only_decisive_pairs():
    stats = agreement([("通过", "通过"), ("失败", "失败"), ("通过", "失败"), (None, "失败"), ("不确定", "失败")])
    assert stats == dict(matrix=[1, 1, 0, 1], n=3, same=2, missing=1, uncertain=1, kappa=0.4)
    assert agreement([])["kappa"] is None
    assert agreement([("失败", "失败")])["kappa"] is None


def test_missing_order_counterexample():
    # TT03 has only one August payment in the snapshot. Both plans initially look correct.
    actual = dict(action="query", month="2026-08", metric="sales", group="all")
    m = dict(
        reference=dict(actual, order_id=1),
        expected_rows=[["合计", "90.00"]],
        final=dict(plan=actual, data=[dict(group="合计", value="90.00")]),
    )
    result = audit.replay_missing_order(m)
    assert result["before"] == ["90.00", "90.00"]
    assert result["after"] == ["90.00", "115.00"]
    assert audit.replay_missing_order(m) == result
    assert audit.replay_missing_order(audit.money_control(m)) is None
    actual["order_id"] = 1
    assert audit.replay_missing_order(m) is None


def test_missing_study_is_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROOT", tmp_path)
    client = TestClient(app)
    assert client.get("/api/audit").json() == {"ready": False}
    assert client.get("/api/audit/blind/A").status_code == 404
    for path in ("/blind.html", "/blind.js", "/audit.css", "/audit.js"):
        assert client.get(path).status_code == 200

"""Isolated V1.2 experiment, with no external model calls."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from datapilot import experiment as exp, workspace as ws
from datapilot.regression import paired_p, compare_pair
from datapilot.candidate import CANDIDATE, VERSION


def test_exact_paired_test():
    assert paired_p(0, 0) == 1
    assert paired_p(8, 1) == paired_p(1, 8) == 0.0390625
    assert paired_p(5, 0) == 0.0625
    assert paired_p(1, 1) == 1


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "ROOT", tmp_path / "ws")
    monkeypatch.setattr(ws, "ARCHIVES", tmp_path / "runs")
    monkeypatch.setattr(exp, "get_settings", lambda: None)
    monkeypatch.setattr(exp, "provider_settings", lambda _, p: SimpleNamespace(model_name=p))
    monkeypatch.setattr(exp, "model_config_error", lambda _: None)
    # Small but complete versions of both splits, for offline end-to-end checks.
    for split in ("dev", "test"):
        monkeypatch.setitem(ws.SUITES, split, ws.SUITES[split][:2])
        monkeypatch.setitem(ws.suites, split, ws.fingerprint(ws.SUITES[split]))
    calls = []

    def fake(c, client, settings, prompt, guard):
        calls.append((settings.model_name, c.key))
        row = dict(
            id=c.key,
            question=c.question,
            history=c.history,
            expected_action=c.status,
            expected_month=c.month if c.status == "query" else None,
            expected_group=c.group if c.status == "query" else None,
            expected_metric_or_reason=c.metric,
            expected_rows=c.expected,
            topic=c.topic,
            served_model=settings.model_name,
            model_response='{"action":"clarify","reason":"month"}',
        )
        return {**ws.offline(c, row, guard), "served_model": settings.model_name}

    monkeypatch.setattr(exp, "run_case", fake)
    for suite in exp.SUITE_ORDER:
        for provider in exp.PROVIDERS:
            name = provider + "-" + suite
            config = SimpleNamespace(model_name=provider)
            report = exp.start_job({"suite": suite, "provider": provider}, config)
            report.update(
                run_id=name,
                system_prompt=ws.SUITE_PROMPT,
                prompt_version="suite-v0.3",
                status="complete",
                cases=[fake(c, None, config, ws.SUITE_PROMPT, True) for c in ws.SUITES[suite]],
            )
            ws.write(ws.ARCHIVES / name / "report.json", report)
    calls.clear()
    return calls


def test_budget_dry_run_and_resume(isolated):
    plan = exp.prepare()
    assert not isolated
    with pytest.raises(ValueError, match="超过指定上限"):
        exp.run_experiment(plan, 11)
    assert not isolated
    exp.run_experiment(plan, 12)
    assert len(isolated) == 12
    exp.run_experiment(exp.prepare(), 0)
    assert len(isolated) == 12
    assert len(exp.verified_metrics(plan)["batches"]) == 6
    assert not ws.workspace()["experiment"]["errors"]
    assert all(not r["matched"] for r in ws.workspace()["runs"] if r["prompt"] == VERSION)
    assert ws.workspace()["prompts"][VERSION] == CANDIDATE


def test_mismatched_candidate_rejected(isolated):
    plan = exp.prepare()
    exp.run_experiment(plan, 12)
    job = plan["jobs"][0]
    base = ws.find_report(job["baseline_id"])
    old = ws.summary(base)
    candidate = ws.read(exp.job_paths(job))
    for update in (
        {"guard_enabled": False},
        {"temperature": 1},
        {"system_prompt": "changed"},
        {"status": "running"},
        {"planner": "different"},
        {"kind": "replay"},
        {"planned": 10},
        {"dataset_id": "old"},
        {"cases": candidate["cases"][:1]},
    ):
        invalid = {**candidate, **update}
        with pytest.raises(ValueError):
            compare_pair(base, invalid, old, ws.summary(invalid))
    altered = deepcopy(candidate)
    altered["cases"][0]["question"] = "已修改"
    with pytest.raises(ValueError, match="不一致"):
        compare_pair(base, altered, old, ws.summary(altered))
    changed = {**base, "name": "mutated"}
    with pytest.raises(ValueError, match="基线"):
        compare_pair(changed, candidate, old, ws.summary(candidate))


def test_service_failure_retains_success_and_blocks_holdout(isolated, monkeypatch):
    plan = exp.prepare()
    fake = exp.run_case
    target = ws.SUITES["dev"][1].key

    def failing(c, client, settings, prompt, guard):
        if settings.model_name == "qwen" and c.key == target:
            return {"failure_stage": "service", "verdict": "HTTP 429"}
        return fake(c, client, settings, prompt, guard)

    monkeypatch.setattr(exp, "run_case", failing)
    with pytest.raises(RuntimeError, match="服务中断"):
        exp.run_experiment(plan, 12)
    assert not any(exp.job_paths(j).exists() for j in plan["jobs"] if j["suite"] == "test")
    assert len(ws.read(exp.job_paths(plan["jobs"][0]))["cases"]) == 1
    monkeypatch.setattr(exp, "run_case", fake)
    exp.run_experiment(exp.prepare(), 7)
    assert len(isolated) == 12 and len(set(isolated)) == 12
    assert len(ws.workspace()["experiment"]["pairs"]) == 6

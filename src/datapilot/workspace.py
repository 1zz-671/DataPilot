"""Local, single-process evaluation workspace. CLI archives stay read-only."""
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from threading import Event, RLock, Thread
from time import monotonic
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from datapilot.benchmark import SUITES, fingerprint
from datapilot.cases import AS_OF, Case
from datapilot.compare import usage_summary
from datapilot.config import get_settings, provider_settings
from datapilot.engine import execute
from datapilot.evaluate import (
    BASELINE_PROMPT,
    PROMPT,
    SUITE_PROMPT,
    evaluate_plan,
    model_config_error,
    run_case,
)
from datapilot.planner import Plan
from datapilot.quality import diagnose, digest, evidence
from datapilot.candidate import VERSION, CANDIDATE
from datapilot.regression import comparison_index


def same_origin(request: Request):
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        raise HTTPException(403, "工作区仅支持同源访问")


router = APIRouter(prefix="/api", dependencies=[Depends(same_origin)])
ROOT = Path("outputs/workspace")
ARCHIVES = Path("outputs/runs")
LOCK = RLock()
active = {}
builtins = {case.key: case for cases in SUITES.values() for case in cases}
prompts = {
    "suite-v0.3": SUITE_PROMPT,
    VERSION: CANDIDATE,
    "clarify-v3": PROMPT,
    "baseline": BASELINE_PROMPT,
}
suites = {name: fingerprint(cases) for name, cases in SUITES.items()}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def library():
    path = ROOT / "library.json"
    return read(path) if path.exists() else {"custom": {}, "prompts": {}, "reviews": {}}


def reports():
    for path in ARCHIVES.glob("*/report.json"):
        try:
            report = read(path)
        except (FileNotFoundError, json.JSONDecodeError):
            continue
        if (
            not isinstance(report, dict)
            or not {"mode", "planner", "cases", "run_id"} <= report.keys()
        ):
            continue
        if report["mode"].startswith("smoke") or report.get("stop_reason"):
            continue
        yield report
    for path in ROOT.glob("jobs/*.json"):
        report = read(path)
        if report["status"] in ("running", "stopping") and report["run_id"] not in active:
            report["status"] = "interrupted"
        elif report["run_id"] in active and active[report["run_id"]].is_set():
            report["status"] = "stopping"
        yield report


def find_report(key):
    for report in reports():
        if report["run_id"] == key:
            return report
    raise HTTPException(404, "找不到实验记录")


def identify(report):
    if report.get("provider"):
        return report["provider"]
    model = report["planner"]
    return (
        "qwen"
        if model.startswith("qwen")
        else ("deepseek" if model.startswith("deepseek") else "doubao")
    )


def reference_cases(report):
    if "snapshot" in report:
        return {c["key"]: from_snapshot(c) for c in report["snapshot"]}
    suite = report.get("suite")
    return builtins if suite in suites and report.get("dataset_id") == suites[suite] else {}


def summary(report):
    key = report["run_id"]
    suite = report.get("suite")
    records = report["cases"]
    provider = identify(report)
    status = report.get("status", "complete")
    kind = report.get("kind", "online")
    matched = (
        status == "complete"
        and kind == "online"
        and suite in suites
        and report.get("dataset_id") == suites[suite]
        and report.get("system_prompt") == SUITE_PROMPT
        and report.get("temperature") == 0
        and report.get("guard_enabled") is True
        and len(records) == len(SUITES[suite])
        and {r["id"] for r in records} == {c.key for c in SUITES[suite]}
    )
    references = reference_cases(report)
    rows = []
    for r in records:
        case = references.get(r["id"])
        material = evidence(r, case, report.get("as_of") or AS_OF)
        identity = [
            r.get(k)
            for k in (
                "question",
                "history",
                "expected_action",
                "expected_metric_or_reason",
                "expected_month",
                "expected_group",
                "expected_rows",
                "reference_sql",
            )
        ]
        identity.append(material["reference"])
        signature = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        rows.append(
            {
                "id": r["id"],
                "question": r["question"],
                "topic": r.get("topic", "历史用例"),
                "signature": signature,
                "audit": diagnose(r, case),
                "evidence_id": digest(material),
                "sample": digest([key, r["id"]])[:8].upper(),
                "verdict": r["verdict"],
                "strict": r.get("strict_verdict", r["verdict"]),
                "ms": r["total_ms"],
                "usage": r.get("usage"),
                "served": r.get("served_model"),
                "guard": bool(r.get("guard")),
                "retry": bool(r.get("activation_errors")),
            }
        )
    usage = usage_summary(provider, rows) if rows and kind == "online" else None
    model = report["planner"]
    return dict(
        id=key,
        provider=provider,
        model="豆包自定义接入点" if model.startswith("ep-") else model,
        name=report.get("name"),
        suite=suite or ("challenge" if "challenge" in key else "legacy"),
        prompt=report.get("prompt_version") or "baseline",
        kind=kind,
        status=status,
        planned=report.get("planned", len(rows)),
        rows=rows,
        usage=usage,
        matched=matched,
        guard_enabled=report.get("guard_enabled"),
        error=report.get("stop_reason"),
        source=report.get("source"),
    )


@router.get("/workspace")
def workspace():
    with LOCK:
        state = library()
        runs = sorted(reports(), key=lambda r: r["run_id"], reverse=True)
        versions = {**prompts, **state["prompts"]}
        for report in runs:
            if report.get("prompt_version") and report.get("system_prompt"):
                versions.setdefault(report["prompt_version"], report["system_prompt"])
        cases = [dict(**asdict(c), suite=name) for name, cs in SUITES.items() for c in cs]
        cases.extend(dict(**v, suite="custom") for v in state["custom"].values())
        summaries = [summary(r) for r in runs]
        return dict(
            cases=cases,
            runs=summaries,
            experiment=comparison_index(runs, summaries),
            reviews=state["reviews"],
            assessments=state.get("assessments", {}),
            prompts=versions,
            as_of=AS_OF,
        )


@router.get("/runs/{key}")
def report_detail(key: str):
    with LOCK:
        report = find_report(key)
        return {"cases": report["cases"], "prompt": report.get("system_prompt", "")}


class CaseInput(BaseModel):
    key: str | None = None
    question: str = Field(min_length=1, max_length=500)
    topic: str = Field(min_length=1, max_length=32)
    plan: Plan


@router.post("/cases")
def save_case(body: CaseInput):
    with LOCK:
        state = library()
        key = body.key or "U" + uuid4().hex[:7]
        if body.key and key not in state["custom"]:
            raise HTTPException(409, "内置用例只读，请另存副本")
        plan = body.plan
        result = execute(plan)
        if result["status"] == "error" or result["truncated"]:
            raise HTTPException(422, "请缩小查询范围或检查参考计划")
        case = Case(
            key,
            body.question,
            plan.metric or plan.reason,
            [(v["group"], v["value"]) for v in result["data"]],
            status=plan.action,
            month=plan.month or "2026-09",
            region=plan.region,
            group=plan.group,
            top=plan.top,
            order_id=plan.order_id,
            topic=body.topic,
        )
        state["custom"][key] = asdict(case)
        write(ROOT / "library.json", state)
        return case


@router.delete("/cases/{key}")
def delete_case(key: str):
    with LOCK:
        state = library()
        if key not in state["custom"]:
            raise HTTPException(404, "只能删除自定义用例")
        del state["custom"][key]
        write(ROOT / "library.json", state)
        return {"ok": True}


class Version(BaseModel):
    name: str = Field(min_length=1, max_length=48, pattern=r"^[\w.\-\u4e00-\u9fff]+$")
    text: str = Field(min_length=1, max_length=16000)


@router.post("/prompts")
def save_prompt(body: Version):
    with LOCK:
        state = library()
        if body.name in {
            *prompts,
            *state["prompts"],
            "clarify-v2",
            "__proto__",
            "constructor",
            "prototype",
        }:
            raise HTTPException(409, "版本名称已存在或不可用")
        state["prompts"][body.name] = body.text
        write(ROOT / "library.json", state)
        return {"name": body.name}


class Review(BaseModel):
    state: Literal["待分析", "已定位", "已解决"]
    note: str = Field(max_length=2000, default="")


@router.post("/reviews/{key}/{case_id}")
def review(key: str, case_id: str, body: Review):
    with LOCK:
        if not any(r["id"] == case_id for r in find_report(key)["cases"]):
            raise HTTPException(404, "没有该条评测记录")
        state = library()
        state["reviews"][key + "/" + case_id] = body.model_dump()
        write(ROOT / "library.json", state)
        return body


class Job(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    kind: Literal["online", "replay"]
    provider: Literal["qwen", "deepseek", "doubao"] = "qwen"
    suite: Literal["dev", "test", "custom"] = "dev"
    version: str = "suite-v0.3"
    source: str | None = None
    ids: list[str] = Field(default_factory=list, max_length=200)
    guard: bool = True


def from_snapshot(data):
    return Case(
        **{
            **data,
            "expected": [tuple(r) for r in data["expected"]],
            "history": tuple(tuple(pair) for pair in data["history"]),
        }
    )


def offline(case, old, guard):
    row = {
        k: old[k]
        for k in (
            "id",
            "question",
            "expected_action",
            "expected_metric_or_reason",
            "expected_month",
            "expected_group",
            "expected_rows",
            "reference_sql",
            "model_response",
            "history",
            "validation_errors",
        )
        if k in old
    }
    row["topic"] = case.topic
    start = monotonic()
    if old.get("failure_stage") == "format":
        row.update(failure_stage="format", verdict=old["verdict"], tool_calls=[])
    else:
        evaluate_plan(case, row, Plan.model_validate_json(old["model_response"]), guard)
    row.setdefault("strict_verdict", row["verdict"])
    row["total_ms"] = round((monotonic() - start) * 1000, 2)
    return row


def work(report, cases, previous, settings, stop):
    key = report["run_id"]
    path = ROOT / "jobs" / (key + ".json")
    try:
        with httpx.Client(timeout=30) as client:
            for case in cases:
                if stop.is_set():
                    break
                if previous is not None:
                    row = offline(case, previous[case.key], report["guard_enabled"])
                else:
                    row = run_case(
                        case, client, settings, report["system_prompt"], report["guard_enabled"]
                    )
                row["topic"] = case.topic
                report["cases"].append(row)
                if row.get("failure_stage") == "service":
                    report.update(status="failed", stop_reason=row["verdict"])
                    break
                with LOCK:
                    write(path, report)
        if report["status"] == "running":
            report["status"] = "complete" if len(report["cases"]) == len(cases) else "cancelled"
    except Exception as exc:
        report.update(status="failed", stop_reason=type(exc).__name__)
    finally:
        with LOCK:
            active.pop(key, None)
            write(path, report)


@router.post("/jobs", status_code=202)
def create_job(body: Job):
    with LOCK:
        if active:
            raise HTTPException(409, "已有评测正在执行，请等待完成或停止该任务")
        state = library()
        settings = None
        previous = None
        suite = body.suite
        if body.kind == "replay":
            source = find_report(body.source)
            suite = source.get("suite") or ("challenge" if "challenge" in body.source else "legacy")
            if source.get("status", "complete") != "complete":
                raise HTTPException(409, "请选择已完成的实验")
            previous = {r["id"]: r for r in source["cases"]}
            if "snapshot" in source:
                cases = [from_snapshot(c) for c in source["snapshot"]]
                if source.get("dataset_id") != fingerprint(cases):
                    raise HTTPException(409, "实验快照或数据版本已变化")
            else:
                cases = [builtins[k] for k in previous if k in builtins]
                if suite in suites and source.get("dataset_id") != suites[suite]:
                    raise HTTPException(409, "题库版本已变化")
            if len(cases) != len(previous) or any(
                c.key not in previous
                or c.question != previous[c.key]["question"]
                or tuple(map(tuple, previous[c.key].get("history", []))) != c.history
                for c in cases
            ):
                raise HTTPException(409, "归档用例与题库不一致")
            provider = identify(source)
            model = source["planner"]
            version = source.get("prompt_version") or "baseline"
            prompt = source["system_prompt"]
        else:
            provider = body.provider
            version = body.version
            prompt = workspace()["prompts"].get(version)
            if not prompt:
                raise HTTPException(422, "提示词版本不存在")
            cases = (
                SUITES[suite]
                if suite in SUITES
                else [from_snapshot(c) for c in state["custom"].values()]
            )
            try:
                settings = provider_settings(get_settings(), provider)
                error = model_config_error(settings)
                if error:
                    raise ValueError(error)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            model = settings.model_name
        if body.ids:
            ids = set(body.ids)
            cases = [c for c in cases if c.key in ids]
            if len(cases) != len(ids):
                raise HTTPException(409, "所选用例已变化，请刷新后重选")
        if not cases:
            raise HTTPException(422, "题集为空，请先添加用例")
        key = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:10]
        report = dict(
            run_id=key,
            name=body.name,
            kind=body.kind,
            status="running",
            provider=provider,
            planner=model,
            prompt_version=version,
            system_prompt=prompt,
            suite=suite or "legacy",
            dataset_id=fingerprint(cases),
            guard_enabled=body.guard,
            temperature=0,
            as_of=AS_OF,
            planned=len(cases),
            snapshot=[asdict(c) for c in cases],
            cases=[],
            source=body.source if previous else None,
        )
        write(ROOT / "jobs" / (key + ".json"), report)
        stop = active[key] = Event()
        Thread(target=work, args=(report, cases, previous, settings, stop), daemon=True).start()
        return {"id": key}


@router.post("/jobs/{key}/cancel")
def cancel(key: str):
    with LOCK:
        if key not in active:
            raise HTTPException(409, "任务已结束")
        active[key].set()
        return {"ok": True}

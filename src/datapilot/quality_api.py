"""Local annotations and single-record, opt-in model adjudication."""
from datetime import datetime, timezone
import json
from threading import Lock
from time import monotonic
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from datapilot import workspace as ws
from datapilot.cases import AS_OF, Case
from datapilot.evaluate import model_response
from datapilot.quality import Decision, JUDGE_PROMPT, RUBRIC, digest, evidence

router = APIRouter(prefix="/api/quality", dependencies=[Depends(ws.same_origin)])
judge_lock = Lock()


class Annotation(Decision):
    reviewer: Literal["A", "B"]
    evidence_id: str


class JudgeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    provider: Literal["deepseek", "doubao", "qwen"]
    evidence_id: str
    confirm: Literal[True]


def load_material(key, case_id):
    report = ws.find_report(key)
    if report.get("status", "complete") != "complete":
        raise HTTPException(409, "请选择已完成的实验")
    row = next((r for r in report["cases"] if r["id"] == case_id), None)
    if row is None:
        raise HTTPException(404, "未找到该记录")
    if row.get("failure_stage") == "service":
        raise HTTPException(409, "服务失败记录无法评审")
    case = ws.reference_cases(report).get(case_id)
    return evidence(row, case, report.get("as_of") or AS_OF)


def verified(key, case_id, expected):
    material = load_material(key, case_id)
    if digest(material) != expected:
        raise HTTPException(409, "评测材料有变化，请刷新后重新评审")
    return material


def save(key, case_id, slot, decision, fingerprint, **extra):
    state = ws.library()
    slots = state.setdefault("assessments", {}).setdefault(key + "/" + case_id, {})
    slots[slot] = dict(
        **decision.model_dump(include={"label", "reason"}),
        evidence_id=fingerprint,
        at=datetime.now(timezone.utc).isoformat(),
        **extra
    )
    ws.write(ws.ROOT / "library.json", state)
    return slots[slot]


@router.get("/{key}/{case_id}")
def material(key: str, case_id: str):
    with ws.LOCK:
        data = load_material(key, case_id)
        return {"material": data, "evidence_id": digest(data)}


@router.post("/{key}/{case_id}/labels")
def annotate(key: str, case_id: str, body: Annotation):
    with ws.LOCK:
        verified(key, case_id, body.evidence_id)
        return save(key, case_id, body.reviewer, body, body.evidence_id)


@router.post("/{key}/{case_id}/judge")
def judge(key: str, case_id: str, body: JudgeRequest):
    if not judge_lock.acquire(blocking=False):
        raise HTTPException(409, "已有裁判请求正在执行")
    try:
        with ws.LOCK:
            data = verified(key, case_id, body.evidence_id)
            try:
                settings = ws.provider_settings(ws.get_settings(), body.provider)
            except ValueError as err:
                raise HTTPException(422, "请检查所选裁判的服务地址和密钥配置") from err
            if ws.model_config_error(settings):
                raise HTTPException(422, "裁判配置不完整，请检查本地 .env")
            slot = "judge_" + body.provider
            cache_id = digest([RUBRIC, JUDGE_PROMPT, body.evidence_id, settings.model_name])
            old = ws.library().get("assessments", {}).get(key + "/" + case_id, {}).get(slot, {})
            if old.get("cache_id") == cache_id:
                return dict(**old, cached=True)

        prompt = json.dumps(data, ensure_ascii=False, sort_keys=True)
        question = Case("judge", prompt, "", [])
        start = monotonic()
        try:
            with httpx.Client(timeout=45) as client:
                response = model_response(client, settings, question, JUDGE_PROMPT)
            choice = response["choices"][0]
            if choice.get("finish_reason") not in (None, "stop"):
                raise ValueError("incomplete")
            decision = Decision.model_validate_json(choice["message"]["content"])
            usage = response.get("usage") or {}
            tokens = usage.get("total_tokens") if isinstance(usage, dict) else None
        except httpx.HTTPError as err:
            raise HTTPException(502, "裁判服务请求失败，未计入评审结果") from err
        except (ValueError, TypeError, IndexError, KeyError, AttributeError) as err:
            raise HTTPException(502, "裁判返回内容不符合评审格式，未计入结果") from err

        model = settings.model_name
        with ws.LOCK:
            verified(key, case_id, body.evidence_id)
            result = save(
                key,
                case_id,
                slot,
                decision,
                body.evidence_id,
                cache_id=cache_id,
                rubric=RUBRIC,
                model="豆包自定义接入点" if model.startswith("ep-") else model,
                tokens=tokens if type(tokens) is int and tokens >= 0 else None,
                ms=round((monotonic() - start) * 1000, 2),
            )
            return dict(**result, cached=False)
    finally:
        judge_lock.release()

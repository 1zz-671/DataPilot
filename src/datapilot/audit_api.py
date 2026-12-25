"""Local double review. The blind page never requests the unmasked workspace."""
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from datapilot import workspace as ws
from datapilot.audit import DECISIVE, folder, read_votes, replay_missing_order, validate_plan
from datapilot.audit_metrics import resolve, summarize, verdicts
from datapilot.quality import Decision, digest

router = APIRouter(prefix="/api/audit", dependencies=[Depends(ws.same_origin)])
Seat = Literal["A", "B"]


class HumanInput(Decision):
    evidence_id: str
    revision: str


def state():
    path = folder() / "manifest.json"
    if not path.exists():
        raise HTTPException(404, "没有冻结的评审样本")
    plan = ws.read(path)
    validate_plan(plan)
    path = folder() / "human.json"
    labels = ws.read(path) if path.exists() else {}
    return plan, {
        r["sample"]: labels.get(r["sample"], {}).get("slots", {})
        for r in plan["rows"]
        if labels.get(r["sample"], {}).get("evidence_id") == r["evidence_id"]
    }


def select_row(plan, sample):
    item = next((r for r in plan["rows"] if r["sample"] == sample), None)
    if not item:
        raise HTTPException(404, "样本不存在")
    return item


def revision(slots, role):
    return digest(slots if role == "final" else slots.get(role))


def commit(row, slots, role, body):
    if row["evidence_id"] != body.evidence_id or revision(slots, role) != body.revision:
        raise HTTPException(409, "材料或标注已更新，请刷新")
    if role == "final":
        if resolve(slots)[0] != "待裁决" or body.label not in DECISIVE:
            raise HTTPException(409, "只有存在分歧或不确定的完整双标才可裁决，请给出确定结论")
    else:
        slots.pop("final", None)
    slots[role] = dict(
        label=body.label, reason=body.reason, at=datetime.now(timezone.utc).isoformat()
    )
    path = folder() / "human.json"
    db = ws.read(path) if path.exists() else {}
    db[row["sample"]] = dict(evidence_id=row["evidence_id"], slots=slots)
    ws.write(path, db)
    return {"saved": True}


@router.get("")
def dashboard():
    with ws.LOCK:
        if not (folder() / "manifest.json").exists():
            return {"ready": False}
        plan, labels = state()
        votes = read_votes(plan)
        results = []
        originals = {(r["run"], r["case"]): r for r in plan["rows"] if r["kind"] == "original"}
        for r in plan["rows"]:
            sample = r["sample"]
            slots = labels.get(sample, {})
            status, final = resolve(slots)
            pair = verdicts(r, votes)
            if None in pair:
                outcome = "待评审"
            elif "不确定" in pair:
                outcome = "不确定"
            elif pair[0] != pair[1]:
                outcome = "裁判分歧"
            elif pair[0] != r["rule"]:
                outcome = "偏离规则"
            else:
                outcome = "三方一致"
            clean = originals[r["run"], r["case"]]
            results.append(
                dict(
                    **{
                        k: r[k]
                        for k in ("sample", "kind", "provider", "case", "arm", "suite", "rule")
                    },
                    question=r["material"]["question"],
                    judges=dict(zip(r["judges"], pair)),
                    clean_sample=clean["sample"],
                    clean_votes=dict(zip(r["judges"], verdicts(clean, votes))),
                    outcome=outcome,
                    human=status,
                    final=final,
                    filled=[k for k in ("A", "B") if k in slots]
                )
            )
        return dict(
            ready=True,
            rows=results,
            stats=summarize(plan, votes, labels),
            rubric=plan["rubric"],
            plan_id=digest(plan),
        )


@router.get("/review/{sample}")
def review(sample: str):
    with ws.LOCK:
        plan, labels = state()
        row = select_row(plan, sample)
        votes = read_votes(plan)
        slots = labels.get(sample, {})
        return dict(
            material=row["material"],
            replay=replay_missing_order(row["material"]) if row["kind"] == "original" else None,
            evidence_id=row["evidence_id"],
            judges={p: votes.get((sample, p)) for p in row["judges"]},
            slots=slots,
            revision=revision(slots, "final"),
            human=resolve(slots)[0],
        )


@router.get("/blind/{seat}")
def blind(seat: Seat):
    with ws.LOCK:
        plan, labels = state()
        # Return only the current seat's own judgments and the original evaluation materials.
        rows = [
            dict(
                sample=r["sample"],
                evidence_id=r["evidence_id"],
                material=r["material"],
                mine=labels.get(r["sample"], {}).get(seat),
                revision=revision(labels.get(r["sample"], {}), seat),
            )
            for r in plan["rows"]
        ]
        if seat == "B":
            rows.sort(key=lambda r: digest([seat, r["sample"]]))
        return {"rows": rows}


@router.post("/blind/{seat}/{sample}")
def label(seat: Seat, sample: str, body: HumanInput):
    with ws.LOCK:
        plan, labels = state()
        return commit(select_row(plan, sample), labels.get(sample, {}), seat, body)


@router.post("/resolve/{sample}")
def arbitrate(sample: str, body: HumanInput):
    with ws.LOCK:
        plan, labels = state()
        return commit(select_row(plan, sample), labels.get(sample, {}), "final", body)

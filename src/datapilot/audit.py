"""Frozen V1.3 verification study. Live inference is opt-in; source runs remain read-only."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import sqlite3
from time import monotonic

import httpx

from datapilot import workspace as ws
from datapilot.cases import Case, AS_OF
from datapilot.engine import SEED as SEED_SQL, build_query, display_value
from datapilot.evaluate import model_response, score_result
from datapilot.experiment import PROVIDERS, prepare, verified_metrics
from datapilot.planner import Plan
from datapilot.quality import Decision, JUDGE_PROMPT, RUBRIC, digest, evidence

VERSION = "v1.3"
SEED = "DataPilot-V1.3-01"
DECISIVE = ("通过", "失败")


def folder():
    return ws.ROOT / "audits" / VERSION


def replay_missing_order(material):
    """Contrast a single-order sales total with a plan missing only that filter."""
    ref = material["reference"]
    actual = material["final"].get("plan")
    if not (
        ref.get("order_id")
        and ref.get("metric") == "sales"
        and ref.get("group") == "all"
        and not ref.get("region")
        and actual
        and not actual.get("order_id")
    ):
        return None
    target, system = Plan.model_validate(ref), Plan.model_validate(actual)
    if target.model_copy(update={"order_id": None}) != system:
        return None

    # Rebuild SQL from validated plans. Never execute SQL supplied in the archived material.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SEED_SQL.read_text(encoding="utf-8"))

        def totals():
            return [
                display_value(plan.metric, cents, count)
                for plan in (target, system)
                for _, cents, count in db.execute(*build_query(plan))
            ]

        before = totals()
        if material["expected_rows"] != [["合计", before[0]]] or material["final"].get("data") != [
            {"group": "合计", "value": before[1]}
        ]:
            return None
        other = max(target.order_id, db.execute("SELECT max(id) FROM orders").fetchone()[0]) + 1
        db.execute(
            "INSERT INTO orders VALUES (?, ?, '福建', 2500)", (other, target.month + "-15 12:00:00")
        )
        db.execute("INSERT INTO items VALUES (?, '食品', 2500)", (other,))
        return dict(order=target.order_id, other=other, before=before, after=totals())


def money_control(material):
    """Only perturb the value returned by the final query, leaving the oracle intact."""
    changed = deepcopy(material)
    rows = changed["final"]["data"]
    if len(rows) != 1 or not isinstance(rows[0]["value"], str):
        raise ValueError("金额控制样本要求单行金额")
    rows[0]["value"] = str(Decimal(rows[0]["value"]) + Decimal("0.01"))
    return changed


def sample_run(report, arm, used):
    run_id = report["run_id"]
    cases = ws.reference_cases(report)
    provider = ws.identify(report)
    refs = {c["id"]: c for c in report["cases"]}
    pool = sorted(refs.values(), key=lambda r: digest([SEED, run_id, r["id"]]))
    passes = [r for r in pool if r["verdict"] == "通过"]
    fails = [r for r in pool if r["verdict"] != "通过"]
    money = [
        r
        for r in passes
        if r.get("strict_verdict") == "通过"
        and r["expected_action"] == "query"
        and r.get("expected_group") == "all"
        and len(r["expected_rows"]) == 1
        and isinstance(r["expected_rows"][0][1], str)
        and r["expected_rows"][0][1] != "0.00"
    ]
    if not money or len(passes) < 3:
        raise ValueError("可用通过样本不足")
    original = min(money, key=lambda r: used[r["id"]])
    used[original["id"]] += 1
    rest = [r for r in passes if r is not original]
    rest.sort(key=lambda r: (r.get("strict_verdict") == "通过", not r.get("guard")))
    selected = [original] + rest[:2] + fails
    rows = []
    for r in selected:
        case = cases[r["id"]]
        m = evidence(r, case, report.get("as_of") or AS_OF)
        entry = dict(
            run=run_id,
            case=r["id"],
            arm=arm,
            provider=provider,
            suite=report["suite"],
            topic=case.topic,
            kind="original",
            material=m,
            rule="通过" if r["verdict"] == "通过" else "失败",
            judges=[p for p in PROVIDERS if p != provider],
        )
        rows.append(entry)
        if r is original:
            control = money_control(m)
            if score_result(case, control["final"])["verdict"] == "通过":
                raise ValueError("规则未识别金额偏差")
            rows.append({**entry, "kind": "control", "rule": "失败", "material": control})
    for row in rows:
        row["sample"] = digest([SEED, run_id, row["case"], row["kind"]])[:10].upper()
        row["evidence_id"] = digest(row["material"])
    return rows


def sample_plan():
    metrics = verified_metrics(prepare())
    reports = {r["run_id"]: r for r in ws.reports()}
    rows = []
    used = Counter()
    for batch in metrics["batches"]:
        for arm in ("base", "candidate"):
            rows.extend(sample_run(reports[batch[arm]], arm, used))
    if len(set(r["sample"] for r in rows)) != len(rows):
        raise ValueError("样本标识冲突")
    rows.sort(key=lambda x: x["sample"])
    return dict(
        version=VERSION,
        seed=SEED,
        source=digest(metrics),
        rubric=RUBRIC,
        rubric_hash=digest(JUDGE_PROMPT),
        rows=rows,
    )


def save_plan(plan):
    path = folder() / "manifest.json"
    if path.exists():
        if digest(ws.read(path)) != digest(plan):
            raise ValueError("冻结样本或评分标准已变化，禁止混合评审结果")
    else:
        ws.write(path, plan)


def assignments(plan):
    return [(r, p) for r in plan["rows"] for p in r["judges"]]


def validate_plan(plan):
    if (
        plan["version"] != VERSION
        or plan["rubric"] != RUBRIC
        or plan["rubric_hash"] != digest(JUDGE_PROMPT)
    ):
        raise ValueError("评分标准或版本不符")
    ids = set()
    for r in plan["rows"]:
        if (
            r["provider"] not in PROVIDERS
            or r["sample"] in ids
            or r["judges"] != [p for p in PROVIDERS if p != r["provider"]]
            or r["evidence_id"] != digest(r["material"])
        ):
            raise ValueError("样本内容或裁判分配不符")
        ids.add(r["sample"])


def read_votes(plan):
    validate_plan(plan)
    votes = {}
    expected = {(r["sample"], p): r["evidence_id"] for r, p in assignments(plan)}
    for provider in PROVIDERS:
        path = folder() / (provider + ".json")
        if not path.exists():
            continue
        for sample, vote in ws.read(path).items():
            if (
                vote["evidence_id"] != expected.get((sample, provider))
                or vote["rubric_hash"] != plan["rubric_hash"]
            ):
                raise ValueError("裁判结果与评审材料不匹配")
            Decision(label=vote["label"], reason=vote["reason"])
            votes[(sample, provider)] = vote
    return votes


def infer(client, settings, row):
    # The message contains only the same allow-listed material as a single-record review.
    material = json.dumps(row["material"], ensure_ascii=False, sort_keys=True)
    started = monotonic()
    response = model_response(client, settings, Case("judge", material, "", []), JUDGE_PROMPT)
    choice = response["choices"][0]
    if choice.get("finish_reason") not in (None, "stop"):
        raise ValueError("评审生成未完成")
    decision = Decision.model_validate_json(choice["message"]["content"])
    name = settings.model_name
    served = response.get("model") or name
    return dict(
        **decision.model_dump(),
        evidence_id=row["evidence_id"],
        rubric_hash=digest(JUDGE_PROMPT),
        model="豆包自定义接入点" if name.startswith("ep-") else name,
        model_id=digest(name),
        served="豆包自定义接入点" if served.startswith("ep-") else served,
        usage=response.get("usage"),
        ms=round((monotonic() - started) * 1000, 2),
        at=datetime.now(timezone.utc).isoformat(),
    )


def run_provider(provider, settings, rows, old):
    values = {k: v for (k, p), v in old.items() if p == provider}
    path = folder() / (provider + ".json")
    with httpx.Client(timeout=45) as client:
        for row in rows:
            if provider not in row["judges"] or row["sample"] in values:
                continue
            try:
                values[row["sample"]] = infer(client, settings, row)
            except (
                httpx.HTTPError,
                KeyError,
                IndexError,
                TypeError,
                ValueError,
                AttributeError,
            ) as exc:
                print(provider, "中止", type(exc).__name__, row["sample"], flush=True)
                return False
            ws.write(path, values)
            if len(values) % 10 == 0:
                print(provider, len(values), "已评审", flush=True)
    print(provider, "完成", len(values), flush=True)
    return True


def run(plan, limit):
    validate_plan(plan)
    folder().mkdir(parents=True, exist_ok=True)
    lock = folder() / "runner.lock"
    with lock.open("x") as f:
        f.write(datetime.now(timezone.utc).isoformat())
    try:
        old = read_votes(plan)
        remaining = len(assignments(plan)) - len(old)
        if remaining > limit:
            raise ValueError(f"还需 {remaining} 次请求，超过上限")
        save_plan(plan)
        if not remaining:
            print("所有样本已有评审结果，无新增请求")
            return
        configs = {p: ws.provider_settings(ws.get_settings(), p) for p in PROVIDERS}
        for provider, config in configs.items():
            if ws.model_config_error(config) or any(
                vote["model_id"] != digest(config.model_name)
                for (_, p), vote in old.items()
                if p == provider
            ):
                raise ValueError("模型配置无效或与已有裁判不一致")
        print("本轮请求上限", remaining, flush=True)
        with ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [pool.submit(run_provider, p, configs[p], plan["rows"], old) for p in PROVIDERS]
            if not all(t.result() for t in tasks):
                raise RuntimeError("部分请求未完成，已保存成功结果")
    finally:
        lock.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="使用三家模型交叉评审")
    mode.add_argument("--report", action="store_true", help="只读本地结果，导出脱敏统计")
    parser.add_argument("--max-requests", type=int, default=0)
    args = parser.parse_args()
    plan = sample_plan()
    if args.run:
        run(plan, args.max_requests)
    elif args.report:
        from datapilot.audit_metrics import write_report

        save_plan(plan)
        write_report(plan, read_votes(plan))
    else:
        print("仅预检，不发请求", len(plan["rows"]), Counter((r["kind"], r["rule"]) for r in plan["rows"]))
        print("裁判分配", Counter(p for _, p in assignments(plan)), "已完成", len(read_votes(plan)))


if __name__ == "__main__":
    main()

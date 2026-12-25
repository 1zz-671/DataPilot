"""Paired V1.2 experiment. Only --run makes live calls, one at a time per provider."""
import argparse
from collections import Counter
import json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from datapilot import workspace as ws
from datapilot.benchmark import SUITES, fingerprint
from datapilot.candidate import CANDIDATE, VERSION
from datapilot.cases import AS_OF
from datapilot.config import get_settings, provider_settings
from datapilot.evaluate import SUITE_PROMPT, model_config_error, run_case
from datapilot.quality import digest
from datapilot.replay import replay

PROVIDERS = ("qwen", "deepseek", "doubao")
SUITE_ORDER = ("dev", "test")
NAMES = {"qwen": "千问", "deepseek": "DeepSeek", "doubao": "豆包"}
SPLITS = {"dev": "开发集", "test": "留出集"}


def folder():
    return ws.ROOT / "experiments" / VERSION


def check_baseline(report):
    if not ws.summary(report)["matched"]:
        raise ValueError("基线未通过完整性检查")
    scores = {k: verdict for k, _, _, verdict, _ in replay(report)}
    if any(
        c["verdict"] != scores[c["id"]] or c.get("failure_stage") == "service"
        for c in report["cases"]
    ):
        raise ValueError("原始判定与离线复评不一致")


def prepare():
    path = folder() / "manifest.json"
    runs = {r["run_id"]: r for r in ws.reports()}
    plan = ws.read(path) if path.exists() else None
    spec = dict(
        candidate=digest(CANDIDATE),
        baseline=digest(SUITE_PROMPT),
        datasets={s: fingerprint(SUITES[s]) for s in SUITE_ORDER},
        as_of=AS_OF,
        temperature=0,
        guard_enabled=True,
    )
    if plan and plan["spec"] != spec:
        raise ValueError("实验条件已变化，请为新实验创建独立版本")
    jobs = []
    for suite in SUITE_ORDER:
        for provider in PROVIDERS:
            saved = (
                next(
                    (j for j in plan["jobs"] if j["suite"] == suite and j["provider"] == provider),
                    None,
                )
                if plan
                else None
            )
            if saved:
                base = runs[saved["baseline_id"]]
                if saved["baseline_hash"] != digest(base):
                    raise ValueError("原始基线被修改")
            else:
                choices = [
                    r
                    for r in runs.values()
                    if r.get("suite") == suite
                    and ws.identify(r) == provider
                    and ws.summary(r)["matched"]
                ]
                if not choices:
                    raise ValueError(f"缺少 {provider} {suite} 标准在线基线")
                base = max(choices, key=lambda r: r["run_id"])
            check_baseline(base)
            if base.get("suite") != suite or ws.identify(base) != provider:
                raise ValueError("基线模型或题集不匹配")
            jobs.append(
                saved
                or dict(
                    provider=provider,
                    suite=suite,
                    baseline_id=base["run_id"],
                    baseline_hash=digest(base),
                )
            )
    return dict(spec=spec, jobs=jobs)


def job_paths(job):
    stem = job["provider"] + "-" + job["suite"]
    return folder() / (stem + ".json")


def start_job(job, settings):
    suite = job["suite"]
    cases = SUITES[suite]
    return dict(
        **job,
        run_id=datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:10],
        name=f"V1.2 · {NAMES[job['provider']]} · {SPLITS[suite]}",
        planner=settings.model_name,
        mode="model",
        kind="online",
        status="running",
        as_of=AS_OF,
        temperature=0,
        guard_enabled=True,
        prompt_version=VERSION,
        system_prompt=CANDIDATE,
        dataset_id=fingerprint(cases),
        planned=len(cases),
        snapshot=[asdict(c) for c in cases],
        cases=[],
    )


def load_progress(job, settings):
    path = job_paths(job)
    if not path.exists():
        return start_job(job, settings)
    report = ws.read(path)
    template = start_job(job, settings)
    for k, v in template.items():
        if k not in ("cases", "status", "run_id") and digest(report.get(k)) != digest(v):
            raise ValueError("检查点与实验配置不符")
    keys = [c.key for c in SUITES[job["suite"]]]
    if [c["id"] for c in report["cases"]] != keys[: len(report["cases"])]:
        raise ValueError("检查点用例顺序不符")
    return report


def run_batch(job, settings, report):
    path = job_paths(job)
    suite = job["suite"]
    cases = SUITES[suite]
    report.pop("stop_reason", None)
    with httpx.Client(timeout=40) as client:
        for c in cases[len(report["cases"]) :]:
            row = run_case(c, client, settings, CANDIDATE, True)
            if row.get("failure_stage") == "service":
                report.update(status="failed", stop_reason=row["verdict"])
                ws.write(path, report)
                print(job["provider"], suite, "中止", row["verdict"], flush=True)
                return False
            report["cases"].append(row)
            ws.write(path, report)
            if len(report["cases"]) % 15 == 0:
                print(job["provider"], suite, len(report["cases"]), "/", len(cases), flush=True)
    report["status"] = "complete"
    ws.write(path, report)
    dest = ws.ROOT / "jobs" / (report["run_id"] + ".json")
    if not dest.exists():
        ws.write(dest, report)
    elif ws.read(dest) != ws.read(path):
        raise ValueError("工作区实验记录冲突")
    print(
        job["provider"], suite, "通过", sum(r["verdict"] == "通过" for r in report["cases"]), flush=True
    )
    return True


def run_experiment(plan, limit):
    folder().mkdir(parents=True, exist_ok=True)
    lock = folder() / "runner.lock"
    with lock.open("x") as stream:
        stream.write(datetime.now(timezone.utc).isoformat())
    try:
        manifest = folder() / "manifest.json"
        if manifest.exists() and ws.read(manifest) != plan:
            raise ValueError("实验清单不一致")
        settings = {p: provider_settings(get_settings(), p) for p in PROVIDERS}
        work = []
        for job in plan["jobs"]:
            config = settings[job["provider"]]
            if (
                model_config_error(config)
                or ws.find_report(job["baseline_id"])["planner"] != config.model_name
            ):
                raise ValueError("模型配置不可用或与基线不匹配")
            work.append((job, config, load_progress(job, config)))
        needed = sum(r["planned"] - len(r["cases"]) for _, _, r in work)
        if needed > limit:
            raise ValueError(f"需要 {needed} 次请求，超过指定上限")
        if not manifest.exists():
            ws.write(manifest, plan)
        print("本轮最多请求", needed, "次", flush=True)
        with ThreadPoolExecutor(max_workers=len(PROVIDERS)) as pool:
            for suite in SUITE_ORDER:
                pending = [
                    pool.submit(run_batch, j, s, r) for j, s, r in work if j["suite"] == suite
                ]
                if not all(result.result() for result in pending):
                    raise RuntimeError("服务中断，已保存检查点。检查配置后用相同命令继续。")
    finally:
        lock.unlink(missing_ok=True)


def verified_metrics(plan):
    """Regrade both arms from disk. Emit only IDs, labels and aggregate usage."""
    state = ws.workspace()
    exp = state["experiment"]
    runs = {r["id"]: r for r in state["runs"]}
    pairs = {p["base"]: p for p in exp["pairs"]}
    if exp["errors"] or set(pairs) != {j["baseline_id"] for j in plan["jobs"]}:
        raise ValueError("对照实验未完成或含不兼容批次")
    batches = []
    totals = Counter()
    for job in plan["jobs"]:
        pair = pairs[job["baseline_id"]]
        candidate = ws.find_report(pair["candidate"])
        if candidate != ws.read(job_paths(job)):
            raise ValueError("候选归档和检查点不一致")
        scores = {k: verdict for k, _, _, verdict, _ in replay(candidate)}
        if any(r["verdict"] != scores[r["id"]] for r in candidate["cases"]):
            raise ValueError("候选离线复评不一致")
        before, after = (runs[pair[k]] for k in ("base", "candidate"))
        totals.update(pair["counts"])
        batches.append(
            {
                **pair,
                "rows": [c for c in pair["rows"] if c["change"] != "持续通过"],
                "size": len(pair["rows"]),
                "base_usage": before["usage"],
                "candidate_usage": after["usage"],
            }
        )
    return dict(version=VERSION, spec=plan["spec"], totals=dict(totals), batches=batches)


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="使用本地配置调用三家模型服务")
    mode.add_argument("--report", action="store_true", help="离线核验两组回答并生成汇总")
    parser.add_argument("--max-requests", type=int, default=0)
    args = parser.parse_args()
    plan = prepare()
    if args.run:
        run_experiment(plan, args.max_requests)
    elif args.report:
        metrics = verified_metrics(plan)
        path = Path("docs/v1.2-metrics.json")
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(path, metrics["totals"])
    else:
        print("仅检查基线和实验条件，不请求模型。候选版本", VERSION, plan["spec"]["candidate"])
        for j in plan["jobs"]:
            print(j["provider"], j["suite"], j["baseline_id"])


if __name__ == "__main__":
    main()

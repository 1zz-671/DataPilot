"""Report original and injected samples separately. The rule is a comparator, not human truth."""
from itertools import combinations
import json
from pathlib import Path

from datapilot.audit import PROVIDERS, DECISIVE
from datapilot.compare import usage_summary
from datapilot.quality import digest


def agreement(pairs):
    matrix = [0] * 4
    missing = uncertain = 0
    for a, b in pairs:
        if not a or not b:
            missing += 1
        elif a not in DECISIVE or b not in DECISIVE:
            uncertain += 1
        else:
            matrix[2 * int(a == "失败") + int(b == "失败")] += 1
    a, b, c, d = matrix
    n = sum(matrix)
    e = (a + b) * (a + c) + (c + d) * (b + d)
    return dict(
        matrix=matrix,
        n=n,
        same=a + d,
        missing=missing,
        uncertain=uncertain,
        kappa=None if n * n == e else round(((a + d) * n - e) / (n * n - e), 6),
    )


def resolve(labels):
    a, b = (labels.get(k, {}).get("label") for k in ("A", "B"))
    if not a or not b:
        return "待双标", None
    if a == b and a in DECISIVE:
        return "双标一致", a
    if labels.get("final", {}).get("label") in DECISIVE:
        return "已裁决", labels["final"]["label"]
    return "待裁决", None


def verdicts(row, votes):
    return [votes.get((row["sample"], p), {}).get("label") for p in row["judges"]]


def summarize(plan, votes, human=None):
    rows = plan["rows"]
    source = [r for r in rows if r["kind"] == "original"]
    controls = [r for r in rows if r["kind"] == "control"]
    origins = {(r["run"], r["case"]): r for r in source}
    human = human or {}
    by_provider = {}
    for p in PROVIDERS:
        metrics = agreement(
            (r["rule"], votes.get((r["sample"], p), {}).get("label"))
            for r in source
            if p in r["judges"]
        )
        entries = [v for (k, j), v in votes.items() if j == p]
        mutations = []
        for r in controls:
            if p in r["judges"]:
                clean = origins[r["run"], r["case"]]
                mutations.append(
                    (
                        votes.get((clean["sample"], p), {}).get("label"),
                        votes.get((r["sample"], p), {}).get("label"),
                    )
                )
        by_provider[p] = dict(
            agreement=metrics,
            controls=len(mutations),
            detected=sum(b == "失败" for _, b in mutations),
            flips=sum(a == "通过" and b == "失败" for a, b in mutations),
            received=sum(bool(b) for _, b in mutations),
            calls=len(entries),
            models=sorted({v["model"] for v in entries}),
            usage=usage_summary(p, entries) if entries else None,
        )
    paired = {}
    for a, b in combinations(PROVIDERS, 2):
        paired[a + "+" + b] = agreement(verdicts(r, votes) for r in source if r["judges"] == [a, b])

    def labels(row):
        return human.get(row["sample"], {})

    ab = agreement(
        (labels(r).get("A", {}).get("label"), labels(r).get("B", {}).get("label")) for r in source
    )
    rule_vs_human = agreement((r["rule"], resolve(labels(r))[1]) for r in source)
    human_judges = {
        p: agreement(
            (resolve(labels(r))[1], votes.get((r["sample"], p), {}).get("label"))
            for r in source
            if p in r["judges"]
        )
        for p in PROVIDERS
    }
    return dict(
        originals=len(source),
        controls=len(controls),
        received=len(votes),
        scheduled=len(rows) * 2,
        by_provider=by_provider,
        pairs=paired,
        judges=agreement(verdicts(r, votes) for r in source),
        rule=agreement((r["rule"], v) for r in source for v in verdicts(r, votes)),
        human_pair=ab,
        human_rule=rule_vs_human,
        human_judges=human_judges,
        both_match=sum(verdicts(r, votes) == [r["rule"]] * 2 for r in source),
        failed_controls=sum(verdicts(r, votes) == ["失败"] * 2 for r in controls),
        topics=len({r["topic"] for r in source}),
        distinct_cases=len({r["case"] for r in source}),
    )


def write_report(plan, votes):
    if len(votes) != 2 * len(plan["rows"]):
        raise ValueError("评审记录不全，暂不生成完整实验报告")
    stats = summarize(plan, votes)
    public = dict(
        version=plan["version"],
        seed=plan["seed"],
        rubric=plan["rubric"],
        plan_hash=digest(plan),
        rubric_hash=plan["rubric_hash"],
        stats={k: v for k, v in stats.items() if not k.startswith("human")},
        samples=[
            {
                **{k: r[k] for k in ("sample", "kind", "case", "arm", "provider", "suite", "rule")},
                "votes": dict(zip(r["judges"], verdicts(r, votes))),
            }
            for r in plan["rows"]
        ],
    )
    path = Path("docs/v1.3-metrics.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(public, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(path, public["stats"])

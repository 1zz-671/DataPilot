# DataPilot Agent

[中文](README.md) | **English**

**A reproducible evaluation and quality-verification platform for an e-commerce question-answering agent.**

It answers three harder questions than "did the model get the right answer": **should the agent have queried the database at all, were its parameters correct, and can the grader itself be trusted?**

`Python 3.11+` · `FastAPI` · `Pydantic v2` · `SQLite` · `pytest` + `node:test`

---

## What this project actually tests

A single order refunded twice — the naive SQL counts the payment twice:

| Synthetic data | Correct net | Aggregated with a plain `LEFT JOIN` |
|---|---:|---:|
| Order 2 paid ¥100, refunded ¥10 then ¥15 | **75.00** | 175.00 |

The subtler failure is an answer that is *accidentally* right. The question asks for order 1's paid amount in August 2026:

| Scenario | Correct plan (with `order_id`) | System plan (missing `order_id`) |
|---|---:|---:|
| Original snapshot (one payment that month) | 90.00 | 90.00 ← passes, but the process is wrong |
| Add one unrelated ¥25 payment in the same month | 90.00 | **115.00** ← the bug surfaces |

So this project never compares a single number. It asserts on **both the process and the result**: the action taken (query / clarify / refuse), every parameter (month, metric, order, region, ranking, grouping), and the returned value.

## Key results

| Metric | Result | Definition |
|---|---:|---|
| Business pass rate | 286 / 315 = **90.8%** | Same questions answered by Qwen, DeepSeek and Doubao, one call per case |
| Tool-call precision | 209 / 213 = **98.1%** | Of the queries actually issued, how many should have been issued |
| Tool-call recall | 209 / 219 = **95.4%** | Of the queries required, how many were issued |
| Exact-parameter agreement | 202 / 209 = **96.7%** | Field-by-field: month, metric, order, region, ranking, grouping |
| Prompt A/B (315 pairs) | 286 → **308** (+7.0pp) | 26 fixed, 4 regressed; holdout split 80/90 → 87/90 |
| Grader vs business rules | 132 / 144 = **91.7%** (κ 0.833) | 168 cross-model judge votes |
| Inter-judge agreement | 60 / 72 = **83.3%** (κ 0.665) | Each answer reviewed independently by two other models |
| Money-perturbation detection | **24 / 24**, 87.5% correct flip | A single-row amount shifted by ¥0.01 must fail |

> The sample deliberately over-represents failures, and the 315 records come from 105 cases × 3 models — they are not independent samples. The numbers support regression comparison; **they are not an online accuracy estimate.**

## Architecture

```text
Question (+ multi-turn history)
   │
   ▼
System prompt + model ──→ JSON plan ──→ schema validation ──→ refund-period guard
                        │                                      │ (ambiguous → clarify)
                        │                                      ▼
                        │                    parameterized SQL execution
                        │                    (SQL is generated only by the engine)
                        │                                      ▼
                        │                    query / clarify / refuse + evidence
                        │                    (plan, SQL, bound params, latency, rows)
                        ▼                                      │
Reference answer + reference SQL ──────→ six-layer grading ──→ archive
                                                       │
                                          failure triage ──→ fix ──→ re-run same case
```

Three deliberate trade-offs:

- **The model plans; it never writes SQL.** Scope is fixed (5 metrics × one calendar month × 4 groupings), so illegal combinations are rejected up front, planning errors are separated from execution errors, and every statement is generated from a template with bound parameters. The cost: adding a metric means extending the plan schema, the engine, the reference answers and the tests — arbitrary analysis is out of scope.
- **Every failure has one culprit stage.** Triage distinguishes service errors, malformed plans, execution errors and answer deviations; answer deviations are further split into wrong action, wrong reason, wrong month/metric, wrong order filter, wrong region filter, wrong ranking limit, wrong result and wrong grouping.
- **Rules can be replayed offline.** Any archived batch of model answers can be re-graded with zero API cost, which separates "the model changed" from "the grading rules changed".

## Quick start

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env          # add your model endpoint and key (optional)
.\start-dashboard.cmd                # open http://127.0.0.1:8011
```

macOS / Linux:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
python -X utf8 -m uvicorn datapilot.main:app --host 127.0.0.1 --port 8011
```

No model configuration is required: browsing archives, blind review, offline replay and report recomputation never call an external service. Only live evaluation and LLM judging incur requests and cost.

Run the test suites:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest                    # 85 backend tests
node --test tests/quality.test.cjs tests/experiment.test.cjs    # 5 frontend metric tests
```

> `.env`, `outputs/runs/`, `outputs/workspace/` and `outputs/*.json` are git-ignored. A fresh clone has no archived batches, so the overview is empty until you run an evaluation or restore an archive locally.

## CLI

| Command | Purpose | Calls models |
|---|---|:--:|
| `-m datapilot.evaluate` | Rule-based planner over the original 15 cases | No |
| `-m datapilot.evaluate --smoke --provider doubao` | Single-case connectivity check | 1 call |
| `-m datapilot.evaluate --model --suite dev --provider qwen` | Run the development split (75 cases) | up to 75 |
| `-m datapilot.evaluate --model --suite test --provider qwen` | Run the holdout split (30 cases) | up to 30 |
| `-m datapilot.compare qwen deepseek doubao` | Compare results, latency and cost | No |
| `-m datapilot.replay outputs/model.dev.json` | Re-grade saved answers with the current rules | No |
| `-m datapilot.experiment --report` | Re-verify both A/B arms and recount fixes/regressions | No |
| `-m datapilot.audit --report` | Recompute judge agreement and the perturbation control | No |
| `-m datapilot.audit --run --max-requests 168` | Fill in missing blind-review votes | Yes |

`--provider` accepts `qwen`, `deepseek` or `doubao`. Doubao uses a dedicated Volcengine Ark key in Beijing; Qwen and DeepSeek go through Alibaba Cloud Bailian. If a batch aborts on a service error, re-run the same command with `--resume` to reuse completed results.

## Evaluation protocol

- **Dataset**: 105 synthetic cases — 75 in the development split, 30 in the holdout split. Six cases each cover business ambiguity, time interpretation, complex queries, multi-turn dialogue and out-of-scope handling. The holdout split is never used for prompt tuning.
- **Two independent oracles**: every query case carries a hand-computed expected answer *and* a separately written reference SQL. They are cross-checked before a run starts; any mismatch aborts it, so a wrong expectation cannot silently corrupt grading.
- **Units and time**: amounts are stored as integer cents and formatted with `Decimal`; timezone is fixed to `Asia/Shanghai`; the evaluation date is frozen at 2026-10-03 so that "last month" means the same thing whenever a batch runs; temperature is fixed at 0.
- **Equivalent expressions**: alongside strict grading there is a business grading that accepts a "region label vs total label" difference only when a single-region filter returns exactly one identical non-null value. Divergences are counted separately.
- **Fault injection**: two intentionally broken SQL statements (a bad join and a missing order filter) verify that the grader detects them — 2/2 detected.

## Repository layout

```text
src/datapilot/
  planner.py      Plan schema (strict Pydantic) and refund-period guard
  engine.py       Parameterized SQL generation, execution, amount formatting
  cases.py        Built-in cases and hand-computed answers
  benchmark.py    105-case layered benchmark and dataset fingerprint
  evaluate.py     Grading pipeline, failure triage, fault injection, archiving
  replay.py       Offline replay (no requests)
  compare.py      Multi-model comparison and cost estimation
  workspace.py    Dashboard: cases, prompt versions, job queue, human labels
  quality.py      Failure diagnosis and evidence allow-listing
  experiment.py   Paired prompt A/B experiment
  audit.py        Judge verification: stratified sampling, blind review, money control
  web/            Vanilla-JS dashboard (10 modules, no build step)
tests/            85 pytest cases + node:test frontend metric tests
docs/             Experiment reports per version, plus a guided walkthrough
outputs/          Run archives and reports (raw records git-ignored)
```

## Documentation

| Document | Content |
|---|---|
| [docs/project-walkthrough.md](docs/project-walkthrough.md) | Guided walkthrough: from one ¥90 order to the grading pipeline, with interview notes |
| [docs/v0.2-baseline.md](docs/v0.2-baseline.md) | First live run: two scoring deviations out of 15 cases |
| [docs/v0.2.2-experiment.md](docs/v0.2.2-experiment.md) | Controlled comparison of a prompt change and a pre-execution check |
| [docs/v0.3-results.md](docs/v0.3-results.md) | Development / holdout split results |
| [docs/v1.1-results.md](docs/v1.1-results.md) | Tool-call evidence trail and grading consistency |
| [docs/v1.2-results.md](docs/v1.2-results.md) | Three-model paired prompt A/B experiment |
| [docs/v1.3-results.md](docs/v1.3-results.md) | Cross-model blind review and the one-cent control |
| [docs/mvp.md](docs/mvp.md) | The original MVP draft |

## Known limitations

- **Single machine, single user**: one process, no authentication, one evaluation job at a time. Never expose the dashboard to the public internet.
- **Narrow scope**: one month, one metric, fixed groupings and filters. No arbitrary date ranges, no cross-month comparison, no multi-metric analysis.
- **Limited experimental power**: single-round runs, one attempt per case, and baseline vs candidate batches were not generated concurrently. Conclusions hold for the current regression experiment only; a fresh blinded holdout and repeated rounds are required before any release claim.
- **Human labels incomplete**: the two-reviewer blind workflow is implemented, but no valid double-labelled pairs exist yet, so no human agreement rate is reported.
- **Reference values can be wrong too**: a reference SQL statement and the business interpretation behind it can be wrong together. Expected values for custom cases are produced by the same executor under test and need manual review.
- **Cost**: live evaluation is billed by the provider; the 168 cross-model judge calls consumed roughly 96k tokens.

## Version history

| Version | Change |
|---|---|
| v0.1 | Rule-based planner + 15 cases; end-to-end plan → execute → grade loop |
| v0.2 | Qwen integration; two scoring deviations reviewed; refund-period guard added |
| v0.3 | Benchmark expanded to 105 cases; dev/holdout split; fault injection and offline replay |
| v0.4 | Three-model comparison (Qwen / DeepSeek / Doubao); 315 recorded answers |
| v1.0 | Local evaluation dashboard (FastAPI + vanilla JS) |
| v1.1 | Tool-call evidence trail and 2×2 confusion matrix; human labels and agreement analysis |
| v1.2 | Paired prompt A/B experiment separating fixes from regressions |
| v1.3 | Cross-model blind review and the one-cent perturbation control |

---

All questions, orders and refunds are synthetic; no real business data is included. The repository ships without a license — please get in touch before reusing it in a course or article.

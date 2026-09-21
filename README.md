# HTTP Deadline Lab

Reproducible experiments with HTTP operation deadlines, retries, queueing, response consumption, and cancellation in Python.

Проверяем, какие участки ожидания на самом деле входят в общий бюджет клиентской операции: очередь допуска, пул соединений, попытки, паузы между ними, чтение тела.

This is a research bench, not a production HTTP SDK. Every measured HTTP call goes to a local aiohttp server on loopback; server delays are declared in YAML. Checked with CPython 3.14 and aiohttp 3.14.3 on macOS.

[![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## What this demonstrates

Four ways to bound one logical operation (semaphore → up to N attempts → backoff → body), all on the same aiohttp adapter with the same transport timeouts:

```text
A  single_attempt        [ semaphore | attempt ]                        per-attempt timeout only
B  retries_per_attempt   [ semaphore | attempt | backoff | attempt … ]  per-attempt timeouts, no deadline
C  retry_cycle_deadline    semaphore | [ retry cycle, fresh budget B ]  timeout_at(t_admitted + B)
D  operation_deadline    [ semaphore | retry cycle | context exits ]    timeout_at(t0 + B)
                         └──────────── one budget from t0 ───────────┘
```

Every policy is judged against the same target, `t0 + B`, where `t0` is the entry into the operation, before the semaphore. Ten scenarios put the boundary under pressure: slow headers, slow body, a held semaphore, a busy connection pool, transient and persistent 503s, a non-retryable 400, and external cancellation inside an HTTP call or inside a backoff pause.

## Quick start

```bash
make develop
make demo SCENARIO=semaphore_wait
```

The demo runs one operation per policy and prints the event timeline of each. `SCENARIO` is any file name from `experiments/` without `.yaml`.

Short data run with validation and figures:

```bash
make benchmark-smoke RUN=local-01
make validate-results RUN=local-01
make plots RUN=local-01
```

## Policies A–D

| Label | Id | Enforced boundary | Judged against |
|---|---|---|---|
| A | `single_attempt` | none; one attempt with `ClientTimeout` | `t0 + B` |
| B | `retries_per_attempt` | none; N attempts, each with `ClientTimeout`, pauses between | `t0 + B` |
| C | `retry_cycle_deadline` | `asyncio.timeout_at(t_admitted + B)` around the retry cycle, opened after the semaphore | `t0 + B` |
| D | `operation_deadline` | `asyncio.timeout_at(t0 + B)` around semaphore and retry cycle | `t0 + B` |

B, C and D share N, pauses, retry predicate (503 and per-attempt timeout) and transport timeouts inside a scenario. A differs only by N=1. The semaphore admits logical operations and is held through the retry cycle for all four (ADR-002). The pool queue lives inside an attempt, so C and D cover it alike when there is no semaphore wait.

## Experiments

| ID | File | Server / resources | Question |
|---|---|---|---|
| S01 | `healthy.yaml` | 200 after 20 ms | control: no cost of the boundary on the happy path |
| S02 | `transient_error.yaml` | 503 after 50 ms, then 200 after 50 ms | does retry pay off in time |
| S03 | `persistent_error.yaml` | 503 after 50 ms, always | cost of useless retries |
| S04 | `slow_headers.yaml` | headers after 800 ms, attempt `total` 400 ms | attempts and pauses adding up |
| S05 | `slow_body.yaml` | 16 chunks, 75 ms apart; `total` 1600, `sock_read` 200 | headers are not the result |
| S06 | `semaphore_wait.yaml` | semaphore 1, held 1100 ms from t0 | C vs D: is admission inside the budget |
| S07 | `pool_wait.yaml` | connector 1, held 1100 ms from t0; `total`/`connect` 2000 | pool queue inside the attempt |
| S08 | `cancel_in_http.yaml` | cancel 100 ms after the server saw the request | cancellation does not retry |
| S09 | `cancel_in_backoff.yaml` | cancel 50 ms into a 600 ms pause | cancellation in a pause; A not applicable |
| S10 | `permanent_error.yaml` | 400 after 20 ms | non-retryable status |

Common profile: B = 1000 ms, N = 3, `total` 400 ms, `connect`/`sock_connect` 300 ms, pauses 100 and 200 ms, semaphore 8, connector 8. Full details and the reasoning behind each number: [docs/methodology.md](docs/methodology.md).

## Project layout

```text
http_deadline/
├── __main__.py               CLI entry: parses args, loads config, wires dependencies
├── application/              config (strict YAML → pydantic), manifest, composition root, run loop
├── domains/                  entities, retry policy, deadline arithmetic, metrics, validation
│   └── use_cases/            ExecuteOperation (A–D boundaries), RunExperiment (one repetition)
├── adapters/
│   ├── http/                 aiohttp adapter: one call, full body, tracing → events
│   ├── upstream/             loopback aiohttp server, per-operation scripts, gates, control request
│   └── results/              in-memory recorder, CSV/JSONL writer
└── presentors/cli/           argparse parser and terminal reports
tests/                        mirrors the package; real sockets for integration tests
experiments/                  one YAML per scenario, suites/core.yaml and suites/smoke.yaml
tools/                        validate_results, plot_results, build_article_tables, verify_article_refs
examples/article_deadline.py  the C/D placement snippets from the article; tests/test_article_example.py runs them
docs/                         methodology, limitations, data schema, hypotheses, claims, ADRs
articles/                     the Habr article (Russian) and review checklist
results/                      published raw data; local runs are git-ignored
```

Import direction is enforced by `import-linter` (`make lint-imports`): domains know nothing about adapters, application or presentors; presentors talk to domains only; `__main__` is the only place that sees everything.

## Running tests

```bash
make lint-ci   # ruff, mypy, import-linter
make test-ci   # pytest with coverage; integration tests use real loopback sockets
```

Test IDs from the plan (UT01–UT10, IT01–IT16, DT01–DT05, CLI01–CLI04, AR01) are referenced in test module docstrings. `tests/test_architecture.py` copies the package, injects a forbidden import and asserts that `lint-imports` goes red.

## Reproducing the published results

Published data: `results/published-2026-09-20/`, one directory per scenario. The code that produced it is the commit recorded in each `manifest.json` (`code.git_commit`); the article and data were added afterwards without touching the measured code.

```bash
uv run python -m tools.validate_results results/published-2026-09-20
uv run python -m tools.plot_results results/published-2026-09-20             # lab figures, all policies
uv run python -m tools.plot_results results/published-2026-09-20 --article   # the four figures used in the article
uv run python -m tools.build_article_tables results/published-2026-09-20
```

To measure again on your machine:

```bash
make benchmark RUN=local-01        # core suite, roughly 40 minutes
make validate-results RUN=local-01
```

Absolute milliseconds will differ. What should reproduce is the placement of each policy's boundary relative to `t0 + B` and the outcome pattern per scenario. See [results/README.md](results/README.md).

## Results format

Per scenario: `manifest.json`, `operations.csv`, `attempts.csv`, `client-events.jsonl`, `server-events.jsonl`, `summary.json`, `validation.json`, `checksums.sha256`, plus `derived/` with figures and tables. Fields, units and null rules: [docs/data-schema.md](docs/data-schema.md). Summary is recomputed from `operations.csv` by the validator; no hand-entered numbers.

## Limitations

Loopback only, one event loop for client and server, synthetic delays, closed-loop load with concurrency 1, `handler_cancellation=false` on the server, no TLS/DNS/proxy, no hard real-time guarantee. Full list with consequences: [docs/limitations.md](docs/limitations.md).

## Article and related work

- Article (Russian): [articles/01-operation-deadline.md](articles/01-operation-deadline.md).
- Claim → evidence map: [docs/claims.md](docs/claims.md).
- Hypotheses fixed before the run and their status after it: [docs/hypotheses.md](docs/hypotheses.md).
- What was already published on Habr and how this differs: [docs/related-work.md](docs/related-work.md).
- What was checked in aiohttp 3.14.3 and asyncio sources: [docs/dependency-audit.md](docs/dependency-audit.md).

## License

[MIT](LICENSE)

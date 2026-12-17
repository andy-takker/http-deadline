# HTTP Deadline Lab

A small, reproducible bench that answers one question about async Python HTTP clients: **which waits does your "overall timeout" actually cover?** The local semaphore before the request, the connection-pool queue, the retries and the pauses between them, reading the response body, and what happens when the caller cancels.

Стенд, на котором проверяется, какие ожидания на самом деле входят в общий таймаут HTTP-операции: семафор, пул, ретраи, чтение тела, отмена.

[![CI](https://github.com/andy-takker/http-deadline/actions/workflows/ci.yaml/badge.svg?branch=master)](https://github.com/andy-takker/http-deadline/actions/workflows/ci.yaml?query=branch%3Amaster)
[![Python](https://img.shields.io/badge/Python-3.14-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Published article (in Russian): [«Почему HTTP‑вызов не укладывается в таймаут: очереди, ретраи и asyncio»](https://habr.com/ru/articles/1094050/).

This is a research bench, not an HTTP library. Every measured call goes to a local aiohttp server on loopback whose delays are declared in YAML. Checked with CPython 3.14 and aiohttp 3.14.3 on macOS.

---

## Table of contents

1. [The problem in one example](#the-problem-in-one-example)
2. [What the bench compares](#what-the-bench-compares)
3. [Try it in two minutes](#try-it-in-two-minutes)
4. [What was found](#what-was-found)
5. [Scenarios](#scenarios)
6. [Reproducing the published run](#reproducing-the-published-run)
7. [How the bench works](#how-the-bench-works)
8. [Project layout](#project-layout)
9. [Development](#development)
10. [Limitations](#limitations)
11. [Documents](#documents)
12. [License](#license)

---

## The problem in one example

This client has a concurrency limit, retries and an overall timeout of one second:

```python
async with semaphore:
    deadline = loop.time() + 1.0
    async with asyncio.timeout_at(deadline):
        return await retry_cycle()
```

When the semaphore is busy for 1100 ms, the call returns a **successful** response after **1124 ms**. The timeout never fired: it started counting only after the semaphore was acquired, so the caller's second and the client's second are different seconds.

Swap the two `async with` and compute the deadline first:

```python
deadline = loop.time() + 1.0
async with asyncio.timeout_at(deadline):
    async with semaphore:
        return await retry_cycle()
```

Same busy semaphore: the call stops after **1001 ms** with `TimeoutError` and never sends an HTTP request. Nothing got faster. The client stopped starting work it had no time left for.

The rest of the bench checks the same boundary against retries, the pool queue, slow bodies, external cancellation and 503s, so that you can tell which waits your own timeout covers.

## What the bench compares

Four ways to bound one logical operation (semaphore → up to N attempts → pauses → body), all on the same aiohttp adapter with identical transport timeouts. Every variant is judged against the same target: **t0 + budget**, where t0 is the entry into the operation, *before* the semaphore.

| Variant | Id in data | What bounds it |
|---|---|---|
| single attempt | `single_attempt` (A) | one attempt with its `ClientTimeout`; no retries, no outer deadline |
| per-attempt timeouts | `retries_per_attempt` (B) | up to 3 attempts, each with `ClientTimeout`, pauses between; no outer deadline |
| budget after the semaphore | `retry_cycle_deadline` (C) | `asyncio.timeout_at(t_admitted + budget)` around the retry cycle, opened after the semaphore |
| budget before the semaphore | `operation_deadline` (D) | `asyncio.timeout_at(t0 + budget)` around the semaphore and the retry cycle |

```text
per-attempt timeouts     [ semaphore | attempt | pause | attempt | pause | attempt ]
                                      └ 400 ┘         └ 400 ┘         └ 400 ┘
budget after semaphore     semaphore | [ retry cycle ─────── fresh 1000 ms ──────── ]
budget before semaphore  [ semaphore | retry cycle ─────────────────────────────── ]
                         └───────────────────── 1000 ms from t0 ───────────────────┘
```

The letters A–D and the ids appear in CSV files, figures and tests; the README uses the plain names.

## Try it in two minutes

```bash
make develop                       # venv + uv sync + pre-commit
make demo SCENARIO=semaphore_wait
```

The demo runs one operation per variant against the local server and prints each operation's event timeline. This is the busy-semaphore case from above, trimmed:

```text
== C retry_cycle_deadline -> success in 1123.4 ms (enforced deadline at 2100 ms)
      -0.1 ms  client     holder_ready
       0.0 ms  client     operation_started
       0.0 ms  client     semaphore_wait_started
    1100.3 ms  client     semaphore_acquired wait_s=1.1003
    1100.4 ms  client a1  attempt_started
    1123.2 ms  client a1  body_read_finished bytes=103
    1123.3 ms  client     operation_finished outcome=success attempts=1

== D operation_deadline -> deadline_exceeded in 1001.4 ms (enforced deadline at 1000 ms)
      -0.1 ms  client     holder_ready
       0.0 ms  client     operation_started
       0.0 ms  client     semaphore_wait_started
    1001.3 ms  client     semaphore_wait_interrupted wait_s=1.0012
    1001.3 ms  client     scope_expired_observed
    1001.4 ms  client     operation_finished outcome=deadline_exceeded attempts=0
```

Other scenarios to try: `slow_headers` (retries adding up to 1.5 s), `pool_wait` (queue for a connection), `slow_body` (headers early, body late), `cancel_in_backoff` (caller cancels during a pause). Any file name from `experiments/` without `.yaml` works.

A short measured run with validation and figures:

```bash
make benchmark-smoke RUN=local-01   # 3 operations per variant, 5 scenarios, ~1 minute
make validate-results RUN=local-01
make plots RUN=local-01             # results/local-01/derived/*.png
```

### Runnable article client

The [companion article in Russian](docs/article/article.md) ([published on Habr](https://habr.com/ru/articles/1094050/)) includes the final
figures and cover. Rebuild the four measured timelines with
`.venv/bin/python docs/article/build_figures.py` after installing all groups.
The script verifies the published source checksums before rendering;
[figure-sources.json](docs/article/assets/figure-sources.json) records the selected
operations. The cover is illustrative and is not generated by this script.

[`examples/catalog_client.py`](examples/catalog_client.py) assembles the article's
`fetch_once`, `retry_cycle`, `measured_call` and `get_catalog` into one executable
file. It includes the semaphore, a one-second operation budget, three attempts,
response-body consumption and a Prometheus histogram with `StrEnum` outcomes.

From the repository root, run it against a test HTTP endpoint:

```bash
uv sync --locked --all-groups --all-extras
.venv/bin/python examples/catalog_client.py http://127.0.0.1:8080/product/42
```

For a simple local endpoint, run this in another terminal from the same root:

```bash
python3 -m http.server 8080 --bind 127.0.0.1 --directory examples
```

Then use `http://127.0.0.1:8080/` as the client URL. The client prints the received
byte count or a catalog-unavailable message; it does not parse the body as JSON.

The session and semaphore are shared across calls in a service; `main` owns them
for this one-shot demo. Non-2xx responses other than retryable 503 become errors,
including 404. Cancellation propagates; the original failure remains chained to
`CatalogUnavailable`. The histogram is registered in-process; this CLI does not
start a Prometheus `/metrics` endpoint. The example is separate from the measured
bench and does not change its recorded results.

```bash
.venv/bin/pytest -q tests/test_catalog_client.py
```

## What was found

From the published run (`results/published-2026-09-21`, 30 operations × 3 independent repetitions per variant and scenario, N = 90 per cell):

| Question | Result |
|---|---|
| Overall timeout opened *after* the semaphore, semaphore busy 1100 ms | success at 1124 ms (median), 0 of 90 within budget |
| Same timeout opened *before* the semaphore | stops at 1001 ms, 0 requests sent |
| Three attempts with `total=400 ms` and pauses 100/200 ms | 1506 ms; budget on the operation stops in the second pause at 1001 ms |
| Connection-pool queue (pool of 1, busy 1100 ms) | inside the HTTP call, so both overall-timeout variants cut it alike at 1001 ms |
| Slow body (headers at 2 ms, 16 chunks) | full body at 1146 ms; budget on the operation cuts the read at 1001 ms |
| External cancel in HTTP or in a pause (630 operations) | no second attempt; control returns to the caller in 0.3 ms (median) |
| Deadline overshoot for the budget-before-semaphore variant (360 operations) | median 1.3 ms, maximum 5.3 ms |
| Retry on a transient 503 / on a persistent 503 | 90/90 within budget / 3 requests per operation and no success |

Full tables for all ten scenarios: [results/published-2026-09-21/derived/tables.md](results/published-2026-09-21/derived/tables.md). Hypotheses written before the run and their status after: [docs/hypotheses.md](docs/hypotheses.md).

## Scenarios

Common profile: budget 1000 ms, up to 3 attempts, `ClientTimeout(total=0.4, connect=0.3, sock_connect=0.3)`, pauses 100 and 200 ms, retry on 503 and on a per-attempt timeout, semaphore 8, connector 8. Each scenario changes one thing:

| File | Server / resources | What it shows |
|---|---|---|
| `healthy.yaml` | 200 after 20 ms | control: medians of all variants coincide on the happy path |
| `transient_error.yaml` | 503 after 50 ms, then 200 after 50 ms | retry pays off within the budget |
| `persistent_error.yaml` | 503 after 50 ms, always | retry only multiplies requests |
| `slow_headers.yaml` | headers after 800 ms, attempt `total` 400 ms | attempts and pauses adding up |
| `slow_body.yaml` | 16 chunks, 75 ms between them; `total` 1600, `sock_read` 200 | headers are not the result |
| `semaphore_wait.yaml` | semaphore 1, held 1100 ms from t0 | the central case: is admission inside the budget |
| `pool_wait.yaml` | connector 1, held 1100 ms from t0; `total`/`connect` 2000 | the pool queue is inside the attempt |
| `cancel_in_http.yaml` | caller cancels 100 ms after the server saw the request | cancellation does not retry; server keeps working |
| `cancel_in_backoff.yaml` | caller cancels 50 ms into a 600 ms pause | cancellation in a pause; single attempt not applicable |
| `permanent_error.yaml` | 400 after 20 ms | non-retryable status |

`experiments/suites/core.yaml` lists all ten; `suites/smoke.yaml` picks five quick ones.

## Reproducing the published run

Published data lives in `results/published-2026-09-21/`, one directory per scenario: `manifest.json` (code commit, versions, environment, resolved config), `operations.csv`, `attempts.csv`, `summary.json`, `validation.json`, `checksums.sha256` and `derived/` with figures and tables. Event logs (`*-events.jsonl`, 24 MB) are packed in `events.tar.gz` next to them.

```bash
tar -xzf results/published-2026-09-21/events.tar.gz -C results
uv run python -m tools.validate_results results/published-2026-09-21     # invariants, checksums, summary recomputed from CSV
uv run python -m tools.plot_results results/published-2026-09-21         # lab figures, all variants
uv run python -m tools.plot_results results/published-2026-09-21 --compact   # two-variant figures with plain labels
uv run python -m tools.build_tables results/published-2026-09-21
```

To measure on your own machine:

```bash
make benchmark RUN=local-01         # all ten scenarios, roughly 40 minutes
make validate-results RUN=local-01
```

Absolute milliseconds will differ. What should reproduce is where each variant's boundary falls relative to t0 + budget and the outcome pattern per scenario. How the published run was produced, including which commits it came from, is in [results/README.md](results/README.md).

## How the bench works

- **Real sockets, one process.** Client and server are aiohttp on `127.0.0.1` in the same event loop, so client and server events share one clock (`loop.time()`).
- **One adapter for all variants.** An attempt is one `session.get()`; the body is read in full and checked before an attempt counts as success. HTTP statuses are returned, not raised; the retry policy decides.
- **Two sources of `TimeoutError` never mix.** Inside the adapter a `TimeoutError` can only come from aiohttp's timers (per-attempt). The outer `asyncio.timeout_at` delivers `CancelledError` and converts it only at its own exit (deadline). Caller cancellation is re-raised after cleanup, never swallowed.
- **Queues are created, not assumed.** A control task takes the semaphore (or a control request holds the pool's only connection with an unfinished body) and signals readiness before the measured operation starts. No `sleep(0.1)`; if the queue was not there, the run is marked invalid.
- **Everything is an event.** Semaphore wait, pool queue (via `TraceConfig`), headers, body, backoff, cancellation and server-side handler phases are recorded in memory; CSV rows, summaries and figures are derived from them and can be recomputed.
- **Cancellation is targeted.** External cancels fire after a specific observed event (server started the request, backoff started) plus a delay.

Details and the reasoning behind each number: [docs/methodology.md](docs/methodology.md). Design decisions: [docs/decisions/](docs/decisions/).

## Project layout

```text
http_deadline/
├── __main__.py               CLI entry: parses args, loads config, wires dependencies
├── application/              strict YAML config (pydantic), manifest, composition root, run loop
├── domains/                  entities, retry policy, deadline arithmetic, metrics, validation
│   └── use_cases/            ExecuteOperation (the four boundaries), RunExperiment (one repetition)
├── adapters/
│   ├── http/                 aiohttp adapter: one call, full body, tracing → events
│   ├── upstream/             loopback server, per-operation scripts, gates, control request
│   └── results/              in-memory recorder, CSV/JSONL writer
└── presentors/cli/           argparse parser and terminal reports
tests/                        mirrors the package; integration tests use real loopback sockets
experiments/                  one YAML per scenario, suites/core.yaml and suites/smoke.yaml
tools/                        validate_results, plot_results, build_tables, verify_links
examples/deadline_placement.py  the two placements above, runnable; tests/test_deadline_placement.py
docs/                         methodology, limitations, data schema, hypotheses, claims, ADRs
results/                      published raw data; local runs are git-ignored
```

Import direction is enforced by `import-linter`: domains know nothing about adapters, application or presentors; presentors talk to domains only; `__main__` is the only place that sees everything.

## Development

```bash
make lint-ci   # ruff, mypy, import-linter
make test-ci   # pytest with coverage; integration tests hit real loopback sockets
make help      # every target with a one-line description
```

`tests/test_architecture.py` copies the package, injects a forbidden import and asserts that `lint-imports` goes red. CI (`.github/workflows/ci.yaml`) runs lint, tests, the smoke suite with validation and plots, and the docs gate (`make docs-check`: no placeholders, no dead local links in the READMEs, the example runs).

## Limitations

Loopback only (no DNS, TLS, proxy or network delay); one event loop for client and server; synthetic delays; closed-loop load with one operation at a time; `handler_cancellation=false` on the server; cooperative cancellation, not hard real-time; no independent reproduction by another person yet. Consequences of each: [docs/limitations.md](docs/limitations.md).

## Documents

- [docs/claims.md](docs/claims.md) — every claim drawn from the bench → where the evidence is.
- [docs/hypotheses.md](docs/hypotheses.md) — hypotheses fixed before the run, status after.
- [docs/methodology.md](docs/methodology.md) — t0, clocks, N, warmup, rotation, quantiles.
- [docs/data-schema.md](docs/data-schema.md) — fields, units, null rules, terminal outcomes.
- [docs/dependency-audit.md](docs/dependency-audit.md) — what was checked in aiohttp 3.14.3 and asyncio sources.
- [docs/related-work.md](docs/related-work.md) — what was already published on Habr and how this differs.
- [docs/decisions/](docs/decisions/) — ADRs: where the operation starts, what the semaphore bounds, deadline vs per-attempt timeout.

## License

[MIT](LICENSE)

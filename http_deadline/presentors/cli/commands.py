"""Terminal reports. Expected client failures (503, deadline) are results."""

import sys
from collections.abc import Mapping
from typing import Any

from http_deadline.domains.entities import ExperimentResult, Outcome, PolicyId

EXIT_OK = 0
EXIT_CONFIG = 2
EXIT_HARNESS = 3
EXIT_INTERRUPTED = 130

TIMELINE_EVENTS = (
    "operation_started",
    "holder_ready",
    "semaphore_wait_started",
    "semaphore_acquired",
    "semaphore_wait_interrupted",
    "attempt_started",
    "pool_wait_started",
    "pool_wait_finished",
    "headers_received",
    "body_read_finished",
    "attempt_finished",
    "attempt_cancelled",
    "backoff_started",
    "backoff_finished",
    "external_cancel_requested",
    "cancellation_observed",
    "scope_expired_observed",
    "operation_finished",
    "server_request_started",
    "server_headers_prepared",
    "server_body_finished",
    "server_handler_finished",
)


def print_demo(result: ExperimentResult) -> int:
    """One timeline per policy, offsets relative to the operation's t0."""
    out = sys.stdout
    for observation in result.operations:
        if observation.identity.role.value != "measured":
            continue
        identity = observation.identity
        t0 = observation.started_s
        out.write(
            f"\n== {identity.policy.label} {identity.policy.value} "
            f"-> {observation.outcome.value} "
            f"in {(observation.completed_s - t0) * 1000:.1f} ms"
        )
        if (
            observation.result is not None
            and observation.result.enforced_deadline_s is not None
        ):
            enforced_ms = (observation.result.enforced_deadline_s - t0) * 1000
            out.write(f" (enforced deadline at {enforced_ms:.0f} ms)")
        out.write("\n")
        for recorded in result.events:
            event = recorded.event
            if (
                event.operation_id != identity.operation_id
                or event.name not in TIMELINE_EVENTS
            ):
                continue
            attempt = f" a{event.attempt_no}" if event.attempt_no else ""
            attrs = " ".join(f"{k}={_attr(v)}" for k, v in event.attributes.items())
            offset_ms = (event.at_s - t0) * 1000
            line = f"{offset_ms:8.1f} ms  {event.source:6}{attempt:4} {event.name}"
            out.write(f"  {line} {attrs}\n")
    return EXIT_HARNESS if result.run_status != "valid" else EXIT_OK


def print_run_report(
    result: ExperimentResult,
    validation: Mapping[str, Any],
    summary: Mapping[str, Any],
    destination: str,
) -> int:
    out = sys.stdout
    out.write(
        f"\n{result.scenario_id}: run_status={result.run_status} -> {destination}\n"
    )
    for policy in result.not_applicable:
        out.write(f"  {policy.label}: not_applicable\n")
    for cell in summary["cells"]:
        label = PolicyId(cell["policy_id"]).label
        rate = cell["useful_success_rate"]
        rate_text = "n/a" if rate is None else f"{rate:.0%}"
        out.write(
            f"  {label}: N={cell['n_started']} useful={rate_text} "
            f"late={cell['n_success_late']} "
            f"deadline={cell['n_' + Outcome.DEADLINE_EXCEEDED.value]} "
            f"cancelled={cell['n_' + Outcome.EXTERNALLY_CANCELLED.value]} "
            f"p50={_fmt(cell['p50_all_ms'])} p95={_fmt(cell['p95_all_ms'])} "
            f"attempts/op={_fmt(cell['adapter_attempts_per_op'], 2)} "
            f"arrivals/op={_fmt(cell['server_arrivals_per_op'], 2)}\n"
        )
    if not validation["ok"]:
        out.write("  validation problems:\n")
        for problem in validation["problems"][:20]:
            out.write(f"    - {problem}\n")
    if result.run_status != "valid" or not validation["ok"]:
        out.write(
            "  experiment did not complete cleanly (see manifest.invalid_reasons)\n"
        )
        return EXIT_HARNESS
    return EXIT_OK


def _attr(value: object) -> object:
    if isinstance(value, float):
        return f"{value:.4f}"
    return getattr(value, "value", value)


def _fmt(value: float | None, digits: int = 0) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"

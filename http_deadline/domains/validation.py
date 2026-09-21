"""Integrity checks over raw rows; shared by the writer and validate_results."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from http_deadline.domains.entities import Outcome, PolicyId, ScenarioType
from http_deadline.domains.metrics import summarize


@dataclass(frozen=True, slots=True)
class ExpectedRun:
    """What the configuration promised; rows are checked against it."""

    policies: tuple[str, ...]
    not_applicable: tuple[str, ...]
    repetitions: int
    operations_per_policy: int
    warmup_operations: int
    scenario_type: ScenarioType


KNOWN_POLICIES = {p.value for p in PolicyId}
KNOWN_OUTCOMES = {o.value for o in Outcome}


def _num(value: object) -> float | None:
    if value in (None, ""):
        return None
    return float(value)  # type: ignore[arg-type]


def _truthy(value: object) -> bool:
    return value in (True, "True", "true", 1, "1")


def validate(  # noqa: C901 - a flat checklist reads better than helpers per rule
    operations: Sequence[Mapping[str, Any]],
    attempts: Sequence[Mapping[str, Any]],
    events: Iterable[Mapping[str, Any]],
    *,
    max_attempts: int,
    expected: ExpectedRun | None = None,
) -> dict[str, Any]:
    problems: list[str] = []
    events = list(events)
    ids = [str(r["operation_id"]) for r in operations]
    for operation_id, count in Counter(ids).items():
        if count > 1:
            problems.append(f"duplicate operation_id {operation_id}")
    attempts_by_op: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for row in attempts:
        attempts_by_op[str(row["operation_id"])].append(row)
    for operation_id, rows in attempts_by_op.items():
        numbers = [int(r["attempt_no"]) for r in rows]
        if len(numbers) != len(set(numbers)):
            problems.append(f"duplicate attempt_no in {operation_id}")
        if operation_id not in set(ids):
            problems.append(f"attempt without operation {operation_id}")

    events_by_op: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for event in events:
        if event.get("operation_id") is not None:
            events_by_op[str(event["operation_id"])].append(event)

    for row in operations:
        operation_id = str(row["operation_id"])
        if row["policy_id"] not in KNOWN_POLICIES:
            problems.append(f"{operation_id}: unknown policy {row['policy_id']}")
        if row["outcome"] not in KNOWN_OUTCOMES:
            problems.append(f"{operation_id}: unknown outcome {row['outcome']}")
        duration = _num(row.get("duration_ms"))
        if duration is None or duration < 0:
            problems.append(f"{operation_id}: bad duration {duration}")
        adapter_attempts = _num(row.get("adapter_attempts")) or 0
        if adapter_attempts > max_attempts:
            problems.append(
                f"{operation_id}: {adapter_attempts} attempts > {max_attempts}"
            )
        if len(attempts_by_op.get(operation_id, [])) != int(adapter_attempts):
            problems.append(
                f"{operation_id}: attempts.csv disagrees with adapter_attempts"
            )
        op_events = events_by_op.get(operation_id, [])
        names = [str(e["event"]) for e in op_events]
        if names.count("operation_started") != 1:
            problems.append(f"{operation_id}: expected one operation_started")
        if names.count("operation_finished") != 1:
            problems.append(f"{operation_id}: expected one operation_finished")
        problems.extend(_check_backoff(operation_id, op_events))
        if row["policy_id"] == PolicyId.OPERATION_DEADLINE.value:
            problems.extend(
                _check_no_attempt_after_deadline(operation_id, row, op_events)
            )
        if row["outcome"] in (
            Outcome.HARNESS_ERROR.value,
            Outcome.HARNESS_TIMEOUT.value,
        ):
            problems.append(
                f"{operation_id}: harness outcome {row['outcome']}: {row.get('note')}"
            )

    if expected is not None:
        problems.extend(check_completeness(operations, expected))
        problems.extend(check_queue(operations, events_by_op, expected.scenario_type))

    summary = summarize(operations)
    for cell in summary["cells"]:
        if not cell["outcomes_balance_ok"]:
            problems.append(
                f"{cell['scenario_id']}/{cell['policy_id']}: outcomes != n_started"
            )
    return {"schema_version": 1, "ok": not problems, "problems": problems}


def check_completeness(
    operations: Sequence[Mapping[str, Any]], expected: ExpectedRun
) -> list[str]:
    """Every (repetition, policy) cell must hold exactly the promised rows."""
    problems: list[str] = []
    applicable = [p for p in expected.policies if p not in expected.not_applicable]
    counts: Counter[tuple[int, str, str]] = Counter(
        (int(r["repetition_id"]), str(r["policy_id"]), str(r["role"]))
        for r in operations
    )
    for repetition in range(expected.repetitions):
        for policy in applicable:
            measured = counts.get((repetition, policy, "measured"), 0)
            warmup = counts.get((repetition, policy, "warmup"), 0)
            if measured != expected.operations_per_policy:
                problems.append(
                    f"repetition {repetition}/{policy}: {measured} measured, "
                    f"expected {expected.operations_per_policy}"
                )
            if warmup != expected.warmup_operations:
                problems.append(
                    f"repetition {repetition}/{policy}: {warmup} warmup operations, "
                    f"expected {expected.warmup_operations}"
                )
    seen = {(rep, pol) for rep, pol, _ in counts}
    for repetition, policy in sorted(seen):
        if repetition >= expected.repetitions or policy not in applicable:
            problems.append(f"unexpected rows for repetition {repetition}/{policy}")
    return problems


def check_queue(
    operations: Sequence[Mapping[str, Any]],
    events_by_op: Mapping[str, list[Mapping[str, Any]]],
    scenario_type: ScenarioType,
) -> list[str]:
    """The queue a scenario promises must be visible in each operation's events."""
    problems: list[str] = []
    for row in operations:
        if row.get("role") != "measured":
            continue
        operation_id = str(row["operation_id"])
        seq = {e["event"]: int(e["seq"]) for e in events_by_op.get(operation_id, [])}
        if scenario_type is ScenarioType.SEMAPHORE_WAIT:
            if "holder_ready" not in seq or seq["holder_ready"] > seq.get(
                "operation_started", -1
            ):
                problems.append(
                    f"{operation_id}: holder_ready not before operation_started"
                )
            if "semaphore_acquired" in seq and seq["semaphore_acquired"] < seq.get(
                "holder_release_requested", 1 << 62
            ):
                problems.append(
                    f"{operation_id}: semaphore acquired before the holder released it"
                )
        elif scenario_type is ScenarioType.POOL_WAIT:
            if "pool_wait_started" not in seq:
                problems.append(
                    f"{operation_id}: no pool_wait_started; the pool was not busy"
                )
            if "pool_wait_finished" in seq and seq["pool_wait_finished"] < seq.get(
                "control_release_requested", 1 << 62
            ):
                problems.append(
                    f"{operation_id}: pool queue ended before the control released it"
                )
    return problems


def _check_backoff(operation_id: str, events: list[Mapping[str, Any]]) -> list[str]:
    """No backoff may start after the last attempt that was actually made."""
    problems = []
    attempt_starts = [
        int(e["attempt_no"]) for e in events if e["event"] == "attempt_started"
    ]
    last_attempt = max(attempt_starts, default=0)
    for event in events:
        if (
            event["event"] == "backoff_started"
            and int(event["attempt_no"]) >= last_attempt
        ):
            finished = any(
                e["event"] == "attempt_started"
                and int(e["attempt_no"]) > int(event["attempt_no"])
                for e in events
            )
            cancelled = any(e["event"] == "cancellation_observed" for e in events)
            expired = any(e["event"] == "scope_expired_observed" for e in events)
            if not (finished or cancelled or expired):
                problems.append(f"{operation_id}: backoff after the last attempt")
    return problems


def _check_no_attempt_after_deadline(
    operation_id: str, row: Mapping[str, Any], events: list[Mapping[str, Any]]
) -> list[str]:
    enforced = _num(row.get("enforced_deadline_offset_ms"))
    if enforced is None:
        return [f"{operation_id}: D without enforced deadline"]
    late = [
        e
        for e in events
        if e["event"] == "attempt_started" and float(e["offset_ms"]) > enforced
    ]
    return [f"{operation_id}: attempt started after enforced deadline"] if late else []


def resources_ok(operations: Iterable[Mapping[str, Any]]) -> list[str]:
    return [
        f"{r['operation_id']}: local resources not released"
        for r in operations
        if not _truthy(r.get("local_resources_released"))
    ]

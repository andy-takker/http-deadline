"""Derive flat CSV rows from observations and the raw event log.

Everything here is recomputable from client/server events; nothing is
measured twice. Missing phases stay ``None`` and are never replaced by 0.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from http_deadline.domains.entities import (
    ExperimentResult,
    ExperimentSpec,
    OperationObservation,
    Outcome,
    PolicyId,
    RecordedEvent,
)

OPERATION_FIELDS = (
    "run_id",
    "repetition_id",
    "scenario_id",
    "policy_id",
    "operation_id",
    "role",
    "submitted_offset_ms",
    "started_offset_ms",
    "completed_offset_ms",
    "duration_ms",
    "budget_ms",
    "target_deadline_offset_ms",
    "enforced_deadline_offset_ms",
    "outcome",
    "last_failure_kind",
    "last_http_status",
    "adapter_attempts",
    "server_arrivals",
    "semaphore_wait_ms",
    "pool_wait_ms",
    "backoff_ms",
    "body_ready_offset_ms",
    "external_cancel_requested_offset_ms",
    "scope_expired",
    "payload_ready",
    "overshoot_ms",
    "success_within_budget",
    "local_resources_released",
    "server_observation_complete",
    "note",
)

ATTEMPT_FIELDS = (
    "operation_id",
    "attempt_no",
    "started_offset_ms",
    "finished_offset_ms",
    "attempt_duration_ms",
    "status",
    "failure_kind",
    "interrupted",
    "timeout_total_ms",
    "pool_wait_ms",
    "pool_wait_interrupted",
    "connection_mode",
    "headers_offset_ms",
    "body_finished_offset_ms",
    "response_context_exited_offset_ms",
    "bytes_read",
    "application_send_events",
    "server_arrivals",
)


def ms(value: float | None, origin: float) -> float | None:
    return None if value is None else round((value - origin) * 1000, 3)


def dur_ms(value: float | None) -> float | None:
    return None if value is None else round(value * 1000, 3)


def _index_events(
    events: Iterable[RecordedEvent],
) -> dict[str, list[RecordedEvent]]:
    by_operation: dict[str, list[RecordedEvent]] = defaultdict(list)
    for recorded in events:
        if recorded.event.operation_id is not None:
            by_operation[recorded.event.operation_id].append(recorded)
    return by_operation


def operation_rows(
    result: ExperimentResult, spec: ExperimentSpec
) -> list[dict[str, Any]]:
    by_operation = _index_events(result.events)
    origin = result.origin_s
    rows = []
    for observation in result.operations:
        events = by_operation.get(observation.identity.operation_id, [])
        rows.append(_operation_row(observation, events, origin, spec))
    return rows


def _operation_row(
    observation: OperationObservation,
    events: list[RecordedEvent],
    origin: float,
    spec: ExperimentSpec,
) -> dict[str, Any]:
    identity = observation.identity
    result = observation.result
    duration_s = observation.completed_s - observation.started_s
    budget_s = spec.operation.budget_s
    target_s = observation.started_s + budget_s
    pool_wait_s = sum(
        wait
        for wait, _ in (_pool_wait(events, a) for a in _attempt_numbers(events))
        if wait is not None
    )
    attempts = result.attempts if result is not None else len(_attempt_numbers(events))
    success = observation.outcome is Outcome.SUCCESS
    return {
        "run_id": identity.run_id,
        "repetition_id": identity.repetition_id,
        "scenario_id": identity.scenario_id,
        "policy_id": identity.policy.value,
        "operation_id": identity.operation_id,
        "role": identity.role.value,
        "submitted_offset_ms": ms(observation.submitted_s, origin),
        "started_offset_ms": ms(observation.started_s, origin),
        "completed_offset_ms": ms(observation.completed_s, origin),
        "duration_ms": dur_ms(duration_s),
        "budget_ms": dur_ms(budget_s),
        "target_deadline_offset_ms": ms(target_s, origin),
        "enforced_deadline_offset_ms": ms(_enforced_s(observation, budget_s), origin),
        "outcome": observation.outcome.value,
        "last_failure_kind": (
            result.last_failure_kind.value
            if result is not None and result.last_failure_kind is not None
            else None
        ),
        "last_http_status": result.last_http_status if result is not None else None,
        "adapter_attempts": attempts,
        "server_arrivals": observation.server.arrivals if observation.server else None,
        "semaphore_wait_ms": dur_ms(_semaphore_wait(events)),
        "pool_wait_ms": dur_ms(pool_wait_s) if _attempt_numbers(events) else None,
        "backoff_ms": dur_ms(_backoff_total(events)),
        "body_ready_offset_ms": ms(
            result.body_ready_s if result is not None else None, origin
        ),
        "external_cancel_requested_offset_ms": ms(
            observation.external_cancel_requested_s, origin
        ),
        "scope_expired": result.scope_expired
        if result is not None
        else _scope_expired(events),
        "payload_ready": result.payload_ready if result is not None else False,
        "overshoot_ms": dur_ms(max(0.0, duration_s - budget_s)),
        "success_within_budget": success and duration_s <= budget_s,
        "local_resources_released": observation.resources_released,
        "server_observation_complete": (
            observation.server.complete if observation.server else None
        ),
        "note": observation.note,
    }


def _enforced_s(observation: OperationObservation, budget_s: float) -> float | None:
    """D enforces t0 + B by definition, even if the task was cancelled before
    it could report a result; C's boundary depends on admission and is only
    known from the result."""
    if observation.result is not None:
        return observation.result.enforced_deadline_s
    if observation.identity.policy is PolicyId.OPERATION_DEADLINE:
        return observation.started_s + budget_s
    return None


def attempt_rows(
    result: ExperimentResult, spec: ExperimentSpec
) -> list[dict[str, Any]]:
    by_operation = _index_events(result.events)
    origin = result.origin_s
    timeout_total_ms = dur_ms(spec.operation.timeouts.total_s)
    rows = []
    for observation in result.operations:
        events = by_operation.get(observation.identity.operation_id, [])
        for attempt_no in _attempt_numbers(events):
            rows.append(
                _attempt_row(observation, events, attempt_no, origin, timeout_total_ms)
            )
    return rows


def _attempt_row(
    observation: OperationObservation,
    events: list[RecordedEvent],
    attempt_no: int,
    origin: float,
    timeout_total_ms: float | None,
) -> dict[str, Any]:
    started = _first(events, "attempt_started", attempt_no)
    finished = _first(events, "attempt_finished", attempt_no)
    cancelled = _first(events, "attempt_cancelled", attempt_no)
    end = finished or cancelled
    end_s = end.event.at_s if end else observation.completed_s
    pool_wait_s, pool_interrupted = _pool_wait(events, attempt_no)
    created = _first(events, "connection_created", attempt_no)
    reused = _first(events, "connection_reused", attempt_no)
    headers = _first(events, "headers_received", attempt_no)
    body = _first(events, "body_read_finished", attempt_no)
    exited = _first(events, "response_context_exited", attempt_no)
    attrs = finished.event.attributes if finished else {}
    return {
        "operation_id": observation.identity.operation_id,
        "attempt_no": attempt_no,
        "started_offset_ms": ms(started.event.at_s if started else None, origin),
        "finished_offset_ms": ms(end_s, origin),
        "attempt_duration_ms": dur_ms(end_s - started.event.at_s) if started else None,
        "status": attrs.get("status"),
        "failure_kind": _enum_value(attrs.get("failure_kind")),
        "interrupted": finished is None,
        "timeout_total_ms": timeout_total_ms,
        "pool_wait_ms": dur_ms(pool_wait_s),
        "pool_wait_interrupted": pool_interrupted,
        "connection_mode": "created" if created else ("reused" if reused else None),
        "headers_offset_ms": ms(headers.event.at_s if headers else None, origin),
        "body_finished_offset_ms": ms(body.event.at_s if body else None, origin),
        "response_context_exited_offset_ms": ms(
            exited.event.at_s if exited else None, origin
        ),
        "bytes_read": body.event.attributes.get("bytes") if body else None,
        "application_send_events": sum(
            1
            for r in events
            if r.event.name == "request_headers_sent"
            and r.event.attempt_no == attempt_no
        ),
        "server_arrivals": sum(
            1
            for r in events
            if r.event.source == "server"
            and r.event.name == "server_request_started"
            and r.event.attempt_no == attempt_no
            and r.event.attributes.get("role") == "measured"
        ),
    }


def _attempt_numbers(events: list[RecordedEvent]) -> list[int]:
    numbers = sorted(
        {
            r.event.attempt_no
            for r in events
            if r.event.name == "attempt_started" and r.event.attempt_no is not None
        }
    )
    return numbers


def _first(
    events: list[RecordedEvent], name: str, attempt_no: int | None = None
) -> RecordedEvent | None:
    for recorded in events:
        if recorded.event.name == name and (
            attempt_no is None or recorded.event.attempt_no == attempt_no
        ):
            return recorded
    return None


def _pool_wait(
    events: list[RecordedEvent], attempt_no: int
) -> tuple[float | None, bool]:
    """Queue interval; if interrupted, closed by the attempt's own end."""
    started = _first(events, "pool_wait_started", attempt_no)
    if started is None:
        return None, False
    finished = _first(events, "pool_wait_finished", attempt_no)
    if finished is not None:
        return finished.event.at_s - started.event.at_s, False
    end = _first(events, "attempt_cancelled", attempt_no) or _first(
        events, "attempt_finished", attempt_no
    )
    if end is None:
        return None, True
    return end.event.at_s - started.event.at_s, True


def _semaphore_wait(events: list[RecordedEvent]) -> float | None:
    started = _first(events, "semaphore_wait_started")
    if started is None:
        return None
    end = _first(events, "semaphore_acquired") or _first(
        events, "semaphore_wait_interrupted"
    )
    if end is None:
        return None
    return end.event.at_s - started.event.at_s


def _backoff_total(events: list[RecordedEvent]) -> float | None:
    starts = [r for r in events if r.event.name == "backoff_started"]
    if not starts:
        return None
    total = 0.0
    for start in starts:
        end = _first(events, "backoff_finished", start.event.attempt_no) or _first(
            events, "backoff_interrupted", start.event.attempt_no
        )
        if end is None:
            # Logs written before backoff_interrupted existed: close the pause
            # by the first observation of the cancellation or of the expired scope.
            end = _first_after(
                events, ("cancellation_observed", "scope_expired_observed"), start
            )
        if end is not None:
            total += end.event.at_s - start.event.at_s
    return total


def _first_after(
    events: list[RecordedEvent], names: tuple[str, ...], after: RecordedEvent
) -> RecordedEvent | None:
    for recorded in events:
        if recorded.event.name in names and recorded.seq > after.seq:
            return recorded
    return None


def _scope_expired(events: list[RecordedEvent]) -> bool:
    return _first(events, "scope_expired_observed") is not None


def _enum_value(value: object) -> object:
    return getattr(value, "value", value)


def event_row(recorded: RecordedEvent, run_id: str, origin: float) -> Mapping[str, Any]:
    event = recorded.event
    return {
        "schema_version": 1,
        "seq": recorded.seq,
        "source": event.source,
        "event": event.name,
        "run_id": run_id,
        "operation_id": event.operation_id,
        "attempt_no": event.attempt_no,
        "offset_ms": ms(event.at_s, origin),
        "attributes": {k: _enum_value(v) for k, v in event.attributes.items()},
    }

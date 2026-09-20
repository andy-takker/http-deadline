"""Derived metrics, recomputable from operations.csv without hand constants."""

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import Any

from http_deadline.domains.entities import Outcome

TERMINAL_OUTCOMES = tuple(o.value for o in Outcome)
CANCEL_SCENARIO_PREFIX = "cancel_"


def nearest_rank(values: Iterable[float], p: float) -> float | None:
    """Q(p) = x[ceil(p*n) - 1] on sorted x; None for an empty sample."""
    if not 0 < p <= 1:
        raise ValueError("p must be in (0, 1]")
    data = sorted(values)
    if not data:
        return None
    return data[math.ceil(p * len(data)) - 1]


def _truthy(value: object) -> bool:
    return value in (True, "True", "true", 1, "1")


def _number(value: object) -> float | None:
    if value in (None, ""):
        return None
    return float(value)  # type: ignore[arg-type]


def summarize(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """Per (scenario, policy) and per repetition; only measured operations."""
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = defaultdict(list)
    for row in rows:
        if row.get("role") != "measured":
            continue
        groups[(str(row["scenario_id"]), str(row["policy_id"]))].append(row)
    cells = []
    for (scenario_id, policy_id), group in sorted(groups.items()):
        cell = _cell(group)
        cell["scenario_id"] = scenario_id
        cell["policy_id"] = policy_id
        reps: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in group:
            reps[str(row["repetition_id"])].append(row)
        cell["repetitions"] = {rep: _cell(rows_) for rep, rows_ in sorted(reps.items())}
        cells.append(cell)
    return {"schema_version": 1, "quantile_method": "nearest_rank", "cells": cells}


def _cell(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    n_started = len(rows)
    counts = {outcome: 0 for outcome in TERMINAL_OUTCOMES}
    for row in rows:
        counts[str(row["outcome"])] += 1
    within = sum(1 for r in rows if _truthy(r.get("success_within_budget")))
    n_success = counts[Outcome.SUCCESS.value]
    durations = [d for r in rows if (d := _number(r.get("duration_ms"))) is not None]
    success_durations = [
        d
        for r in rows
        if str(r["outcome"]) == Outcome.SUCCESS.value
        and (d := _number(r.get("duration_ms"))) is not None
    ]
    attempts = [
        a for r in rows if (a := _number(r.get("adapter_attempts"))) is not None
    ]
    arrivals = [a for r in rows if (a := _number(r.get("server_arrivals"))) is not None]
    overshoots = [o for r in rows if (o := _number(r.get("overshoot_ms"))) is not None]
    is_cancel_scenario = all(
        str(r["scenario_id"]).startswith(CANCEL_SCENARIO_PREFIX) for r in rows
    )
    return {
        "n_started": n_started,
        "n_success": n_success,
        "n_success_within_budget": within,
        "n_success_late": n_success - within,
        **{
            f"n_{outcome}": count
            for outcome, count in counts.items()
            if outcome != "success"
        },
        "outcomes_balance_ok": sum(counts.values()) == n_started,
        "useful_success_rate": (within / n_started)
        if n_started and not is_cancel_scenario
        else None,
        "cancel_scenario": is_cancel_scenario,
        "p50_all_ms": nearest_rank(durations, 0.5),
        "p95_all_ms": nearest_rank(durations, 0.95),
        "max_all_ms": max(durations) if durations else None,
        "p50_success_ms": nearest_rank(success_durations, 0.5),
        "p95_success_ms": nearest_rank(success_durations, 0.95),
        "n_success_durations": len(success_durations),
        "adapter_attempts_per_op": (sum(attempts) / n_started) if n_started else None,
        "server_arrivals_per_op": (sum(arrivals) / len(arrivals)) if arrivals else None,
        "adapter_attempts_total": int(sum(attempts)),
        "server_arrivals_total": int(sum(arrivals)),
        "p50_overshoot_ms": nearest_rank(overshoots, 0.5),
        "max_overshoot_ms": max(overshoots) if overshoots else None,
    }

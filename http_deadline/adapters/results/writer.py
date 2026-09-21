import csv
import hashlib
import json
from pathlib import Path
from typing import Any

from http_deadline.adapters.results.rows import (
    ATTEMPT_FIELDS,
    OPERATION_FIELDS,
    attempt_rows,
    event_row,
    operation_rows,
)
from http_deadline.domains.entities import ExperimentResult, ExperimentSpec, PolicyId
from http_deadline.domains.metrics import summarize
from http_deadline.domains.validation import ExpectedRun, resources_ok, validate

RAW_FILES = (
    "manifest.json",
    "operations.csv",
    "attempts.csv",
    "client-events.jsonl",
    "server-events.jsonl",
)


class FileResultWriter:
    """Writes one scenario run into ``destination``; never overwrites a finished run."""

    def __init__(self, spec: ExperimentSpec, overwrite: bool = False) -> None:
        self._spec = spec
        self._overwrite = overwrite

    def write(
        self,
        result: ExperimentResult,
        manifest: dict[str, object],
        destination: Path,
    ) -> dict[str, Any]:
        if destination.exists() and any(destination.iterdir()) and not self._overwrite:
            raise FileExistsError(
                f"{destination} already holds a run; pass --overwrite"
            )
        destination.mkdir(parents=True, exist_ok=True)
        operations = operation_rows(result, self._spec)
        attempts = attempt_rows(result, self._spec)
        events = [event_row(r, result.run_id, result.origin_s) for r in result.events]

        _write_csv(destination / "operations.csv", OPERATION_FIELDS, operations)
        _write_csv(destination / "attempts.csv", ATTEMPT_FIELDS, attempts)
        _write_jsonl(
            destination / "client-events.jsonl",
            [e for e in events if e["source"] == "client"],
        )
        _write_jsonl(
            destination / "server-events.jsonl",
            [e for e in events if e["source"] == "server"],
        )
        manifest = {
            **manifest,
            "run_status": result.run_status,
            "invalid_reasons": list(result.invalid_reasons),
            "policy_orders": [
                [p.value for p in order] for order in result.policy_orders
            ],
            "not_applicable": [p.value for p in result.not_applicable],
            "events_recorded": len(events),
        }
        _write_json(destination / "manifest.json", manifest)

        validation = validate(
            operations,
            attempts,
            events,
            max_attempts=self._spec.operation.retry.max_attempts,
            expected=expected_run(self._spec, result.not_applicable),
        )
        validation["problems"].extend(resources_ok(operations))
        validation["ok"] = not validation["problems"]
        validation["run_status"] = result.run_status
        _write_json(destination / "validation.json", validation)
        _write_json(destination / "summary.json", summarize(operations))
        (destination / "checksums.sha256").write_text(checksums(destination))
        return validation


def expected_run(
    spec: ExperimentSpec, not_applicable: tuple[PolicyId, ...]
) -> ExpectedRun:
    return ExpectedRun(
        policies=tuple(p.value for p in spec.policies),
        not_applicable=tuple(p.value for p in not_applicable),
        repetitions=spec.repetitions,
        operations_per_policy=spec.operations_per_policy,
        warmup_operations=spec.warmup_operations,
        scenario_type=spec.scenario.type,
    )


def checksums(directory: Path) -> str:
    lines = []
    for name in RAW_FILES:
        path = directory / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {name}")
    return "\n".join(lines) + "\n"


def _write_csv(path: Path, fields: tuple[str, ...], rows: list[dict[str, Any]]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _cell(row.get(k)) for k in fields})


def _cell(value: object) -> object:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


def _write_jsonl(path: Path, rows: list[Any]) -> None:
    with path.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")


def _write_json(path: Path, payload: object) -> None:
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False, default=str) + "\n"
    )

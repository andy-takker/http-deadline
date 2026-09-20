"""Validate a run directory: schemas, invariants, checksums, recomputed summary.

uv run python -m tools.validate_results results/<run-id>
"""

import sys
from pathlib import Path

from http_deadline.domains.metrics import summarize
from http_deadline.domains.validation import resources_ok, validate
from tools.results_io import (
    read_csv,
    read_json,
    read_jsonl,
    scenario_dirs,
    verify_checksums,
)


def validate_dir(scenario_dir: Path) -> list[str]:
    manifest = read_json(scenario_dir / "manifest.json")
    operations = read_csv(scenario_dir / "operations.csv")
    attempts = read_csv(scenario_dir / "attempts.csv")
    events = read_jsonl(scenario_dir / "client-events.jsonl") + read_jsonl(
        scenario_dir / "server-events.jsonl"
    )
    max_attempts = manifest["resolved_config"]["operation"]["max_attempts"]
    report = validate(operations, attempts, events, max_attempts=max_attempts)
    problems = list(report["problems"])
    problems.extend(resources_ok(operations))
    problems.extend(verify_checksums(scenario_dir))
    if manifest["run_status"] != "valid":
        problems.append(
            f"run_status={manifest['run_status']}: {manifest['invalid_reasons']}"
        )
    stored = read_json(scenario_dir / "summary.json")
    if stored != summarize(operations):
        problems.append(
            "summary.json does not match a recomputation from operations.csv"
        )
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write(__doc__ or "")
        return 2
    run_dir = Path(argv[1])
    exit_code = 0
    for scenario_dir in scenario_dirs(run_dir):
        problems = validate_dir(scenario_dir)
        status = "ok" if not problems else f"{len(problems)} problem(s)"
        print(f"{scenario_dir.name}: {status}")
        for problem in problems[:30]:
            print(f"  - {problem}")
        if problems:
            exit_code = 3
    return exit_code


if __name__ == "__main__":
    sys.exit(main(sys.argv))

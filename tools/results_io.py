"""Shared readers for the raw run directory. Tools never make HTTP calls."""

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

RAW_FILES = (
    "manifest.json",
    "operations.csv",
    "attempts.csv",
    "client-events.jsonl",
    "server-events.jsonl",
)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open() as handle:
        return [json.loads(line) for line in handle if line.strip()]


def read_json(path: Path) -> Any:
    return json.loads(path.read_text())


def scenario_dirs(run_dir: Path) -> list[Path]:
    """A run dir holds one sub-directory per scenario (or is itself a scenario)."""
    if (run_dir / "manifest.json").exists():
        return [run_dir]
    return sorted(p for p in run_dir.iterdir() if (p / "manifest.json").exists())


def verify_checksums(scenario_dir: Path) -> list[str]:
    problems = []
    listed = {}
    for line in (scenario_dir / "checksums.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        listed[name] = digest
    for name in RAW_FILES:
        actual = hashlib.sha256((scenario_dir / name).read_bytes()).hexdigest()
        if listed.get(name) != actual:
            problems.append(f"{scenario_dir.name}/{name}: checksum mismatch")
    return problems


def num(value: str | None) -> float | None:
    return None if value in (None, "") else float(value)  # type: ignore[arg-type]

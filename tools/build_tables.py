"""Markdown tables and a numbers.json, from summary.json only.

uv run python -m tools.build_tables results/<run-id> [--out derived] [--allow-invalid]
"""

import json
import sys
from pathlib import Path
from typing import Any

from http_deadline.domains.entities import PolicyId
from tools.results_io import publishable, read_json, scenario_dirs

COLUMNS = (
    ("N", "n_started", "d"),
    ("успешно в срок", "n_success_within_budget", "d"),
    ("успешно поздно", "n_success_late", "d"),
    ("deadline", "n_deadline_exceeded", "d"),
    ("исчерпано", "n_attempts_exhausted", "d"),
    ("ошибка", "n_upstream_error", "d"),
    ("отменено", "n_externally_cancelled", "d"),
    ("p50, мс", "p50_all_ms", ".0f"),
    ("p95, мс", "p95_all_ms", ".0f"),
    ("макс, мс", "max_all_ms", ".0f"),
    ("попыток/оп", "adapter_attempts_per_op", ".2f"),
    ("запросов/оп", "server_arrivals_per_op", ".2f"),
)


def fmt(value: Any, spec: str) -> str:
    if value is None:
        return "n/a"
    return format(value, spec)


def table(scenario_id: str, summary: dict[str, Any], not_applicable: list[str]) -> str:
    head = "| политика | " + " | ".join(name for name, _, _ in COLUMNS) + " |"
    sep = "|---|" + "|".join("---:" for _ in COLUMNS) + "|"
    lines = [f"**{scenario_id}**", "", head, sep]
    cells = {c["policy_id"]: c for c in summary["cells"]}
    for policy in PolicyId:
        if policy.value in not_applicable:
            lines.append(
                f"| {policy.label} | n/a | "
                + " | ".join("n/a" for _ in COLUMNS[1:])
                + " |"
            )
            continue
        cell = cells.get(policy.value)
        if cell is None:
            continue
        values = " | ".join(fmt(cell.get(key), spec) for _, key, spec in COLUMNS)
        lines.append(f"| {policy.label} | {values} |")
    lines.append("")
    reps = []
    for policy in PolicyId:
        cell = cells.get(policy.value)
        if cell is None:
            continue
        p50s = [
            r["p50_all_ms"]
            for r in cell["repetitions"].values()
            if r["p50_all_ms"] is not None
        ]
        if p50s:
            reps.append(
                f"{policy.label}: p50 по повторам {min(p50s):.0f}–{max(p50s):.0f} мс"
            )
    if reps:
        lines.append("_Разброс между независимыми повторами: " + "; ".join(reps) + "._")
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        sys.stderr.write(__doc__ or "")
        return 2
    run_dir = Path(argv[1])
    allow_invalid = "--allow-invalid" in argv
    argv = [a for a in argv if a != "--allow-invalid"]
    refused = [p for d in scenario_dirs(run_dir) for p in publishable(d)]
    if refused and not allow_invalid:
        for problem in refused:
            print(f"refusing to tabulate: {problem}")
        return 3
    out_dir = (
        Path(argv[3]) if len(argv) > 3 and argv[2] == "--out" else run_dir / "derived"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    numbers: dict[str, Any] = {}
    chunks = []
    for scenario_dir in scenario_dirs(run_dir):
        manifest = read_json(scenario_dir / "manifest.json")
        summary = read_json(scenario_dir / "summary.json")
        name = scenario_dir.name
        if publishable(scenario_dir):
            name = f"INVALID RUN {name}"
        chunks.append(table(name, summary, manifest["not_applicable"]))
        numbers[scenario_dir.name] = {
            "run_id": manifest["run_id"],
            "git_commit": manifest["code"]["git_commit"],
            "not_applicable": manifest["not_applicable"],
            "cells": {
                c["policy_id"]: {k: v for k, v in c.items() if k != "repetitions"}
                for c in summary["cells"]
            },
        }
    (out_dir / "tables.md").write_text("\n".join(chunks))
    (out_dir / "numbers.json").write_text(
        json.dumps(numbers, indent=2, ensure_ascii=False)
    )
    print(f"wrote {out_dir / 'tables.md'} and {out_dir / 'numbers.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

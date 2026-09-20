"""DT01-DT04: rows, null handling, recomputable summary, invalid runs."""

import csv
import json
from pathlib import Path

import pytest

from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.adapters.results.writer import FileResultWriter, checksums
from http_deadline.application.experiment import run_scenario
from http_deadline.domains.entities import Event
from http_deadline.domains.exceptions import HarnessError
from http_deadline.domains.metrics import summarize
from tests.conftest import make_config


class TestSuiteWriter:
    async def test_files_rows_and_summary(self, tmp_path: Path) -> None:
        config = make_config(
            scenario={"type": "slow_headers", "status": 200, "response_delay_ms": 300}
        )
        spec = config.to_spec()
        result = await run_scenario(config, spec, "unit")
        validation = FileResultWriter(spec).write(result, {"run_id": "unit"}, tmp_path)
        assert validation["ok"], validation["problems"]
        assert (tmp_path / "checksums.sha256").read_text() == checksums(tmp_path)
        with (tmp_path / "operations.csv").open() as handle:
            rows = list(csv.DictReader(handle))
        assert {r["policy_id"] for r in rows} == set(config.policies)
        assert all(r["outcome"] for r in rows)
        # every started operation has exactly one terminal outcome
        summary = json.loads((tmp_path / "summary.json").read_text())
        assert all(cell["outcomes_balance_ok"] for cell in summary["cells"])
        assert summary == summarize(rows)  # DT03: recomputed from raw
        # nulls stay empty, not zero
        for row in rows:
            assert row["external_cancel_requested_offset_ms"] == ""
        with (tmp_path / "attempts.csv").open() as handle:
            attempts = list(csv.DictReader(handle))
        assert all(a["pool_wait_ms"] == "" for a in attempts)  # no queue in this run

    async def test_refuses_to_overwrite(self, tmp_path: Path) -> None:
        config = make_config()
        spec = config.to_spec()
        result = await run_scenario(config, spec, "unit")
        FileResultWriter(spec).write(result, {}, tmp_path)
        with pytest.raises(FileExistsError):
            FileResultWriter(spec).write(result, {}, tmp_path)
        FileResultWriter(spec, overwrite=True).write(result, {}, tmp_path)


class TestSuiteRecorder:
    def test_overflow_is_a_harness_error(self) -> None:
        recorder = InMemoryRecorder(origin_s=0.0, max_events=2)
        recorder.record(Event("client", "a", 0.0))
        recorder.record(Event("client", "b", 0.0))
        with pytest.raises(HarnessError):
            recorder.record(Event("client", "c", 0.0))

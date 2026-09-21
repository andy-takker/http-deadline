"""Regressions from the external review of snapshot ac90afb (F1-F5)."""

import asyncio
import json
import shutil
import tarfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

import http_deadline.__main__ as cli
from http_deadline.adapters.results.rows import _backoff_total
from http_deadline.adapters.results.writer import checksums
from http_deadline.application.experiment import RunInterrupted, run_scenario
from http_deadline.domains.entities import (
    Event,
    OperationSpec,
    Outcome,
    PolicyId,
    RecordedEvent,
    ScenarioType,
)
from http_deadline.domains.metrics import summarize
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation
from http_deadline.domains.validation import check_queue
from tests.conftest import DEFAULT_RETRY, DEFAULT_TIMEOUTS, make_config, make_identity
from tests.fakes import FakeStep, FakeUpstreamClient
from tools.build_tables import main as tables_main
from tools.plot_results import main as plot_main
from tools.validate_results import main as validate_main
from tools.validate_results import validate_dir

ROOT = Path(cli.__file__).resolve().parent.parent
PUBLISHED = sorted(ROOT.glob("results/published-*/healthy"))


def _events(raw: list[tuple[str, float, int | None]]) -> list[RecordedEvent]:
    return [
        RecordedEvent(
            seq=i,
            event=Event(
                source="client", name=name, at_s=t, operation_id="op", attempt_no=a
            ),
        )
        for i, (name, t, a) in enumerate(raw)
    ]


class TestSuiteBackoffInterrupted:
    def test_backoff_includes_pause_interrupted_by_own_deadline(self) -> None:
        # Old log shape: no backoff_interrupted, only the scope observation.
        events = _events(
            [
                ("backoff_started", 0.4, 1),
                ("backoff_finished", 0.5, 1),
                ("backoff_started", 0.9, 2),
                ("scope_expired_observed", 1.0, None),
                ("operation_finished", 1.0, None),
            ]
        )
        assert _backoff_total(events) == pytest.approx(0.2)

    def test_backoff_interrupted_event_closes_the_pause(self) -> None:
        events = _events(
            [
                ("backoff_started", 0.9, 2),
                ("backoff_interrupted", 0.95, 2),
                ("scope_expired_observed", 1.2, None),
            ]
        )
        assert _backoff_total(events) == pytest.approx(0.05)

    async def test_use_case_records_backoff_interrupted(self, recorder) -> None:  # type: ignore[no-untyped-def]
        client = FakeUpstreamClient([FakeStep(503, delay_s=0.15)])
        spec = OperationSpec(
            0.2, PolicyId.OPERATION_DEADLINE, DEFAULT_TIMEOUTS, DEFAULT_RETRY, 1024
        )
        result = await ExecuteOperation(client, recorder, asyncio.Semaphore(1))(
            spec, make_identity("op")
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        names = [r.event.name for r in recorder.events()]
        assert "backoff_interrupted" in names
        assert "backoff_finished" not in names
        assert 0.03 < result.backoff_s < 0.1  # actual elapsed, not the requested 0.1


class TestSuiteCompleteness:
    def test_empty_directory_is_not_a_successfully_validated_run(
        self, tmp_path: Path
    ) -> None:
        assert validate_main(["validate_results", str(tmp_path)]) != 0

    @pytest.mark.skipif(not PUBLISHED, reason="no published run in the tree")
    def test_zero_observations_cannot_satisfy_nonzero_manifest(
        self, tmp_path: Path
    ) -> None:
        published = PUBLISHED[-1]
        manifest = json.loads((published / "manifest.json").read_text())
        manifest["events_recorded"] = 0
        (tmp_path / "manifest.json").write_text(json.dumps(manifest))
        for name in ("operations.csv", "attempts.csv"):
            header = (published / name).read_text().splitlines()[0]
            (tmp_path / name).write_text(header + "\n")
        for name in ("client-events.jsonl", "server-events.jsonl"):
            (tmp_path / name).write_text("")
        (tmp_path / "summary.json").write_text(json.dumps(summarize([])))
        (tmp_path / "checksums.sha256").write_text(checksums(tmp_path))
        problems = validate_dir(tmp_path)
        assert any("expected" in p for p in problems), problems


class TestSuiteInterruption:
    async def test_interrupted_suite_does_not_start_the_next_scenario(
        self, tmp_path: Path
    ) -> None:
        path = ROOT / "experiments" / "healthy.yaml"
        run_one = AsyncMock(side_effect=[cli.EXIT_INTERRUPTED, cli.EXIT_OK])
        with patch.object(cli, "_run_one", run_one):
            code = await cli._run([path, path], "full", tmp_path, False)
        assert code == cli.EXIT_INTERRUPTED
        assert run_one.await_count == 1

    async def test_interruption_keeps_finished_operations(self, tmp_path: Path) -> None:
        config = make_config(
            scenario={"type": "slow_headers", "status": 200, "response_delay_ms": 300},
            run={"operations_per_policy": 3},
        )
        spec = config.to_spec()
        task = asyncio.create_task(run_scenario(config, spec, "unit"))
        await asyncio.sleep(1.5)  # a few operations have finished by now
        task.cancel()
        with pytest.raises(RunInterrupted) as excinfo:
            await task
        result = excinfo.value.result
        assert result.run_status == "interrupted"
        assert 0 < len(result.operations) < 12


class TestSuiteQueueGuards:
    def test_semaphore_scenario_requires_capacity_one(self) -> None:
        with pytest.raises(ValidationError, match="admission.limit = 1"):
            make_config(
                scenario={
                    "type": "semaphore_wait",
                    "hold_ms": 300,
                    "response_delay_ms": 20,
                },
                admission={"limit": 2},
            )

    def test_pool_scenario_requires_capacity_one(self) -> None:
        with pytest.raises(ValidationError, match="connector.limit = 1"):
            make_config(
                scenario={"type": "pool_wait", "hold_ms": 300, "response_delay_ms": 20},
                http={"connector": {"limit": 2, "limit_per_host": 2}},
            )

    def test_missing_pool_queue_is_a_validation_problem(self) -> None:
        rows = [{"operation_id": "op", "role": "measured"}]
        events = {
            "op": [
                {"event": "operation_started", "seq": 1},
                {"event": "attempt_started", "seq": 2},
            ]
        }
        problems = check_queue(rows, events, ScenarioType.POOL_WAIT)
        assert problems and "pool_wait_started" in problems[0]

    def test_semaphore_queue_must_be_armed_before_t0(self) -> None:
        rows = [{"operation_id": "op", "role": "measured"}]
        events = {
            "op": [
                {"event": "operation_started", "seq": 1},
                {"event": "holder_ready", "seq": 2},
                {"event": "semaphore_acquired", "seq": 3},
                {"event": "holder_release_requested", "seq": 4},
            ]
        }
        problems = check_queue(rows, events, ScenarioType.SEMAPHORE_WAIT)
        assert len(problems) == 2


def _ensure_event_logs(published: Path, copy: Path) -> None:
    """Event logs are shipped in events.tar.gz, not as loose files in git."""
    archive = published.parent / "events.tar.gz"
    for name in ("client-events.jsonl", "server-events.jsonl"):
        if (copy / name).exists():
            continue
        member = f"{published.parent.name}/{published.name}/{name}"
        with tarfile.open(archive) as tar:
            (copy / name).write_bytes(tar.extractfile(member).read())  # type: ignore[union-attr]


class TestSuitePublishGate:
    @pytest.mark.skipif(not PUBLISHED, reason="no published run in the tree")
    def test_invalid_run_is_refused_by_plots_and_tables(self, tmp_path: Path) -> None:
        copy = tmp_path / "healthy"
        shutil.copytree(PUBLISHED[-1], copy, ignore=shutil.ignore_patterns("derived"))
        _ensure_event_logs(PUBLISHED[-1], copy)
        manifest = json.loads((copy / "manifest.json").read_text())
        manifest["run_status"] = "invalid"
        (copy / "manifest.json").write_text(json.dumps(manifest))
        assert plot_main(["plot_results", str(tmp_path)]) == 3
        assert tables_main(["build_tables", str(tmp_path)]) == 3
        assert not list(tmp_path.glob("derived/*.png"))
        assert plot_main(["plot_results", str(tmp_path), "--allow-invalid"]) == 0
        assert list(tmp_path.glob("derived/*.png"))

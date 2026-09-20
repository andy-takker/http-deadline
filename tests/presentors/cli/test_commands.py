"""CLI02-CLI04: exit codes and refusal to overwrite."""

from pathlib import Path

import pytest

from http_deadline.__main__ import main
from http_deadline.presentors.cli.commands import EXIT_CONFIG, EXIT_HARNESS, EXIT_OK

EXPERIMENTS = Path(__file__).resolve().parents[3] / "experiments"


class TestSuiteCli:
    def test_expected_client_failures_are_not_cli_errors(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = main(
            [
                "run",
                "--config",
                str(EXPERIMENTS / "permanent_error.yaml"),
                "--profile",
                "demo",
                "--output",
                str(tmp_path / "r"),
            ]
        )
        assert code == EXIT_OK
        assert "run_status=valid" in capsys.readouterr().out

    def test_refuses_to_overwrite_without_flag(self, tmp_path: Path) -> None:
        args = [
            "run",
            "--config",
            str(EXPERIMENTS / "healthy.yaml"),
            "--profile",
            "demo",
            "--output",
            str(tmp_path / "r"),
        ]
        assert main(args) == EXIT_OK
        assert main(args) == EXIT_CONFIG
        assert main([*args, "--overwrite"]) == EXIT_OK

    def test_bad_config_is_exit_2(self, tmp_path: Path) -> None:
        bad = tmp_path / "bad.yaml"
        bad.write_text("schema_version: 1\nname: bad\n")
        assert (
            main(["run", "--config", str(bad), "--output", str(tmp_path / "r")])
            == EXIT_CONFIG
        )

    def test_harness_failure_is_exit_3(self, tmp_path: Path) -> None:
        # A cancel trigger that can never fire makes every operation a harness error.
        broken = tmp_path / "broken.yaml"
        source = (EXPERIMENTS / "cancel_in_http.yaml").read_text()
        broken.write_text(
            source.replace(
                "trigger_event: server_request_started",
                "trigger_event: headers_received",
            ).replace("response_delay_ms: 300", "response_delay_ms: 800")
        )
        code = main(
            [
                "run",
                "--config",
                str(broken),
                "--profile",
                "demo",
                "--output",
                str(tmp_path / "r"),
            ]
        )
        assert code == EXIT_HARNESS

    def test_demo_prints_timelines(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["demo", "healthy", "--experiments", str(EXPERIMENTS)]) == EXIT_OK
        out = capsys.readouterr().out
        assert "== D operation_deadline -> success" in out

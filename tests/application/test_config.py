"""CLI01: strict configuration; profiles change volume only."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from http_deadline.application.config import load_config, load_yaml
from tests.conftest import make_config


class TestSuiteStrictConfig:
    def test_unknown_key_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            make_config(operation={"unknown": 1})

    def test_bool_is_not_an_int(self) -> None:
        with pytest.raises(ValidationError):
            make_config(operation={"budget_ms": True})

    def test_pauses_must_match_attempts(self) -> None:
        with pytest.raises(ValidationError):
            make_config(operation={"max_attempts": 2})

    def test_watchdog_must_cover_the_schedule(self) -> None:
        with pytest.raises(ValidationError):
            make_config(run={"operation_watchdog_ms": 1000})

    def test_duplicate_yaml_key_is_rejected(self, tmp_path: Path) -> None:
        path = tmp_path / "dup.yaml"
        path.write_text("a: 1\nb: 2\na: 3\n")
        with pytest.raises(ValueError, match="duplicate YAML key"):
            load_yaml(path)

    def test_profiles_change_only_volume(self) -> None:
        config = make_config(
            run={"operations_per_policy": 100, "independent_repetitions": 3}
        )
        smoke = config.with_profile("smoke")
        assert (smoke.run.operations_per_policy, smoke.run.independent_repetitions) == (
            3,
            1,
        )
        assert smoke.http == config.http
        assert smoke.operation == config.operation
        assert config.with_profile("full") is config

    def test_repository_experiments_load(self) -> None:
        root = Path(__file__).resolve().parents[2] / "experiments"
        for path in sorted(root.glob("*.yaml")):
            config = load_config(path, "smoke")
            assert config.name == path.stem

    def test_single_attempt_gets_effective_n_1(self) -> None:
        spec = make_config().to_spec()
        from http_deadline.domains.entities import PolicyId  # noqa: PLC0415

        assert spec.operation_for(PolicyId.SINGLE_ATTEMPT).retry.max_attempts == 1
        assert spec.operation_for(PolicyId.RETRIES_PER_ATTEMPT).retry.max_attempts == 3

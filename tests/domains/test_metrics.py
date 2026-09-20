"""DT05: quantiles on known arrays; DT03: summary balance."""

import pytest

from http_deadline.domains.metrics import nearest_rank, summarize


class TestSuiteNearestRank:
    def test_known_values(self) -> None:
        data = [15, 20, 35, 40, 50]
        assert nearest_rank(data, 0.5) == 35
        assert nearest_rank(data, 0.95) == 50
        assert nearest_rank(data, 0.3) == 20
        assert nearest_rank(data, 1.0) == 50

    def test_empty_is_none_not_zero(self) -> None:
        assert nearest_rank([], 0.5) is None

    def test_invalid_p(self) -> None:
        with pytest.raises(ValueError):
            nearest_rank([1.0], 0.0)


class TestSuiteSummarize:
    def test_success_split_and_balance(self) -> None:
        rows = [
            _row("op1", "success", 500, within=True),
            _row("op2", "success", 1200, within=False),
            _row("op3", "deadline_exceeded", 1001, within=False),
            _row("w1", "success", 20, within=True, role="warmup"),
        ]
        cell = summarize(rows)["cells"][0]
        assert cell["n_started"] == 3
        assert cell["n_success"] == 2
        assert cell["n_success_within_budget"] == 1
        assert cell["n_success_late"] == 1
        assert cell["n_deadline_exceeded"] == 1
        assert cell["outcomes_balance_ok"]
        assert cell["useful_success_rate"] == pytest.approx(1 / 3)
        assert cell["p50_all_ms"] == 1001
        assert cell["n_success_durations"] == 2

    def test_cancel_scenarios_have_no_success_rate(self) -> None:
        rows = [
            _row(
                "op1",
                "externally_cancelled",
                100,
                within=False,
                scenario="cancel_in_http",
            )
        ]
        cell = summarize(rows)["cells"][0]
        assert cell["useful_success_rate"] is None
        assert cell["p50_success_ms"] is None


def _row(
    operation_id: str,
    outcome: str,
    duration_ms: float,
    *,
    within: bool,
    role: str = "measured",
    scenario: str = "s",
) -> dict[str, object]:
    return {
        "scenario_id": scenario,
        "policy_id": "operation_deadline",
        "repetition_id": 0,
        "operation_id": operation_id,
        "role": role,
        "outcome": outcome,
        "duration_ms": duration_ms,
        "success_within_budget": within,
        "adapter_attempts": 1,
        "server_arrivals": 1,
        "overshoot_ms": max(0.0, duration_ms - 1000),
    }

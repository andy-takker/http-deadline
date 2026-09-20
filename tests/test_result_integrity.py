"""IT15, DT01: control and warmup traffic never enters N or amplification."""

from http_deadline.adapters.results.rows import operation_rows
from http_deadline.application.experiment import run_scenario
from http_deadline.domains.metrics import summarize
from tests.conftest import make_config


class TestSuiteIntegrity:
    async def test_pool_control_and_warmup_are_excluded(self) -> None:
        config = make_config(
            scenario={"type": "pool_wait", "hold_ms": 300, "response_delay_ms": 20},
            http={
                "timeouts": {"total_ms": 2000, "connect_ms": 2000},
                "connector": {"limit": 1, "limit_per_host": 1},
            },
            operation={"budget_ms": 200},
            policies=["single_attempt", "operation_deadline"],
            run={"warmup_operations": 2},
        )
        spec = config.to_spec()
        result = await run_scenario(config, spec, "unit")
        rows = operation_rows(result, spec)
        measured = [r for r in rows if r["role"] == "measured"]
        assert len(measured) == 2
        assert len(rows) == 6  # 2 warmup + 1 measured per policy
        for row in measured:
            assert row["server_arrivals"] in (0, 1)  # control request is not an arrival
        assert all(r["server_arrivals"] == 1 for r in rows if r["role"] == "warmup")
        cell = {c["policy_id"]: c for c in summarize(rows)["cells"]}
        assert cell["single_attempt"]["n_started"] == 1
        assert cell["single_attempt"]["server_arrivals_per_op"] == 1
        assert cell["operation_deadline"]["n_deadline_exceeded"] == 1
        assert cell["operation_deadline"]["server_arrivals_per_op"] == 0
        assert result.run_status == "valid"

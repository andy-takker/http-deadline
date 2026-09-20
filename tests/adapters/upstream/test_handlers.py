"""IT14: server scripts are isolated per operation id; arrivals are counted."""

import pytest

from http_deadline.adapters.upstream.handlers import ScriptRegistry
from http_deadline.domains.entities import (
    AttemptRequest,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)
from tests.conftest import DEFAULT_TIMEOUTS, Upstream, make_identity

TRANSIENT = ScenarioSpec(
    ScenarioType.TRANSIENT_ERROR, (ServerStep(503, 0.0), ServerStep(200, 0.0)), False
)


class TestSuiteRegistry:
    def test_steps_follow_arrivals_and_last_step_repeats(self) -> None:
        registry = ScriptRegistry()
        registry.register("op", TRANSIENT)
        assert registry.arrival("op")[1] == 1
        assert TRANSIENT.step_for(1).status == 503
        assert TRANSIENT.step_for(2).status == 200
        assert TRANSIENT.step_for(7).status == 200

    def test_duplicate_registration_is_refused(self) -> None:
        registry = ScriptRegistry()
        registry.register("op", TRANSIENT)
        with pytest.raises(ValueError):
            registry.register("op", TRANSIENT)


class TestSuiteHandlers:
    async def test_transient_state_is_per_operation(self, upstream: Upstream) -> None:
        upstream.registry.register("x", TRANSIENT)
        upstream.registry.register("y", TRANSIENT)
        first_x = await upstream.client.fetch(
            AttemptRequest(make_identity("x"), 1, DEFAULT_TIMEOUTS, 4096)
        )
        first_y = await upstream.client.fetch(
            AttemptRequest(make_identity("y"), 1, DEFAULT_TIMEOUTS, 4096)
        )
        second_x = await upstream.client.fetch(
            AttemptRequest(make_identity("x"), 2, DEFAULT_TIMEOUTS, 4096)
        )
        assert (first_x.status, first_y.status, second_x.status) == (503, 503, 200)
        arrivals = [
            r.event.attributes["arrival"]
            for r in upstream.recorder.events()
            if r.event.name == "server_request_started" and r.event.operation_id == "x"
        ]
        assert arrivals == [1, 2]

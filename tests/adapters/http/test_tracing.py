"""IT09 (tracing part): connection events carry the attempt identity."""

from http_deadline.domains.entities import (
    AttemptRequest,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)
from tests.conftest import DEFAULT_TIMEOUTS, Upstream, make_identity

HEALTHY = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.0),), False)


class TestSuiteTracing:
    async def test_first_call_creates_second_reuses(self, upstream: Upstream) -> None:
        upstream.registry.register("t1", HEALTHY)
        upstream.registry.register("t2", HEALTHY)
        await upstream.client.fetch(
            AttemptRequest(make_identity("t1"), 1, DEFAULT_TIMEOUTS, 4096)
        )
        await upstream.client.fetch(
            AttemptRequest(make_identity("t2"), 2, DEFAULT_TIMEOUTS, 4096)
        )
        assert "connection_created" in upstream.event_names("t1")
        assert "connection_reused" in upstream.event_names("t2")
        sent = [
            r
            for r in upstream.recorder.events()
            if r.event.name == "request_headers_sent"
        ]
        assert [(r.event.operation_id, r.event.attempt_no) for r in sent] == [
            ("t1", 1),
            ("t2", 2),
        ]

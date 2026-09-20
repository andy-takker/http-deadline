"""IT01-IT06: the aiohttp adapter against the real loopback server."""

import asyncio

import pytest

from http_deadline.domains.entities import (
    AttemptRequest,
    AttemptTimeouts,
    Event,
    FailureKind,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)
from http_deadline.domains.exceptions import AttemptFailure
from tests.conftest import DEFAULT_TIMEOUTS, Upstream, make_identity, upstream_stack

HEALTHY = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.02),), False)


def request(
    operation_id: str,
    timeouts: AttemptTimeouts = DEFAULT_TIMEOUTS,
    max_body: int = 4096,
) -> AttemptRequest:
    return AttemptRequest(make_identity(operation_id), 1, timeouts, max_body)


class TestSuiteClient:
    async def test_talks_to_the_local_server(self, upstream: Upstream) -> None:
        upstream.registry.register("op1", HEALTHY)
        response = await upstream.client.fetch(request("op1"))
        assert response.status == 200
        assert b'"operation_id": "op1"' in response.body
        names = upstream.event_names("op1")
        assert names.index("headers_received") < names.index("body_read_finished")
        assert names.index("body_read_finished") < names.index(
            "response_context_exited"
        )
        assert "server_request_started" in names

    async def test_status_is_returned_not_raised(self, upstream: Upstream) -> None:
        upstream.registry.register(
            "op503",
            ScenarioSpec(ScenarioType.PERSISTENT_ERROR, (ServerStep(503, 0.0),), False),
        )
        response = await upstream.client.fetch(request("op503"))
        assert response.status == 503

    async def test_slow_headers_hit_attempt_total(self, upstream: Upstream) -> None:
        upstream.registry.register(
            "slow",
            ScenarioSpec(ScenarioType.SLOW_HEADERS, (ServerStep(200, 0.8),), False),
        )
        with pytest.raises(AttemptFailure) as excinfo:
            await upstream.client.fetch(
                request("slow", AttemptTimeouts(0.2, 0.3, 0.3, None))
            )
        assert excinfo.value.kind is FailureKind.ATTEMPT_TIMEOUT
        assert "headers_received" not in upstream.event_names("slow")

    async def test_slow_body_is_not_success_at_headers(
        self, upstream: Upstream
    ) -> None:
        upstream.registry.register(
            "body",
            ScenarioSpec(
                ScenarioType.SLOW_BODY,
                (ServerStep(200, 0.0, chunks=4, chunk_interval_s=0.05),),
                False,
            ),
        )
        response = await upstream.client.fetch(
            request("body", AttemptTimeouts(1.0, 0.3, 0.3, 0.2))
        )
        assert response.status == 200
        events = [
            r for r in upstream.recorder.events() if r.event.operation_id == "body"
        ]
        by_name = {r.event.name: r.event.at_s for r in events}
        assert by_name["body_read_finished"] - by_name["headers_received"] > 0.1
        assert b'"operation_id": "body"' in response.body

    async def test_slow_body_total_cuts_the_read(self, upstream: Upstream) -> None:
        upstream.registry.register(
            "cut",
            ScenarioSpec(
                ScenarioType.SLOW_BODY,
                (ServerStep(200, 0.0, chunks=16, chunk_interval_s=0.075),),
                False,
            ),
        )
        with pytest.raises(AttemptFailure) as excinfo:
            await upstream.client.fetch(
                request("cut", AttemptTimeouts(0.3, 0.3, 0.3, None))
            )
        assert excinfo.value.kind is FailureKind.ATTEMPT_TIMEOUT
        names = upstream.event_names("cut")
        assert "headers_received" in names
        assert "body_read_finished" not in names

    async def test_body_over_limit_is_payload_error(self, upstream: Upstream) -> None:
        upstream.registry.register("big", HEALTHY)
        with pytest.raises(AttemptFailure) as excinfo:
            await upstream.client.fetch(request("big", max_body=16))
        assert excinfo.value.kind is FailureKind.PAYLOAD_ERROR

    async def test_short_connect_limits_the_pool_queue(self, recorder) -> None:  # type: ignore[no-untyped-def]
        async with upstream_stack(recorder, connector_limit=1) as stack:
            hold = ScenarioSpec(
                ScenarioType.POOL_WAIT, (ServerStep(200, 0.02),), False, hold_s=0.5
            )
            handle = await stack.control.prepare(make_identity("pool"), hold)
            # no ExecuteOperation here, so emit the event the holder is armed on
            loop = asyncio.get_running_loop()
            recorder.record(Event("client", "operation_started", loop.time(), "pool"))
            with pytest.raises(AttemptFailure) as excinfo:
                await stack.client.fetch(
                    request("pool", AttemptTimeouts(2.0, 0.1, 0.1, None))
                )
            assert excinfo.value.kind is FailureKind.CONNECT_TIMEOUT
            assert "pool_wait_started" in stack.event_names("pool")
            stack.registry.release("pool")
            await stack.control.finish(handle, 1.0)

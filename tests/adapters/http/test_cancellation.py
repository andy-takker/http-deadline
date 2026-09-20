"""IT07-IT13, IT16: boundaries and cancellation on real sockets."""

import asyncio

import pytest

from http_deadline.domains.entities import (
    OperationSpec,
    Outcome,
    PolicyId,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation
from tests.conftest import (
    DEFAULT_RETRY,
    DEFAULT_TIMEOUTS,
    Upstream,
    make_identity,
    upstream_stack,
)

HEALTHY = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.02),), False)
SLOW = ScenarioSpec(ScenarioType.SLOW_HEADERS, (ServerStep(200, 0.8),), False)


def spec(policy: PolicyId, budget_s: float = 1.0) -> OperationSpec:
    return OperationSpec(budget_s, policy, DEFAULT_TIMEOUTS, DEFAULT_RETRY, 4096)


class TestSuiteSemaphoreBoundary:
    async def test_d_stops_waiting_without_http(self, upstream: Upstream) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        upstream.registry.register("d", HEALTHY)
        use_case = ExecuteOperation(upstream.client, upstream.recorder, semaphore)
        result = await use_case(
            spec(PolicyId.OPERATION_DEADLINE, 0.2), make_identity("d")
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        assert result.attempts == 0
        assert "server_request_started" not in upstream.event_names("d")
        semaphore.release()

    async def test_c_does_not_limit_the_semaphore_wait(
        self, upstream: Upstream
    ) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        asyncio.get_running_loop().call_later(0.3, semaphore.release)
        upstream.registry.register("c", HEALTHY)
        use_case = ExecuteOperation(upstream.client, upstream.recorder, semaphore)
        result = await use_case(
            spec(PolicyId.RETRY_CYCLE_DEADLINE, 0.2), make_identity("c")
        )
        assert result.outcome is Outcome.SUCCESS
        assert result.semaphore_wait_s is not None and result.semaphore_wait_s > 0.25
        assert "server_request_started" in upstream.event_names("c")


class TestSuitePoolBoundary:
    @pytest.mark.parametrize(
        "policy", [PolicyId.RETRY_CYCLE_DEADLINE, PolicyId.OPERATION_DEADLINE]
    )
    async def test_c_and_d_cover_the_pool_queue(
        self, recorder, policy: PolicyId
    ) -> None:  # type: ignore[no-untyped-def]
        async with upstream_stack(recorder, connector_limit=1) as stack:
            hold = ScenarioSpec(
                ScenarioType.POOL_WAIT, (ServerStep(200, 0.02),), False, hold_s=0.6
            )
            identity = make_identity("pool", policy)
            handle = await stack.control.prepare(identity, hold)
            use_case = ExecuteOperation(stack.client, recorder, asyncio.Semaphore(8))
            wide = OperationSpec(
                0.3,
                policy,
                DEFAULT_TIMEOUTS.__class__(2.0, 2.0, 2.0, None),
                DEFAULT_RETRY,
                4096,
            )
            result = await use_case(wide, identity)
            assert result.outcome is Outcome.DEADLINE_EXCEEDED
            names = stack.event_names("pool")
            assert "pool_wait_started" in names
            assert "pool_wait_finished" not in names
            assert "attempt_cancelled" in names
            server = await stack.control.finish(handle, 2.0)
            assert server.arrivals == 0
            # the pool is usable again after the interrupted queue wait
            stack.registry.register("after", HEALTHY)
            after = await use_case(
                spec(PolicyId.SINGLE_ATTEMPT),
                make_identity("after", PolicyId.SINGLE_ATTEMPT),
            )
            assert after.outcome is Outcome.SUCCESS


class TestSuiteExternalCancel:
    async def test_cancel_in_http_does_not_retry(self, upstream: Upstream) -> None:
        upstream.registry.register("http", SLOW)
        use_case = ExecuteOperation(
            upstream.client, upstream.recorder, asyncio.Semaphore(8)
        )
        task = asyncio.create_task(
            use_case(spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("http"))
        )
        await upstream.recorder.wait_for("server_request_started", "http")
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        names = upstream.event_names("http")
        assert names.count("attempt_started") == 1
        assert "backoff_started" not in names
        assert "attempt_cancelled" in names
        assert await upstream.server.wait_handlers("http", 2.0)

    async def test_cancel_in_backoff_does_not_start_next_attempt(
        self, upstream: Upstream
    ) -> None:
        upstream.registry.register(
            "bo",
            ScenarioSpec(ScenarioType.PERSISTENT_ERROR, (ServerStep(503, 0.0),), False),
        )
        use_case = ExecuteOperation(
            upstream.client, upstream.recorder, asyncio.Semaphore(8)
        )
        task = asyncio.create_task(
            use_case(spec(PolicyId.OPERATION_DEADLINE), make_identity("bo"))
        )
        await upstream.recorder.wait_for("backoff_started", "bo")
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        names = upstream.event_names("bo")
        assert names.count("attempt_started") == 1
        assert "backoff_finished" not in names
        server = [
            r
            for r in upstream.recorder.events()
            if r.event.operation_id == "bo" and r.event.source == "server"
        ]
        assert sum(1 for r in server if r.event.name == "server_request_started") == 1

    async def test_resources_recover_after_repeated_cancels(
        self, upstream: Upstream
    ) -> None:
        semaphore = asyncio.Semaphore(1)
        use_case = ExecuteOperation(upstream.client, upstream.recorder, semaphore)
        for index in range(3):
            operation_id = f"rc{index}"
            upstream.registry.register(operation_id, SLOW)
            task = asyncio.create_task(
                use_case(spec(PolicyId.OPERATION_DEADLINE), make_identity(operation_id))
            )
            await upstream.recorder.wait_for("server_request_started", operation_id)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert not semaphore.locked()
        upstream.registry.register("ok", HEALTHY)
        result = await use_case(spec(PolicyId.OPERATION_DEADLINE), make_identity("ok"))
        assert result.outcome is Outcome.SUCCESS

    async def test_pool_recovers_after_repeated_attempt_timeouts(
        self, upstream: Upstream
    ) -> None:
        use_case = ExecuteOperation(
            upstream.client, upstream.recorder, asyncio.Semaphore(8)
        )
        upstream.registry.register("to", SLOW)
        result = await use_case(spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("to"))
        assert result.outcome is Outcome.ATTEMPTS_EXHAUSTED
        upstream.registry.register("ok", HEALTHY)
        after = await use_case(spec(PolicyId.SINGLE_ATTEMPT), make_identity("ok"))
        assert after.outcome is Outcome.SUCCESS

    async def test_race_between_cancel_and_deadline_keeps_diagnostics(
        self, upstream: Upstream
    ) -> None:
        upstream.registry.register("race", SLOW)
        use_case = ExecuteOperation(
            upstream.client, upstream.recorder, asyncio.Semaphore(8)
        )
        loop = asyncio.get_running_loop()
        task = asyncio.create_task(
            use_case(spec(PolicyId.OPERATION_DEADLINE, 0.2), make_identity("race"))
        )
        loop.call_later(0.2, task.cancel)  # same instant as the deadline
        try:
            result = await task
            assert result.outcome is Outcome.DEADLINE_EXCEEDED
        except asyncio.CancelledError:
            pass
        names = upstream.event_names("race")
        assert names.count("attempt_started") == 1
        assert "operation_finished" in names
        assert ("cancellation_observed" in names) or ("scope_expired_observed" in names)

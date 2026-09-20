"""UT06-UT10, T01, T02: one operation against a scripted fake client."""

import asyncio

import pytest

from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.domains.entities import (
    FailureKind,
    OperationSpec,
    Outcome,
    PolicyId,
)
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation
from tests.conftest import DEFAULT_RETRY, DEFAULT_TIMEOUTS, make_identity
from tests.fakes import FakeStep, FakeUpstreamClient


def spec(
    policy: PolicyId, budget_s: float = 1.0, max_attempts: int = 3
) -> OperationSpec:
    retry = DEFAULT_RETRY if max_attempts == 3 else DEFAULT_RETRY.single_attempt()
    return OperationSpec(
        budget_s=budget_s,
        policy=policy,
        timeouts=DEFAULT_TIMEOUTS,
        retry=retry,
        max_body_bytes=1024,
    )


def execute(client: FakeUpstreamClient, recorder: InMemoryRecorder) -> ExecuteOperation:
    return ExecuteOperation(client, recorder, asyncio.Semaphore(1))


class TestSuiteRetryCycle:
    async def test_success_stops_the_cycle(self, recorder: InMemoryRecorder) -> None:
        client = FakeUpstreamClient([FakeStep(200)])
        result = await execute(client, recorder)(
            spec(PolicyId.OPERATION_DEADLINE), make_identity("op")
        )
        assert result.outcome is Outcome.SUCCESS
        assert result.attempts == 1
        assert len(client.calls) == 1

    async def test_transient_503_then_success(self, recorder: InMemoryRecorder) -> None:
        client = FakeUpstreamClient([FakeStep(503), FakeStep(200)])
        result = await execute(client, recorder)(
            spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("op")
        )
        assert result.outcome is Outcome.SUCCESS
        assert result.attempts == 2
        assert result.backoff_s == pytest.approx(0.1, abs=0.05)

    async def test_last_failure_kept_on_exhaustion(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(failure=FailureKind.ATTEMPT_TIMEOUT)])
        result = await execute(client, recorder)(
            spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("op")
        )
        assert result.outcome is Outcome.ATTEMPTS_EXHAUSTED
        assert result.last_failure_kind is FailureKind.ATTEMPT_TIMEOUT
        assert result.attempts == 3
        names = [r.event.name for r in recorder.events()]
        assert (
            names.count("backoff_started") == 2
        )  # T02: no pause after the last attempt

    async def test_single_attempt_exhausts_after_one_retryable_error(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(503)])
        result = await execute(client, recorder)(
            spec(PolicyId.SINGLE_ATTEMPT, max_attempts=1), make_identity("op")
        )
        assert result.outcome is Outcome.ATTEMPTS_EXHAUSTED
        assert result.last_http_status == 503
        assert len(client.calls) == 1

    async def test_non_retryable_status_is_upstream_error(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(400)])
        result = await execute(client, recorder)(
            spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("op")
        )
        assert result.outcome is Outcome.UPSTREAM_ERROR
        assert len(client.calls) == 1

    async def test_bad_payload_is_invalid_response_not_retry(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(200, body=b'{"marker": "other"}')])
        result = await execute(client, recorder)(
            spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("op")
        )
        assert result.outcome is Outcome.INVALID_RESPONSE
        assert len(client.calls) == 1

    async def test_programming_error_is_not_retried(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(raise_programming_error=True)])
        with pytest.raises(TypeError):
            await execute(client, recorder)(
                spec(PolicyId.RETRIES_PER_ATTEMPT), make_identity("op")
            )
        assert len(client.calls) == 1


class TestSuiteBoundaries:
    async def test_expired_caller_deadline_makes_no_call(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(200)])
        loop = asyncio.get_running_loop()
        result = await execute(client, recorder)(
            spec(PolicyId.OPERATION_DEADLINE),
            make_identity("op"),
            caller_deadline_s=loop.time() - 1,
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        assert result.attempts == 0
        assert client.calls == []
        assert "semaphore_wait_started" not in [r.event.name for r in recorder.events()]

    async def test_d_cancels_a_slow_attempt(self, recorder: InMemoryRecorder) -> None:
        client = FakeUpstreamClient([FakeStep(200, delay_s=5.0)])
        result = await execute(client, recorder)(
            spec(PolicyId.OPERATION_DEADLINE, budget_s=0.2), make_identity("op")
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        assert result.scope_expired
        assert result.attempts == 1

    async def test_d_does_not_start_an_attempt_after_the_boundary(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(503, delay_s=0.15)])
        result = await execute(client, recorder)(
            spec(PolicyId.OPERATION_DEADLINE, budget_s=0.2), make_identity("op")
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        assert result.attempts == 1  # cancelled in the first backoff

    async def test_c_budget_starts_after_admission(
        self, recorder: InMemoryRecorder
    ) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, semaphore.release)
        client = FakeUpstreamClient([FakeStep(200)])
        use_case = ExecuteOperation(client, recorder, semaphore)
        result = await use_case(
            spec(PolicyId.RETRY_CYCLE_DEADLINE, budget_s=0.2), make_identity("op")
        )
        assert result.outcome is Outcome.SUCCESS
        assert result.semaphore_wait_s == pytest.approx(0.3, abs=0.05)
        assert result.enforced_deadline_s is not None
        assert result.enforced_deadline_s - result.started_s == pytest.approx(
            0.5, abs=0.05
        )

    async def test_d_gives_up_while_waiting_for_the_semaphore(
        self, recorder: InMemoryRecorder
    ) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        client = FakeUpstreamClient([FakeStep(200)])
        use_case = ExecuteOperation(client, recorder, semaphore)
        result = await use_case(
            spec(PolicyId.OPERATION_DEADLINE, budget_s=0.2), make_identity("op")
        )
        assert result.outcome is Outcome.DEADLINE_EXCEEDED
        assert result.attempts == 0
        assert client.calls == []
        semaphore.release()
        assert not semaphore.locked()

    async def test_external_cancel_propagates_and_releases_permit(
        self, recorder: InMemoryRecorder
    ) -> None:
        semaphore = asyncio.Semaphore(1)
        client = FakeUpstreamClient([FakeStep(200, delay_s=5.0)])
        use_case = ExecuteOperation(client, recorder, semaphore)
        task = asyncio.create_task(
            use_case(spec(PolicyId.OPERATION_DEADLINE), make_identity("op"))
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not semaphore.locked()
        names = [r.event.name for r in recorder.events()]
        assert "cancellation_observed" in names
        assert names.index("semaphore_released") < names.index("operation_finished")

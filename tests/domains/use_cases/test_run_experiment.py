"""Policy rotation, applicability and the runner's harness outcomes."""

import asyncio

import pytest

from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.domains.entities import (
    CancelTrigger,
    ExperimentSpec,
    OperationSpec,
    Outcome,
    PolicyId,
    ScenarioHandle,
    ScenarioSpec,
    ScenarioType,
    ServerObservation,
    ServerStep,
)
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation
from http_deadline.domains.use_cases.run_experiment import (
    RunExperiment,
    is_applicable,
    policy_order,
)
from tests.conftest import DEFAULT_RETRY, DEFAULT_TIMEOUTS
from tests.fakes import FakeStep, FakeUpstreamClient

ALL = tuple(PolicyId)


class FakeControl:
    async def prepare(self, identity: object, scenario: ScenarioSpec) -> ScenarioHandle:
        return ScenarioHandle(operation_id=getattr(identity, "operation_id"))

    async def finish(self, handle: ScenarioHandle, grace_s: float) -> ServerObservation:
        return ServerObservation(arrivals=0, handlers_finished=0, complete=True)


def experiment(
    scenario: ScenarioSpec,
    policies: tuple[PolicyId, ...] = ALL,
    watchdog_s: float = 5.0,
) -> ExperimentSpec:
    return ExperimentSpec(
        scenario_id="unit",
        scenario=scenario,
        policies=policies,
        operation=OperationSpec(
            1.0, PolicyId.OPERATION_DEADLINE, DEFAULT_TIMEOUTS, DEFAULT_RETRY, 1024
        ),
        semaphore_limit=8,
        operations_per_policy=1,
        repetitions=1,
        warmup_operations=0,
        seed=1,
        watchdog_s=watchdog_s,
        cleanup_grace_s=0.1,
    )


def runner(client: FakeUpstreamClient, recorder: InMemoryRecorder) -> RunExperiment:
    semaphore = asyncio.Semaphore(8)
    execute = ExecuteOperation(client, recorder, semaphore)
    return RunExperiment(execute, recorder, FakeControl(), semaphore, "run")


class TestSuitePolicyOrder:
    def test_balanced_rotation(self) -> None:
        assert policy_order(ALL, 0) == ALL
        assert policy_order(ALL, 1) == ALL[1:] + ALL[:1]
        assert policy_order(ALL, 4) == ALL

    def test_cancel_in_backoff_is_not_applicable_to_a(self) -> None:
        scenario = ScenarioSpec(
            ScenarioType.CANCEL_IN_BACKOFF,
            (ServerStep(503, 0.02),),
            False,
            cancel=CancelTrigger("backoff_started", 0.05),
        )
        assert not is_applicable(PolicyId.SINGLE_ATTEMPT, scenario)
        assert all(is_applicable(p, scenario) for p in ALL[1:])


class TestSuiteRunner:
    async def test_runs_every_policy_once(self, recorder: InMemoryRecorder) -> None:
        client = FakeUpstreamClient([FakeStep(200)])
        healthy = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.0),), False)
        observations = await runner(client, recorder)(experiment(healthy), 0)
        assert [o.identity.policy for o in observations] == list(ALL)
        assert all(o.outcome is Outcome.SUCCESS for o in observations)
        assert all(o.resources_released for o in observations)

    async def test_watchdog_marks_harness_timeout(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(200, delay_s=5.0)])
        healthy = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.0),), False)
        spec = experiment(healthy, policies=(PolicyId.SINGLE_ATTEMPT,), watchdog_s=0.1)
        observations = await runner(client, recorder)(spec, 0)
        assert observations[0].outcome is Outcome.HARNESS_TIMEOUT

    async def test_cancel_trigger_never_observed_is_harness_error(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(200)])
        scenario = ScenarioSpec(
            ScenarioType.CANCEL_IN_HTTP,
            (ServerStep(200, 0.0),),
            False,
            cancel=CancelTrigger(
                "server_request_started", 0.0
            ),  # fake client never emits it
        )
        spec = experiment(scenario, policies=(PolicyId.OPERATION_DEADLINE,))
        observations = await runner(client, recorder)(spec, 0)
        assert observations[0].outcome is Outcome.HARNESS_ERROR
        assert observations[0].note is not None

    async def test_cancel_in_backoff_is_observed_not_retried(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(503)])
        scenario = ScenarioSpec(
            ScenarioType.CANCEL_IN_BACKOFF,
            (ServerStep(503, 0.0),),
            False,
            cancel=CancelTrigger("backoff_started", 0.02),
        )
        spec = experiment(scenario, policies=(PolicyId.RETRIES_PER_ATTEMPT,))
        observations = await runner(client, recorder)(spec, 0)
        observation = observations[0]
        assert observation.outcome is Outcome.EXTERNALLY_CANCELLED
        assert observation.external_cancel_requested_s is not None
        assert len(client.calls) == 1
        assert observation.resources_released

    async def test_interrupting_the_runner_propagates(
        self, recorder: InMemoryRecorder
    ) -> None:
        client = FakeUpstreamClient([FakeStep(200, delay_s=5.0)])
        healthy = ScenarioSpec(ScenarioType.HEALTHY, (ServerStep(200, 0.0),), False)
        task = asyncio.create_task(runner(client, recorder)(experiment(healthy), 0))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

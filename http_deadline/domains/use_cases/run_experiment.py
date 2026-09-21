import asyncio
from collections.abc import Sequence
from typing import Any

from http_deadline.domains.entities import (
    CancelTrigger,
    Event,
    ExperimentSpec,
    OperationIdentity,
    OperationObservation,
    OperationResult,
    Outcome,
    PolicyId,
    Role,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)
from http_deadline.domains.exceptions import HarnessError
from http_deadline.domains.interfaces import IEventRecorder, IScenarioControl
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation

WARMUP_SCENARIO = ScenarioSpec(
    type=ScenarioType.HEALTHY,
    steps=(ServerStep(status=200, delay_s=0.02),),
    handler_cancellation=False,
)


def policy_order(
    policies: Sequence[PolicyId], repetition_id: int
) -> tuple[PolicyId, ...]:
    """Balanced rotation: repetition k starts from the k-th policy."""
    shift = repetition_id % len(policies)
    return tuple(policies[shift:]) + tuple(policies[:shift])


def is_applicable(policy: PolicyId, scenario: ScenarioSpec) -> bool:
    """A has no backoff, so a cancel-in-backoff trigger can never fire for it."""
    if scenario.cancel is None:
        return True
    if policy is PolicyId.SINGLE_ATTEMPT and scenario.cancel.event == "backoff_started":
        return False
    return True


class RunExperiment:
    """One independent repetition: every policy, sequentially, on one stack."""

    def __init__(
        self,
        execute: ExecuteOperation,
        recorder: IEventRecorder,
        control: IScenarioControl,
        semaphore: asyncio.Semaphore,
        run_id: str,
    ) -> None:
        self._execute = execute
        self._recorder = recorder
        self._control = control
        self._semaphore = semaphore
        self._run_id = run_id

    async def __call__(
        self,
        spec: ExperimentSpec,
        repetition_id: int,
        sink: list[OperationObservation] | None = None,
    ) -> list[OperationObservation]:
        """``sink`` receives each observation as soon as it completes, so an
        interrupted repetition still leaves its finished operations behind."""
        observations = sink if sink is not None else []
        for policy in policy_order(spec.policies, repetition_id):
            if not is_applicable(policy, spec.scenario):
                continue
            for index in range(spec.warmup_operations):
                identity = self._identity(
                    spec, repetition_id, policy, index, Role.WARMUP
                )
                observations.append(
                    await self._run_one(spec, identity, WARMUP_SCENARIO)
                )
            for index in range(spec.operations_per_policy):
                identity = self._identity(
                    spec, repetition_id, policy, index, Role.MEASURED
                )
                observations.append(await self._run_one(spec, identity, spec.scenario))
        return observations

    def _identity(
        self,
        spec: ExperimentSpec,
        repetition_id: int,
        policy: PolicyId,
        index: int,
        role: Role,
    ) -> OperationIdentity:
        prefix = "w" if role is Role.WARMUP else "m"
        return OperationIdentity(
            run_id=self._run_id,
            repetition_id=repetition_id,
            scenario_id=spec.scenario_id,
            policy=policy,
            operation_id=f"{spec.scenario_id}-r{repetition_id}-{policy.label}-{prefix}{index:04d}",
            role=role,
        )

    async def _run_one(  # noqa: C901 - every outcome branch is deliberate
        self,
        spec: ExperimentSpec,
        identity: OperationIdentity,
        scenario: ScenarioSpec,
    ) -> OperationObservation:
        loop = asyncio.get_running_loop()
        operation = spec.operation_for(identity.policy)
        handle = await self._control.prepare(identity, scenario)
        holder = None
        if scenario.type is ScenarioType.SEMAPHORE_WAIT and scenario.hold_s is not None:
            holder = await self._start_semaphore_holder(identity, scenario.hold_s)
        submitted_s = loop.time()
        task: asyncio.Task[OperationResult] = asyncio.create_task(
            self._execute(operation, identity), name=identity.operation_id
        )
        canceller = None
        if scenario.cancel is not None:
            canceller = asyncio.create_task(
                self._cancel_after(identity, scenario.cancel, task),
                name=f"cancel-{identity.operation_id}",
            )
        result: OperationResult | None = None
        outcome: Outcome
        note: str | None = None
        cancel_requested_s: float | None = None
        try:
            async with asyncio.timeout(spec.watchdog_s):
                result = await task
            outcome = result.outcome
        except TimeoutError:
            outcome = Outcome.HARNESS_TIMEOUT
            note = f"watchdog {spec.watchdog_s}s expired"
        except asyncio.CancelledError:
            current = asyncio.current_task()
            if current is not None and current.cancelling():
                # The whole run is being interrupted: stop our helpers, then go.
                await _settle(task, canceller, holder)
                raise
            outcome = Outcome.EXTERNALLY_CANCELLED
        except HarnessError as exc:
            outcome = Outcome.HARNESS_ERROR
            note = str(exc)
        except Exception as exc:  # noqa: BLE001 - programming errors are harness errors
            outcome = Outcome.HARNESS_ERROR
            note = f"{type(exc).__name__}: {exc}"
        completed_s = loop.time()
        if canceller is not None:
            cancel_requested_s, cancel_note = await self._settle_canceller(canceller)
            if cancel_note is not None:
                outcome = Outcome.HARNESS_ERROR
                note = cancel_note
        if holder is not None:
            await holder
        server = await self._control.finish(handle, spec.cleanup_grace_s)
        started = await self._recorder.wait_for(
            "operation_started", identity.operation_id
        )
        return OperationObservation(
            identity=identity,
            result=result,
            outcome=outcome,
            started_s=started.event.at_s,
            completed_s=completed_s,
            submitted_s=submitted_s,
            external_cancel_requested_s=cancel_requested_s,
            server=server,
            resources_released=task.done() and not self._semaphore.locked(),
            note=note,
        )

    async def _start_semaphore_holder(
        self, identity: OperationIdentity, hold_s: float
    ) -> asyncio.Task[None]:
        ready = asyncio.Event()
        task = asyncio.create_task(
            self._hold_semaphore(identity, hold_s, ready),
            name=f"holder-{identity.operation_id}",
        )
        await ready.wait()
        return task

    async def _hold_semaphore(
        self, identity: OperationIdentity, hold_s: float, ready: asyncio.Event
    ) -> None:
        loop = asyncio.get_running_loop()
        async with self._semaphore:
            self._emit(identity, "holder_ready")
            ready.set()
            started = await self._recorder.wait_for(
                "operation_started", identity.operation_id
            )
            await asyncio.sleep(max(0.0, started.event.at_s + hold_s - loop.time()))
            self._emit(identity, "holder_release_requested")
        self._emit(identity, "holder_released")

    async def _cancel_after(
        self,
        identity: OperationIdentity,
        trigger: CancelTrigger,
        task: asyncio.Task[OperationResult],
    ) -> float | None:
        loop = asyncio.get_running_loop()
        fired = await self._recorder.wait_for(trigger.event, identity.operation_id)
        await asyncio.sleep(max(0.0, fired.event.at_s + trigger.delay_s - loop.time()))
        if task.done():
            return None
        now = loop.time()
        self._emit(
            identity, "external_cancel_requested", at_s=now, trigger=trigger.event
        )
        task.cancel()
        return now

    async def _settle_canceller(
        self, canceller: asyncio.Task[float | None]
    ) -> tuple[float | None, str | None]:
        if not canceller.done():
            canceller.cancel()
            try:
                await canceller
            except asyncio.CancelledError:
                pass
            return None, "cancel trigger event was never observed"
        requested = canceller.result()
        if requested is None:
            return None, "operation finished before the external cancel"
        return requested, None

    def _emit(
        self,
        identity: OperationIdentity,
        name: str,
        *,
        at_s: float | None = None,
        **attributes: object,
    ) -> None:
        self._recorder.record(
            Event(
                source="client",
                name=name,
                at_s=asyncio.get_running_loop().time() if at_s is None else at_s,
                operation_id=identity.operation_id,
                attributes=attributes,
            )
        )


async def _settle(*tasks: asyncio.Task[Any] | None) -> None:
    """Cancel and await helper tasks so nothing outlives an interrupted run."""
    for task in tasks:
        if task is None or task.done():
            continue
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):  # noqa: BLE001 - shutdown path
            pass

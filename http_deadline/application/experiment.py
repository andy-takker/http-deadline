"""Run every independent repetition of one scenario and assemble the result."""

import asyncio

from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.application.config import ExperimentConfig
from http_deadline.application.di import open_stack
from http_deadline.domains.entities import (
    ExperimentResult,
    ExperimentSpec,
    OperationObservation,
    Outcome,
    PolicyId,
)
from http_deadline.domains.exceptions import HarnessError
from http_deadline.domains.use_cases.run_experiment import is_applicable, policy_order

HARNESS_OUTCOMES = (Outcome.HARNESS_ERROR, Outcome.HARNESS_TIMEOUT)


class RunInterrupted(Exception):
    """The caller cancelled the run; carries whatever finished before that."""

    def __init__(self, result: ExperimentResult) -> None:
        super().__init__(f"run interrupted after {len(result.operations)} operations")
        self.result = result


async def run_scenario(
    config: ExperimentConfig, spec: ExperimentSpec, run_id: str
) -> ExperimentResult:
    loop = asyncio.get_running_loop()
    recorder = InMemoryRecorder(
        origin_s=loop.time(), max_events=config.output.max_buffered_events
    )
    observations: list[OperationObservation] = []
    orders: list[tuple[PolicyId, ...]] = []
    reasons: list[str] = []
    status = "valid"
    try:
        for repetition_id in range(spec.repetitions):
            orders.append(policy_order(spec.policies, repetition_id))
            async with open_stack(config, recorder, run_id) as stack:
                try:
                    await stack.runner(spec, repetition_id, sink=observations)
                except HarnessError as exc:
                    reasons.append(f"repetition {repetition_id}: {exc}")
                    status = "invalid"
                    break
    except asyncio.CancelledError:
        status = "interrupted"
        reasons.append("run interrupted by the caller")
        interrupted = True
    else:
        interrupted = False
    finally:
        for observation in observations:
            if observation.outcome in HARNESS_OUTCOMES:
                status = "invalid"
                reasons.append(
                    f"{observation.identity.operation_id}: {observation.note}"
                )
        result = ExperimentResult(
            run_id=run_id,
            scenario_id=spec.scenario_id,
            origin_s=recorder.origin_s,
            operations=tuple(observations),
            events=tuple(recorder.events()),
            policy_orders=tuple(orders),
            not_applicable=tuple(
                p for p in spec.policies if not is_applicable(p, spec.scenario)
            ),
            run_status=status,
            invalid_reasons=tuple(reasons),
        )
    if interrupted:
        raise RunInterrupted(result)
    return result

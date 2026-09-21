"""Strict experiment configuration: YAML → validated models → domain specs."""

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from http_deadline.domains.entities import (
    AttemptTimeouts,
    CancelTrigger,
    ExperimentSpec,
    FailureKind,
    OperationSpec,
    PolicyId,
    RetryPolicy,
    ScenarioSpec,
    ScenarioType,
    ServerStep,
)

PositiveMs = Annotated[int, Field(gt=0, le=600_000, strict=True)]
NonNegativeMs = Annotated[int, Field(ge=0, le=600_000, strict=True)]
Profile = Literal["demo", "smoke", "full"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class OperationConfig(_Strict):
    budget_ms: PositiveMs
    max_attempts: Annotated[int, Field(ge=1, le=10)]
    backoff_ms: list[NonNegativeMs]
    jitter: Literal[False] = False
    retryable_statuses: list[Annotated[int, Field(ge=100, le=599)]]
    retryable_failures: list[Annotated[FailureKind, Field(strict=False)]]
    max_body_bytes: Annotated[int, Field(ge=1, le=16 * 1024 * 1024)] = 1_048_576

    @model_validator(mode="after")
    def _pauses_match_attempts(self) -> "OperationConfig":
        if len(self.backoff_ms) != self.max_attempts - 1:
            raise ValueError("backoff_ms must list exactly max_attempts - 1 pauses")
        return self


class TimeoutsConfig(_Strict):
    total_ms: PositiveMs | None
    connect_ms: PositiveMs | None
    sock_connect_ms: PositiveMs | None
    sock_read_ms: PositiveMs | None


class ConnectorConfig(_Strict):
    limit: Annotated[int, Field(ge=1, le=64)]
    limit_per_host: Annotated[int, Field(ge=0, le=64)]


class HttpConfig(_Strict):
    adapter: Literal["aiohttp"]
    timeouts: TimeoutsConfig
    connector: ConnectorConfig
    allow_redirects: Literal[False] = False
    trust_env: Literal[False] = False


class AdmissionConfig(_Strict):
    kind: Literal["semaphore"]
    limit: Annotated[int, Field(ge=1, le=64)]
    scope: Literal["operation"]


class StepConfig(_Strict):
    status: Annotated[int, Field(ge=100, le=599)]
    delay_ms: NonNegativeMs


class _ScenarioBase(_Strict):
    handler_cancellation: bool = False


class HealthyScenario(_ScenarioBase):
    type: Literal["healthy"]
    status: Literal[200] = 200
    response_delay_ms: NonNegativeMs


class TransientErrorScenario(_ScenarioBase):
    type: Literal["transient_error"]
    steps: Annotated[list[StepConfig], Field(min_length=2, max_length=10)]


class PersistentErrorScenario(_ScenarioBase):
    type: Literal["persistent_error"]
    status: Annotated[int, Field(ge=500, le=599)]
    response_delay_ms: NonNegativeMs


class PermanentErrorScenario(_ScenarioBase):
    type: Literal["permanent_error"]
    status: Annotated[int, Field(ge=400, le=499)]
    response_delay_ms: NonNegativeMs


class SlowHeadersScenario(_ScenarioBase):
    type: Literal["slow_headers"]
    status: Literal[200] = 200
    response_delay_ms: PositiveMs


class SlowBodyScenario(_ScenarioBase):
    type: Literal["slow_body"]
    status: Literal[200] = 200
    chunks: Annotated[int, Field(ge=2, le=256)]
    chunk_interval_ms: PositiveMs


class SemaphoreWaitScenario(_ScenarioBase):
    type: Literal["semaphore_wait"]
    hold_ms: PositiveMs
    response_delay_ms: NonNegativeMs


class PoolWaitScenario(_ScenarioBase):
    type: Literal["pool_wait"]
    hold_ms: PositiveMs
    response_delay_ms: NonNegativeMs


class CancelInHttpScenario(_ScenarioBase):
    type: Literal["cancel_in_http"]
    response_delay_ms: PositiveMs
    trigger_event: Literal["server_request_started", "headers_received"]
    delay_after_event_ms: NonNegativeMs


class CancelInBackoffScenario(_ScenarioBase):
    type: Literal["cancel_in_backoff"]
    status: Annotated[int, Field(ge=500, le=599)]
    response_delay_ms: NonNegativeMs
    trigger_event: Literal["backoff_started"]
    delay_after_event_ms: NonNegativeMs


ScenarioConfig = Annotated[
    HealthyScenario
    | TransientErrorScenario
    | PersistentErrorScenario
    | PermanentErrorScenario
    | SlowHeadersScenario
    | SlowBodyScenario
    | SemaphoreWaitScenario
    | PoolWaitScenario
    | CancelInHttpScenario
    | CancelInBackoffScenario,
    Field(discriminator="type"),
]


class RunConfig(_Strict):
    operations_per_policy: Annotated[int, Field(ge=1, le=1000)]
    independent_repetitions: Annotated[int, Field(ge=1, le=20)]
    concurrency: Literal[1] = 1
    warmup_operations: Annotated[int, Field(ge=0, le=50)]
    warmup_mode: Literal["healthy"] = "healthy"
    policy_order: Literal["balanced_rotation"] = "balanced_rotation"
    seed: Annotated[int, Field(ge=0)]
    operation_watchdog_ms: PositiveMs
    scenario_cleanup_grace_ms: PositiveMs


class OutputConfig(_Strict):
    schema_version: Literal[1] = 1
    include_events: Literal[True] = True
    max_buffered_events: Annotated[int, Field(ge=1000, le=5_000_000)] = 1_000_000


class ExperimentConfig(_Strict):
    schema_version: Literal[1]
    name: Annotated[str, Field(pattern=r"^[a-z0-9_]+$")]
    policies: Annotated[
        list[Annotated[PolicyId, Field(strict=False)]], Field(min_length=1)
    ]
    operation: OperationConfig
    http: HttpConfig
    admission: AdmissionConfig
    scenario: ScenarioConfig
    run: RunConfig
    output: OutputConfig = OutputConfig()

    @model_validator(mode="after")
    def _watchdog_covers_schedule(self) -> "ExperimentConfig":
        # The watchdog must outlast the longest legitimate A/B schedule, or it
        # becomes an undeclared fifth policy.
        total = self.http.timeouts.total_ms or 0
        longest = total * self.operation.max_attempts + sum(self.operation.backoff_ms)
        longest += getattr(self.scenario, "hold_ms", 0)
        if self.run.operation_watchdog_ms <= longest:
            raise ValueError(
                f"operation_watchdog_ms must exceed the longest schedule ({longest} ms)"
            )
        if len(set(self.policies)) != len(self.policies):
            raise ValueError("policies must be unique")
        # A queue scenario holds exactly one permit/connection, so the capacity
        # must be one; otherwise the promised queue never forms.
        if self.scenario.type == "semaphore_wait" and self.admission.limit != 1:
            raise ValueError("semaphore_wait requires admission.limit = 1")
        if self.scenario.type == "pool_wait" and (
            self.http.connector.limit != 1 or self.http.connector.limit_per_host > 1
        ):
            raise ValueError(
                "pool_wait requires connector.limit = 1 and limit_per_host <= 1"
            )
        return self

    def with_profile(self, profile: Profile) -> "ExperimentConfig":
        """Profiles change only volume, never timeouts or boundaries."""
        if profile == "full":
            return self
        volume = {"demo": (1, 1, 0), "smoke": (3, 1, 1)}[profile]
        run = self.run.model_copy(
            update={
                "operations_per_policy": volume[0],
                "independent_repetitions": volume[1],
                "warmup_operations": volume[2],
            }
        )
        return self.model_copy(update={"run": run})

    def to_spec(self) -> ExperimentSpec:
        op = self.operation
        retry = RetryPolicy(
            max_attempts=op.max_attempts,
            backoff_s=tuple(b / 1000 for b in op.backoff_ms),
            retryable_statuses=frozenset(op.retryable_statuses),
            retryable_failures=frozenset(op.retryable_failures),
        )
        timeouts = self.http.timeouts
        operation = OperationSpec(
            budget_s=op.budget_ms / 1000,
            policy=self.policies[0],
            timeouts=AttemptTimeouts(
                total_s=_s(timeouts.total_ms),
                connect_s=_s(timeouts.connect_ms),
                sock_connect_s=_s(timeouts.sock_connect_ms),
                sock_read_s=_s(timeouts.sock_read_ms),
            ),
            retry=retry,
            max_body_bytes=op.max_body_bytes,
        )
        return ExperimentSpec(
            scenario_id=self.name,
            scenario=scenario_spec(self.scenario),
            policies=tuple(self.policies),
            operation=operation,
            semaphore_limit=self.admission.limit,
            operations_per_policy=self.run.operations_per_policy,
            repetitions=self.run.independent_repetitions,
            warmup_operations=self.run.warmup_operations,
            seed=self.run.seed,
            watchdog_s=self.run.operation_watchdog_ms / 1000,
            cleanup_grace_s=self.run.scenario_cleanup_grace_ms / 1000,
        )


def _s(value: int | None) -> float | None:
    return None if value is None else value / 1000


def scenario_spec(scenario: Any) -> ScenarioSpec:
    kind = ScenarioType(scenario.type)
    hc = scenario.handler_cancellation
    match scenario:
        case TransientErrorScenario():
            steps = tuple(
                ServerStep(s.status, s.delay_ms / 1000) for s in scenario.steps
            )
            return ScenarioSpec(kind, steps, hc)
        case SlowBodyScenario():
            step = ServerStep(
                scenario.status,
                0.0,
                chunks=scenario.chunks,
                chunk_interval_s=scenario.chunk_interval_ms / 1000,
            )
            return ScenarioSpec(kind, (step,), hc)
        case SemaphoreWaitScenario() | PoolWaitScenario():
            step = ServerStep(200, scenario.response_delay_ms / 1000)
            return ScenarioSpec(kind, (step,), hc, hold_s=scenario.hold_ms / 1000)
        case CancelInHttpScenario():
            step = ServerStep(200, scenario.response_delay_ms / 1000)
            trigger = CancelTrigger(
                scenario.trigger_event, scenario.delay_after_event_ms / 1000
            )
            return ScenarioSpec(kind, (step,), hc, cancel=trigger)
        case CancelInBackoffScenario():
            step = ServerStep(scenario.status, scenario.response_delay_ms / 1000)
            trigger = CancelTrigger(
                scenario.trigger_event, scenario.delay_after_event_ms / 1000
            )
            return ScenarioSpec(kind, (step,), hc, cancel=trigger)
        case _:
            step = ServerStep(scenario.status, scenario.response_delay_ms / 1000)
            return ScenarioSpec(kind, (step,), hc)


class _NoDuplicatesLoader(yaml.SafeLoader):
    def construct_mapping(
        self, node: yaml.MappingNode, deep: bool = False
    ) -> dict[Any, Any]:
        seen: set[Any] = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(
                    f"duplicate YAML key {key!r} at line {key_node.start_mark.line + 1}"
                )
            seen.add(key)
        return super().construct_mapping(node, deep)


def load_yaml(path: Path) -> Any:
    return yaml.load(path.read_text(), Loader=_NoDuplicatesLoader)


def load_config(path: Path, profile: Profile = "full") -> ExperimentConfig:
    return ExperimentConfig.model_validate(load_yaml(path)).with_profile(profile)


class SuiteConfig(_Strict):
    schema_version: Literal[1]
    name: str
    scenarios: Annotated[list[str], Field(min_length=1)]


def load_suite(path: Path) -> list[Path]:
    suite = SuiteConfig.model_validate(load_yaml(path))
    return [(path.parent / item).resolve() for item in suite.scenarios]

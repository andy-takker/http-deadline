import asyncio
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class PolicyId(StrEnum):
    SINGLE_ATTEMPT = "single_attempt"  # A
    RETRIES_PER_ATTEMPT = "retries_per_attempt"  # B
    RETRY_CYCLE_DEADLINE = "retry_cycle_deadline"  # C
    OPERATION_DEADLINE = "operation_deadline"  # D

    @property
    def label(self) -> str:
        return _LABELS[self]


_LABELS = {
    PolicyId.SINGLE_ATTEMPT: "A",
    PolicyId.RETRIES_PER_ATTEMPT: "B",
    PolicyId.RETRY_CYCLE_DEADLINE: "C",
    PolicyId.OPERATION_DEADLINE: "D",
}


class Outcome(StrEnum):
    SUCCESS = "success"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    ATTEMPTS_EXHAUSTED = "attempts_exhausted"
    UPSTREAM_ERROR = "upstream_error"
    INVALID_RESPONSE = "invalid_response"
    EXTERNALLY_CANCELLED = "externally_cancelled"
    HARNESS_TIMEOUT = "harness_timeout"
    HARNESS_ERROR = "harness_error"


class FailureKind(StrEnum):
    HTTP_STATUS = "http_status"
    ATTEMPT_TIMEOUT = "attempt_timeout"
    CONNECT_TIMEOUT = "connect_timeout"
    TRANSPORT_ERROR = "transport_error"
    PAYLOAD_ERROR = "payload_error"


class Role(StrEnum):
    MEASURED = "measured"
    CONTROL = "control"
    WARMUP = "warmup"


class ScenarioType(StrEnum):
    HEALTHY = "healthy"
    TRANSIENT_ERROR = "transient_error"
    PERSISTENT_ERROR = "persistent_error"
    SLOW_HEADERS = "slow_headers"
    SLOW_BODY = "slow_body"
    SEMAPHORE_WAIT = "semaphore_wait"
    POOL_WAIT = "pool_wait"
    CANCEL_IN_HTTP = "cancel_in_http"
    CANCEL_IN_BACKOFF = "cancel_in_backoff"
    PERMANENT_ERROR = "permanent_error"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_attempts: int
    backoff_s: tuple[float, ...]
    retryable_statuses: frozenset[int]
    retryable_failures: frozenset[FailureKind]

    def __post_init__(self) -> None:
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be >= 1")
        if len(self.backoff_s) != self.max_attempts - 1:
            raise ValueError("backoff_s must have exactly max_attempts - 1 entries")

    def single_attempt(self) -> "RetryPolicy":
        return RetryPolicy(
            max_attempts=1,
            backoff_s=(),
            retryable_statuses=self.retryable_statuses,
            retryable_failures=self.retryable_failures,
        )


@dataclass(frozen=True, slots=True)
class AttemptTimeouts:
    total_s: float | None
    connect_s: float | None
    sock_connect_s: float | None
    sock_read_s: float | None


@dataclass(frozen=True, slots=True)
class OperationSpec:
    budget_s: float
    policy: PolicyId
    timeouts: AttemptTimeouts
    retry: RetryPolicy
    max_body_bytes: int


@dataclass(frozen=True, slots=True)
class ServerStep:
    """One scripted server reply for the n-th arrival of an operation."""

    status: int
    delay_s: float
    chunks: int = 1
    chunk_interval_s: float = 0.0
    hold_until_release: bool = False


@dataclass(frozen=True, slots=True)
class CancelTrigger:
    event: str
    delay_s: float


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    type: ScenarioType
    steps: tuple[ServerStep, ...]
    handler_cancellation: bool
    hold_s: float | None = None
    cancel: CancelTrigger | None = None

    def step_for(self, arrival: int) -> ServerStep:
        """Arrival is 1-based; the last step repeats for later arrivals."""
        return self.steps[min(arrival, len(self.steps)) - 1]


@dataclass(frozen=True, slots=True)
class ExperimentSpec:
    scenario_id: str
    scenario: ScenarioSpec
    policies: tuple[PolicyId, ...]
    operation: OperationSpec
    semaphore_limit: int
    operations_per_policy: int
    repetitions: int
    warmup_operations: int
    seed: int
    watchdog_s: float
    cleanup_grace_s: float

    def operation_for(self, policy: PolicyId) -> OperationSpec:
        retry = self.operation.retry
        if policy is PolicyId.SINGLE_ATTEMPT:
            retry = retry.single_attempt()
        return OperationSpec(
            budget_s=self.operation.budget_s,
            policy=policy,
            timeouts=self.operation.timeouts,
            retry=retry,
            max_body_bytes=self.operation.max_body_bytes,
        )


@dataclass(frozen=True, slots=True)
class OperationIdentity:
    run_id: str
    repetition_id: int
    scenario_id: str
    policy: PolicyId
    operation_id: str
    role: Role


@dataclass(frozen=True, slots=True)
class AttemptRequest:
    identity: OperationIdentity
    attempt_no: int
    timeouts: AttemptTimeouts
    max_body_bytes: int


@dataclass(frozen=True, slots=True)
class AttemptResponse:
    status: int
    body: bytes


@dataclass(frozen=True, slots=True)
class Event:
    source: str  # "client" | "server"
    name: str
    at_s: float  # loop.time()
    operation_id: str | None = None
    attempt_no: int | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RecordedEvent:
    seq: int
    event: Event


@dataclass(frozen=True, slots=True)
class OperationResult:
    """What ExecuteOperation reports for one expected completion."""

    outcome: Outcome
    started_s: float
    target_deadline_s: float
    enforced_deadline_s: float | None
    attempts: int
    last_failure_kind: FailureKind | None
    last_http_status: int | None
    semaphore_wait_s: float | None
    backoff_s: float
    payload_ready: bool
    scope_expired: bool
    body_ready_s: float | None


@dataclass(slots=True)
class ScenarioHandle:
    """Per-operation scenario state owned by IScenarioControl."""

    operation_id: str
    control_task: asyncio.Task[None] | None = None


@dataclass(frozen=True, slots=True)
class ServerObservation:
    arrivals: int
    handlers_finished: int
    complete: bool


@dataclass(frozen=True, slots=True)
class OperationObservation:
    identity: OperationIdentity
    result: OperationResult | None
    outcome: Outcome
    started_s: float
    completed_s: float
    submitted_s: float
    external_cancel_requested_s: float | None
    server: ServerObservation | None
    resources_released: bool
    note: str | None = None


@dataclass(frozen=True, slots=True)
class ExperimentResult:
    run_id: str
    scenario_id: str
    origin_s: float
    operations: tuple[OperationObservation, ...]
    events: tuple[RecordedEvent, ...]
    policy_orders: tuple[tuple[PolicyId, ...], ...]
    not_applicable: tuple[PolicyId, ...]
    run_status: str  # "valid" | "invalid" | "interrupted"
    invalid_reasons: tuple[str, ...]

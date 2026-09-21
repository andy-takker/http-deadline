import asyncio
import json
from dataclasses import dataclass

from http_deadline.domains.deadline import (
    enforced_deadline,
    is_expired,
    target_deadline,
)
from http_deadline.domains.entities import (
    AttemptRequest,
    AttemptResponse,
    Event,
    FailureKind,
    OperationIdentity,
    OperationResult,
    OperationSpec,
    Outcome,
    PolicyId,
)
from http_deadline.domains.exceptions import AttemptFailure
from http_deadline.domains.interfaces import IEventRecorder, IUpstreamClient
from http_deadline.domains.policies import (
    backoff_after,
    is_success_status,
    should_retry,
)

PAYLOAD_MARKER = "http-deadline"


@dataclass(slots=True)
class _Trace:
    """Mutable bookkeeping for one operation; frozen into OperationResult."""

    started_s: float
    target_s: float
    enforced_s: float | None = None
    outcome: Outcome | None = None
    attempts: int = 0
    last_failure_kind: FailureKind | None = None
    last_http_status: int | None = None
    semaphore_wait_s: float | None = None
    backoff_s: float = 0.0
    payload_ready: bool = False
    scope_expired: bool = False
    body_ready_s: float | None = None


class ExecuteOperation:
    """One logical operation: admission, retry cycle, one policy-defined boundary.

    A/B: no outer scope. C: scope opened after the semaphore, fresh budget.
    D: scope opened at t0, before the semaphore. External CancelledError is
    always re-raised after the operation's own cleanup.
    """

    def __init__(
        self,
        client: IUpstreamClient,
        recorder: IEventRecorder,
        semaphore: asyncio.Semaphore,
    ) -> None:
        self._client = client
        self._recorder = recorder
        self._semaphore = semaphore

    async def __call__(
        self,
        spec: OperationSpec,
        identity: OperationIdentity,
        *,
        caller_deadline_s: float | None = None,
    ) -> OperationResult:
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        trace = _Trace(started_s=t0, target_s=target_deadline(t0, spec.budget_s))
        self._record("operation_started", identity, at_s=t0, policy=spec.policy)
        try:
            if spec.policy is PolicyId.OPERATION_DEADLINE:
                await self._run_d(spec, identity, trace, caller_deadline_s)
            else:
                await self._run_abc(spec, identity, trace)
        except asyncio.CancelledError:
            self._record(
                "cancellation_observed", identity, scope_expired=trace.scope_expired
            )
            raise
        finally:
            self._record(
                "operation_finished",
                identity,
                outcome=trace.outcome,
                attempts=trace.attempts,
            )
        if trace.outcome is None:
            raise RuntimeError(
                "operation finished without outcome"
            )  # programming error
        return OperationResult(
            outcome=trace.outcome,
            started_s=trace.started_s,
            target_deadline_s=trace.target_s,
            enforced_deadline_s=trace.enforced_s,
            attempts=trace.attempts,
            last_failure_kind=trace.last_failure_kind,
            last_http_status=trace.last_http_status,
            semaphore_wait_s=trace.semaphore_wait_s,
            backoff_s=trace.backoff_s,
            payload_ready=trace.payload_ready,
            scope_expired=trace.scope_expired,
            body_ready_s=trace.body_ready_s,
        )

    # -- policy boundaries -------------------------------------------------

    async def _run_d(
        self,
        spec: OperationSpec,
        identity: OperationIdentity,
        trace: _Trace,
        caller_deadline_s: float | None,
    ) -> None:
        loop = asyncio.get_running_loop()
        enforced = enforced_deadline(
            spec.policy,
            t0=trace.started_s,
            budget_s=spec.budget_s,
            caller_deadline_s=caller_deadline_s,
        )
        assert enforced is not None  # noqa: S101 - D always enforces
        trace.enforced_s = enforced
        if is_expired(enforced, loop.time()):
            # Cancellation is delivered asynchronously; an already expired
            # deadline must be checked explicitly before any work starts.
            trace.outcome = Outcome.DEADLINE_EXCEEDED
            trace.scope_expired = True
            self._record("scope_expired_observed", identity, before_start=True)
            return
        scope = asyncio.timeout_at(enforced)
        try:
            async with scope:
                async with self._admission(identity, trace):
                    await self._retry_cycle(spec, identity, trace)
        except TimeoutError:
            self._on_scope_timeout(scope, identity, trace)
        finally:
            trace.scope_expired = scope.expired()

    async def _run_abc(
        self,
        spec: OperationSpec,
        identity: OperationIdentity,
        trace: _Trace,
    ) -> None:
        loop = asyncio.get_running_loop()
        async with self._admission(identity, trace):
            if spec.policy is PolicyId.RETRY_CYCLE_DEADLINE:
                enforced = enforced_deadline(
                    spec.policy,
                    t0=trace.started_s,
                    budget_s=spec.budget_s,
                    admitted_s=loop.time(),
                )
                trace.enforced_s = enforced
                scope = asyncio.timeout_at(enforced)
                try:
                    async with scope:
                        await self._retry_cycle(spec, identity, trace)
                except TimeoutError:
                    self._on_scope_timeout(scope, identity, trace)
                finally:
                    trace.scope_expired = scope.expired()
            else:
                await self._retry_cycle(spec, identity, trace)

    def _on_scope_timeout(
        self,
        scope: asyncio.Timeout,
        identity: OperationIdentity,
        trace: _Trace,
    ) -> None:
        # Only the operation's own scope converts CancelledError into
        # TimeoutError; a transport TimeoutError never leaves the adapter.
        if not scope.expired():
            raise RuntimeError(
                "TimeoutError without an expired scope"
            )  # programming error
        trace.outcome = Outcome.DEADLINE_EXCEEDED
        self._record("scope_expired_observed", identity)

    def _admission(self, identity: OperationIdentity, trace: _Trace) -> "_Admission":
        return _Admission(self._semaphore, self._recorder, identity, trace)

    # -- retry cycle ---------------------------------------------------------

    async def _retry_cycle(  # noqa: C901 - one loop, many documented exits
        self,
        spec: OperationSpec,
        identity: OperationIdentity,
        trace: _Trace,
    ) -> None:
        loop = asyncio.get_running_loop()
        policy = spec.retry
        for attempt_no in range(1, policy.max_attempts + 1):
            if is_expired(trace.enforced_s, loop.time()):
                # Explicit check: no new attempt after an expired boundary even
                # if cancellation has not been delivered yet.
                trace.outcome = Outcome.DEADLINE_EXCEEDED
                self._record(
                    "scope_expired_observed", identity, before_attempt=attempt_no
                )
                return
            trace.attempts = attempt_no
            request = AttemptRequest(
                identity=identity,
                attempt_no=attempt_no,
                timeouts=spec.timeouts,
                max_body_bytes=spec.max_body_bytes,
            )
            self._record("attempt_started", identity, attempt_no=attempt_no)
            try:
                response = await self._client.fetch(request)
            except AttemptFailure as failure:
                trace.last_failure_kind = failure.kind
                trace.last_http_status = failure.status
                self._record(
                    "attempt_finished",
                    identity,
                    attempt_no=attempt_no,
                    failure_kind=failure.kind,
                    detail=failure.detail,
                )
                if failure.kind is FailureKind.PAYLOAD_ERROR:
                    trace.outcome = Outcome.INVALID_RESPONSE
                    return
                if not should_retry(policy, failure=failure.kind):
                    trace.outcome = Outcome.UPSTREAM_ERROR
                    return
            else:
                trace.last_http_status = response.status
                trace.last_failure_kind = None
                self._record(
                    "attempt_finished",
                    identity,
                    attempt_no=attempt_no,
                    status=response.status,
                    bytes=len(response.body),
                )
                if is_success_status(response.status):
                    if not _payload_is_valid(response, identity):
                        trace.last_failure_kind = FailureKind.PAYLOAD_ERROR
                        trace.outcome = Outcome.INVALID_RESPONSE
                        return
                    trace.body_ready_s = loop.time()
                    trace.payload_ready = True
                    if is_expired(trace.enforced_s, trace.body_ready_s):
                        # Payload arrived, but after the enforced boundary and
                        # before cancellation could be delivered.
                        trace.outcome = Outcome.DEADLINE_EXCEEDED
                        self._record(
                            "scope_expired_observed", identity, late_payload=True
                        )
                        return
                    trace.outcome = Outcome.SUCCESS
                    return
                trace.last_failure_kind = FailureKind.HTTP_STATUS
                if not should_retry(policy, status=response.status):
                    trace.outcome = Outcome.UPSTREAM_ERROR
                    return
            pause = backoff_after(policy, attempt_no)
            if pause is None:
                trace.outcome = Outcome.ATTEMPTS_EXHAUSTED
                return
            self._record(
                "backoff_started", identity, attempt_no=attempt_no, pause_s=pause
            )
            pause_started = loop.time()
            try:
                await asyncio.sleep(pause)
            except asyncio.CancelledError:
                # Own scope or external cancel: record the pause that was
                # actually spent, then let the cancellation propagate.
                elapsed = loop.time() - pause_started
                trace.backoff_s += elapsed
                self._record(
                    "backoff_interrupted",
                    identity,
                    attempt_no=attempt_no,
                    elapsed_s=elapsed,
                )
                raise
            trace.backoff_s += loop.time() - pause_started
            self._record("backoff_finished", identity, attempt_no=attempt_no)
        raise RuntimeError("retry cycle left without outcome")  # programming error

    def _record(
        self,
        name: str,
        identity: OperationIdentity,
        *,
        at_s: float | None = None,
        attempt_no: int | None = None,
        **attributes: object,
    ) -> None:
        self._recorder.record(
            Event(
                source="client",
                name=name,
                at_s=asyncio.get_running_loop().time() if at_s is None else at_s,
                operation_id=identity.operation_id,
                attempt_no=attempt_no,
                attributes={k: v for k, v in attributes.items() if v is not None},
            )
        )


class _Admission:
    """Semaphore wait with recorded start/acquire/release, interruptible."""

    def __init__(
        self,
        semaphore: asyncio.Semaphore,
        recorder: IEventRecorder,
        identity: OperationIdentity,
        trace: _Trace,
    ) -> None:
        self._semaphore = semaphore
        self._recorder = recorder
        self._identity = identity
        self._trace = trace
        self._acquired = False

    async def __aenter__(self) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()
        self._emit("semaphore_wait_started", started)
        try:
            await self._semaphore.acquire()
        except asyncio.CancelledError:
            now = loop.time()
            self._trace.semaphore_wait_s = now - started
            self._emit("semaphore_wait_interrupted", now, wait_s=now - started)
            raise
        self._acquired = True
        now = loop.time()
        self._trace.semaphore_wait_s = now - started
        self._emit("semaphore_acquired", now, wait_s=now - started)

    async def __aexit__(self, *exc: object) -> None:
        if self._acquired:
            self._semaphore.release()
            self._acquired = False
            self._emit("semaphore_released", asyncio.get_running_loop().time())

    def _emit(self, name: str, at_s: float, **attributes: object) -> None:
        self._recorder.record(
            Event(
                source="client",
                name=name,
                at_s=at_s,
                operation_id=self._identity.operation_id,
                attributes=attributes,
            )
        )


def _payload_is_valid(response: AttemptResponse, identity: OperationIdentity) -> bool:
    try:
        payload = json.loads(response.body)
    except ValueError:
        return False
    return (
        isinstance(payload, dict)
        and payload.get("marker") == PAYLOAD_MARKER
        and payload.get("operation_id") == identity.operation_id
    )

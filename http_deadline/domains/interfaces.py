from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from http_deadline.domains.entities import (
    AttemptRequest,
    AttemptResponse,
    Event,
    ExperimentResult,
    OperationIdentity,
    RecordedEvent,
    ScenarioHandle,
    ScenarioSpec,
    ServerObservation,
)


class IUpstreamClient(Protocol):
    async def fetch(self, request: AttemptRequest) -> AttemptResponse:
        """Execute one adapter call and fully consume the response body.

        Raises AttemptFailure for transport errors, per-attempt timeouts and
        payload limits. Re-raises CancelledError unchanged.
        """
        ...


class IEventRecorder(Protocol):
    def record(self, event: Event) -> RecordedEvent:
        """Record in memory without I/O or awaiting."""
        ...

    async def wait_for(self, name: str, operation_id: str) -> RecordedEvent:
        """Return the first matching event, waiting for it if needed."""
        ...

    def events(self) -> Sequence[RecordedEvent]: ...

    @property
    def origin_s(self) -> float: ...


class IScenarioControl(Protocol):
    async def prepare(
        self, identity: OperationIdentity, scenario: ScenarioSpec
    ) -> ScenarioHandle:
        """Register the per-operation server script and arm any gate.

        Returns only when the scenario is really in place (for pool_wait: the
        control response has delivered headers and holds the connection).
        """
        ...

    async def finish(self, handle: ScenarioHandle, grace_s: float) -> ServerObservation:
        """Await control tasks, wait up to grace_s for handlers, report."""
        ...


class IResultWriter(Protocol):
    def write(
        self,
        result: ExperimentResult,
        manifest: dict[str, object],
        destination: Path,
    ) -> None:
        """Persist a completed run without changing observations."""
        ...

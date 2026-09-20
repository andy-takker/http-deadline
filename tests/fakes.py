import asyncio
import json
from dataclasses import dataclass, field

from http_deadline.domains.entities import AttemptRequest, AttemptResponse, FailureKind
from http_deadline.domains.exceptions import AttemptFailure
from http_deadline.domains.use_cases.execute_operation import PAYLOAD_MARKER


def valid_body(operation_id: str) -> bytes:
    return json.dumps({"marker": PAYLOAD_MARKER, "operation_id": operation_id}).encode()


@dataclass(slots=True)
class FakeStep:
    status: int = 200
    delay_s: float = 0.0
    failure: FailureKind | None = None
    body: bytes | None = None
    raise_programming_error: bool = False


@dataclass(slots=True)
class FakeUpstreamClient:
    """Scripted adapter for unit tests; never opens a socket."""

    steps: list[FakeStep]
    calls: list[AttemptRequest] = field(default_factory=list)

    async def fetch(self, request: AttemptRequest) -> AttemptResponse:
        self.calls.append(request)
        step = self.steps[min(len(self.calls), len(self.steps)) - 1]
        if step.delay_s:
            await asyncio.sleep(step.delay_s)
        if step.raise_programming_error:
            raise TypeError("programming error inside the adapter")
        if step.failure is not None:
            raise AttemptFailure(step.failure, "scripted")
        body = (
            step.body
            if step.body is not None
            else valid_body(request.identity.operation_id)
        )
        return AttemptResponse(status=step.status, body=body)

import asyncio

from aiohttp import (
    ClientError,
    ClientPayloadError,
    ClientSession,
    ClientTimeout,
    ConnectionTimeoutError,
    StreamReader,
)
from yarl import URL

from http_deadline.adapters.http.tracing import RequestContext
from http_deadline.domains.entities import (
    AttemptRequest,
    AttemptResponse,
    AttemptTimeouts,
    Event,
    FailureKind,
)
from http_deadline.domains.exceptions import AttemptFailure
from http_deadline.domains.interfaces import IEventRecorder

HEADER_RUN_ID = "X-Lab-Run-Id"
HEADER_OPERATION_ID = "X-Lab-Operation-Id"
HEADER_ATTEMPT_NO = "X-Lab-Attempt-No"
HEADER_ROLE = "X-Lab-Role"
OPERATION_PATH = "/op"
HOLD_PATH = "/hold"
READ_CHUNK = 4096


class AiohttpUpstreamClient:
    """One adapter call == one aiohttp request against the local upstream.

    The session (and its pool) belongs to the run, not to the attempt. The
    response body is fully read, size-limited, and the response context is
    exited before the call returns. HTTP statuses are returned, not raised.
    """

    def __init__(
        self,
        session: ClientSession,
        base_url: URL,
        recorder: IEventRecorder,
    ) -> None:
        self._session = session
        self._base_url = base_url
        self._recorder = recorder

    async def fetch(self, request: AttemptRequest) -> AttemptResponse:
        identity = request.identity
        headers = {
            HEADER_RUN_ID: identity.run_id,
            HEADER_OPERATION_ID: identity.operation_id,
            HEADER_ATTEMPT_NO: str(request.attempt_no),
            HEADER_ROLE: identity.role.value,
        }
        ctx = RequestContext(
            operation_id=identity.operation_id, attempt_no=request.attempt_no
        )
        try:
            async with self._session.get(
                self._base_url.with_path(OPERATION_PATH),
                headers=headers,
                timeout=to_client_timeout(request.timeouts),
                trace_request_ctx=ctx,
                allow_redirects=False,
            ) as response:
                self._emit(request, "headers_received", status=response.status)
                body = await _read_limited(response.content, request.max_body_bytes)
                self._emit(request, "body_read_finished", bytes=len(body))
            self._emit(request, "response_context_exited")
            return AttemptResponse(status=response.status, body=body)
        except ConnectionTimeoutError as exc:
            self._emit(request, "attempt_failed", kind=FailureKind.CONNECT_TIMEOUT)
            raise AttemptFailure(FailureKind.CONNECT_TIMEOUT, repr(exc)) from exc
        except TimeoutError as exc:
            # Inside the adapter a TimeoutError can only come from aiohttp's
            # own timers: the outer asyncio.timeout_at delivers CancelledError
            # here and converts it only at its own exit.
            self._emit(request, "attempt_failed", kind=FailureKind.ATTEMPT_TIMEOUT)
            raise AttemptFailure(FailureKind.ATTEMPT_TIMEOUT, repr(exc)) from exc
        except _BodyTooLarge as exc:
            self._emit(request, "attempt_failed", kind=FailureKind.PAYLOAD_ERROR)
            raise AttemptFailure(FailureKind.PAYLOAD_ERROR, str(exc)) from exc
        except ClientPayloadError as exc:
            self._emit(request, "attempt_failed", kind=FailureKind.PAYLOAD_ERROR)
            raise AttemptFailure(FailureKind.PAYLOAD_ERROR, repr(exc)) from exc
        except ClientError as exc:
            self._emit(request, "attempt_failed", kind=FailureKind.TRANSPORT_ERROR)
            raise AttemptFailure(FailureKind.TRANSPORT_ERROR, repr(exc)) from exc
        except asyncio.CancelledError:
            self._emit(request, "attempt_cancelled")
            raise

    def _emit(self, request: AttemptRequest, name: str, **attributes: object) -> None:
        self._recorder.record(
            Event(
                source="client",
                name=name,
                at_s=asyncio.get_running_loop().time(),
                operation_id=request.identity.operation_id,
                attempt_no=request.attempt_no,
                attributes=attributes,
            )
        )


class _BodyTooLarge(Exception):
    pass


async def _read_limited(content: StreamReader, limit: int) -> bytes:
    """Read the whole body through iter_chunked; refuse bodies over ``limit``.

    ``read(n)`` is not a guarantee of n bytes, so chunks are accumulated.
    """
    chunks: list[bytes] = []
    total = 0
    async for chunk in content.iter_chunked(READ_CHUNK):
        total += len(chunk)
        if total > limit:
            raise _BodyTooLarge(f"body exceeds {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def to_client_timeout(timeouts: AttemptTimeouts) -> ClientTimeout:
    return ClientTimeout(
        total=timeouts.total_s,
        connect=timeouts.connect_s,
        sock_connect=timeouts.sock_connect_s,
        sock_read=timeouts.sock_read_s,
    )

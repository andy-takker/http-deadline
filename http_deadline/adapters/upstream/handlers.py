import asyncio
import json
from typing import TYPE_CHECKING

from aiohttp import web

from http_deadline.domains.entities import Event, ScenarioSpec, ServerStep

if TYPE_CHECKING:
    from http_deadline.adapters.upstream.server import ServerState

HEADER_OPERATION_ID = "X-Lab-Operation-Id"
HEADER_ATTEMPT_NO = "X-Lab-Attempt-No"
HEADER_ROLE = "X-Lab-Role"
PAYLOAD_MARKER = "http-deadline"
STATE_KEY = web.AppKey("state", object)


class ScriptRegistry:
    """Per-operation server scripts, arrival counters and release gates."""

    def __init__(self) -> None:
        self._scripts: dict[str, ScenarioSpec] = {}
        self._arrivals: dict[str, int] = {}
        self._gates: dict[str, asyncio.Event] = {}

    def register(self, operation_id: str, scenario: ScenarioSpec) -> None:
        if operation_id in self._scripts:
            raise ValueError(f"script already registered for {operation_id}")
        self._scripts[operation_id] = scenario
        self._arrivals[operation_id] = 0
        self._gates[operation_id] = asyncio.Event()

    def arrival(self, operation_id: str) -> tuple[ScenarioSpec, int]:
        scenario = self._scripts[operation_id]
        self._arrivals[operation_id] += 1
        return scenario, self._arrivals[operation_id]

    def gate(self, operation_id: str) -> asyncio.Event:
        return self._gates[operation_id]

    def release(self, operation_id: str) -> None:
        self._gates[operation_id].set()


def build_app(state: "ServerState") -> web.Application:
    app = web.Application()
    app[STATE_KEY] = state
    app.router.add_get("/op", handle_operation)
    app.router.add_get("/hold", handle_hold)
    return app


async def handle_operation(request: web.Request) -> web.StreamResponse:
    state: ServerState = request.app[STATE_KEY]  # type: ignore[assignment]
    operation_id = request.headers[HEADER_OPERATION_ID]
    claimed_attempt = int(request.headers.get(HEADER_ATTEMPT_NO, "0"))
    role = request.headers.get(HEADER_ROLE, "measured")
    task = asyncio.current_task()
    assert task is not None  # noqa: S101 - handlers always run in a task
    state.track(operation_id, task)
    emit = _emitter(state, operation_id, claimed_attempt)
    try:
        scenario, arrival = state.registry.arrival(operation_id)
        step = scenario.step_for(arrival)
        emit("server_request_started", arrival=arrival, role=role)
        await asyncio.sleep(step.delay_s)
        payload = _payload(operation_id, claimed_attempt, arrival, step)
        return await _respond(request, step, payload, emit, state, operation_id)
    except asyncio.CancelledError:
        emit("server_handler_cancelled")
        raise
    except (ConnectionResetError, ConnectionError) as exc:
        emit("server_write_failed", error=type(exc).__name__)
        raise
    finally:
        emit("server_handler_finished")
        state.untrack(operation_id, task)


async def handle_hold(request: web.Request) -> web.StreamResponse:
    """Control response that keeps its connection busy until released."""
    state: ServerState = request.app[STATE_KEY]  # type: ignore[assignment]
    operation_id = request.headers[HEADER_OPERATION_ID]
    task = asyncio.current_task()
    assert task is not None  # noqa: S101 - handlers always run in a task
    state.track(operation_id, task)
    emit = _emitter(state, operation_id, 0)
    step = ServerStep(status=200, delay_s=0.0, chunks=2, hold_until_release=True)
    try:
        emit("server_request_started", arrival=0, role="control")
        payload = _payload(operation_id, 0, 0, step)
        return await _respond(request, step, payload, emit, state, operation_id)
    except asyncio.CancelledError:
        emit("server_handler_cancelled")
        raise
    except (ConnectionResetError, ConnectionError) as exc:
        emit("server_write_failed", error=type(exc).__name__)
        raise
    finally:
        emit("server_handler_finished")
        state.untrack(operation_id, task)


async def _respond(
    request: web.Request,
    step: ServerStep,
    payload: bytes,
    emit: "_Emit",
    state: "ServerState",
    operation_id: str,
) -> web.StreamResponse:
    if step.chunks <= 1 and not step.hold_until_release:
        emit("server_headers_prepared", status=step.status)
        response = web.Response(
            status=step.status, body=payload, content_type="application/json"
        )
        emit("server_body_finished", bytes=len(payload))
        return response
    stream = web.StreamResponse(status=step.status)
    stream.content_type = "application/json"
    await stream.prepare(request)
    emit("server_headers_prepared", status=step.status)
    pieces = _split(payload, step.chunks)
    for index, piece in enumerate(pieces):
        if index > 0:
            await asyncio.sleep(step.chunk_interval_s)
        if step.hold_until_release and index == 1:
            await state.registry.gate(operation_id).wait()
        await stream.write(piece)
        emit("server_body_chunk_written", chunk=index + 1, bytes=len(piece))
    await stream.write_eof()
    emit("server_body_finished", bytes=len(payload))
    return stream


def _payload(
    operation_id: str, attempt_no: int, arrival: int, step: ServerStep
) -> bytes:
    body = {
        "marker": PAYLOAD_MARKER,
        "operation_id": operation_id,
        "attempt_no": attempt_no,
        "arrival": arrival,
    }
    encoded = json.dumps(body).encode()
    minimum = 32 * max(step.chunks, 1)
    if len(encoded) < minimum:
        body["pad"] = "x" * (minimum - len(encoded))
        encoded = json.dumps(body).encode()
    return encoded


def _split(payload: bytes, chunks: int) -> list[bytes]:
    size = max(1, -(-len(payload) // chunks))
    pieces = [payload[i : i + size] for i in range(0, len(payload), size)]
    return pieces[:chunks] if len(pieces) > chunks else pieces


class _Emit:
    def __init__(
        self, state: "ServerState", operation_id: str, attempt_no: int
    ) -> None:
        self._state = state
        self._operation_id = operation_id
        self._attempt_no = attempt_no

    def __call__(self, name: str, **attributes: object) -> None:
        self._state.recorder.record(
            Event(
                source="server",
                name=name,
                at_s=asyncio.get_running_loop().time(),
                operation_id=self._operation_id,
                attempt_no=self._attempt_no or None,
                attributes=attributes,
            )
        )


def _emitter(state: "ServerState", operation_id: str, attempt_no: int) -> _Emit:
    return _Emit(state, operation_id, attempt_no)

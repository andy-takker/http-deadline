import asyncio

from aiohttp import ClientSession, ClientTimeout
from yarl import URL

from http_deadline.adapters.http.client import (
    HEADER_ATTEMPT_NO,
    HEADER_OPERATION_ID,
    HEADER_ROLE,
    HEADER_RUN_ID,
    HOLD_PATH,
)
from http_deadline.adapters.http.tracing import RequestContext
from http_deadline.adapters.upstream.server import ScenarioServer
from http_deadline.domains.entities import (
    Event,
    OperationIdentity,
    Role,
    ScenarioHandle,
    ScenarioSpec,
    ScenarioType,
    ServerObservation,
)
from http_deadline.domains.exceptions import HarnessError
from http_deadline.domains.interfaces import IEventRecorder

READY_TIMEOUT_S = 5.0


class ScenarioControl:
    """Registers per-operation scripts and drives the pool-hold control request."""

    def __init__(
        self,
        server: ScenarioServer,
        session: ClientSession,
        base_url: URL,
        recorder: IEventRecorder,
    ) -> None:
        self._server = server
        self._session = session
        self._base_url = base_url
        self._recorder = recorder

    async def prepare(
        self, identity: OperationIdentity, scenario: ScenarioSpec
    ) -> ScenarioHandle:
        self._server.state.registry.register(identity.operation_id, scenario)
        handle = ScenarioHandle(operation_id=identity.operation_id)
        if scenario.type is ScenarioType.POOL_WAIT:
            if scenario.hold_s is None:
                raise HarnessError("pool_wait requires hold_s")
            ready = asyncio.Event()
            handle.control_task = asyncio.create_task(
                self._hold_connection(identity, scenario.hold_s, ready),
                name=f"hold-{identity.operation_id}",
            )
            try:
                async with asyncio.timeout(READY_TIMEOUT_S):
                    await ready.wait()
            except TimeoutError as exc:
                handle.control_task.cancel()
                raise HarnessError("pool holder never became ready") from exc
        return handle

    async def finish(self, handle: ScenarioHandle, grace_s: float) -> ServerObservation:
        if handle.control_task is not None:
            try:
                async with asyncio.timeout(grace_s + READY_TIMEOUT_S):
                    await handle.control_task
            except TimeoutError as exc:
                handle.control_task.cancel()
                raise HarnessError("pool holder did not finish") from exc
        complete = await self._server.wait_handlers(handle.operation_id, grace_s)
        arrivals = 0
        finished = 0
        for recorded in self._recorder.events():
            event = recorded.event
            if event.source != "server" or event.operation_id != handle.operation_id:
                continue
            if (
                event.name == "server_request_started"
                and event.attributes.get("role") != "control"
            ):
                arrivals += 1
            elif event.name == "server_handler_finished":
                finished += 1
        return ServerObservation(
            arrivals=arrivals, handlers_finished=finished, complete=complete
        )

    async def _hold_connection(
        self, identity: OperationIdentity, hold_s: float, ready: asyncio.Event
    ) -> None:
        loop = asyncio.get_running_loop()
        headers = {
            HEADER_RUN_ID: identity.run_id,
            HEADER_OPERATION_ID: identity.operation_id,
            HEADER_ATTEMPT_NO: "0",
            HEADER_ROLE: Role.CONTROL.value,
        }
        ctx = RequestContext(operation_id=identity.operation_id, attempt_no=0)
        async with self._session.get(
            self._base_url.with_path(HOLD_PATH),
            headers=headers,
            timeout=ClientTimeout(total=None),
            trace_request_ctx=ctx,
        ) as response:
            # Headers are in: the connection is busy until the body completes.
            self._emit(identity, "control_headers_received", status=response.status)
            ready.set()
            started = await self._recorder.wait_for(
                "operation_started", identity.operation_id
            )
            await asyncio.sleep(max(0.0, started.event.at_s + hold_s - loop.time()))
            self._emit(identity, "control_release_requested")
            self._server.state.registry.release(identity.operation_id)
            await response.read()
        self._emit(identity, "control_finished")

    def _emit(
        self, identity: OperationIdentity, name: str, **attributes: object
    ) -> None:
        self._recorder.record(
            Event(
                source="client",
                name=name,
                at_s=asyncio.get_running_loop().time(),
                operation_id=identity.operation_id,
                attributes={"role": "control", **attributes},
            )
        )

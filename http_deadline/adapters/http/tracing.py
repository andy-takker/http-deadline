import asyncio
from types import SimpleNamespace

from aiohttp import (
    TraceConfig,
    TraceConnectionCreateEndParams,
    TraceConnectionCreateStartParams,
    TraceConnectionQueuedEndParams,
    TraceConnectionQueuedStartParams,
    TraceConnectionReuseconnParams,
    TraceRequestHeadersSentParams,
)
from aiohttp.client import ClientSession

from http_deadline.domains.entities import Event
from http_deadline.domains.interfaces import IEventRecorder


class RequestContext(SimpleNamespace):
    """Passed as ``trace_request_ctx``; identifies the attempt in events."""

    operation_id: str
    attempt_no: int


def build_trace_config(recorder: IEventRecorder) -> TraceConfig:
    """Map aiohttp connection signals onto client events.

    ``on_request_end`` is deliberately not used: it fires before the body is
    read, so it cannot stand for the end of the operation.
    """
    trace = TraceConfig()

    def emit(ctx: SimpleNamespace, name: str, **attributes: object) -> None:
        request_ctx = ctx.trace_request_ctx
        recorder.record(
            Event(
                source="client",
                name=name,
                at_s=asyncio.get_running_loop().time(),
                operation_id=request_ctx.operation_id,
                attempt_no=request_ctx.attempt_no,
                attributes=attributes,
            )
        )

    async def queued_start(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceConnectionQueuedStartParams,
    ) -> None:
        emit(ctx, "pool_wait_started")

    async def queued_end(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceConnectionQueuedEndParams,
    ) -> None:
        emit(ctx, "pool_wait_finished")

    async def create_start(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceConnectionCreateStartParams,
    ) -> None:
        emit(ctx, "connection_create_started")

    async def create_end(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceConnectionCreateEndParams,
    ) -> None:
        emit(ctx, "connection_created")

    async def reuseconn(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceConnectionReuseconnParams,
    ) -> None:
        emit(ctx, "connection_reused")

    async def headers_sent(
        session: ClientSession,
        ctx: SimpleNamespace,
        params: TraceRequestHeadersSentParams,
    ) -> None:
        emit(ctx, "request_headers_sent")

    trace.on_connection_queued_start.append(queued_start)
    trace.on_connection_queued_end.append(queued_end)
    trace.on_connection_create_start.append(create_start)
    trace.on_connection_create_end.append(create_end)
    trace.on_connection_reuseconn.append(reuseconn)
    trace.on_request_headers_sent.append(headers_sent)
    return trace

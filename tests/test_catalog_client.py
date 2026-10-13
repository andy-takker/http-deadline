"""Exercise the runnable catalog client against real local HTTP and cancellation."""

import asyncio
from collections.abc import Iterator

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from prometheus_client import REGISTRY

from examples import catalog_client as EXAMPLES


@pytest.fixture(autouse=True)
def clean_metrics() -> Iterator[None]:
    EXAMPLES.OPERATION_SECONDS.clear()
    yield
    EXAMPLES.OPERATION_SECONDS.clear()


def sample(suffix: str, outcome: str) -> float:
    value: float | None = REGISTRY.get_sample_value(
        f"upstream_operation_duration_seconds_{suffix}",
        {"dependency": "catalog", "outcome": outcome},
    )
    return value or 0.0


@pytest.mark.asyncio
@pytest.mark.parametrize("first_timeout", [False, True])
async def test_retry_is_one_successful_operation(first_timeout: bool) -> None:
    calls: int = 0

    async def fetch() -> tuple[int, bytes]:
        nonlocal calls
        calls += 1
        if calls == 1:
            if first_timeout:
                raise TimeoutError("attempt timer")
            return 503, b"unavailable"
        return 200, b"ok"

    result: bytes = await EXAMPLES.measured_call(asyncio.Semaphore(1), 1.0, fetch)
    assert result == b"ok" and calls == 2
    assert sample("count", "success") == 1
    assert sample("sum", "success") >= 0.1
    assert sample("count", "error") == 0


@pytest.mark.asyncio
async def test_exhausted_retries_are_one_error() -> None:
    calls: int = 0

    async def fetch() -> tuple[int, bytes]:
        nonlocal calls
        calls += 1
        return 503, b"unavailable"

    with pytest.raises(EXAMPLES.RetriesExhausted):
        await EXAMPLES.measured_call(asyncio.Semaphore(1), 1.0, fetch)
    assert calls == 3
    assert sample("count", "error") == 1
    assert sample("count", "deadline") == 0


@pytest.mark.asyncio
async def test_deadline_in_queue_is_counted_without_an_attempt() -> None:
    semaphore: asyncio.Semaphore = asyncio.Semaphore(1)
    await semaphore.acquire()
    calls: int = 0

    async def fetch() -> tuple[int, bytes]:
        nonlocal calls
        calls += 1
        return 200, b"ok"

    try:
        with pytest.raises(TimeoutError):
            await EXAMPLES.measured_call(semaphore, 0.02, fetch)
        assert calls == 0
        assert sample("count", "deadline") == 1
        assert sample("sum", "deadline") >= 0.02
    finally:
        semaphore.release()
    assert await EXAMPLES.measured_call(semaphore, 1.0, fetch) == b"ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("external", [False, True])
async def test_cancellation_during_backoff_does_not_retry(external: bool) -> None:
    started: asyncio.Event = asyncio.Event()
    semaphore: asyncio.Semaphore = asyncio.Semaphore(1)
    calls: int = 0

    async def fetch() -> tuple[int, bytes]:
        nonlocal calls
        calls += 1
        started.set()
        return 503, b"unavailable"

    task: asyncio.Task[bytes] = asyncio.create_task(
        EXAMPLES.measured_call(semaphore, 1.0 if external else 0.02, fetch)
    )
    await started.wait()  # fetch has returned; retry_cycle is awaiting its first pause
    if external:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(TimeoutError):
            await task
    assert calls == 1 and not semaphore.locked()
    assert sample("count", "cancelled" if external else "deadline") == 1
    assert sample("count", "error") == 0


@pytest.mark.asyncio
async def test_connection_timeout_is_not_retried_or_called_deadline() -> None:
    calls: int = 0

    async def fetch() -> tuple[int, bytes]:
        nonlocal calls
        calls += 1
        raise aiohttp.ConnectionTimeoutError("pool queue")

    with pytest.raises(aiohttp.ConnectionTimeoutError):
        await EXAMPLES.measured_call(asyncio.Semaphore(1), 1.0, fetch)
    assert calls == 1
    assert sample("count", "error") == 1
    assert sample("count", "deadline") == 0


@pytest.mark.asyncio
async def test_real_http_body_is_included_in_latency() -> None:
    async def handler(request: web.Request) -> web.StreamResponse:
        response: web.StreamResponse = web.StreamResponse()
        await response.prepare(request)
        await asyncio.sleep(0.03)
        await response.write(b"full body")
        await response.write_eof()
        return response

    app: web.Application = web.Application()
    app.router.add_get("/", handler)
    server: TestServer
    session: aiohttp.ClientSession
    async with TestServer(app) as server, aiohttp.ClientSession() as session:

        async def fetch() -> tuple[int, bytes]:
            return await EXAMPLES.fetch_once(
                session, str(server.make_url("/")), aiohttp.ClientTimeout(total=1.0)
            )

        result: bytes = await EXAMPLES.measured_call(asyncio.Semaphore(1), 1.0, fetch)
    assert result == b"full body"
    assert sample("count", "success") == 1
    assert sample("sum", "success") >= 0.03


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 404, 503])
async def test_catalog_assembly_preserves_result_and_failure_cause(status: int) -> None:
    calls: int = 0

    async def handler(request: web.Request) -> web.Response:
        nonlocal calls
        calls += 1
        return web.Response(status=status, body=b"catalog data")

    app: web.Application = web.Application()
    app.router.add_get("/", handler)
    async with TestServer(app) as server, aiohttp.ClientSession() as session:
        url: str = str(server.make_url("/"))
        if status == 200:
            assert (
                await EXAMPLES.get_catalog(session, asyncio.Semaphore(1), url, 1.0)
                == b"catalog data"
            )
            assert sample("count", "success") == 1
        else:
            with pytest.raises(EXAMPLES.CatalogUnavailable) as caught:
                await EXAMPLES.get_catalog(session, asyncio.Semaphore(1), url, 1.0)
            expected: type[Exception] = (
                EXAMPLES.UnexpectedStatus
                if status == 404
                else EXAMPLES.RetriesExhausted
            )
            assert isinstance(caught.value.__cause__, expected)
            assert sample("count", "error") == 1
    assert calls == (3 if status == 503 else 1)


@pytest.mark.asyncio
async def test_catalog_queue_deadline_and_external_cancellation() -> None:
    semaphore: asyncio.Semaphore = asyncio.Semaphore(0)
    async with aiohttp.ClientSession() as session:
        with pytest.raises(EXAMPLES.CatalogUnavailable) as caught:
            await EXAMPLES.get_catalog(
                session, semaphore, "http://unused.invalid", 0.02
            )
        assert isinstance(caught.value.__cause__, TimeoutError)
        assert sample("count", "deadline") == 1

        task: asyncio.Task[bytes] = asyncio.create_task(
            EXAMPLES.get_catalog(session, semaphore, "http://unused.invalid", 1.0)
        )
        await asyncio.sleep(0)  # give the task a turn to enter the semaphore queue
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert sample("count", "cancelled") == 1

"""Runnable article example: one budget for queueing, retries and response body.

Run: uv run --group examples python examples/catalog_client.py URL
Educational client: returns bytes, retries GET only, treats non-2xx/503 as errors.
"""

import argparse
import asyncio
from collections.abc import Awaitable, Callable
from enum import StrEnum

import aiohttp
from prometheus_client import Histogram


async def fetch_once(
    session: aiohttp.ClientSession,
    url: str,
    timeout: aiohttp.ClientTimeout,
) -> tuple[int, bytes]:
    response: aiohttp.ClientResponse
    async with session.get(url, timeout=timeout, allow_redirects=False) as response:
        status = response.status
        body = await response.read()
    return status, body


class OperationDeadlineExceeded(TimeoutError):
    pass


class RetriesExhausted(RuntimeError):
    pass


class UnexpectedStatus(RuntimeError):
    pass


async def retry_cycle(
    fetch: Callable[[], Awaitable[tuple[int, bytes]]],
    deadline: float,
) -> bytes:
    loop: asyncio.AbstractEventLoop = asyncio.get_running_loop()

    for pause_s in (0.0, 0.1, 0.2):  # первая попытка сразу, затем две с паузами
        if pause_s:
            await asyncio.sleep(pause_s)
        if loop.time() >= deadline:
            raise OperationDeadlineExceeded("Бюджет операции исчерпан")

        try:
            status, body = await fetch()
        except aiohttp.ConnectionTimeoutError:
            raise  # на стенде ошибка соединения не входит в причины повтора
        except TimeoutError:
            continue  # таймаут одной попытки

        if 200 <= status < 300:
            if loop.time() >= deadline:
                raise OperationDeadlineExceeded("Ответ пришёл после deadline")
            return body
        if status != 503:
            raise UnexpectedStatus(f"Неповторяемый HTTP-статус: {status}")

    raise RetriesExhausted("Три попытки не дали успешного ответа")


class OperationOutcome(StrEnum):
    SUCCESS = "success"
    DEADLINE = "deadline"
    CANCELLED = "cancelled"
    ERROR = "error"


OPERATION_SECONDS: Histogram = Histogram(
    "upstream_operation_duration_seconds",
    "Полное ожидание операции, включая очередь, повторы и очистку",
    labelnames=("dependency", "outcome"),
    buckets=(0.05, 0.1, 0.25, 0.5, 0.75, 1.0, 1.1, 1.5, 2.0, 5.0),
)

for known_outcome in OperationOutcome:
    OPERATION_SECONDS.labels(dependency="catalog", outcome=known_outcome)


async def measured_call(
    semaphore: asyncio.Semaphore,
    budget_s: float,
    fetch: Callable[[], Awaitable[tuple[int, bytes]]],
) -> bytes:
    loop = asyncio.get_running_loop()
    started = loop.time()  # до первой очереди
    deadline = started + budget_s
    scope = asyncio.timeout_at(deadline)
    outcome: OperationOutcome = OperationOutcome.ERROR
    try:
        async with scope:
            if loop.time() >= deadline:
                raise OperationDeadlineExceeded("Бюджет уже исчерпан")
            async with semaphore:
                result: bytes = await retry_cycle(fetch, deadline)
        outcome = OperationOutcome.SUCCESS
        return result
    except OperationDeadlineExceeded:
        outcome = OperationOutcome.DEADLINE
        raise
    except TimeoutError:
        if scope.expired():
            outcome = OperationOutcome.DEADLINE
        raise
    except asyncio.CancelledError:
        outcome = OperationOutcome.CANCELLED
        raise
    finally:
        elapsed = loop.time() - started
        OPERATION_SECONDS.labels(
            dependency="catalog",
            outcome=outcome,
        ).observe(elapsed)


class CatalogUnavailable(RuntimeError):
    pass


async def get_catalog(
    session: aiohttp.ClientSession,
    semaphore: asyncio.Semaphore,
    url: str,
    budget_s: float,
) -> bytes:
    timeout: aiohttp.ClientTimeout = aiohttp.ClientTimeout(
        total=0.4,
        connect=0.3,
        sock_connect=0.3,
        sock_read=None,
    )

    async def fetch() -> tuple[int, bytes]:
        return await fetch_once(session, url, timeout)

    try:
        return await measured_call(semaphore, budget_s, fetch)
    except (
        TimeoutError,
        RetriesExhausted,
        UnexpectedStatus,
        aiohttp.ClientError,
    ) as exc:
        raise CatalogUnavailable("Не удалось получить данные каталога") from exc


async def main(url: str) -> None:
    semaphore: asyncio.Semaphore = asyncio.Semaphore(20)
    session: aiohttp.ClientSession
    async with aiohttp.ClientSession() as session:
        try:
            body: bytes = await get_catalog(session, semaphore, url, budget_s=1.0)
        except CatalogUnavailable as exc:
            print(f"Страница товара недоступна: {exc}")
        else:
            print(f"Данные каталога получены: {len(body)} байт")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="URL тестового HTTP-сервера (GET)")
    args = parser.parse_args()
    asyncio.run(main(args.url))

"""The runnable test shown in the article: a deadline must cover admission."""

import asyncio

import pytest

from examples.article_deadline import policy_c, policy_d


class TestSuiteArticleExample:
    async def test_deadline_covers_admission(self) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()  # the queue exists before the call
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, semaphore.release)  # freed later than the budget
        calls = 0

        async def fetch() -> str:
            nonlocal calls
            calls += 1
            return "ok"

        with pytest.raises(TimeoutError):
            await policy_d(semaphore, 0.2, fetch)
        assert calls == 0  # no HTTP call was started

        await asyncio.sleep(0.15)  # let the scheduled release run
        assert not semaphore.locked()

    async def test_budget_after_admission_misses_the_queue(self) -> None:
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, semaphore.release)
        started = loop.time()

        async def fetch() -> str:
            return "ok"

        assert await policy_c(semaphore, 0.2, fetch) == "ok"
        assert loop.time() - started > 0.25  # waited past the budget

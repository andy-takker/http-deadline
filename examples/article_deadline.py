"""The two boundary placements shown in the article, runnable on their own.

This is a placement illustration, not the lab's ExecuteOperation: no error
classification, no pre-expired deadline check, no recorder, no cleanup audit.

    uv run python examples/article_deadline.py
"""

import asyncio
from collections.abc import Awaitable, Callable

RetryCycle = Callable[[], Awaitable[str]]


async def policy_c(
    semaphore: asyncio.Semaphore, budget_s: float, retry_cycle: RetryCycle
) -> str:
    # C: semaphore wait is outside the enforced budget.
    loop = asyncio.get_running_loop()
    async with semaphore:
        deadline = loop.time() + budget_s
        async with asyncio.timeout_at(deadline):
            return await retry_cycle()


async def policy_d(
    semaphore: asyncio.Semaphore, budget_s: float, retry_cycle: RetryCycle
) -> str:
    # D: the same budget starts before semaphore acquisition.
    loop = asyncio.get_running_loop()
    deadline = loop.time() + budget_s
    async with asyncio.timeout_at(deadline):
        async with semaphore:
            return await retry_cycle()


async def demo() -> None:
    """A held permit for 0.3 s and a 0.2 s budget: C waits it out, D gives up."""
    loop = asyncio.get_running_loop()

    async def retry_cycle() -> str:
        await asyncio.sleep(0.01)
        return "ok"

    for name, policy in (("C", policy_c), ("D", policy_d)):
        semaphore = asyncio.Semaphore(1)
        await semaphore.acquire()
        loop.call_later(0.3, semaphore.release)
        started = loop.time()
        try:
            outcome = await policy(semaphore, 0.2, retry_cycle)
        except TimeoutError:
            outcome = "deadline_exceeded"
        print(f"{name}: {outcome} after {(loop.time() - started) * 1000:.0f} ms")
        if name == "C":
            assert outcome == "ok"
        else:
            assert outcome == "deadline_exceeded"
            await asyncio.sleep(0.15)  # let the scheduled release run
        assert not semaphore.locked()


if __name__ == "__main__":
    asyncio.run(demo())

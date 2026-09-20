import asyncio
from collections.abc import Sequence

from http_deadline.domains.entities import Event, RecordedEvent
from http_deadline.domains.exceptions import HarnessError


class InMemoryRecorder:
    """Synchronous append-only event buffer with waiters for scenario gates.

    Overflow is a harness failure: events are never dropped silently.
    """

    def __init__(self, origin_s: float, max_events: int) -> None:
        self._origin_s = origin_s
        self._max_events = max_events
        self._events: list[RecordedEvent] = []
        self._waiters: dict[tuple[str, str], list[asyncio.Future[RecordedEvent]]] = {}

    @property
    def origin_s(self) -> float:
        return self._origin_s

    def record(self, event: Event) -> RecordedEvent:
        if len(self._events) >= self._max_events:
            raise HarnessError(f"event buffer overflow at {self._max_events} events")
        recorded = RecordedEvent(seq=len(self._events), event=event)
        self._events.append(recorded)
        if event.operation_id is not None:
            for future in self._waiters.pop((event.name, event.operation_id), ()):
                if not future.done():
                    future.set_result(recorded)
        return recorded

    async def wait_for(self, name: str, operation_id: str) -> RecordedEvent:
        for recorded in self._events:
            if (
                recorded.event.name == name
                and recorded.event.operation_id == operation_id
            ):
                return recorded
        future: asyncio.Future[RecordedEvent] = (
            asyncio.get_running_loop().create_future()
        )
        self._waiters.setdefault((name, operation_id), []).append(future)
        return await future

    def events(self) -> Sequence[RecordedEvent]:
        return tuple(self._events)

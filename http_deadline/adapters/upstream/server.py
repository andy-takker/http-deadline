import asyncio
import socket
from dataclasses import dataclass, field

from aiohttp import web
from yarl import URL

from http_deadline.adapters.upstream.handlers import ScriptRegistry, build_app
from http_deadline.domains.interfaces import IEventRecorder


@dataclass(slots=True)
class ServerState:
    registry: ScriptRegistry
    recorder: IEventRecorder
    live_handlers: dict[str, set[asyncio.Task[None]]] = field(default_factory=dict)

    def track(self, operation_id: str, task: asyncio.Task[None]) -> None:
        self.live_handlers.setdefault(operation_id, set()).add(task)

    def untrack(self, operation_id: str, task: asyncio.Task[None]) -> None:
        tasks = self.live_handlers.get(operation_id)
        if tasks is not None:
            tasks.discard(task)
            if not tasks:
                del self.live_handlers[operation_id]


class ScenarioServer:
    """Real aiohttp server on 127.0.0.1 with a kernel-assigned port.

    ``handler_cancellation`` is set explicitly on the runner; TestServer would
    force it to True, which is why AppRunner + SockSite are used here.
    """

    def __init__(self, recorder: IEventRecorder, handler_cancellation: bool) -> None:
        self.state = ServerState(registry=ScriptRegistry(), recorder=recorder)
        self._handler_cancellation = handler_cancellation
        self._runner: web.AppRunner | None = None
        self._sock: socket.socket | None = None
        self.url: URL | None = None

    async def start(self) -> URL:
        app = build_app(self.state)
        self._runner = web.AppRunner(
            app, handler_cancellation=self._handler_cancellation, shutdown_timeout=1.0
        )
        await self._runner.setup()
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        site = web.SockSite(self._runner, self._sock)
        await site.start()
        host, port = self._sock.getsockname()[:2]
        self.url = URL.build(scheme="http", host=host, port=port)
        return self.url

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    async def wait_handlers(self, operation_id: str, grace_s: float) -> bool:
        """True if every handler of the operation finished within grace."""
        tasks = set(self.state.live_handlers.get(operation_id, ()))
        if not tasks:
            return True
        _, pending = await asyncio.wait(tasks, timeout=grace_s)
        return not pending

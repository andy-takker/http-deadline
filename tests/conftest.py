import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import ClientSession, TCPConnector

from http_deadline.adapters.http.client import AiohttpUpstreamClient
from http_deadline.adapters.http.tracing import build_trace_config
from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.adapters.upstream.control import ScenarioControl
from http_deadline.adapters.upstream.server import ScenarioServer
from http_deadline.application.config import ExperimentConfig
from http_deadline.domains.entities import (
    AttemptTimeouts,
    OperationIdentity,
    PolicyId,
    RetryPolicy,
    Role,
)
from http_deadline.domains.entities import FailureKind as FK

BASE_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "name": "test",
    "policies": [p.value for p in PolicyId],
    "operation": {
        "budget_ms": 1000,
        "max_attempts": 3,
        "backoff_ms": [100, 200],
        "jitter": False,
        "retryable_statuses": [503],
        "retryable_failures": ["attempt_timeout"],
        "max_body_bytes": 1048576,
    },
    "http": {
        "adapter": "aiohttp",
        "timeouts": {
            "total_ms": 400,
            "connect_ms": 300,
            "sock_connect_ms": 300,
            "sock_read_ms": None,
        },
        "connector": {"limit": 8, "limit_per_host": 8},
        "allow_redirects": False,
        "trust_env": False,
    },
    "admission": {"kind": "semaphore", "limit": 8, "scope": "operation"},
    "scenario": {"type": "healthy", "status": 200, "response_delay_ms": 20},
    "run": {
        "operations_per_policy": 1,
        "independent_repetitions": 1,
        "concurrency": 1,
        "warmup_operations": 0,
        "warmup_mode": "healthy",
        "policy_order": "balanced_rotation",
        "seed": 1,
        "operation_watchdog_ms": 10000,
        "scenario_cleanup_grace_ms": 3000,
    },
    "output": {
        "schema_version": 1,
        "include_events": True,
        "max_buffered_events": 100000,
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def make_config(**overrides: Any) -> ExperimentConfig:
    merged = deep_merge(BASE_CONFIG, overrides)
    if "scenario" in overrides:
        merged["scenario"] = overrides["scenario"]  # a scenario is replaced, not merged
    return ExperimentConfig.model_validate(merged)


def make_identity(
    operation_id: str, policy: PolicyId = PolicyId.OPERATION_DEADLINE
) -> OperationIdentity:
    return OperationIdentity(
        run_id="run",
        repetition_id=0,
        scenario_id="test",
        policy=policy,
        operation_id=operation_id,
        role=Role.MEASURED,
    )


DEFAULT_TIMEOUTS = AttemptTimeouts(
    total_s=0.4, connect_s=0.3, sock_connect_s=0.3, sock_read_s=None
)
DEFAULT_RETRY = RetryPolicy(
    max_attempts=3,
    backoff_s=(0.1, 0.2),
    retryable_statuses=frozenset({503}),
    retryable_failures=frozenset({FK.ATTEMPT_TIMEOUT}),
)


@pytest.fixture
async def recorder() -> InMemoryRecorder:
    origin = asyncio.get_running_loop().time()
    return InMemoryRecorder(origin_s=origin, max_events=100000)


class Upstream:
    """Real loopback server + one session + adapter, for integration tests."""

    def __init__(
        self, server: ScenarioServer, session: ClientSession, recorder: InMemoryRecorder
    ) -> None:
        assert server.url is not None
        self.server = server
        self.session = session
        self.recorder = recorder
        self.client = AiohttpUpstreamClient(session, server.url, recorder)
        self.control = ScenarioControl(server, session, server.url, recorder)
        self.registry = server.state.registry

    def event_names(self, operation_id: str) -> list[str]:
        return [
            r.event.name
            for r in self.recorder.events()
            if r.event.operation_id == operation_id
        ]


@pytest.fixture
async def upstream(recorder: InMemoryRecorder) -> AsyncIterator[Upstream]:
    async with upstream_stack(recorder, connector_limit=8) as stack:
        yield stack


class upstream_stack:
    def __init__(self, recorder: InMemoryRecorder, connector_limit: int) -> None:
        self._recorder = recorder
        self._limit = connector_limit

    async def __aenter__(self) -> Upstream:
        self._server = ScenarioServer(self._recorder, handler_cancellation=False)
        await self._server.start()
        self._session = ClientSession(
            connector=TCPConnector(limit=self._limit, limit_per_host=self._limit),
            trace_configs=[build_trace_config(self._recorder)],
            trust_env=False,
        )
        return Upstream(self._server, self._session, self._recorder)

    async def __aexit__(self, *exc: object) -> None:
        await self._session.close()
        await self._server.stop()

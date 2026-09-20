"""Composition root: one fresh server + session + semaphore per repetition."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from aiohttp import ClientSession, TCPConnector

from http_deadline.adapters.http.client import AiohttpUpstreamClient
from http_deadline.adapters.http.tracing import build_trace_config
from http_deadline.adapters.results.recorder import InMemoryRecorder
from http_deadline.adapters.upstream.control import ScenarioControl
from http_deadline.adapters.upstream.server import ScenarioServer
from http_deadline.application.config import ExperimentConfig
from http_deadline.domains.use_cases.execute_operation import ExecuteOperation
from http_deadline.domains.use_cases.run_experiment import RunExperiment


@dataclass(frozen=True, slots=True)
class Stack:
    runner: RunExperiment
    server: ScenarioServer
    session: ClientSession


@asynccontextmanager
async def open_stack(
    config: ExperimentConfig, recorder: InMemoryRecorder, run_id: str
) -> AsyncIterator[Stack]:
    server = ScenarioServer(
        recorder, handler_cancellation=config.scenario.handler_cancellation
    )
    url = await server.start()
    connector = TCPConnector(
        limit=config.http.connector.limit,
        limit_per_host=config.http.connector.limit_per_host,
    )
    session = ClientSession(
        connector=connector,
        trace_configs=[build_trace_config(recorder)],
        trust_env=config.http.trust_env,
    )
    try:
        semaphore = asyncio.Semaphore(config.admission.limit)
        client = AiohttpUpstreamClient(session, url, recorder)
        control = ScenarioControl(server, session, url, recorder)
        execute = ExecuteOperation(client, recorder, semaphore)
        runner = RunExperiment(execute, recorder, control, semaphore, run_id)
        yield Stack(runner=runner, server=server, session=session)
    finally:
        await session.close()
        await server.stop()

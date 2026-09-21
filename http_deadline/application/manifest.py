"""Run manifest: code, dependencies, environment, resolved configuration."""

import asyncio
import hashlib
import os
import platform
import subprocess
import sys
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

from http_deadline.application.config import ExperimentConfig, Profile

TRACKED = ("aiohttp", "pydantic", "pyyaml", "uv")


def _git(*args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], capture_output=True, text=True, check=True, timeout=5
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else "unknown"


def _version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "unknown"


def _ram_bytes() -> int | str:
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    except (ValueError, OSError, AttributeError):
        return "unknown"


def build_manifest(
    config: ExperimentConfig,
    *,
    run_id: str,
    profile: Profile,
    config_path: Path,
    root: Path,
) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    resolved = config.model_dump(mode="json")
    return {
        "schema_version": 1,
        "run_id": run_id,
        "created_utc": datetime.now(UTC).isoformat(),
        "profile": profile,
        "code": {
            "git_commit": _git("rev-parse", "HEAD"),
            # The run's own output under results/ is not a code change.
            "git_dirty": _git("status", "--porcelain", "--", ".", ":!results") != "",
            "config_path": str(config_path.relative_to(root))
            if config_path.is_relative_to(root)
            else str(config_path),
            "config_sha256": _sha256(config_path),
            "lock_sha256": _sha256(root / "uv.lock"),
        },
        "dependencies": {
            "python_implementation": platform.python_implementation(),
            "python_version": platform.python_version(),
            **{name: _version(name) for name in TRACKED},
        },
        "environment": {
            "os": platform.system(),
            "platform": platform.platform(),
            "machine": platform.machine(),
            "cpu_count": os.cpu_count(),
            "ram_bytes": _ram_bytes(),
            "power_mode": "unknown",
            "container": "unknown",
        },
        "async_runtime": {
            "event_loop": type(loop).__qualname__,
            "debug": loop.get_debug(),
            "task_factory": "default" if loop.get_task_factory() is None else "custom",
            "handler_cancellation": config.scenario.handler_cancellation,
        },
        "measurement": {
            "t0": "entry into ExecuteOperation, before the local semaphore",
            "clock": "loop.time() (monotonic); offsets relative to run origin",
            "units": "milliseconds in *_ms fields",
            "quantile_method": "nearest_rank",
            "python_executable": sys.executable,
        },
        "resolved_config": resolved,
        "resolved_config_sha256": hashlib.sha256(
            repr(sorted(resolved.items())).encode()
        ).hexdigest(),
    }

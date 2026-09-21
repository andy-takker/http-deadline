import asyncio
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from http_deadline.adapters.results.rows import operation_rows
from http_deadline.adapters.results.writer import FileResultWriter
from http_deadline.application.config import (
    ExperimentConfig,
    Profile,
    load_config,
    load_suite,
)
from http_deadline.application.experiment import RunInterrupted, run_scenario
from http_deadline.application.manifest import build_manifest
from http_deadline.domains.metrics import summarize
from http_deadline.presentors.cli.commands import (
    EXIT_CONFIG,
    EXIT_INTERRUPTED,
    EXIT_OK,
    print_demo,
    print_run_report,
)
from http_deadline.presentors.cli.parser import build_parser

ROOT = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "demo":
            config_path = args.experiments / f"{args.scenario}.yaml"
            return asyncio.run(_demo(config_path))
        paths = [args.config] if args.config else load_suite(args.suite)
        return asyncio.run(_run(paths, args.profile, args.output, args.overwrite))
    except (ValidationError, ValueError, FileNotFoundError) as exc:
        sys.stderr.write(f"configuration error: {exc}\n")
        return EXIT_CONFIG
    except FileExistsError as exc:
        sys.stderr.write(f"{exc}\n")
        return EXIT_CONFIG
    except KeyboardInterrupt:
        sys.stderr.write("interrupted\n")
        return EXIT_INTERRUPTED


async def _demo(config_path: Path) -> int:
    config = load_config(config_path, "demo")
    result = await run_scenario(config, config.to_spec(), run_id=_run_id("demo"))
    return print_demo(result)


async def _run(
    paths: list[Path], profile: Profile, output: Path, overwrite: bool
) -> int:
    run_id = output.name
    exit_code = EXIT_OK
    for path in paths:
        config = load_config(path, profile)
        code = await _run_one(config, path, profile, output, run_id, overwrite)
        exit_code = max(exit_code, code)
        if code == EXIT_INTERRUPTED:
            break  # never start the next scenario after Ctrl+C
    return exit_code


async def _run_one(
    config: ExperimentConfig,
    path: Path,
    profile: Profile,
    output: Path,
    run_id: str,
    overwrite: bool,
) -> int:
    spec = config.to_spec()
    destination = output / config.name
    if destination.exists() and any(destination.iterdir()) and not overwrite:
        raise FileExistsError(f"{destination} already holds a run; pass --overwrite")
    manifest = build_manifest(
        config, run_id=run_id, profile=profile, config_path=path, root=ROOT
    )
    try:
        result = await run_scenario(config, spec, run_id)
    except RunInterrupted as exc:
        # Keep what finished, marked interrupted; no rows are invented.
        FileResultWriter(spec, overwrite=overwrite).write(
            exc.result, manifest, destination
        )
        sys.stderr.write(f"interrupted; partial results in {destination}\n")
        return EXIT_INTERRUPTED
    validation = FileResultWriter(spec, overwrite=overwrite).write(
        result, manifest, destination
    )
    summary = summarize(operation_rows(result, spec))
    return print_run_report(result, validation, summary, str(destination))


def _run_id(prefix: str) -> str:
    return f"{prefix}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}"


if __name__ == "__main__":
    sys.exit(main())

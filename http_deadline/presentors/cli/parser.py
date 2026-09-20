import argparse
from pathlib import Path

PROFILES = ("demo", "smoke", "full")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="http_deadline",
        description="Reproducible experiments with HTTP operation deadlines.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    demo = commands.add_parser(
        "demo", help="run one operation per policy and print timelines"
    )
    demo.add_argument("scenario", help="scenario name, e.g. slow_headers")
    demo.add_argument("--experiments", type=Path, default=Path("experiments"))

    run = commands.add_parser(
        "run", help="run a scenario or a suite and store raw results"
    )
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="one scenario YAML")
    source.add_argument("--suite", type=Path, help="suite YAML listing scenarios")
    run.add_argument("--profile", choices=PROFILES, default="full")
    run.add_argument("--output", type=Path, required=True, help="results/<run-id>")
    run.add_argument(
        "--overwrite",
        action="store_true",
        help="allow writing into a non-empty run dir",
    )
    return parser

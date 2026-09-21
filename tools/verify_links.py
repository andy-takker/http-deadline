"""Docs gate: no TODO_RESULT placeholders, no local paths, local links resolve.

uv run python -m tools.verify_links README.md
"""

import re
import sys
from pathlib import Path

FORBIDDEN = ("TODO_RESULT", "/mnt/data", "/Users/", "file://")
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def check(document: Path) -> list[str]:
    text = document.read_text()
    problems = [
        f"forbidden marker {marker!r}" for marker in FORBIDDEN if marker in text
    ]
    for match in LINK.finditer(text):
        target = match.group(1)
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        if not (document.parent / target.split("#")[0]).exists():
            problems.append(f"missing local file {target}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write(__doc__ or "")
        return 2
    problems = check(Path(argv[1]))
    for problem in problems:
        print(f"- {problem}")
    print("links: ok" if not problems else f"links: {len(problems)} problem(s)")
    return 3 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

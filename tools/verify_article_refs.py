"""Article gate: no TODO_RESULT placeholders, no local paths, local links resolve.

uv run python -m tools.verify_article_refs articles/01-operation-deadline.md
"""

import re
import sys
from pathlib import Path

FORBIDDEN = ("TODO_RESULT", "/mnt/data", "/Users/", "file://")
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)\)")


def check(article: Path) -> list[str]:
    text = article.read_text()
    problems = [
        f"forbidden marker {marker!r}" for marker in FORBIDDEN if marker in text
    ]
    for match in LINK.finditer(text):
        target = match.group(1)
        if target.startswith(("http://", "https://", "#", "mailto:")):
            continue
        if not (article.parent / target.split("#")[0]).exists():
            problems.append(f"missing local file {target}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        sys.stderr.write(__doc__ or "")
        return 2
    problems = check(Path(argv[1]))
    for problem in problems:
        print(f"- {problem}")
    print("article: ok" if not problems else f"article: {len(problems)} problem(s)")
    return 3 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

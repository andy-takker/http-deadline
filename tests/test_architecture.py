"""AR01: the import contracts really break on a forbidden import."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINT_IMPORTS = Path(sys.executable).parent / "lint-imports"


def _run(cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(cwd)}
    return subprocess.run(
        [str(LINT_IMPORTS), "--config", str(cwd / "pyproject.toml")],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


class TestSuiteImportContracts:
    def test_contracts_hold_on_the_real_tree(self) -> None:
        completed = _run(ROOT)
        assert completed.returncode == 0, completed.stdout + completed.stderr

    def test_forbidden_import_breaks_the_contract(self, tmp_path: Path) -> None:
        shutil.copytree(ROOT / "http_deadline", tmp_path / "http_deadline")
        shutil.copytree(
            ROOT / "tests",
            tmp_path / "tests",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copytree(
            ROOT / "tools",
            tmp_path / "tools",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        shutil.copy(ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
        policies = tmp_path / "http_deadline" / "domains" / "policies.py"
        policies.write_text(
            "from http_deadline.adapters.http.client import HOLD_PATH  # forbidden\n"
            + policies.read_text()
        )
        completed = _run(tmp_path)
        assert completed.returncode != 0
        assert "BROKEN" in completed.stdout

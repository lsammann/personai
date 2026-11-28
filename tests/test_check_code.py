"""The Stop hook in .claude/hooks/check_code.py (WORKFLOW_PLAN §4, build step 2)."""

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "check_code_under_test", REPO / ".claude" / "hooks" / "check_code.py"
)
check_code = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_code)


@pytest.mark.parametrize(
    "porcelain, changed",
    [
        (" M app/agent.py\0", True),
        ("?? .claude/hooks/check_code.py\0", True),
        ("R  app/new.py\0docs/old.md\0", True),
        (" M docs/PLAN.md\0?? notes.txt\0", False),
        ("", False),
    ],
)
def test_changed_python(porcelain, changed):
    """A missed .py change ends a turn on red tests; a false one costs a run."""
    assert check_code.changed_python(porcelain) is changed

"""Stop hook: ruff and pytest whenever a .py file in the working tree has changed."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKS = (["uv", "run", "ruff", "check"], ["uv", "run", "pytest", "-q", "-x"])
TAIL_LINES = 40


def changed_python(porcelain_z: str) -> bool:
    """True if `git status --porcelain -z` output names any .py path."""
    # A rename's other path is its own NUL-separated entry, so it is checked too.
    return any(entry.endswith(".py") for entry in porcelain_z.split("\0"))


def main() -> None:
    """Exit 2 on red so Claude fixes it; exit 1 if it already had that chance."""
    event = json.load(sys.stdin)
    # all: an untracked directory is otherwise one entry, hiding the .py inside.
    status = subprocess.run(
        ["git", "status", "--porcelain", "-z", "--untracked-files=all"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout
    if not changed_python(status):
        return
    for command in CHECKS:
        run = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
        if run.returncode:
            tail = "\n".join((run.stdout + run.stderr).splitlines()[-TAIL_LINES:])
            print(f"{' '.join(command)} failed:\n{tail}", file=sys.stderr)
            sys.exit(1 if event["stop_hook_active"] else 2)


if __name__ == "__main__":
    main()

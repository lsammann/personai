"""The git pre-commit hook in .githooks/ (WORKFLOW_PLAN Q8, G5)."""

import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
HOOK = REPO / ".githooks" / "pre-commit"

# R4: without an explicit loader an extensionless file gets no spec.
_loader = importlib.machinery.SourceFileLoader("pre_commit_under_test", str(HOOK))
_spec = importlib.util.spec_from_file_location("pre_commit_under_test", HOOK, loader=_loader)
pre_commit = importlib.util.module_from_spec(_spec)
_loader.exec_module(pre_commit)

# Built at runtime so this file never holds a token shape itself.
FAKE = {
    "Google client secret": "GOCSPX-" + "a" * 12,
    "Google refresh token": "1//" + "0" * 24,
    "Google access token": "ya29." + "b" * 24,
    "OAuth secret in JSON": '{"refresh_token": "' + "c" * 24 + '"}',
}

AUTH_LINES = [
    "    return Flow.from_client_secrets_file(",
    "    if creds.expired and creds.refresh_token:",
    '    payload = {"credentials": {"token": "x", "refresh_token": "y"}}',
    '        return json.dumps({"token": "new", "refresh_token": "r"})',
    '    assert stored["credentials"]["refresh_token"] == "r"',
    '        refresh_token = "r"',
]


@pytest.mark.parametrize("path", ["data/x", "data", "data/token.json"])
def test_refuses_data_paths(path):
    """A forced `git add -f data/...` is the commit this hook exists for."""
    assert pre_commit.refusals([path], []) != []


def test_allows_other_paths():
    """A refusal here would block every ordinary commit."""
    assert pre_commit.refusals(["app/agent.py", "docs/data.md", "tests/data_x.py"], []) == []


@pytest.mark.parametrize("name", list(FAKE))
def test_refuses_each_secret_shape(name):
    """Each G5 shape must be caught on its own."""
    found = pre_commit.refusals([], [f"x = {FAKE[name]}"])
    assert found == [f"adds a line shaped like a {name}"]


def test_never_prints_the_secret():
    """The refusal message must not leak what it refused."""
    found = pre_commit.refusals([], [FAKE["Google refresh token"]])
    assert FAKE["Google refresh token"] not in " ".join(found)


def test_passes_the_committed_auth_lines():
    """Q8's key-name rule would have refused these real lines (G5)."""
    assert pre_commit.refusals([], AUTH_LINES) == []


def test_hook_is_executable():
    """Git silently skips a hook without the exec bit (R3)."""
    assert os.access(HOOK, os.X_OK)


def _system_python_env():
    # Drop the venv so `env python3` finds the interpreter a terminal commit uses.
    path = [p for p in os.environ["PATH"].split(os.pathsep) if not p.startswith(sys.prefix)]
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env.update(PATH=os.pathsep.join(path), GIT_CONFIG_GLOBAL=os.devnull,
               GIT_CONFIG_NOSYSTEM="1")
    return env


@pytest.fixture
def repo(tmp_path):
    env = _system_python_env()

    def git(*args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
        )

    git("init", "-q")
    git("config", "core.hooksPath", str(HOOK.parent))
    return tmp_path, git


def test_end_to_end_refuses_a_data_commit(repo):
    """Proves git runs the hook through its shebang and it refuses (R3)."""
    path, git = repo
    (path / "data").mkdir()
    (path / "data" / "x").write_text("private\n")
    git("add", "data/x")
    result = git("commit", "-q", "-m", "x")
    assert result.returncode != 0
    assert "pre-commit: stages data/x" in result.stderr
    assert git("rev-parse", "HEAD").returncode != 0


def test_end_to_end_allows_a_clean_commit(repo):
    """Without it, a hook that crashes on every commit would pass the test above."""
    path, git = repo
    (path / "notes.md").write_text("fine\n")
    git("add", "notes.md")
    assert git("commit", "-q", "-m", "x").returncode == 0

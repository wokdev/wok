"""Subprocess checks for the real console-script entry point."""

from __future__ import annotations

import os
import subprocess
import sys


def _run(
    args: list[str], env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "wok", *args],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert "Traceback" not in result.stdout + result.stderr
    return result


def test_no_arguments_exits_with_usage() -> None:
    result = _run([])
    assert result.returncode == 2
    assert "Usage" in result.stdout + result.stderr


def test_unknown_command_exits_with_usage() -> None:
    result = _run(["bogus"])
    assert result.returncode == 2
    assert "No such command" in result.stdout + result.stderr


def test_unknown_option_exits_with_usage() -> None:
    result = _run(["status", "--bogus"])
    assert result.returncode == 2


def test_version_exits_zero() -> None:
    result = _run(["--version"])
    assert result.returncode == 0


def test_guarded_error_exits_one() -> None:
    result = _run(["push", "--all", "sub-a"])
    assert result.returncode == 1
    assert "Error: Cannot specify repositories when using --all" in (
        result.stdout + result.stderr
    )


def test_runtime_bash_completion() -> None:
    env = os.environ.copy()
    env["_WOK_COMPLETE"] = "complete_bash"
    env["COMP_WORDS"] = "wok st"
    env["COMP_CWORD"] = "1"
    status = _run([], env=env)
    assert "status" in status.stdout

    env["COMP_WORDS"] = "wok tag "
    env["COMP_CWORD"] = "2"
    tags = _run([], env=env)
    assert "create" in tags.stdout
    assert "push" in tags.stdout
    assert "list" in tags.stdout

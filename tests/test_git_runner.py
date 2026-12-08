"""Git runner keeps queries quiet and shows actions."""

from __future__ import annotations

import asyncio
import shlex
import sys
import time
from collections.abc import Sequence
from pathlib import Path

import pytest
from tests.conftest import init_repo

from wok.git import git, git_action
from wok.runtime import inherit_tty
from wok.ui import Section, section_var


def test_queries_stay_out_of_the_section(tmp_path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)

    async def scenario() -> None:
        section = Section("repo")
        token = section_var.set(section)
        try:
            await git(["config", "--get", "user.email"], repo)
            assert section.lines == []
            await git_action(["rev-parse", "HEAD"], repo)
            assert section.lines
            assert "test@localhost" not in "\n".join(section.lines)
        finally:
            section_var.reset(token)

    asyncio.run(scenario())


def test_interactive_queries_write_nothing(tmp_path, capsys) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)

    async def scenario() -> None:
        token = inherit_tty.set(True)
        try:
            await git(["config", "--get", "user.email"], repo)
        finally:
            inherit_tty.reset(token)

    asyncio.run(scenario())
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "test@localhost" not in captured.out


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["push", "origin", "main"], ["git", "push", "--progress", "origin", "main"]),
        (["fetch", "origin"], ["git", "fetch", "--progress", "origin"]),
        (["pull", "--ff-only"], ["git", "pull", "--progress", "--ff-only"]),
        (["switch", "main"], ["git", "switch", "--progress", "main"]),
        (
            ["submodule", "update", "--init"],
            ["git", "submodule", "update", "--progress", "--init"],
        ),
        (["commit", "-m", "x"], ["git", "commit", "-m", "x"]),
        (["tag", "v1"], ["git", "tag", "v1"]),
        (
            ["ls-remote", "--heads", "origin"],
            ["git", "ls-remote", "--heads", "origin"],
        ),
        (
            ["fetch", "--progress", "origin"],
            ["git", "fetch", "--progress", "origin"],
        ),
        (
            ["-c", "k=v", "push", "origin"],
            ["git", "-c", "k=v", "push", "--progress", "origin"],
        ),
    ],
)
def test_git_action_adds_progress_once(
    tmp_path, monkeypatch, args: list[str], expected: list[str]
) -> None:
    calls: list[list[str]] = []

    async def fake_run_cmd(
        argv: Sequence[str], _cwd: Path, **_kwargs: object
    ) -> tuple[int, str]:
        calls.append(list(argv))
        return 0, ""

    monkeypatch.setattr("wok.git.run_cmd", fake_run_cmd)
    asyncio.run(git_action(args, tmp_path))
    assert calls == [expected]


def test_action_env_is_set_for_actions_only(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("PYTHONUNBUFFERED", raising=False)
    monkeypatch.delenv("GIT_LFS_FORCE_PROGRESS", raising=False)
    repo = tmp_path / "repo"
    init_repo(repo)
    args = _env_probe_args()
    query = asyncio.run(git(args, repo))
    action = asyncio.run(git_action(args, repo))
    monkeypatch.setenv("PYTHONUNBUFFERED", "preset")
    monkeypatch.setenv("GIT_LFS_FORCE_PROGRESS", "preset")
    preset = asyncio.run(git_action(args, repo))
    assert query.splitlines() == ["", ""]
    assert action.splitlines() == ["1", "1"]
    assert preset.splitlines() == ["preset", "preset"]


def test_action_streams_partial_line_before_exit(tmp_path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    script = (
        "import sys, time; "
        "sys.stdout.write('partial'); "
        "time.sleep(1); "
        "sys.stdout.write('done\\n')"
    )
    command = f"{sys.executable} -c {shlex.quote(script)}"
    section = _TimestampedSection("repo")

    async def scenario() -> None:
        token = section_var.set(section)
        try:
            await git_action(["-c", f"alias.slow=!{command}", "slow"], repo)
        finally:
            section_var.reset(token)

    asyncio.run(scenario())
    partial = next(stamp for stamp, text in section.events if "partial" in text)
    finished = next(stamp for stamp, text in section.events if "done" in text)
    assert finished - partial >= 0.5


class _TimestampedSection(Section):
    """Section that records when each chunk arrives."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.events: list[tuple[float, str]] = []

    def feed(self, text: str) -> None:
        self.events.append((time.monotonic(), text))
        super().feed(text)


def _env_probe_args() -> list[str]:
    script = (
        "import os; "
        "print(os.environ.get('PYTHONUNBUFFERED', '')); "
        "print(os.environ.get('GIT_LFS_FORCE_PROGRESS', ''))"
    )
    command = f"{sys.executable} -c {shlex.quote(script)}"
    return ["-c", f"alias.probe=!{command}", "probe"]

"""Git runner keeps queries quiet and shows actions."""

from __future__ import annotations

import asyncio
import shlex
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import init_repo

import wok.git
from wok.git import GitError, _tail, git, git_action
from wok.runtime import disable_prompt, inherit_tty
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
    ) -> tuple[int, str, str]:
        calls.append(list(argv))
        return 0, "", ""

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


_COLOR_VARS = ("PRE_COMMIT_COLOR", "PY_COLORS", "FORCE_COLOR", "CLICOLOR_FORCE")


def _color_probe_args() -> list[str]:
    names = ", ".join(repr(name) for name in _COLOR_VARS)
    script = f"import os; print(','.join(os.environ.get(n, '') for n in ({names},)))"
    command = f"{sys.executable} -c {shlex.quote(script)}"
    return ["-c", f"alias.probe=!{command}", "probe"]


def _terminal(monkeypatch, *, term: str = "xterm-256color", no_color=False) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
    monkeypatch.setenv("TERM", term)
    monkeypatch.delenv("NO_COLOR", raising=False)
    if no_color:
        monkeypatch.setenv("NO_COLOR", "1")
    for name in _COLOR_VARS:
        monkeypatch.delenv(name, raising=False)


def _spy_argv(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    real = wok.git.run_cmd

    async def spy(argv: Sequence[str], cwd: Path, **kwargs: Any):
        calls.append(list(argv))
        return await real(argv, cwd, **kwargs)

    monkeypatch.setattr(wok.git, "run_cmd", spy)
    return calls


def test_color_is_forced_for_actions_on_a_terminal(tmp_path, monkeypatch) -> None:
    _terminal(monkeypatch)
    repo = tmp_path / "repo"
    init_repo(repo)
    calls = _spy_argv(monkeypatch)
    action = asyncio.run(git_action(_color_probe_args(), repo))
    assert calls[0][:3] == ["git", "-c", "color.ui=always"]
    assert action.splitlines() == ["always,1,,"]


def test_user_color_environment_wins(tmp_path, monkeypatch) -> None:
    _terminal(monkeypatch)
    monkeypatch.setenv("PY_COLORS", "0")
    repo = tmp_path / "repo"
    init_repo(repo)
    action = asyncio.run(git_action(_color_probe_args(), repo))
    assert action.splitlines()[0] == "always,0,,"


def test_color_is_not_forced_for_queries(tmp_path, monkeypatch) -> None:
    _terminal(monkeypatch)
    repo = tmp_path / "repo"
    init_repo(repo)
    calls = _spy_argv(monkeypatch)
    query = asyncio.run(git(_color_probe_args(), repo))
    assert "color.ui=always" not in calls[0]
    assert query.splitlines() == [",,,"]


@pytest.mark.parametrize(
    ("kwargs", "tty"),
    [({"term": "dumb"}, True), ({"no_color": True}, True), ({}, False)],
)
def test_color_is_not_forced_without_a_color_terminal(
    tmp_path, monkeypatch, kwargs: dict[str, Any], tty: bool
) -> None:
    _terminal(monkeypatch, **kwargs)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: tty)
    repo = tmp_path / "repo"
    init_repo(repo)
    calls = _spy_argv(monkeypatch)
    action = asyncio.run(git_action(_color_probe_args(), repo))
    assert "color.ui=always" not in calls[0]
    assert action.splitlines() == [",,,"]


def test_capture_stdout_keeps_stdout_out_of_the_section(tmp_path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    script = "import sys; print('machine'); print('human', file=sys.stderr)"
    command = f"{sys.executable} -c {shlex.quote(script)}"
    args = ["-c", f"alias.both=!{command}", "both"]

    async def scenario() -> tuple[str, Section]:
        section = Section("repo")
        token = section_var.set(section)
        try:
            return await git_action(args, repo, capture_stdout=True), section
        finally:
            section_var.reset(token)

    output, section = asyncio.run(scenario())
    assert output.strip() == "machine"
    assert section.lines == ["human"]


def test_capture_stdout_error_tail_has_stderr_and_stdout(tmp_path) -> None:
    repo = tmp_path / "repo"
    init_repo(repo)
    script = (
        "import sys; print('out-line'); print('err-line', file=sys.stderr); sys.exit(3)"
    )
    command = f"{sys.executable} -c {shlex.quote(script)}"
    args = ["-c", f"alias.bad=!{command}", "bad"]
    with pytest.raises(GitError) as raised:
        asyncio.run(git_action(args, repo, capture_stdout=True))
    assert "err-line" in raised.value.tail
    assert "out-line" in raised.value.tail


def test_tail_strips_ansi_codes() -> None:
    assert _tail("\x1b[31mred\x1b[m text\x1b[K\n\n\x1b[1;32mok\x1b[0m\n") == (
        "red text\nok"
    )


@pytest.mark.parametrize(
    ("tail", "hinted"),
    [
        (
            "fatal: could not read Username for 'https://x': terminal prompts disabled",
            True,
        ),
        ("git@host: Permission denied (publickey).", True),
        ("remote: Authentication failed", True),
        ("pre-push hook failed: 1 test failed", False),
        ("! [rejected] main -> main (non-fast-forward)", False),
    ],
)
def test_prompt_hint_only_for_auth_failures(tmp_path, tail: str, hinted: bool) -> None:
    token = disable_prompt.set(True)
    try:
        error = GitError(["git", "push"], tmp_path, tail, 1)
    finally:
        disable_prompt.reset(token)
    assert ("re-run with -j1" in str(error)) is hinted


def test_no_prompt_hint_when_prompts_are_allowed(tmp_path) -> None:
    error = GitError(["git", "push"], tmp_path, "Permission denied", 1)
    assert "-j1" not in str(error)

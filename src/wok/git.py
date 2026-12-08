"""Async subprocess runner for git and git-lfs."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from wok.runtime import disable_prompt, inherit_tty
from wok.ui import section_var

_TAIL_LINES = 20
_PROGRESS_COMMANDS = frozenset({"push", "fetch", "pull", "clone", "switch", "checkout"})
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_PORCELAIN_LINE = re.compile(r"^([ +\-*!=])\t")
# Only tool-specific switches are forced. pre-commit and pytest (the usual git
# hooks) cannot detect a terminal behind wok's pipe. Generic `FORCE_COLOR` and
# `CLICOLOR_FORCE` stay unset: they flip arbitrary hooks, and Rich/Typer based
# ones, into styled output that scripts cannot parse.
_COLOR_ENV = {
    "PRE_COMMIT_COLOR": "always",
    "PY_COLORS": "1",
}
_PROMPT_FAILURE = re.compile(
    r"terminal prompts disabled"
    r"|could not read (?:username|password)"
    r"|permission denied"
    r"|authentication failed"
    r"|host key verification failed",
    re.IGNORECASE,
)


class GitError(Exception):
    """A git or git-lfs command exited non-zero."""

    def __init__(self, argv: Sequence[str], cwd: Path, tail: str, code: int) -> None:
        self.argv = list(argv)
        self.cwd = cwd
        self.tail = tail
        self.code = code
        rendered = " ".join(argv)
        message = f"`{rendered}` failed in `{cwd}`"
        if tail:
            message = f"{message}: {tail}"
        if disable_prompt.get() and _PROMPT_FAILURE.search(tail):
            message += "\nHint: re-run with -j1 to allow interactive prompts."
        super().__init__(message)


def lfs_missing_message(work_dir: Path) -> str:
    """Fedora install hint used when a repo needs Git LFS."""
    return (
        f"Git LFS support required for `{work_dir}` but `git-lfs` is not installed.\n"
        "Install it on Fedora with:\n"
        "sudo dnf install git-lfs\n"
        "git lfs install"
    )


async def git(
    args: Sequence[str],
    cwd: Path,
    *,
    input_text: str | None = None,
    extra_env: Mapping[str, str] | None = None,
    check: bool = True,
) -> str:
    """Run a git query and return merged stdout/stderr."""
    code, output, _errors = await run_cmd(
        ["git", *args],
        cwd,
        input_text=input_text,
        extra_env=extra_env,
    )
    if check and code != 0:
        raise GitError(["git", *args], cwd, _tail(output), code)
    return output


async def git_action(
    args: Sequence[str],
    cwd: Path,
    *,
    input_text: str | None = None,
    extra_env: Mapping[str, str] | None = None,
    check: bool = True,
    capture_stdout: bool = False,
) -> str:
    """Run a user-visible git action in the current section.

    With `capture_stdout`, stdout is returned instead of shown, so callers can
    parse machine-readable output while stderr still streams live.
    """
    argv = _with_progress(args)
    # Forced color stays out of `argv` so error messages show the plain command.
    colored = ["-c", "color.ui=always", *argv] if _color_enabled() else argv
    code, output, errors = await run_cmd(
        ["git", *colored],
        cwd,
        input_text=input_text,
        extra_env=extra_env,
        show=True,
        capture_stdout=capture_stdout,
    )
    if check and code != 0:
        raise GitError(["git", *argv], cwd, _tail(f"{errors}\n{output}"), code)
    return output


async def git_lfs(args: Sequence[str], cwd: Path) -> str:
    """Run `git lfs`, with the Fedora install hint when the helper is missing."""
    argv = ["git", "lfs", *args]
    if shutil.which("git-lfs") is None:
        raise GitError(argv, cwd, lfs_missing_message(cwd), 127)
    code, output, _errors = await run_cmd(argv, cwd, show=True)
    if code != 0:
        raise GitError(argv, cwd, _tail(output), code)
    return output


async def git_raw(
    args: Sequence[str],
    cwd: Path,
    *,
    extra_env: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    """Run git and return the exit code without raising."""
    code, output, _errors = await run_cmd(["git", *args], cwd, extra_env=extra_env)
    return code, output


async def run_cmd(
    argv: Sequence[str],
    cwd: Path,
    *,
    input_text: str | None = None,
    extra_env: Mapping[str, str] | None = None,
    show: bool = False,
    capture_stdout: bool = False,
) -> tuple[int, str, str]:
    """Run a command, optionally streaming an action into the current section.

    Queries (`show=False`) are captured and never written to a section or the
    terminal. Actions (`show=True`) feed the current section, or stderr when
    the user explicitly asked for one job.

    Returns `(code, output, errors)`. Normally stdout and stderr are merged into
    `output` and `errors` is empty. With `capture_stdout`, `output` holds stdout
    alone, it is never shown, and `errors` holds the streamed stderr.
    """
    env = os.environ.copy()
    if extra_env:
        env.update({key: value for key, value in extra_env.items()})
    if disable_prompt.get():
        env["GIT_TERMINAL_PROMPT"] = "0"
    if show:
        _action_env(env, color=_color_enabled())

    section = section_var.get() if show else None
    # Explicit -j1 streams action output. Stdin stays a pipe when the caller
    # supplies input, such as a commit message.
    stream = show and inherit_tty.get() and section is None
    inherit_stdin = stream and input_text is None
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=cwd,
        env=env,
        stdin=None if inherit_stdin else asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE if capture_stdout else asyncio.subprocess.STDOUT,
    )
    output, errors, code = await _communicate(
        process, input_text, section, tee=stream, split=capture_stdout
    )
    return code, output, errors


async def _communicate(
    process: asyncio.subprocess.Process,
    input_text: str | None,
    section: object,
    *,
    tee: bool,
    split: bool,
) -> tuple[str, str, int]:
    async def feed_stdin() -> None:
        if process.stdin is None:
            return
        if input_text:
            process.stdin.write(input_text.encode())
            await process.stdin.drain()
        process.stdin.close()
        await process.stdin.wait_closed()

    writer = asyncio.create_task(feed_stdin()) if process.stdin is not None else None
    output = ""
    errors = ""
    if split:
        reader = None
        if process.stdout is not None:
            reader = asyncio.create_task(_read_stream(process.stdout, None, tee=False))
        if process.stderr is not None:
            errors = await _read_stream(process.stderr, section, tee=tee)
        if reader is not None:
            output = await reader
    elif process.stdout is not None:
        output = await _read_stream(process.stdout, section, tee=tee)
    if writer is not None:
        await writer
    code = await process.wait()
    return output, errors, code if code is not None else 1


async def _read_stream(
    stream: asyncio.StreamReader, section: object, *, tee: bool
) -> str:
    chunks: list[str] = []
    while True:
        data = await stream.read(4096)
        if not data:
            break
        text = data.decode(errors="replace")
        chunks.append(text)
        feed = getattr(section, "feed", None)
        if feed is not None:
            feed(text)
        elif tee:
            sys.stderr.write(text)
            sys.stderr.flush()
    return "".join(chunks)


def _with_progress(args: Sequence[str]) -> list[str]:
    """Insert `--progress` after a subcommand that supports it."""
    argv = list(args)
    if "--progress" in argv:
        return argv
    index = _subcommand_index(argv)
    if index is None:
        return argv
    command = argv[index]
    if command == "submodule" and _is_submodule_update(argv, index):
        argv.insert(index + 2, "--progress")
    elif command in _PROGRESS_COMMANDS:
        argv.insert(index + 1, "--progress")
    return argv


def _subcommand_index(argv: Sequence[str]) -> int | None:
    index = 0
    while index < len(argv):
        if argv[index] == "-c" and index + 1 < len(argv):
            index += 2
            continue
        return index
    return None


def _is_submodule_update(argv: Sequence[str], index: int) -> bool:
    return index + 1 < len(argv) and argv[index + 1] == "update"


def _color_enabled() -> bool:
    """Colored output is forced only when sections draw on a color terminal."""
    return (
        sys.stderr.isatty()
        and os.environ.get("TERM") != "dumb"
        and "NO_COLOR" not in os.environ
    )


def _action_env(env: dict[str, str], *, color: bool = False) -> None:
    """Unbuffer Python hooks and force progress and color unless already set."""
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("GIT_LFS_FORCE_PROGRESS", "1")
    if color:
        for key, value in _COLOR_ENV.items():
            env.setdefault(key, value)


def _tail(output: str) -> str:
    lines = [line for line in _ANSI.sub("", output).splitlines() if line.strip()]
    return "\n".join(lines[-_TAIL_LINES:])


def push_up_to_date(output: str, argv: Sequence[str], cwd: Path) -> bool:
    """Read `git push --porcelain` stdout: True when every ref was up to date.

    Raises `GitError` when git flagged any ref as rejected or failed.
    """
    flags: list[tuple[str, str]] = []
    for line in _ANSI.sub("", output).splitlines():
        if _PORCELAIN_LINE.match(line):
            flags.append((line[0], line[2:]))
    for flag, rest in flags:
        if flag == "!":
            reason = rest.split("\t")[-1].strip()
            raise GitError(argv, cwd, reason, 1)
    return bool(flags) and all(flag == "=" for flag, _rest in flags)

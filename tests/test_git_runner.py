"""Git runner keeps queries quiet and shows actions."""

from __future__ import annotations

import asyncio

from tests.conftest import init_repo

from wok.git import git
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
            await git(["rev-parse", "HEAD"], repo, show=True)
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

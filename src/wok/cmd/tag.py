"""Create, list, and push tags through git."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from enum import Enum
from pathlib import Path
from typing import TextIO

from wok.config import Config
from wok.config import Repo as ConfigRepo
from wok.errors import PartialFailure, WokError
from wok.git import GitError, git_action, git_raw, push_up_to_date
from wok.repo import (
    Repo,
    describe_head,
    head_has_tags,
    list_tags,
    local_branch_exists,
    remote_exists,
    remote_name_for_branch,
)
from wok.runtime import resolve_jobs
from wok.ui import Summary, run_parallel


class TagResult(Enum):
    CREATED = "created"
    EXISTS = "exists"


class TagPushResult(Enum):
    PUSHED = "pushed"
    SKIPPED = "skipped"


def tag(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    tag_name: str | None,
    sign: bool,
    message: str | None,
    push: bool,
    all_repos: bool,
    include_umbrella: bool,
    target_repos: list[Path],
) -> None:
    failed = 0
    try:
        if tag_name is None:
            tag_list(
                wok_config, umbrella, stdout, all_repos, include_umbrella, target_repos
            )
        else:
            tag_create(
                wok_config,
                umbrella,
                stdout,
                tag_name,
                sign,
                message,
                all_repos,
                include_umbrella,
                False,
                target_repos,
            )
    except PartialFailure as exc:
        failed += exc.failed
    if push:
        try:
            tag_push(
                wok_config, umbrella, stdout, all_repos, include_umbrella, target_repos
            )
        except PartialFailure as exc:
            failed += exc.failed
    if failed:
        raise PartialFailure(failed)


def tag_list(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    all_repos: bool,
    include_umbrella: bool,
    target_repos: list[Path],
) -> None:
    failed = asyncio.run(
        _tag_list(
            wok_config, umbrella, stdout, all_repos, include_umbrella, target_repos
        )
    )
    if failed:
        raise PartialFailure(failed)


def tag_create(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    tag_name: str,
    sign: bool,
    message: str | None,
    all_repos: bool,
    include_umbrella: bool,
    updated: bool,
    target_repos: list[Path],
) -> None:
    failed = asyncio.run(
        _tag_create(
            wok_config,
            umbrella,
            stdout,
            tag_name,
            sign,
            message,
            all_repos,
            include_umbrella,
            updated,
            target_repos,
        )
    )
    if failed:
        raise PartialFailure(failed)


def tag_push(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    all_repos: bool,
    include_umbrella: bool,
    target_repos: list[Path],
) -> None:
    failed = asyncio.run(
        _tag_push(
            wok_config, umbrella, stdout, all_repos, include_umbrella, target_repos
        )
    )
    if failed:
        raise PartialFailure(failed)


def _select(
    wok_config: Config,
    umbrella: Repo,
    all_repos: bool,
    target_repos: list[Path],
) -> list[ConfigRepo]:
    wok_config.require_known(target_repos)
    if all_repos:
        return [
            repo
            for repo in wok_config.repos
            if not repo.is_skipped_for("tag") or repo.path in target_repos
        ]
    if target_repos:
        return [repo for repo in wok_config.repos if repo.path in target_repos]
    return [
        repo
        for repo in wok_config.repos
        if repo.head == umbrella.head and not repo.is_skipped_for("tag")
    ]


async def _tag_list(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    all_repos: bool,
    include_umbrella: bool,
    target_repos: list[Path],
) -> int:
    selected = _select(wok_config, umbrella, all_repos, target_repos)
    if len(selected) + int(include_umbrella) == 0:
        stdout.write("No repositories to tag\n")
        return 0
    failed = 0
    if include_umbrella:
        line, ok = await _list_line(umbrella, "umbrella")
        failed += not ok
        stdout.write(line + "\n")
    for config_repo in selected:
        subrepo = umbrella.get_subrepo_by_path(config_repo.path)
        name = config_repo.path.as_posix()
        if subrepo is None:
            stdout.write(f"❌ {name}: failed to list tags - missing submodule\n")
            failed += 1
            continue
        line, ok = await _list_line(subrepo, name)
        failed += not ok
        stdout.write(line + "\n")
    return failed


async def _list_line(repo: Repo, name: str) -> tuple[str, bool]:
    try:
        tags = await list_tags(repo.work_dir)
        described = await describe_head(repo.work_dir)
    except (GitError, WokError) as exc:
        return f"❌ {name}: failed to list tags - {exc}", False
    if described is None:
        symbol, head_text = "✅", "no-tags"
    elif described[1] > 0:
        symbol, head_text = "⬆", f"{described[0]}-{described[1]}"
    else:
        symbol, head_text = "✅", described[0]
    names = [tag_name for tag_name, _stamp in tags]
    if not names:
        return f"{symbol} {name} [{head_text}]: no tags found", True
    return f"{symbol} {name} [{head_text}]: {', '.join(names)}", True


async def _tag_create(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    tag_name: str,
    sign: bool,
    message: str | None,
    all_repos: bool,
    include_umbrella: bool,
    updated: bool,
    target_repos: list[Path],
) -> int:
    selected = _select(wok_config, umbrella, all_repos, target_repos)
    if updated:
        filtered: list[ConfigRepo] = []
        for config_repo in selected:
            subrepo = umbrella.get_subrepo_by_path(config_repo.path)
            if subrepo is not None and not await head_has_tags(subrepo.work_dir):
                filtered.append(config_repo)
        selected = filtered
    total = len(selected) + int(include_umbrella)
    if total == 0:
        stdout.write("No repositories to tag\n")
        return 0
    stdout.write(f"Creating tag '{tag_name}' in {total} repositories...\n")

    items: list[tuple[str, Repo | None]] = []
    if include_umbrella:
        items.append(("umbrella", umbrella))
    items.extend(
        (config_repo.path.as_posix(), umbrella.get_subrepo_by_path(config_repo.path))
        for config_repo in selected
    )

    async def create_one(item: tuple[str, Repo | None]) -> TagResult:
        name, repo = item
        if repo is None:
            raise WokError(f"Cannot find submodule at `{name}`")
        return await _create_tag(repo, tag_name, sign, message)

    results = await run_parallel(
        items,
        create_one,
        1 if sign else resolve_jobs(max(1, len(items))),
        label=_target_name,
        interactive=True if sign else None,
        summary=_summary_create(tag_name),
        out=stdout,
    )
    stdout.write(f"Successfully processed {total} repositories\n")
    return _count_failures(results)


def _count_failures(results: Sequence[object]) -> int:
    return sum(isinstance(result, BaseException) for result in results)


def _summary_create(
    tag_name: str,
) -> Callable[[object, TagResult | BaseException], Summary]:
    def summarize(_item: object, result: TagResult | BaseException) -> Summary:
        if isinstance(result, BaseException):
            return Summary(f"failed to create tag '{tag_name}' - {result}", ok=False)
        if result is TagResult.CREATED:
            return Summary(f"created tag '{tag_name}'")
        return Summary(f"tag '{tag_name}' already exists")

    return summarize


async def _create_tag(
    repo: Repo, tag_name: str, sign: bool, message: str | None
) -> TagResult:
    code, _output = await git_raw(
        ["rev-parse", "--verify", "--quiet", f"refs/tags/{tag_name}"], repo.work_dir
    )
    if code == 0:
        return TagResult.EXISTS
    if sign or message is not None:
        tag_message = message if message is not None else f"Tag {tag_name}"
        args = ["tag", "-s" if sign else "-a", "-m", tag_message, tag_name]
        await git_action(args, repo.work_dir)
    else:
        await git_action(["tag", tag_name], repo.work_dir)
    return TagResult.CREATED


async def _tag_push(
    wok_config: Config,
    umbrella: Repo,
    stdout: TextIO,
    all_repos: bool,
    include_umbrella: bool,
    target_repos: list[Path],
) -> int:
    selected = _select(wok_config, umbrella, all_repos, target_repos)
    total = len(selected) + int(include_umbrella)
    if total == 0:
        stdout.write("No repositories to tag\n")
        return 0
    stdout.write("Pushing tags to remotes...\n")

    items: list[tuple[str, Repo | None]] = []
    if include_umbrella:
        items.append(("umbrella", umbrella))
    items.extend(
        (config_repo.path.as_posix(), umbrella.get_subrepo_by_path(config_repo.path))
        for config_repo in selected
    )

    async def push_one(item: tuple[str, Repo | None]) -> TagPushResult:
        name, repo = item
        if repo is None:
            raise WokError(f"Cannot find submodule at `{name}`")
        return await _push_tags(repo)

    results = await run_parallel(
        items,
        push_one,
        resolve_jobs(max(1, len(items))),
        label=_target_name,
        summary=_summary_push,
        out=stdout,
    )
    stdout.write(f"Successfully processed {total} repositories\n")
    return _count_failures(results)


def _summary_push(_item: object, result: TagPushResult | BaseException) -> Summary:
    if isinstance(result, BaseException):
        return Summary(f"failed to push tags - {result}", ok=False)
    if result is TagPushResult.PUSHED:
        return Summary("pushed tags")
    return Summary("no tags to push")


async def _push_tags(repo: Repo) -> TagPushResult:
    branch = repo.head if repo.head != "<detached>" else await _branch_or_error(repo)
    if (
        not await local_branch_exists(repo.work_dir, branch)
        and repo.head == "<detached>"
    ):
        raise WokError(f"Cannot get branch name for repo at `{repo.work_dir}`")
    remote = await remote_name_for_branch(repo.work_dir, branch)
    if not await remote_exists(repo.work_dir, remote):
        raise WokError(f"No remote '{remote}' configured")
    tags = await list_tags(repo.work_dir)
    if not tags:
        return TagPushResult.SKIPPED
    args = ["push", "--porcelain", remote, "--tags"]
    output = await git_action(args, repo.work_dir, capture_stdout=True)
    if push_up_to_date(output, ["git", *args], repo.work_dir):
        return TagPushResult.SKIPPED
    return TagPushResult.PUSHED


def _target_name(item: tuple[str, Repo | None]) -> str:
    return item[0]


async def _branch_or_error(repo: Repo) -> str:
    from wok.repo import current_branch

    branch = await current_branch(repo.work_dir)
    if branch == "<detached>":
        raise WokError(f"Cannot get branch name for repo at `{repo.work_dir}`")
    return branch

import sys
from collections.abc import Sequence
from io import StringIO
from pathlib import Path
from typing import Any

import pytest
from tests.conftest import git

import wok.git
from wok.cmd import push
from wok.cmd.tag import tag_push
from wok.config import Config
from wok.errors import PartialFailure, WokError
from wok.runtime import Runtime, runtime_var


def test_push_all_without_remote(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        True,
        None,
        True,
        [],
    )
    text = output.getvalue()
    assert "Pushing 2 repositories to branch 'main'" in text
    assert "- 'umbrella': no remote configured, skipping" in text
    assert "- 'sub-a': no remote configured, skipping" in text
    assert "Successfully processed 2 repositories" in text


def test_push_specific_repo(repo_sample) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b.toml")
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        False,
        None,
        False,
        [Path("sub-a")],
    )
    text = output.getvalue()
    assert "- 'sub-a':" in text
    assert "sub-b" not in text


def test_push_missing_repo_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    with pytest.raises(WokError, match="not in the workspace"):
        push(
            Config.load(sample.config_path()),
            sample.repo(),
            StringIO(),
            False,
            False,
            None,
            False,
            [Path("missing")],
        )


def test_push_to_bare_remote(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    git(["add", "."], sample.root)
    git(["commit", "-m", "baseline"], sample.root)
    remote = sample.root / "remotes" / "sub-a.git"
    remote.parent.mkdir()
    git(["init", "--bare", remote.name], remote.parent)
    git(["remote", "add", "origin", str(remote)], sample.subrepo_path("sub-a"))
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        True,
        False,
        None,
        False,
        [Path("sub-a")],
    )
    text = output.getvalue()
    assert "pushed to 'main'" in text
    assert (
        git(["rev-parse", "refs/heads/main"], remote).strip()
        == git(["rev-parse", "HEAD"], sample.subrepo_path("sub-a")).strip()
    )


def test_push_already_up_to_date(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    remote = sample.root / "sub-a.git"
    git(["init", "--bare", remote.name], sample.root)
    git(["remote", "add", "origin", str(remote)], sample.subrepo_path("sub-a"))
    git(["push", "-u", "origin", "main"], sample.subrepo_path("sub-a"))
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        False,
        None,
        False,
        [Path("sub-a")],
    )
    assert "already up to date" in output.getvalue()


def test_push_skips_configured_repo(repo_sample) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b-skip.toml")
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        True,
        None,
        False,
        [],
    )
    text = output.getvalue()
    assert "sub-a" not in text
    assert "sub-b" in text


def test_push_explicit_overrides_skip(repo_sample) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b-skip.toml")
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        True,
        None,
        False,
        [Path("sub-a")],
    )
    assert "sub-a" in output.getvalue()


def test_push_all_with_repos_is_rejected() -> None:
    from typer.testing import CliRunner

    from wok.cli import app

    result = CliRunner().invoke(app, ["push", "--all", "sub-a"])
    assert result.exit_code == 1
    assert "Cannot specify repositories when using --all" in (
        result.stderr + result.output
    )


def test_push_no_repositories(repo_sample) -> None:
    sample = repo_sample([], "empty.toml")
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        False,
        None,
        False,
        [],
    )
    assert output.getvalue() == "No repositories to push\n"


def test_pre_push_hook_runs(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    remote = sample.root / "sub-a.git"
    git(["init", "--bare", remote.name], sample.root)
    sub = sample.subrepo_path("sub-a")
    git(["remote", "add", "origin", str(remote)], sub)
    hooks = sub / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    marker = sample.root / "pushed"
    (hooks / "pre-push").write_text(f"#!/bin/sh\ntouch {marker}\n")
    (hooks / "pre-push").chmod(0o755)
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        False,
        False,
        None,
        False,
        [Path("sub-a")],
    )
    assert marker.exists()
    assert "pushed to 'main'" in output.getvalue()


def test_failing_pre_push_hook_is_reported(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    remote = sample.root / "sub-a.git"
    git(["init", "--bare", remote.name], sample.root)
    sub = sample.subrepo_path("sub-a")
    git(["remote", "add", "origin", str(remote)], sub)
    hooks = sub / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-push").write_text("#!/bin/sh\necho blocked >&2\nexit 1\n")
    (hooks / "pre-push").chmod(0o755)
    output = StringIO()
    with pytest.raises(PartialFailure):
        push(
            Config.load(sample.config_path()),
            sample.repo(),
            output,
            False,
            False,
            None,
            False,
            [Path("sub-a")],
        )
    text = output.getvalue()
    assert "failed" in text
    assert "Successfully processed" not in text
    assert "Failed to push 1 of 1 repositories" in text
    assert "-j1" not in text
    assert not (remote / "refs" / "heads" / "main").exists()


def test_push_sections_show_actions_without_query_noise(
    repo_sample, capsys, monkeypatch
) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    sample = repo_sample(["sub-a"], "a.toml")
    git(["add", "."], sample.root)
    git(["commit", "-m", "baseline"], sample.root)
    remote_parent = sample.root / "remotes"
    remote_parent.mkdir()
    for name, path in (
        ("sub-a", sample.subrepo_path("sub-a")),
        ("umbrella", sample.root),
    ):
        remote = remote_parent / f"{name}.git"
        git(["init", "--bare", remote.name], remote_parent)
        git(["remote", "add", "origin", str(remote)], path)
    output = StringIO()
    token = runtime_var.set(Runtime())
    try:
        push(
            Config.load(sample.config_path()),
            sample.repo(),
            output,
            False,
            False,
            None,
            True,
            [],
        )
    finally:
        runtime_var.reset(token)
    text = output.getvalue()
    assert "Pushing 2 repositories to branch 'main'" in text
    assert "- 'sub-a':" in text
    assert "- 'umbrella':" in text
    assert "Successfully processed 2 repositories" in text
    err = capsys.readouterr().err
    assert "== sub-a (ok) ==" in err
    assert "== umbrella (ok) ==" in err
    assert "objects" in err
    bare = {line.strip() for line in err.splitlines()}
    assert "origin" not in bare
    assert "refs/heads/main" not in bare


def test_push_non_fast_forward_is_a_failure(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    sub = sample.subrepo_path("sub-a")
    git(["add", "."], sample.root)
    git(["commit", "-m", "baseline"], sample.root)
    remote = sample.root / "remotes" / "sub-a.git"
    remote.parent.mkdir()
    git(["init", "--bare", remote.name], remote.parent)
    git(["remote", "add", "origin", str(remote)], sub)
    git(["push", "-u", "origin", "main"], sub)
    clone = sample.root / "remotes" / "other"
    git(["clone", str(remote), str(clone)], remote.parent)
    git(["config", "user.email", "test@localhost"], clone)
    git(["config", "user.name", "Test User"], clone)
    (clone / "OTHER.md").write_text("other\n")
    git(["add", "OTHER.md"], clone)
    git(["commit", "-m", "other"], clone)
    git(["push"], clone)
    (sub / "LOCAL.md").write_text("local\n")
    git(["add", "LOCAL.md"], sub)
    git(["commit", "-m", "local"], sub)
    output = StringIO()
    with pytest.raises(PartialFailure):
        push(
            Config.load(sample.config_path()),
            sample.repo(),
            output,
            False,
            False,
            None,
            False,
            [Path("sub-a")],
        )
    text = output.getvalue()
    line = next(item for item in text.splitlines() if item.startswith("- 'sub-a':"))
    assert "failed to push to 'main'" in line
    assert "rejected" in text
    assert "already up to date" not in text
    assert (
        git(["rev-parse", "refs/heads/main"], remote).strip()
        != git(["rev-parse", "HEAD"], sub).strip()
    )


def test_push_and_tag_push_request_progress(repo_sample, monkeypatch) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    remote = sample.root / "sub-a.git"
    git(["init", "--bare", remote.name], sample.root)
    sub = sample.subrepo_path("sub-a")
    git(["remote", "add", "origin", str(remote)], sub)
    git(["tag", "v1.0.0"], sub)
    calls: list[list[str]] = []
    real = wok.git.run_cmd

    async def spy(
        argv: Sequence[str], cwd: Path, **kwargs: Any
    ) -> tuple[int, str, str]:
        calls.append(list(argv))
        return await real(argv, cwd, **kwargs)

    monkeypatch.setattr(wok.git, "run_cmd", spy)
    config = Config.load(sample.config_path())
    repo = sample.repo()
    push(config, repo, StringIO(), False, False, None, False, [Path("sub-a")])
    tag_push(config, repo, StringIO(), False, False, [Path("sub-a")])
    pushed = [argv for argv in calls if argv[:2] == ["git", "push"]]
    assert any(
        "--progress" in argv and any("refs/heads/" in arg for arg in argv)
        for argv in pushed
    )
    assert any("--progress" in argv and "--tags" in argv for argv in pushed)


def test_push_does_not_query_the_remote_first(repo_sample, monkeypatch) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    remote = sample.root / "sub-a.git"
    git(["init", "--bare", remote.name], sample.root)
    sub = sample.subrepo_path("sub-a")
    git(["remote", "add", "origin", str(remote)], sub)
    calls: list[list[str]] = []
    real = wok.git.run_cmd

    async def spy(
        argv: Sequence[str], cwd: Path, **kwargs: Any
    ) -> tuple[int, str, str]:
        calls.append(list(argv))
        return await real(argv, cwd, **kwargs)

    monkeypatch.setattr(wok.git, "run_cmd", spy)
    targets = [Path("sub-a")]
    first = _push(sample, umbrella=False, targets=targets)
    second = _push(sample, umbrella=False, targets=targets)
    assert "- 'sub-a': pushed to 'main'" in first
    assert "- 'sub-a': already up to date" in second
    assert not any("ls-remote" in argv for argv in calls)
    pushes = [argv for argv in calls if "push" in argv]
    assert len(pushes) == 2
    assert all("--porcelain" in argv for argv in pushes)


def _push(
    sample, *, upstream=False, all_repos=False, branch=None, umbrella=True, targets=None
):
    output = StringIO()
    push(
        Config.load(sample.config_path()),
        sample.repo(),
        output,
        upstream,
        all_repos,
        branch,
        umbrella,
        list(targets or []),
    )
    return output.getvalue()


def test_push_all_repos(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    text = _push(sample, all_repos=True)
    assert "Pushing 2 repositories to branch 'main'" in text
    assert "- 'umbrella':" in text
    assert "- 'sub-a':" in text
    assert (
        "pushed to 'main'" in text
        or "already up to date" in text
        or "no remote configured, skipping" in text
    )
    assert "Successfully processed 2 repositories" in text


def test_push_multiple_repos(repo_sample) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b.toml")
    text = _push(sample, all_repos=True)
    assert "Pushing 3 repositories to branch 'main'" in text
    assert "- 'umbrella':" in text
    assert "- 'sub-a':" in text
    assert "- 'sub-b':" in text
    assert "Successfully processed 3 repositories" in text


def test_push_specific_multiple_repos(repo_sample) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b.toml")
    text = _push(sample, targets=[Path("sub-a"), Path("sub-b")])
    assert "Pushing 3 repositories to branch 'main'" in text
    assert "- 'umbrella':" in text
    assert "- 'sub-a':" in text
    assert "- 'sub-b':" in text
    assert "Successfully processed 3 repositories" in text


def test_push_skips_umbrella_when_disabled(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    text = _push(sample, all_repos=True, umbrella=False)
    assert "Pushing 1 repositories to branch 'main'" in text
    assert "- 'umbrella':" not in text
    assert "- 'sub-a':" in text
    assert "Successfully processed 1 repositories" in text


def test_push_with_branch_option(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    text = _push(sample, branch="develop")
    assert "Pushing 2 repositories to branch 'develop'" in text
    assert "- 'umbrella':" in text
    assert "Successfully processed 2 repositories" in text


def test_push_with_upstream_option(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    text = _push(sample, upstream=True)
    assert "Pushing 2 repositories to branch 'main'" in text
    assert "- 'umbrella':" in text
    assert (
        "pushed to 'main' and set upstream" in text
        or "already up to date" in text
        or "no remote configured, skipping" in text
    )
    assert "Successfully processed 2 repositories" in text


def test_push_with_no_repos(repo_sample) -> None:
    sample = repo_sample([], "empty.toml")
    text = _push(sample)
    assert "Pushing 1 repositories to branch 'main'" in text
    assert "- 'umbrella':" in text
    assert "Successfully processed 1 repositories" in text

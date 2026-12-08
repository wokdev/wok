"""Exit codes of bulk commands, checked through the real entry point."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tests.conftest import git

if TYPE_CHECKING:
    from tests.conftest import TestRepo


def _wok(
    sample: TestRepo, *args: str, expected: int
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, "-m", "wok", *args],
        check=False,
        capture_output=True,
        text=True,
        cwd=sample.root,
    )
    assert "Traceback" not in result.stdout + result.stderr
    assert result.returncode == expected, result.stdout + result.stderr
    return result


def _add_bare_remote(sample: TestRepo, repo: Path, name: str) -> Path:
    remote = sample.root / "remotes" / f"{name}.git"
    remote.parent.mkdir(exist_ok=True)
    git(["init", "--bare", remote.name], remote.parent)
    git(["remote", "add", "origin", str(remote)], repo)
    return remote


def _block_pushes(sub: Path) -> None:
    hook = sub / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\necho blocked >&2\nexit 1\n")
    hook.chmod(0o755)


def test_push_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    result = _wok(sample, "push", expected=0)
    assert "Successfully processed 2 repositories" in result.stdout


def test_push_exits_one_when_a_repo_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    sub = sample.subrepo_path("sub-a")
    _add_bare_remote(sample, sub, "sub-a")
    _block_pushes(sub)
    result = _wok(sample, "push", expected=1)
    assert "- 'sub-a': failed to push to 'main'" in result.stdout
    assert "- 'umbrella': no remote configured, skipping" in result.stdout
    assert "Failed to push 1 of 2 repositories" in result.stdout
    assert "Successfully processed" not in result.stdout
    assert "Error:" not in result.stderr
    assert "== sub-a (failed) ==" in result.stderr


def test_tag_create_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    result = _wok(sample, "tag", "create", "v1.0.0", expected=0)
    assert "Successfully processed 2 repositories" in result.stdout


def test_tag_create_exits_one_when_a_repo_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    # A tag name git rejects fails in every repo while the closing line stays.
    result = _wok(sample, "tag", "create", "bad..name", expected=1)
    assert "- 'umbrella': failed to create tag 'bad..name'" in result.stdout
    assert "- 'sub-a': failed to create tag 'bad..name'" in result.stdout
    assert "Successfully processed 2 repositories" in result.stdout
    assert "Error:" not in result.stderr


def test_tag_push_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample([], "empty.toml")
    _add_bare_remote(sample, sample.root, "umbrella")
    git(["push", "-u", "origin", "main"], sample.root)
    git(["tag", "v1.0.0"], sample.root)
    result = _wok(sample, "tag", "push", expected=0)
    assert "- 'umbrella': pushed tags" in result.stdout
    assert "Successfully processed 1 repositories" in result.stdout


def test_tag_push_exits_one_when_a_repo_fails(repo_sample) -> None:
    sample = repo_sample([], "empty.toml")
    git(["tag", "v1.0.0"], sample.root)
    result = _wok(sample, "tag", "push", expected=1)
    assert "- 'umbrella': failed to push tags - No remote 'origin'" in result.stdout
    assert "Successfully processed 1 repositories" in result.stdout
    assert "Error:" not in result.stderr


def test_tag_list_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    result = _wok(sample, "tag", "list", "--all", expected=0)
    assert "✅ sub-a [no-tags]: no tags found" in result.stdout


def test_tag_list_exits_one_when_a_repo_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a-b.toml")
    result = _wok(sample, "tag", "list", "--all", expected=1)
    assert "✅ sub-a [no-tags]: no tags found" in result.stdout
    assert "❌ sub-b: failed to list tags - missing submodule" in result.stdout
    assert "Error:" not in result.stderr


def test_update_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    result = _wok(sample, "update", "--no-umbrella", expected=0)
    assert "already up to date" in result.stdout


def _conflicting_workspace(sample: TestRepo) -> None:
    sub = sample.subrepo_path("sub-a")
    git(["add", "."], sample.root)
    git(["commit", "-m", "baseline"], sample.root)
    remote = _add_bare_remote(sample, sub, "sub-a")
    (sub / "SAME.md").write_text("base\n")
    git(["add", "SAME.md"], sub)
    git(["commit", "-m", "base file"], sub)
    git(["push", "-u", "origin", "main"], sub)
    clone = sample.root / "remotes" / "contributor"
    git(["clone", str(remote), str(clone)], remote.parent)
    (clone / "SAME.md").write_text("upstream\n")
    git(["add", "SAME.md"], clone)
    git(["commit", "-m", "upstream"], clone)
    git(["push"], clone)
    (sub / "SAME.md").write_text("local\n")
    git(["add", "SAME.md"], sub)
    git(["commit", "-m", "local"], sub)


def test_update_exits_one_on_merge_conflicts(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    _conflicting_workspace(sample)
    result = _wok(sample, "update", "--no-umbrella", expected=1)
    assert "merge conflicts in 'main'" in result.stdout
    assert "Skipped committing umbrella repo due to merge conflicts" in result.stdout
    assert "Error:" not in result.stderr


def test_update_exits_one_when_a_repo_is_skipped(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a-b.toml")
    result = _wok(sample, "update", "--no-umbrella", expected=1)
    assert "- 'sub-b': skipped 'main': missing submodule" in result.stdout
    assert "- 'sub-a': already up to date" in result.stdout
    assert "Error:" not in result.stderr


def test_switch_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    result = _wok(sample, "switch", "--all", expected=0)
    assert "- 'sub-a': already on 'main'" in result.stdout
    assert "Successfully processed 1 repositories" in result.stdout


def test_switch_exits_one_when_a_repo_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    git(["add", "."], sample.root)
    git(["commit", "-m", "baseline"], sample.root)
    git(["branch", "feature"], sample.root)
    result = _wok(sample, "switch", "-b", "feature", "--all", expected=1)
    assert "- 'sub-a': failed to switch to 'feature'" in result.stdout
    assert "Successfully processed 1 repositories" in result.stdout
    assert "Error:" not in result.stderr


def test_status_fetch_exits_zero_on_success(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    _add_bare_remote(sample, sample.subrepo_path("sub-a"), "sub-a")
    result = _wok(sample, "status", "--fetch", expected=0)
    assert "sub-a [main]: clean" in result.stdout


def test_status_fetch_exits_one_when_a_fetch_fails(repo_sample) -> None:
    sample = repo_sample(["sub-a"], "a.toml")
    sub = sample.subrepo_path("sub-a")
    _add_bare_remote(sample, sub, "sub-a")
    git(["push", "-u", "origin", "main"], sub)
    git(["remote", "set-url", "origin", str(sample.root / "missing.git")], sub)
    result = _wok(sample, "status", "--fetch", expected=1)
    assert "Error:" in result.stderr

import asyncio
import sys
from io import StringIO

from tests.conftest import git

from wok.cmd import status
from wok.config import Config
from wok.git import git as git_async
from wok.git import git_action
from wok.runtime import Runtime, runtime_var
from wok.ui import run_parallel


def test_parallel_status_keeps_config_order(repo_sample, monkeypatch) -> None:
    sample = repo_sample(["sub-a", "sub-b"], "a-b.toml")
    monkeypatch.setenv("WOK_JOBS", "4")
    runtime_var.set(Runtime(jobs=4, verbose=False))
    output = StringIO()
    status(Config.load(sample.config_path()), sample.repo(), output, False)
    text = output.getvalue()
    assert text.index("umbrella") < text.index("sub-a") < text.index("sub-b")


def test_jobs_one_status(repo_sample) -> None:
    from wok.runtime import Runtime, runtime_var

    sample = repo_sample(["sub-a"], "a.toml")
    token = runtime_var.set(Runtime(jobs=1, verbose=False))
    output = StringIO()
    try:
        status(Config.load(sample.config_path()), sample.repo(), output, False)
    finally:
        runtime_var.reset(token)
    assert "✅ sub-a [main]: clean" in output.getvalue()


async def _query_and_action(path) -> None:
    await git_async(["config", "--get", "user.email"], path)
    await git_action(["rev-parse", "HEAD"], path)


def test_explicit_one_job_streams_actions_not_queries(
    repo_sample, capsys, monkeypatch
) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    sample = repo_sample(["sub-a"], "a.toml")
    path = sample.subrepo_path("sub-a")
    token = runtime_var.set(Runtime(jobs=1))
    try:
        asyncio.run(
            run_parallel([path], _query_and_action, 1, label=lambda _path: "sub-a")
        )
    finally:
        runtime_var.reset(token)
    err = capsys.readouterr().err
    assert "== sub-a ==" in err
    sha = git(["rev-parse", "HEAD"], path).strip()
    assert err.index(sha) > err.index("== sub-a ==")
    assert "test@localhost" not in err


def test_single_target_without_jobs_uses_plain_blocks(
    repo_sample, capsys, monkeypatch
) -> None:
    monkeypatch.setattr(sys.stderr, "isatty", lambda: False)
    sample = repo_sample(["sub-a"], "a.toml")
    path = sample.subrepo_path("sub-a")
    token = runtime_var.set(Runtime())
    try:
        asyncio.run(
            run_parallel([path], _query_and_action, 1, label=lambda _path: "sub-a")
        )
    finally:
        runtime_var.reset(token)
    err = capsys.readouterr().err
    assert "== sub-a (ok) ==" in err
    assert git(["rev-parse", "HEAD"], path).strip() in err
    assert "test@localhost" not in err

"""sync.sh end to end, against a local bare repository standing in for the wiki."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ACTION = Path(__file__).resolve().parent.parent


def git(*args: str, cwd: Path, env: dict[str, str]) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


@pytest.fixture
def env(tmp_path: Path) -> dict[str, str]:
    """Git with no user or system configuration, so the test sees neither signing nor hooks."""
    home = tmp_path / "home"
    home.mkdir()
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": str(home / "gitconfig"),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.org",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.org",
    }


@pytest.fixture
def source(tmp_path: Path) -> Path:
    root = tmp_path / "src"
    (root / "docs").mkdir(parents=True)
    (root / "README.md").write_text("# Project\n\nSee [backup](docs/backup.md).\n", encoding="utf-8")
    (root / "docs/backup.md").write_text("# Backup\n", encoding="utf-8")
    return root


def bare(tmp_path: Path, env: dict[str, str], *, branch: str | None = None) -> Path:
    wiki = tmp_path / "wiki.git"
    git("init", "--quiet", "--bare", str(wiki), cwd=tmp_path, env=env)
    if branch:
        seed = tmp_path / "seed"
        git("init", "--quiet", "-b", branch, str(seed), cwd=tmp_path, env=env)
        (seed / "Hand-Made.md").write_text("made by hand\n", encoding="utf-8")
        git("add", "--all", cwd=seed, env=env)
        git("commit", "--quiet", "-m", "first page", cwd=seed, env=env)
        git("push", "--quiet", str(wiki), f"HEAD:refs/heads/{branch}", cwd=seed, env=env)
        git("symbolic-ref", "HEAD", f"refs/heads/{branch}", cwd=wiki, env=env)
    return wiki


def sync(source: Path, wiki: Path, env: dict[str, str], **inputs: str) -> subprocess.CompletedProcess[str]:
    run_env = {
        **env,
        "ACTION_PATH": str(ACTION),
        "WIKI_URL": str(wiki),
        "GITHUB_SERVER_URL": "https://github.com",
        "GITHUB_REPOSITORY": "me/repo",
        "GITHUB_REF_NAME": "main",
        "GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567",
        **{f"INPUT_{k.upper()}": v for k, v in inputs.items()},
    }
    return subprocess.run(
        ["bash", str(ACTION / "sync.sh")],
        cwd=source,
        env=run_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def files_on(wiki: Path, branch: str, env: dict[str, str]) -> list[str]:
    return git("ls-tree", "-r", "--name-only", branch, cwd=wiki, env=env).split()


def test_first_sync_replaces_hand_made_pages_on_top_of_history(
    tmp_path: Path, source: Path, env: dict[str, str]
) -> None:
    wiki = bare(tmp_path, env, branch="master")
    result = sync(source, wiki, env, host="github")
    assert result.returncode == 0, result.stderr
    assert files_on(wiki, "master", env) == ["Home.md", "_Footer.md", "_Sidebar.md", "backup.md"]
    log = git("log", "--format=%an|%s", "master", cwd=wiki, env=env).splitlines()
    assert log == ["docs-to-wiki|docs: sync the wiki from 0123456", "t|first page"]
    home = git("show", "master:Home.md", cwd=wiki, env=env)
    assert home == "# Project\n\nSee [backup](backup).\n"


def test_second_sync_without_changes_commits_nothing(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    wiki = bare(tmp_path, env, branch="master")
    assert sync(source, wiki, env, host="github").returncode == 0
    result = sync(source, wiki, env, host="github")
    assert result.returncode == 0, result.stderr
    assert "already up to date" in result.stdout
    assert len(git("log", "--format=%h", "master", cwd=wiki, env=env).splitlines()) == 2


@pytest.mark.parametrize(("host", "branch"), [("forgejo", "main"), ("github", "master")])
def test_empty_wiki_gets_the_host_default_branch(
    tmp_path: Path, source: Path, env: dict[str, str], host: str, branch: str
) -> None:
    wiki = bare(tmp_path, env)
    result = sync(source, wiki, env, host=host)
    assert result.returncode == 0, result.stderr
    assert git("for-each-ref", "--format=%(refname)", cwd=wiki, env=env).split() == [f"refs/heads/{branch}"]


def test_auto_host_is_forgejo_when_forgejo_token_is_set(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    wiki = bare(tmp_path, env)
    result = sync(source, wiki, {**env, "FORGEJO_TOKEN": "x"}, host="auto")
    assert result.returncode == 0, result.stderr
    assert "../commit/0123456789abcdef" in git("show", "main:_Footer.md", cwd=wiki, env=env)


def test_dry_run_pushes_nothing(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    wiki = bare(tmp_path, env, branch="master")
    result = sync(source, wiki, env, host="github", dry_run="true")
    assert result.returncode == 0, result.stderr
    assert "dry run" in result.stdout
    assert files_on(wiki, "master", env) == ["Hand-Made.md"]


def test_failed_generation_commits_nothing(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    (source / "docs/Home.md").write_text("# clash with the README\n", encoding="utf-8")
    wiki = bare(tmp_path, env, branch="master")
    result = sync(source, wiki, env, host="github")
    assert result.returncode == 2
    assert "would both become the wiki page" in result.stderr
    assert files_on(wiki, "master", env) == ["Hand-Made.md"]


def test_refused_push_is_retried_once_on_the_new_history(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    """A pre-receive hook refuses the first push, as when another sync got there first."""
    wiki = bare(tmp_path, env, branch="master")
    hook = wiki / "hooks/pre-receive"
    flag = tmp_path / "refused-once"
    hook.write_text(f'#!/bin/sh\n[ -e "{flag}" ] && exit 0\ntouch "{flag}"\necho busy >&2\nexit 1\n', encoding="utf-8")
    hook.chmod(0o755)
    result = sync(source, wiki, env, host="github")
    assert result.returncode == 0, result.stderr
    assert "trying once more" in result.stderr
    assert "backup.md" in files_on(wiki, "master", env)


def test_unreachable_wiki_explains_the_first_page(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    result = sync(source, tmp_path / "missing.git", env, host="github")
    assert result.returncode == 2
    assert "first page is made in the web UI" in result.stderr


def test_docs_input_picks_another_folder(tmp_path: Path, source: Path, env: dict[str, str]) -> None:
    (source / "handbook").mkdir()
    (source / "handbook/setup.md").write_text("# Setup\n", encoding="utf-8")
    wiki = bare(tmp_path, env, branch="main")
    result = sync(source, wiki, env, host="forgejo", docs="handbook")
    assert result.returncode == 0, result.stderr
    assert files_on(wiki, "main", env) == ["Home.md", "_Footer.md", "_Sidebar.md", "setup.md"]

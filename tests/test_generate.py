from __future__ import annotations

from pathlib import Path, PurePosixPath

import pytest

from docs_to_wiki.__main__ import main
from docs_to_wiki.generate import (
    Host,
    Layout,
    LayoutError,
    NameClashError,
    Rewriter,
    collect_pages,
    footer,
    generate,
    page_name,
    sidebar,
)

DOCS = PurePosixPath("docs")
README = PurePosixPath("README.md")
FORGEJO = Host(kind="forgejo", server="https://git.example.org", repo="me/repo", branch="main")
GITHUB = Host(kind="github", server="https://github.com", repo="me/repo", branch="main")


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("README.md", "Home"),
        ("docs/backup.md", "backup"),
        ("docs/flows/apply.md", "flows-apply"),
        ("docs/flows/README.md", "flows"),
        ("docs/flows/index.md", "flows"),
        ("docs/README.md", "Index"),
        ("docs/EDGE_CASES.md", "EDGE_CASES"),
    ],
)
def test_page_name(source: str, expected: str) -> None:
    assert page_name(PurePosixPath(source), DOCS, README) == expected


def test_collect_pages_orders_readme_then_folders_index_first(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "README.md": "# Project\n",
            "docs/zeta.md": "# Zeta\n",
            "docs/flows/apply.md": "# Apply a change\n",
            "docs/flows/index.md": "# Flows\n",
            "docs/.hidden/x.md": "# Hidden\n",
            "notes.md": "# Not under docs\n",
        },
    )
    pages = collect_pages(tmp_path, DOCS, README)
    assert [(str(p.source), p.name, p.title) for p in pages] == [
        ("README.md", "Home", "Project"),
        ("docs/zeta.md", "zeta", "Zeta"),
        ("docs/flows/index.md", "flows", "Flows"),
        ("docs/flows/apply.md", "flows-apply", "Apply a change"),
    ]


def test_collect_pages_title_falls_back_to_the_name(tmp_path: Path) -> None:
    write(tmp_path, {"docs/notes.md": "no heading here\n"})
    assert collect_pages(tmp_path, DOCS, README)[0].title == "notes"


@pytest.mark.parametrize(
    "files",
    [
        {"docs/a-b.md": "", "docs/a/b.md": ""},
        {"docs/Home.md": "", "README.md": ""},
        {"docs/_Sidebar.md": ""},
        {"docs/Setup.md": "", "docs/setup/README.md": ""},
    ],
)
def test_collect_pages_refuses_two_files_for_one_page(tmp_path: Path, files: dict[str, str]) -> None:
    write(tmp_path, files)
    with pytest.raises(NameClashError, match="would both become the wiki page"):
        collect_pages(tmp_path, DOCS, README)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    write(
        tmp_path,
        {
            "README.md": "# Project\n",
            "docs/backup.md": "# Backup\n",
            "docs/flows/apply.md": "# Apply\n",
            "docs/img/plan.png": "png",
            "scripts/run.sh": "#!/bin/sh\n",
            "src/pkg/__init__.py": "",
        },
    )
    return tmp_path


def rewriter(root: Path, host: Host = FORGEJO) -> Rewriter:
    pages = {p.source: p.name for p in collect_pages(root, DOCS, README)}
    return Rewriter(root=root, host=host, pages=pages, assets=set())


@pytest.mark.parametrize(
    ("source", "link", "expected"),
    [
        ("README.md", "[b](docs/backup.md)", "[b](backup)"),
        ("README.md", "[b](docs/backup.md#restore)", "[b](backup#restore)"),
        ("README.md", "[b](./docs/backup.md)", "[b](backup)"),
        ("docs/flows/apply.md", "[b](../backup.md)", "[b](backup)"),
        ("docs/backup.md", "[h](../README.md)", "[h](Home)"),
        ("docs/backup.md", "[a](flows/apply.md)", "[a](flows-apply)"),
        ("docs/backup.md", "[s](../scripts/run.sh)", "[s](../src/branch/main/scripts/run.sh)"),
        ("docs/backup.md", "[d](../src/pkg)", "[d](../src/branch/main/src/pkg)"),
        ("docs/backup.md", "[m](../missing.txt)", "[m](../src/branch/main/missing.txt)"),
        ("docs/backup.md", "[x](https://example.org/a.md)", "[x](https://example.org/a.md)"),
        ("docs/backup.md", "[x](mailto:me@example.org)", "[x](mailto:me@example.org)"),
        ("docs/backup.md", "[x](#restore)", "[x](#restore)"),
        ("docs/backup.md", "[x](/abs/path)", "[x](/abs/path)"),
        ("docs/backup.md", "[x](../../outside.md)", "[x](../../outside.md)"),
        ("docs/backup.md", '[b](flows/apply.md "Apply")', '[b](flows-apply "Apply")'),
        ("docs/backup.md", "[b](<flows/apply.md>)", "[b](<flows-apply>)"),
        ("docs/backup.md", "[run script](../scripts/run%2Esh)", "[run script](../src/branch/main/scripts/run.sh)"),
    ],
)
def test_rewrite_links_forgejo(repo: Path, source: str, link: str, expected: str) -> None:
    assert rewriter(repo).rewrite(link, PurePosixPath(source)) == expected


@pytest.mark.parametrize(
    ("link", "expected"),
    [
        ("[s](../scripts/run.sh)", "[s](https://github.com/me/repo/blob/main/scripts/run.sh)"),
        ("[d](../src/pkg)", "[d](https://github.com/me/repo/tree/main/src/pkg)"),
        ("[b](flows/apply.md)", "[b](flows-apply)"),
    ],
)
def test_rewrite_links_github(repo: Path, link: str, expected: str) -> None:
    assert rewriter(repo, GITHUB).rewrite(link, PurePosixPath("docs/backup.md")) == expected


def test_images_are_copied_assets_and_linked_from_the_wiki_root(repo: Path) -> None:
    rw = rewriter(repo)
    text = "![plan](img/plan.png) and [plan file](img/plan.png)"
    assert rw.rewrite(text, PurePosixPath("docs/backup.md")) == (
        "![plan](docs/img/plan.png) and [plan file](../src/branch/main/docs/img/plan.png)"
    )
    assert rw.assets == {PurePosixPath("docs/img/plan.png")}


def test_missing_image_becomes_a_code_link_and_is_not_copied(repo: Path) -> None:
    rw = rewriter(repo)
    assert rw.rewrite("![x](img/gone.png)", PurePosixPath("docs/backup.md")) == (
        "![x](../src/branch/main/docs/img/gone.png)"
    )
    assert rw.assets == set()


def test_badge_link_rewrites_inner_image_and_outer_target(repo: Path) -> None:
    text = "[![plan](docs/img/plan.png)](docs/backup.md)"
    assert rewriter(repo).rewrite(text, README) == "[![plan](docs/img/plan.png)](backup)"


def test_reference_definitions_and_html_are_rewritten(repo: Path) -> None:
    text = (
        "[b]: docs/backup.md\n   [s]: <scripts/run.sh>\n"
        '<img src="docs/img/plan.png" alt="p"> <a href="docs/backup.md">b</a>\n'
    )
    assert rewriter(repo).rewrite(text, README) == (
        "[b]: backup\n   [s]: <../src/branch/main/scripts/run.sh>\n"
        '<img src="docs/img/plan.png" alt="p"> <a href="backup">b</a>\n'
    )


def test_code_blocks_and_spans_are_left_alone(repo: Path) -> None:
    text = (
        "see [b](docs/backup.md) and `[c](docs/backup.md)`\n"
        "```md\n[d](docs/backup.md)\n```\n"
        "~~~~\n[e](docs/backup.md)\n~~~\nstill code [f](docs/backup.md)\n~~~~\n"
        "after [g](docs/backup.md)\n"
    )
    assert rewriter(repo).rewrite(text, README) == (
        "see [b](backup) and `[c](docs/backup.md)`\n"
        "```md\n[d](docs/backup.md)\n```\n"
        "~~~~\n[e](docs/backup.md)\n~~~\nstill code [f](docs/backup.md)\n~~~~\n"
        "after [g](backup)\n"
    )


def test_sidebar_groups_by_folder_with_titles(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "README.md": "# Project\n",
            "docs/README.md": "# Documentation\n",
            "docs/concepts.md": "# Concepts\n",
            "docs/flows/apply.md": "# Apply\n",
            "docs/flows/capture.md": "# Capture\n",
            "docs/reference/deep/x.md": "# X\n",
            "docs/guide/README.md": "# Guide\n",
            "docs/guide/start.md": "# Start\n",
        },
    )
    pages = collect_pages(tmp_path, DOCS, README)
    assert sidebar(pages, DOCS).splitlines()[2:] == [
        "**[Project](Home)**",
        "",
        "- [Documentation](Index)",
        "- [Concepts](concepts)",
        "- flows",
        "  - [Apply](flows-apply)",
        "  - [Capture](flows-capture)",
        "- [Guide](guide)",
        "  - [Start](guide-start)",
        "- reference",
        "  - deep",
        "    - [X](reference-deep-x)",
    ]


def test_footer_links_the_commit_per_host() -> None:
    sha = "0123456789abcdef"
    assert "[0123456](../commit/0123456789abcdef)" in footer(FORGEJO, sha, README, DOCS)
    assert "[0123456](https://github.com/me/repo/commit/0123456789abcdef)" in footer(GITHUB, sha, README, DOCS)


def test_generate_replaces_everything_but_git(repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write(out, {".git/HEAD": "ref: refs/heads/main\n", "Old-Page.md": "stale", "old/asset.png": "x"})
    (repo / "docs/backup.md").write_text("# Backup\n\n![plan](img/plan.png)\n", encoding="utf-8")

    result = generate(repo, out, FORGEJO, "0123456789abcdef")

    files = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())
    assert files == [
        ".git/HEAD",
        "Home.md",
        "_Footer.md",
        "_Sidebar.md",
        "backup.md",
        "docs/img/plan.png",
        "flows-apply.md",
    ]
    assert (out / "backup.md").read_text(encoding="utf-8") == "# Backup\n\n![plan](docs/img/plan.png)\n"
    assert [p.name for p in result.pages] == ["Home", "backup", "flows-apply"]


def test_generate_is_deterministic(repo: Path, tmp_path: Path) -> None:
    first, second = tmp_path / "a", tmp_path / "b"
    generate(repo, first, FORGEJO, "abc1234")
    generate(repo, second, FORGEJO, "abc1234")
    for path in first.rglob("*"):
        if path.is_file():
            assert path.read_bytes() == (second / path.relative_to(first)).read_bytes()


def test_generate_from_another_docs_folder(tmp_path: Path) -> None:
    root, out = tmp_path / "repo", tmp_path / "wiki"
    write(
        root,
        {
            "README.md": "# Project\n\nRead [setup](handbook/setup.md).\n",
            "handbook/setup.md": "# Setup\n\nThen [apply](flows/apply.md) or see [the code](../src/main.py).\n",
            "handbook/flows/apply.md": "# Apply\n",
            "docs/old.md": "# Not published\n",
            "src/main.py": "",
        },
    )
    result = generate(root, out, FORGEJO, "abc1234", Layout(docs=PurePosixPath("handbook")))
    assert [p.name for p in result.pages] == ["Home", "setup", "flows-apply"]
    assert (out / "Home.md").read_text(encoding="utf-8") == "# Project\n\nRead [setup](setup).\n"
    setup = (out / "setup.md").read_text(encoding="utf-8")
    assert setup == "# Setup\n\nThen [apply](flows-apply) or see [the code](../src/branch/main/src/main.py).\n"
    assert "[Apply](flows-apply)" in (out / "_Sidebar.md").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("docs", "readme", "files", "expected"),
    [
        (".", "README.md", {"README.md": "# P\n", "guide.md": "# G\n"}, ["Home", "guide"]),
        ("wiki", "wiki/Home.md", {"wiki/Home.md": "# P\n", "wiki/guide.md": "# G\n"}, ["Home", "guide"]),
    ],
)
def test_readme_inside_the_docs_folder_is_published_once(
    tmp_path: Path, docs: str, readme: str, files: dict[str, str], expected: list[str]
) -> None:
    write(tmp_path, files)
    assert [p.name for p in collect_pages(tmp_path, PurePosixPath(docs), PurePosixPath(readme))] == expected


@pytest.mark.parametrize(
    ("docs", "readme"),
    [("../docs", "README.md"), ("/srv/docs", "README.md"), ("docs/../../x", "README.md"), ("docs", "../README.md")],
)
def test_layout_refuses_paths_outside_the_repository(docs: str, readme: str) -> None:
    with pytest.raises(LayoutError, match="must be a path inside the repository"):
        Layout(docs=PurePosixPath(docs), readme=PurePosixPath(readme))


def cli(root: Path, out: Path, *extra: str) -> int:
    base = ["--root", str(root), "--out", str(out), "--host", "forgejo", "--server", "https://git.example.org"]
    return main([*base, "--repo", "me/repo", "--branch", "main", "--sha", "abc1234", *extra])


def test_cli_refuses_a_docs_folder_outside_the_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path / "repo", {"README.md": "# P\n"})
    assert cli(tmp_path / "repo", tmp_path / "wiki", "--docs", "../elsewhere") == 2
    assert "must be a path inside the repository" in capsys.readouterr().err
    assert not (tmp_path / "wiki").exists()


def test_cli_warns_when_the_docs_folder_is_missing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write(tmp_path / "repo", {"README.md": "# P\n", "docs/a.md": "# A\n"})
    assert cli(tmp_path / "repo", tmp_path / "wiki", "--docs", "wikki") == 0
    assert "warning: no folder wikki/, so only README.md is published" in capsys.readouterr().err
    assert sorted(p.name for p in (tmp_path / "wiki").iterdir()) == ["Home.md", "_Footer.md", "_Sidebar.md"]

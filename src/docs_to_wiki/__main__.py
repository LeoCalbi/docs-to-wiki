"""Command line: ``python -m docs_to_wiki --out <wiki checkout> --host github|forgejo``.

The server, repository, branch and commit default to the variables GitHub Actions and Forgejo Actions
both set, so inside a workflow only ``--out`` and ``--host`` are needed.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path, PurePosixPath

from docs_to_wiki.generate import Host, Layout, LayoutError, NameClashError, generate


def _parser() -> argparse.ArgumentParser:
    env = os.environ.get
    p = argparse.ArgumentParser(prog="docs-to-wiki", description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=Path(), help="repository checkout (default: .)")
    p.add_argument("--out", type=Path, required=True, help="wiki checkout to fill; all but .git is replaced")
    p.add_argument("--host", choices=["github", "forgejo"], required=True, help="where the wiki lives")
    p.add_argument("--server", default=env("GITHUB_SERVER_URL"), help="server URL ($GITHUB_SERVER_URL)")
    p.add_argument("--repo", default=env("GITHUB_REPOSITORY"), help="owner/name ($GITHUB_REPOSITORY)")
    p.add_argument("--branch", default=env("GITHUB_REF_NAME"), help="branch for code links ($GITHUB_REF_NAME)")
    p.add_argument("--sha", default=env("GITHUB_SHA"), help="commit named in the footer ($GITHUB_SHA)")
    p.add_argument("--docs", type=PurePosixPath, default=PurePosixPath("docs"), help="docs folder (default: docs)")
    p.add_argument(
        "--readme", type=PurePosixPath, default=PurePosixPath("README.md"), help="Home page (default: README.md)"
    )
    return p


def main(argv: list[str] | None = None) -> int:
    """Run the generator; return the process exit status."""
    args = _parser().parse_args(argv)
    missing = [name for name in ("server", "repo", "branch", "sha") if not getattr(args, name)]
    if missing:
        sys.stderr.write(f"docs-to-wiki: missing {', '.join('--' + m for m in missing)}\n")
        return 2
    host = Host(kind=args.host, server=args.server, repo=args.repo, branch=args.branch)
    try:
        layout = Layout(docs=args.docs, readme=args.readme)
    except LayoutError as e:
        sys.stderr.write(f"docs-to-wiki: {e}\n")
        return 2
    if not (args.root / layout.docs).is_dir():
        sys.stderr.write(f"docs-to-wiki: warning: no folder {layout.docs}/, so only {layout.readme} is published\n")
    try:
        result = generate(args.root, args.out, host, args.sha, layout)
    except NameClashError as e:
        sys.stderr.write(f"docs-to-wiki: {e}\n")
        return 1
    for page in result.pages:
        _log(f"page {page.name} <- {page.source}")
    for asset in result.assets:
        _log(f"asset {asset}")
    if not result.pages:
        sys.stderr.write(f"docs-to-wiki: no {args.readme} and no Markdown under {args.docs}/\n")
        return 1
    return 0


def _log(line: str) -> None:
    sys.stdout.write(line + "\n")


if __name__ == "__main__":
    sys.exit(main())

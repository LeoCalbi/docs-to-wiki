"""Turn a repository's README and docs folder into flat wiki pages.

Wikis on GitHub and Forgejo list only the files at the root of the wiki repository, and they resolve a
relative link against the wiki root, not against the page's folder. So every Markdown file becomes a
top-level page, and every relative link is rewritten: to another page when it points at a Markdown
file that became one, to a copied file when it is an image, and otherwise to the file in the code view.
"""

from __future__ import annotations

import posixpath
import re
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal
from urllib.parse import quote, unquote, urlsplit

if TYPE_CHECKING:
    from collections.abc import Iterator

HostKind = Literal["forgejo", "github"]

HOME = "Home"
SIDEBAR = "_Sidebar"
FOOTER = "_Footer"
DEFAULT_DOCS = PurePosixPath("docs")
DEFAULT_README = PurePosixPath("README.md")
IMAGE_SUFFIXES = frozenset({".apng", ".avif", ".gif", ".jpeg", ".jpg", ".png", ".svg", ".webp"})

# A link's text may hold one level of brackets, as in a badge: [![alt](image)](target).
_TEXT = r"\[((?:[^\[\]]|\[[^\[\]]*\])*)\]"
_INLINE = re.compile(r"(?P<bang>!?)" + _TEXT + r"\(\s*(?P<target><[^>\n]*>|[^)\s]+)(?P<title>\s+\"[^\"\n]*\")?\s*\)")
_REFERENCE = re.compile(r"^(?P<lead> {0,3}\[[^\]\n]+\]:[ \t]*)(?P<target><[^>\n]*>|\S+)", re.MULTILINE)
_HTML_ATTR = re.compile(
    r"(?P<lead><(?P<tag>img|a|source)\b[^>]*?\b(?:src|href|srcset)=\")(?P<target>[^\"]+)\"", re.IGNORECASE
)
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_HEADING = re.compile(r"^#\s+(.+?)\s*#*\s*$", re.MULTILINE)


class NameClashError(ValueError):
    """Two source files map to the same flat page name."""


class LayoutError(ValueError):
    """The docs folder or the README is not a relative path inside the repository."""


@dataclass(frozen=True)
class Host:
    """Where the wiki lives, and how its pages link back to the code.

    Attributes:
        kind: ``forgejo`` or ``github``; they spell code and commit URLs differently.
        server: the server's base URL, such as ``https://github.com``.
        repo: ``owner/name``.
        branch: the branch whose files the code links open.
    """

    kind: HostKind
    server: str
    repo: str
    branch: str

    def code_url(self, path: str, *, is_dir: bool) -> str:
        """URL of a repository file or folder, as a link written in a wiki page.

        Forgejo resolves a relative link against ``<repo>/wiki``, so ``../src/branch/<branch>/<path>``
        opens the code view without naming the server.
        """
        quoted = quote(path)
        if self.kind == "forgejo":
            return f"../src/branch/{quote(self.branch)}/{quoted}"
        view = "tree" if is_dir else "blob"
        return f"{self.server.rstrip('/')}/{self.repo}/{view}/{quote(self.branch)}/{quoted}"

    def commit_url(self, sha: str) -> str:
        """URL of one commit, as a link written in a wiki page."""
        if self.kind == "forgejo":
            return f"../commit/{sha}"
        return f"{self.server.rstrip('/')}/{self.repo}/commit/{sha}"


@dataclass(frozen=True)
class Page:
    """One source Markdown file and the wiki page it becomes."""

    source: PurePosixPath
    name: str
    title: str


def page_name(source: PurePosixPath, docs: PurePosixPath, readme: PurePosixPath) -> str:
    """The flat wiki page name for a source file.

    The README becomes ``Home``. A file under the docs folder takes its path below that folder, with
    ``/`` turned into ``-``; a folder's own README or index takes the folder's name, and the docs
    folder's own one becomes ``Index``.
    """
    if source == readme:
        return HOME
    parts = list(source.relative_to(docs).with_suffix("").parts)
    if parts[-1].lower() in {"readme", "index"}:
        parts = parts[:-1] or ["Index"]
    return "-".join(parts)


def _title(text: str, fallback: str) -> str:
    match = _HEADING.search(text)
    return match.group(1) if match else fallback


def collect_pages(root: Path, docs: PurePosixPath, readme: PurePosixPath) -> list[Page]:
    """The pages to publish: the README first, then the docs folder's Markdown files in path order.

    The README is published once, as ``Home``, also when it lies inside the docs folder.

    Raises:
        NameClashError: two files would become the same page.
    """
    sources: list[PurePosixPath] = []
    if (root / readme).is_file():
        sources.append(readme)
    if (root / docs).is_dir():
        found = (PurePosixPath(p.relative_to(root).as_posix()) for p in (root / docs).rglob("*.md"))
        sources.extend(sorted((p for p in found if p != readme and _is_visible(p.relative_to(docs))), key=_order))
    pages: list[Page] = []
    seen: dict[str, PurePosixPath] = {}
    for source in sources:
        name = page_name(source, docs, readme)
        if name.lower() in {n.lower() for n in seen} or name in {SIDEBAR, FOOTER}:
            other = next((s for n, s in seen.items() if n.lower() == name.lower()), None)
            msg = f"{source} and {other or 'a special page'} would both become the wiki page {name!r}"
            raise NameClashError(msg)
        seen[name] = source
        text = (root / source).read_text(encoding="utf-8")
        pages.append(Page(source=source, name=name, title=_title(text, name)))
    return pages


def _is_visible(path: PurePosixPath) -> bool:
    return not any(part.startswith(".") for part in path.parts)


def _order(path: PurePosixPath) -> tuple[str, bool, str]:
    """Sort key: by folder, a folder's README or index first, then the other files by name."""
    return (str(path.parent), path.stem.lower() not in {"readme", "index"}, path.name.lower())


def _split_target(raw: str) -> tuple[str, str]:
    """Split a link target into the path and the ``#anchor`` (kept with its ``#``)."""
    path, hash_, anchor = raw.partition("#")
    return path, hash_ + anchor


def _is_external(target: str) -> bool:
    parts = urlsplit(target)
    return bool(parts.scheme or parts.netloc or target.startswith(("#", "/")))


@dataclass
class Rewriter:
    """Rewrites the relative links of one source file for the wiki.

    Attributes:
        root: the repository checkout.
        host: where the wiki lives.
        pages: the page name of every published source file.
        assets: filled with the repository files the pages show as images; they are copied into the wiki.
    """

    root: Path
    host: Host
    pages: dict[PurePosixPath, str]
    assets: set[PurePosixPath]

    def target(self, raw: str, source: PurePosixPath, *, image: bool) -> str:
        """The rewritten form of one link target written in ``source``."""
        wrapped = raw.startswith("<") and raw.endswith(">")
        bare = raw[1:-1] if wrapped else raw
        if not bare or _is_external(bare):
            return raw
        path, anchor = _split_target(bare)
        resolved = posixpath.normpath(posixpath.join(str(source.parent), unquote(path)))
        if resolved == ".." or resolved.startswith("../"):
            return raw
        repo_path = PurePosixPath(resolved)
        if repo_path in self.pages:
            new = self.pages[repo_path] + anchor
        elif image and repo_path.suffix.lower() in IMAGE_SUFFIXES and (self.root / repo_path).is_file():
            self.assets.add(repo_path)
            new = quote(resolved) + anchor
        else:
            new = self.host.code_url(resolved, is_dir=(self.root / repo_path).is_dir()) + anchor
        return f"<{new}>" if wrapped else new

    def rewrite(self, text: str, source: PurePosixPath) -> str:
        """Rewrite every relative link in ``text``, leaving code blocks and code spans as they are."""
        return "".join(self._rewrite_prose(chunk, source) if prose else chunk for prose, chunk in _chunks(text))

    def _rewrite_prose(self, text: str, source: PurePosixPath) -> str:
        def inline(m: re.Match[str]) -> str:
            new = self.target(m["target"], source, image=bool(m["bang"]))
            inner = _INLINE.sub(inline, m.group(2))
            return f"{m['bang']}[{inner}]({new}{m['title'] or ''})"

        def reference(m: re.Match[str]) -> str:
            return m["lead"] + self.target(m["target"], source, image=True)

        def html(m: re.Match[str]) -> str:
            is_image = m["tag"].lower() in {"img", "source"}
            return f'{m["lead"]}{self.target(m["target"], source, image=is_image)}"'

        text = _INLINE.sub(inline, text)
        text = _REFERENCE.sub(reference, text)
        return _HTML_ATTR.sub(html, text)


def _chunks(text: str) -> Iterator[tuple[bool, str]]:
    """Split Markdown into prose and code: fenced blocks and inline code spans are code."""
    prose: list[str] = []
    fence: str | None = None
    for line in text.splitlines(keepends=True):
        opener = _FENCE.match(line)
        if fence is None and opener:
            yield from _spans("".join(prose))
            prose = []
            fence = opener.group(1)
            yield False, line
        elif fence is not None:
            if line.strip().startswith(fence[0] * len(fence)) and not line.strip().strip(fence[0]):
                fence = None
            yield False, line
        else:
            prose.append(line)
    yield from _spans("".join(prose))


def _spans(text: str) -> Iterator[tuple[bool, str]]:
    pos = 0
    for m in re.finditer(r"(`+)(?:.+?)\1", text, re.DOTALL):
        yield True, text[pos : m.start()]
        yield False, m.group(0)
        pos = m.end()
    yield True, text[pos:]


def sidebar(pages: list[Page], docs: PurePosixPath) -> str:
    """The ``_Sidebar`` page: Home, then the docs pages grouped by folder, each shown by its title."""
    lines = ["<!-- generated by docs-to-wiki -->", ""]
    folders_done: set[PurePosixPath] = set()
    for page in pages:
        if page.name == HOME:
            lines.extend([f"**[{page.title}]({HOME})**", ""])
            continue
        rel = page.source.relative_to(docs)
        is_index = rel.stem.lower() in {"readme", "index"}
        folder = rel.parent.parent if is_index else rel.parent
        depth = len(folder.parts)
        for i in range(depth):
            sub = PurePosixPath(*folder.parts[: i + 1])
            if sub not in folders_done and not (is_index and sub == rel.parent):
                folders_done.add(sub)
                lines.append(f"{'  ' * i}- {sub.name}")
        if is_index:
            folders_done.add(rel.parent)
        lines.append(f"{'  ' * depth}- [{page.title}]({page.name})")
    return "\n".join(lines) + "\n"


def footer(host: Host, sha: str, readme: PurePosixPath, docs: PurePosixPath) -> str:
    """The ``_Footer`` page: where the pages come from, and that edits belong there."""
    short = sha[:7]
    return (
        "<!-- generated by docs-to-wiki -->\n\n"
        f"Generated from `{readme}` and `{docs}/` at [{short}]({host.commit_url(sha)}). "
        "Edit those files, not this wiki: the next sync replaces every page.\n"
    )


@dataclass(frozen=True)
class Layout:
    """Which files of the repository become the wiki: the README as Home, the docs folder's Markdown.

    Raises:
        LayoutError: either path is absolute or climbs out of the repository with ``..``.
    """

    docs: PurePosixPath = DEFAULT_DOCS
    readme: PurePosixPath = DEFAULT_README

    def __post_init__(self) -> None:
        """Refuse paths outside the repository."""
        for what, path in (("docs folder", self.docs), ("README", self.readme)):
            if path.is_absolute() or ".." in path.parts:
                msg = f"the {what} must be a path inside the repository, not {str(path)!r}"
                raise LayoutError(msg)


DEFAULT_LAYOUT = Layout()


@dataclass(frozen=True)
class Result:
    """What :func:`generate` wrote."""

    pages: list[Page]
    assets: list[PurePosixPath]


def generate(
    root: Path,
    out: Path,
    host: Host,
    sha: str,
    layout: Layout = DEFAULT_LAYOUT,
) -> Result:
    """Write the wiki for the checkout at ``root`` into ``out``, a wiki checkout.

    Everything in ``out`` except ``.git`` is replaced, so the wiki holds only generated files.
    """
    docs, readme = layout.docs, layout.readme
    pages = collect_pages(root, docs, readme)
    names = {p.source: p.name for p in pages}
    rewriter = Rewriter(root=root, host=host, pages=names, assets=set())
    rendered = {p.name: rewriter.rewrite((root / p.source).read_text(encoding="utf-8"), p.source) for p in pages}

    out.mkdir(parents=True, exist_ok=True)
    for child in out.iterdir():
        if child.name == ".git":
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
    for name, text in rendered.items():
        (out / f"{name}.md").write_text(text, encoding="utf-8")
    (out / f"{SIDEBAR}.md").write_text(sidebar(pages, docs), encoding="utf-8")
    (out / f"{FOOTER}.md").write_text(footer(host, sha, readme, docs), encoding="utf-8")
    for asset in sorted(rewriter.assets):
        dest = out / asset
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / asset, dest)
    return Result(pages=pages, assets=sorted(rewriter.assets))

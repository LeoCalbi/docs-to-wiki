# docs-to-wiki

A GitHub and Forgejo action that publishes a repository's `README.md` and its `docs/` folder as the repository's wiki. The Markdown files stay the source of truth in the code; the wiki is a generated, read-only view of them, rebuilt on each push.

## What it does

- `README.md` becomes the wiki's `Home` page.
- Each `*.md` file under `docs/` becomes a page. Wikis are flat, so a path becomes a name: `docs/guides/setup.md` becomes the page `guides-setup`. A folder's `README.md` or `index.md` takes the folder's name (`docs/guides/README.md` becomes `guides`), and `docs/README.md` becomes `Index`.
- Relative links are rewritten. A link to a published Markdown file points to its page, anchors kept. A link to anything else in the repository (code, a folder, a config file) points to that file in the repository's code view. An image found in the repository is copied into the wiki. Links inside code blocks and code spans are left as written.
- `_Sidebar.md` lists the pages, grouped by folder, and `_Footer.md` says which commit the wiki was built from and that edits belong in the repository.
- The wiki is committed only when something changed, and pushed on top of its history: the action never force-pushes, so every earlier version stays in the wiki's history. If another run pushed in between, it clones again and retries once.

Two files whose page names differ only by case, or a file named `_Sidebar` or `_Footer`, stop the run with an error before anything is pushed.

## Usage on GitHub

GitHub creates a wiki's git repository only when its first page is saved in the web UI. Enable the wiki in the repository settings, save any first page by hand, and then let the action replace it.

```yaml
# .github/workflows/wiki.yml
name: wiki
on:
  push:
    branches: [main]
    paths: [README.md, docs/**]
  workflow_dispatch:
permissions:
  contents: write
concurrency:
  group: wiki
  cancel-in-progress: false
jobs:
  wiki:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: LeoCalbi/docs-to-wiki@v1
```

## Usage on Forgejo

Forgejo creates the wiki repository on the first push, so no page is needed by hand; the wiki must be enabled in the repository settings. Forgejo looks up a short name such as `actions/checkout` on the instance's default actions server, so this action is named by its full URL:

```yaml
# .forgejo/workflows/wiki.yml
name: wiki
on:
  push:
    branches: [main]
    paths: [README.md, docs/**]
  workflow_dispatch:
concurrency:
  group: wiki
  cancel-in-progress: false
jobs:
  wiki:
    runs-on: docker
    container:
      image: node:24-bookworm
    steps:
      - uses: actions/checkout@v7
      - uses: https://github.com/LeoCalbi/docs-to-wiki@v1
```

Forgejo reads workflows from the first of `.forgejo/workflows`, `.gitea/workflows` and `.github/workflows` that exists. A repository with workflows for both hosts keeps the GitHub ones in `.github/workflows` and the Forgejo ones in `.forgejo/workflows`, and each host runs only its own.

The job's image needs `bash`, `git` and Python 3.11 or newer; the Debian-based `node` images have all three.

## Inputs

| Input | Default | Meaning |
| - | - | - |
| `token` | `${{ github.token }}` | Token that can push to the wiki. The job's own token works on both hosts. |
| `host` | `auto` | `github`, `forgejo`, or `auto`: Forgejo when the runner sets `FORGEJO_TOKEN`, which only Forgejo does. It decides the shape of code links and an empty wiki's branch. |
| `docs` | `docs` | Folder whose Markdown files become pages, relative to the repository root: `wiki`, `handbook`, `docs/user`, or `.` for every Markdown file in the repository. If it does not exist, only the `Home` page is published, with a warning in the log. |
| `readme` | `README.md` | File that becomes the `Home` page. It may lie inside the docs folder (`wiki/Home.md`); it is then published only once, as `Home`. |
| `wiki-branch` | empty | The wiki's branch. Empty means the wiki's current branch, or for an empty wiki `master` on GitHub and `main` on Forgejo. |
| `commit-message` | empty | Message of the wiki commit. Empty means `docs: sync the wiki from` and the short commit hash. |
| `author-name` | `docs-to-wiki` | Author of the wiki commit. |
| `author-email` | `docs-to-wiki@users.noreply.invalid` | Author email of the wiki commit. |
| `dry-run` | `false` | `true` builds and commits the wiki in a temporary clone and prints the commit, without pushing. |

Both paths must stay inside the repository: an absolute path or one with `..` stops the run before anything is pushed.

For a project whose pages live in another folder, set `docs` and match the workflow's `paths` filter to it:

```yaml
on:
  push:
    branches: [main]
    paths: [README.md, handbook/**]
# ...
      - uses: LeoCalbi/docs-to-wiki@v1
        with:
          docs: handbook
```

The concurrency group in the examples keeps two runs from racing; the retry covers the rare case that remains.

## Running it locally

The generator is a standard-library Python package, so it runs anywhere Python 3.11 does:

```bash
git clone https://github.com/<owner>/<repo>.wiki.git /tmp/wiki
PYTHONPATH=src python3 -m docs_to_wiki --root ../repo --out /tmp/wiki --host github \
  --server https://github.com --repo <owner>/<repo> --branch main --sha "$(git -C ../repo rev-parse HEAD)"
```

It replaces everything in `--out` except `.git`, then lists the pages and images it wrote.

## Development

The project uses [pixi](https://pixi.sh): `pixi run check` runs ruff, shellcheck, ty and pytest. The tests of `sync.sh` push to local bare repositories, so they need no network. GitHub Actions runs the same checks on pushes to `main`, pull requests and release tags, and runs the action itself against a local bare repository.

A release sets `version` in `pyproject.toml`, then tags that commit `vX.Y.Z` and moves the major tag `vX` to it. CI fails a `vX.Y.Z` tag that does not match `pyproject.toml`.

## License

MIT

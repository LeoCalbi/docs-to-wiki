#!/usr/bin/env bash
# Clone the wiki, regenerate it from the checkout, commit only when something changed, and push the
# commit on top of the wiki's history (never a force push, so the wiki keeps every earlier version).
#
# Inputs come as environment variables, set by action.yml: INPUT_TOKEN, INPUT_HOST (github, forgejo
# or auto), INPUT_DOCS, INPUT_README, INPUT_WIKI_BRANCH, INPUT_COMMIT_MESSAGE, INPUT_AUTHOR_NAME,
# INPUT_AUTHOR_EMAIL, INPUT_DRY_RUN, ACTION_PATH; plus GITHUB_SERVER_URL, GITHUB_REPOSITORY,
# GITHUB_REF_NAME and GITHUB_SHA from the runner. WIKI_URL overrides the wiki's clone URL.
set -euo pipefail

host=${INPUT_HOST:-auto}
if [[ $host == auto ]]; then
	# Forgejo Actions sets FORGEJO_TOKEN next to GITHUB_TOKEN; GitHub never does.
	if [[ -n ${FORGEJO_TOKEN:-} ]]; then host=forgejo; else host=github; fi
fi
if [[ $host != github && $host != forgejo ]]; then
	echo "docs-to-wiki: host must be github, forgejo or auto, not '$host'" >&2
	exit 2
fi
url=${WIKI_URL:-${GITHUB_SERVER_URL%/}/${GITHUB_REPOSITORY}.wiki.git}
root=$(pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

auth=()
if [[ -n ${INPUT_TOKEN:-} ]]; then
	basic=$(printf 'x-access-token:%s' "$INPUT_TOKEN" | base64 | tr -d '\n')
	echo "::add-mask::$basic"
	auth=(-c "http.extraHeader=Authorization: Basic $basic")
fi

# Called as `attempt || status=$?`, where bash ignores set -e, so every step checks its own status:
# 1 means the push was refused, 2 any other failure.
attempt() {
	local wiki=$work/wiki branch
	rm -rf "$wiki"
	if ! git "${auth[@]}" clone --quiet "$url" "$wiki"; then
		echo "docs-to-wiki: cannot clone $url; a GitHub wiki exists only after its first page is made in the web UI" >&2
		return 2
	fi
	if [[ -n ${INPUT_WIKI_BRANCH:-} ]]; then
		branch=$INPUT_WIKI_BRANCH
		git -C "$wiki" checkout --quiet "$branch" 2>/dev/null || git -C "$wiki" checkout --quiet --orphan "$branch" || return 2
	elif git -C "$wiki" rev-parse --verify --quiet HEAD >/dev/null; then
		branch=$(git -C "$wiki" symbolic-ref --short HEAD) || return 2
	else
		# An empty wiki: GitHub's wikis use master, Forgejo's the server's default branch (main).
		if [[ $host == forgejo ]]; then branch=main; else branch=master; fi
		git -C "$wiki" checkout --quiet --orphan "$branch" || return 2
	fi

	PYTHONPATH="$ACTION_PATH/src${PYTHONPATH:+:$PYTHONPATH}" python3 -m docs_to_wiki \
		--root "$root" --out "$wiki" --host "$host" \
		--docs "${INPUT_DOCS:-docs}" --readme "${INPUT_README:-README.md}" || return 2

	git -C "$wiki" add --all || return 2
	if git -C "$wiki" diff --cached --quiet; then
		echo "docs-to-wiki: the wiki is already up to date"
		return 0
	fi
	# Through the environment, which wins over any user.name or GIT_AUTHOR_* the runner already has.
	GIT_AUTHOR_NAME="${INPUT_AUTHOR_NAME:-docs-to-wiki}" GIT_COMMITTER_NAME="${INPUT_AUTHOR_NAME:-docs-to-wiki}" \
		GIT_AUTHOR_EMAIL="${INPUT_AUTHOR_EMAIL:-docs-to-wiki@users.noreply.invalid}" \
		GIT_COMMITTER_EMAIL="${INPUT_AUTHOR_EMAIL:-docs-to-wiki@users.noreply.invalid}" \
		git -C "$wiki" commit --quiet --message "${INPUT_COMMIT_MESSAGE:-docs: sync the wiki from ${GITHUB_SHA:0:7}}" || return 2
	git -C "$wiki" show --stat --format='%h %s' HEAD
	if [[ ${INPUT_DRY_RUN:-false} == true ]]; then
		echo "docs-to-wiki: dry run, nothing pushed"
		return 0
	fi
	git -C "$wiki" "${auth[@]}" push --quiet origin "HEAD:refs/heads/$branch" || return 1
}

# A push loses only to another sync that pushed in between: clone again and regenerate once.
status=0
attempt || status=$?
if [[ $status -eq 1 ]]; then
	echo "docs-to-wiki: push refused, trying once more on top of the new wiki history" >&2
	status=0
	attempt || status=$?
fi
exit "$status"

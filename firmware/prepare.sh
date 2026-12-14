#!/usr/bin/env bash
# Build a fresh tree from a pinned Git object. No device access.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
work=${WATCHER_BUILD_DIR:-"$root/.build"}
mkdir -p "$work"
work=$(cd "$work" && pwd -P)
commit=d58d55cfe7821e61f3769c1e0eb24e7d2f56867c
if [[ -e "$work/xiaozhi" || -L "$work/xiaozhi" ]]; then
    echo "Already prepared. Choose a fresh WATCHER_BUILD_DIR for a new tree." >&2
    exit 1
fi

scratch=$(mktemp -d "$work/prepare.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
if [[ -n "${XIAOZHI_REPO:-}" ]]; then
    repo=$XIAOZHI_REPO
else
    repo="$scratch/base"
    git init -q "$repo"
    git -C "$repo" fetch -q --depth=1 --no-tags https://github.com/78/xiaozhi-esp32.git "$commit"
fi
[[ "$(git -C "$repo" rev-parse --verify "$commit^{commit}")" == "$commit" ]]
mkdir "$scratch/tree"
git -C "$repo" archive --format=tar "$commit" | tar -xf - -C "$scratch/tree"
(
    cd "$scratch/tree"
    export GIT_CEILING_DIRECTORIES="$scratch"
    git apply --check "$root/watcher.patch"
    git apply "$root/watcher.patch"
    cp -R "$root/overlay/." .
    printf '%s\n' "$commit" > .watcher-base
)
mv "$scratch/tree" "$work/xiaozhi"
echo "Prepared $work/xiaozhi"

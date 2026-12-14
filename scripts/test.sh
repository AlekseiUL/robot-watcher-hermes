#!/usr/bin/env bash
# A new home and a clean environment keep tests away from real profiles.
set -euo pipefail
cd "$(dirname "$0")/../bridge/watcher_voice"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
env -i HOME="$tmp" PATH="$PATH" PYTHONPATH=.:.. PYTHONUTF8=1 \
    WATCHER_STATE="$tmp/state" WATCHER_RUNTIME="${WATCHER_RUNTIME:-$tmp/no-hermes}" \
    "${PYTHON:-python3}" -B -m unittest discover -s . -p 'test*.py' "$@"

#!/usr/bin/env bash
# Offline C++ tests use fake network names and generated frame schedules.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
work=${WATCHER_BUILD_DIR:-"$root/.build/mobile"}
if [[ -d "$work/xiaozhi" ]]; then
    cd "$work/xiaozhi"
    python3 -B "$root/verify_mobile.py" --sources
else
    cd "$root/mobile-overlay"
fi
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
flags=(-std=c++17 -Wall -Wextra -Werror -pedantic)
if [[ ${SANITIZE:-0} == 1 ]]; then
    flags+=(-fsanitize=address,undefined -fno-omit-frame-pointer)
fi
for name in route playout; do
    "${CXX:-c++}" "${flags[@]}" "tools/hermes/test_mobile_$name.cpp" -o "$tmp/$name"
    "$tmp/$name"
done
echo "Host checks passed (route selection and mobile playout)."

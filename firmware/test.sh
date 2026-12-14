#!/usr/bin/env bash
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
work=${WATCHER_BUILD_DIR:-"$root/.build"}
[[ -d "$work/xiaozhi" ]] || "$root/prepare.sh"
work=$(cd "$work" && pwd -P)
cd "$work/xiaozhi"
python3 "$root/verify.py" --sources
python3 -B "$root/test_backup.py"
python3 -B "$root/test_inspect_backup.py"
t=tools/hermes/touch_test
flags=(-std=c++17 -I"$t" -Imain/boards/sensecap-watcher)
if [[ ${SANITIZE:-0} == 1 ]]; then
    flags+=(-fsanitize=address,undefined -fno-omit-frame-pointer)
fi
"${CXX:-c++}" "${flags[@]}" "$t/test.cpp" -o "$work/touch-check"
"$work/touch-check"
if [[ ${1:-} == --preview ]]; then
    cmake -S tools/hermes/preview -B "$work/host-lvgl"
    cmake --build "$work/host-lvgl" --parallel 4
    "$work/host-lvgl/coverage"
    mkdir -p "$work/preview"
    cd "$work/preview"
    "$work/host-lvgl/demo"
fi

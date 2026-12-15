#!/usr/bin/env bash
# Optional 1.8.7 source tree only. Never open a serial port or serve an update.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
export WATCHER_BUILD_DIR=${WATCHER_BUILD_DIR:-"$root/.build/mobile"}
"$root/prepare.sh"
work=$(cd "$WATCHER_BUILD_DIR" && pwd -P)
cd "$work/xiaozhi"
python3 -B "$root/verify.py" --sources
export GIT_CEILING_DIRECTORIES="$work"
git apply --check "$root/mobile.patch"
git apply "$root/mobile.patch"
cp -R "$root/mobile-overlay/." .
python3 -B "$root/verify_mobile.py" --sources
echo "Mobile sources prepared. This target requires an existing 1.8.6 installation"
echo "provisioned with websocket.home_ssid on the trusted home network."
echo "The initial one_update.py installer does not support this target."

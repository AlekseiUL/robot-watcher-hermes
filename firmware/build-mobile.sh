#!/usr/bin/env bash
# Build only. Keep the default LAN target and the first-install procedure separate.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
export WATCHER_BUILD_DIR=${WATCHER_BUILD_DIR:-"$root/.build/mobile"}
: "${IDF_PATH:?Activate ESP-IDF v5.4.1 first}"
[[ -d "$WATCHER_BUILD_DIR/xiaozhi" ]] || "$root/prepare-mobile.sh"
cd "$WATCHER_BUILD_DIR/xiaozhi"
python -B "$root/verify_mobile.py" --sources
export IDF_TARGET=esp32s3 IDF_COMPONENT_MANAGER=1
python "$IDF_PATH/tools/idf.py" -DBOARD_NAME=sensecap-watcher-en \
    '-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.hermes;sdkconfig.mobile' build
python -B "$root/verify_mobile.py"
echo "Application only: $PWD/build/xiaozhi.bin"
echo "Do not run generic flash commands or the 1.8.6 installer."

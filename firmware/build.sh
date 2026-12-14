#!/usr/bin/env bash
# Build an application only. Never open serial, erase or flash.
set -euo pipefail
root=$(cd "$(dirname "$0")" && pwd -P)
work=${WATCHER_BUILD_DIR:-"$root/.build"}
: "${IDF_PATH:?Activate ESP-IDF v5.4.1 first}"
[[ -d "$work/xiaozhi" ]] || "$root/prepare.sh"
cd "$work/xiaozhi"
python "$root/verify.py" --sources
export IDF_TARGET=esp32s3 IDF_COMPONENT_MANAGER=1
python "$IDF_PATH/tools/idf.py" -DBOARD_NAME=sensecap-watcher-en \
    '-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.hermes' build
python "$root/verify.py"
python -m esptool --chip esp32s3 image_info --version 2 build/xiaozhi.bin
echo "Application only: $PWD/build/xiaozhi.bin"
echo "Do not run the generic full-flash commands printed by ESP-IDF above."

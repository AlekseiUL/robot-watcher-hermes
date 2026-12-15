#!/usr/bin/env python3
"""Verify the optional 1.8.7 source overlay or compiled app. No device access."""

import argparse
from pathlib import Path

from verify import BASE, ROOT, check, digest, image


def sources():
    check(Path(".watcher-base").read_text().strip() == BASE, "wrong base")
    expected = {}
    for manifest in ("sources.sha256", "mobile-sources.sha256"):
        for line in (ROOT / manifest).read_text().splitlines():
            signature, name = line.split("  ", 1)
            expected[name] = signature
    for name, signature in expected.items():
        path = Path(name)
        check(path.is_file() and not path.is_symlink(), "missing source: " + name)
        check(digest(path.read_bytes()).hex() == signature, "source changed: " + name)
    print("Watcher mobile source files match the reference tree.")


def build():
    config = set(Path("sdkconfig").read_text().splitlines())
    for key in (
        "BOARD_TYPE_SENSECAP_WATCHER", "ESPTOOLPY_FLASHSIZE_32MB",
        "BOOTLOADER_APP_ROLLBACK_ENABLE", "COMPILER_HIDE_PATHS_MACROS",
        "SPIRAM_MODE_OCT", "LANGUAGE_EN_US", "SR_WN_WN9_JARVIS_TTS",
        "SR_WN_WN9_SOPHIA_TTS", "MBEDTLS_HAVE_TIME_DATE",
        "MBEDTLS_CERTIFICATE_BUNDLE_DEFAULT_FULL", "ESP_TLS_USING_MBEDTLS",
    ):
        check(f"CONFIG_{key}=y" in config, "sdkconfig " + key)
    for line in (
        'CONFIG_IDF_TARGET="esp32s3"', 'CONFIG_FREERTOS_HZ=1000',
        'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions/v1/32m.csv"',
        'CONFIG_OTA_URL=""', '# CONFIG_ESP_TLS_INSECURE is not set',
    ):
        check(line in config, line)
    data = Path("build/xiaozhi.bin").read_bytes()
    check(image(data, b"1.8.7") == len(data), "trailing app data")
    check(data[144:176].rstrip(b"\0") == b"v5.4.1", "expected ESP-IDF v5.4.1")
    check(data[176:208] == digest(Path("build/xiaozhi.elf").read_bytes()), "ELF mismatch")
    print("Verified Watcher 1.8.7 app.", len(data), "bytes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", action="store_true", help="check the source tree only")
    args = parser.parse_args()
    sources()
    if not args.sources:
        build()

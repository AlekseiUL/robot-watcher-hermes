#!/usr/bin/env python3
"""Read-only review of the prepared source tree, build and optional owner's backup."""
import argparse
import hashlib
from pathlib import Path
import struct
import zlib

ROOT = Path(__file__).resolve().parent
BASE = "d58d55cfe7821e61f3769c1e0eb24e7d2f56867c"
APP_SPAN = 12 * 1024 * 1024


def check(good, detail):
    if not good:
        raise SystemExit("Check failed: " + detail)


def digest(data):
    return hashlib.sha256(data).digest()


def sources():
    check(Path(".watcher-base").read_text().strip() == BASE, "wrong base")
    for line in (ROOT / "sources.sha256").read_text().splitlines():
        expected, name = line.split("  ", 1)
        check(digest(Path(name).read_bytes()).hex() == expected, "source changed: " + name)
    print("Watcher source files match the reference overlay and patch.")


def image(data, version):
    check(256 < len(data) <= APP_SPAN, "application size")
    check(data[0] == 0xE9 and data[23] == 1, "missing app header or SHA-256")
    check(int.from_bytes(data[12:14], "little") == 9, "expected ESP32-S3")
    check(data[48:80].rstrip(b"\0") == version, "unexpected app version")
    check(data[80:112].rstrip(b"\0") == b"xiaozhi", "unexpected project")
    end = 24
    for _ in range(data[1]):
        check(end + 8 < len(data), "truncated segment")
        end += 8 + struct.unpack_from("<I", data, end + 4)[0]
    end = (end + 16) & ~15
    check(end + 32 <= len(data) and digest(data[:end]) == data[end:end + 32],
          "bad app hash")
    return end + 32


def build():
    config = set(Path("sdkconfig").read_text().splitlines())
    for name in ("BOARD_TYPE_SENSECAP_WATCHER", "ESPTOOLPY_FLASHSIZE_32MB",
                 "BOOTLOADER_APP_ROLLBACK_ENABLE", "COMPILER_HIDE_PATHS_MACROS",
                 "SPIRAM_MODE_OCT",
                 "LANGUAGE_EN_US", "SR_WN_WN9_JARVIS_TTS", "SR_WN_WN9_SOPHIA_TTS"):
        check(f"CONFIG_{name}=y" in config, "sdkconfig " + name)
    for line in ('CONFIG_IDF_TARGET="esp32s3"', 'CONFIG_FREERTOS_HZ=1000',
                 'CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions/v1/32m.csv"',
                 'CONFIG_OTA_URL=""'):
        check(line in config, line)
    data = Path("build/xiaozhi.bin").read_bytes()
    check(image(data, b"1.8.6") == len(data), "trailing app data")
    check(data[144:176].rstrip(b"\0") == b"v5.4.1", "expected ESP-IDF v5.4.1")
    check(data[176:208] == digest(Path("build/xiaozhi.elf").read_bytes()), "ELF mismatch")
    print("App verified.", len(data), "bytes. SHA-256", digest(data).hex())
    return data


def backup(path, readback=None):
    # Share the offline reader's permissions, size and no-follow checks. Import it
    # here because inspect_backup itself uses this module's image validator.
    from inspect_backup import Stop, load

    try:
        original_id, data = load(path)
        if readback is not None:
            current_id, current = load(readback)
            # Identity comes from the opened descriptors. Byte equality is fine.
            check(original_id != current_id, "supply a separate readback file")
    except Stop as exc:
        raise SystemExit(f"Check failed: {exc}") from None
    except (OSError, RuntimeError, ValueError):
        raise SystemExit("Check failed: cannot safely read the private flash files") from None

    # This check covers only the original 1.8.5 layout with one valid boot record.
    table = Path("build/partition_table/partition-table.bin").read_bytes()
    models = Path("build/srmodels/srmodels.bin").read_bytes()
    check(len(table) == 0xc00 and table == data[0x8000:0x8c00], "partition layout differs")
    check(0 < len(models) <= 0xf0000 and models == data[0x110000:0x110000 + len(models)],
          "speech models differ")
    record = data[0x10d000:0x10d020]
    seq, state, crc = struct.unpack_from("<I20xII", record)
    check(seq == 1 and state == 2 and crc == zlib.crc32(record[:4], 0xffffffff),
          "expected a valid first boot record")
    check(data[0x10e000:0x10e020] == bytes([255]) * 32, "second boot record in use")
    original = data[0x200000:0xe00000]
    image(original, b"1.8.5")
    check(data[0xe00000:0x1a00000] == bytes([255]) * APP_SPAN, "second slot in use")
    print("Original layout, models, boot records and app hash match. Check hardware separately.")
    if readback is not None:
        check(current[0x8000:0x8c00] == table, "partition table changed")
        check(current[0x200000:0xe00000] == original, "original slot changed")
        print("Partition table and entire ota_0 are unchanged. Verify the active slot separately.")
    return original[176:208].hex()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sources", action="store_true", help="check the source tree only")
    mode.add_argument("--backup", type=Path, help="also check an existing private 32 MiB backup")
    parser.add_argument("--readback", type=Path, help="compare the original slot in a new full flash read")
    args = parser.parse_args()
    if args.readback and not args.backup:
        parser.error("--readback requires --backup")
    sources()
    if not args.sources:
        build()
    if args.backup:
        backup(args.backup, args.readback)

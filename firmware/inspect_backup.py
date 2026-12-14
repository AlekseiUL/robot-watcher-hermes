#!/usr/bin/env python3
"""Screen two local ESP32-S3 flash reads before building. Never open a serial port."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import struct
import sys
import zlib

from verify import APP_SPAN, image

SIZE = 32 * 1024 * 1024
# SHA-256 of [0x8000,0x8c00) in upstream v1.8.5_sensecap-watcher.zip.
# This is a public layout constant, not a fingerprint of a user's flash.
TABLE_SHA256 = "48b3463a7410466641da41f465aa46fc4c7e206ad5e7e764cfd32267669d1155"


class Stop(Exception):
    """Static diagnostics only. Never include a path or bytes from flash."""


def load(path):
    if path.resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise Stop("Keep both backups outside this repository.")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise Stop("Use regular files, no devices or symbolic links.")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size != SIZE:
            raise Stop("Expected two full 32 MiB flash reads.")
        if info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise Stop("Use owner-only backups in a private directory.")
        data = stream.read(SIZE + 1)
        if len(data) != SIZE:
            raise Stop("Incomplete or changing backup.")
        return (info.st_dev, info.st_ino), data


def screen(first, second):
    identity, data = load(first)
    other, check = load(second)
    if identity == other:
        raise Stop("Supply two independent reads, not the same file twice.")
    if hashlib.sha256(data).digest() != hashlib.sha256(check).digest():
        raise Stop("Backups differ. Verify the board and repeat the reads.")
    del check
    if hashlib.sha256(data[0x8000:0x8c00]).hexdigest() != TABLE_SHA256:
        raise Stop("Unknown partition layout. Follow the factory or unknown device guide.")
    try:
        image(data[0x200000:0xe00000], b"1.8.5")
    except SystemExit:
        raise Stop("Expected a valid Xiaozhi 1.8.5 image in ota_0.") from None
    if data[0xe00000:0x1a00000] != b"\xff" * APP_SPAN:
        raise Stop("ota_1 is in use. Preserve both slots and identify the active application.")
    record = data[0x10d000:0x10d020]
    seq, state, crc = struct.unpack("<I20xII", record)
    if (seq != 1 or state != 2 or crc != zlib.crc32(record[:4], 0xffffffff)
            or data[0x10e000:0x10e020] != b"\xff" * 32):
        raise Stop("Unexpected boot records. Verify the running slot separately.")
    if data[0x110000:0x200000] == b"\xff" * 0xf0000:
        raise Stop("No speech models detected. Keep the original firmware.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("first", type=Path)
    parser.add_argument("second", type=Path)
    args = parser.parse_args(argv)
    try:
        screen(args.first, args.second)
    except Stop as exc:
        print("STOP.", exc, file=sys.stderr)
        return 1
    except (OSError, RuntimeError, ValueError):
        print("STOP. Cannot read both local backups safely.", file=sys.stderr)
        return 1
    print("CANDIDATE ONLY. Matching reads, expected layout, Xiaozhi 1.8.5, "
          "empty ota_1. Confirm hardware and run verify.py --backup before any update.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Synthetic flash fixtures only. No connection to a device."""
import io
import struct
import unittest
import zlib
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import verify


def old_app():
    # A synthetic header and one opaque segment exercise the image parser.
    app = bytearray(288)
    app[0], app[1], app[12], app[23] = 0xe9, 1, 9, 1
    struct.pack_into("<I", app, 28, 256)
    app[48:53], app[80:87] = b"1.8.5", b"xiaozhi"
    app += bytes(16)
    return app + verify.digest(app)


class BackupTests(unittest.TestCase):
    def test_original_and_rollback_check(self):
        table, models = b"t" * 0xc00, b"test models"
        original = bytearray([255]) * (32 * 1024 * 1024)
        original[0x8000:0x8c00] = table
        original[0x110000:0x110000 + len(models)] = models
        crc = zlib.crc32(struct.pack("<I", 1), 0xffffffff)
        struct.pack_into("<I20xII", original, 0x10d000, 1, 2, crc)
        app = old_app()
        original[0x200000:0x200000 + len(app)] = app
        current = original.copy()
        current[0xe00000] = 0xe9
        files = {"partition-table.bin": table, "srmodels.bin": models,
                 "previous": original, "current": current}
        first, second = Path("previous"), Path("current")
        with patch.object(Path, "read_bytes", lambda path: files[path.name]), \
             patch.object(Path, "stat", return_value=type("Size", (), {"st_size": len(original)})), \
             redirect_stdout(io.StringIO()):
            verify.backup(first, second)
            for target, offset in ((original, 0x8000), (original, 0x110000),
                                   (original, 0x10d01c), (original, 0x10e000),
                                   (original, 0x200064), (original, 0xe00000),
                                   (current, 0x8000), (current, 0x200064)):
                target[offset] ^= 1
                with self.assertRaises(SystemExit):
                    verify.backup(first, second)
                target[offset] ^= 1


if __name__ == "__main__":
    unittest.main()

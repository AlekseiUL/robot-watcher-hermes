"""Only synthetic data, including a reconstructed public partition table."""
import contextlib
import hashlib
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

import inspect_backup as inspect
from test_backup import old_app


def synthetic_read():
    # Reconstruct the pinned partitions/v1/32m.csv, including the IDF checksum entry.
    entries = [
        (1, 2, 0x9000, 0x32000, b"nvsfactory"),
        (1, 2, 0x3b000, 0xd2000, b"nvs"),
        (1, 0, 0x10d000, 0x2000, b"otadata"),
        (1, 1, 0x10f000, 0x1000, b"phy_init"),
        (1, 0x82, 0x110000, 0xf0000, b"model"),
        (0, 0x10, 0x200000, inspect.APP_SPAN, b"ota_0"),
        (0, 0x11, 0xe00000, inspect.APP_SPAN, b"ota_1"),
    ]
    table = b"".join(struct.pack("<HBBII16sI", 0x50aa, *e, 0) for e in entries)
    table += b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(table, usedforsecurity=False).digest()
    data = bytearray([255]) * inspect.SIZE
    data[0x8000:0x8000+len(table)] = table
    data[0x110000] = 7
    crc = zlib.crc32(struct.pack("<I", 1), 0xffffffff)
    struct.pack_into("<I20xII", data, 0x10d000, 1, 2, crc)
    app = old_app()
    data[0x200000:0x200000+len(app)] = app
    return data


class InspectTests(unittest.TestCase):
    def invoke(self, *args):
        capture = io.StringIO()
        with contextlib.redirect_stdout(capture), contextlib.redirect_stderr(capture):
            code = inspect.main(list(map(str, args)))
        self.assertNotIn("private-fixture", capture.getvalue())
        return code, capture.getvalue()

    def test_reject_paths_without_logging(self):
        with tempfile.TemporaryDirectory() as root:
            first = Path(root) / "private-fixture"
            self.assertEqual(self.invoke(first, first)[0], 1)
            first.write_bytes(b"private-fixture")
            second = Path(root) / "link"
            second.symlink_to(first)
            for source in (second, first, Path(__file__)):
                with self.assertRaises(inspect.Stop):
                    inspect.load(source)

    def test_full_read_offline(self):
        with tempfile.TemporaryDirectory() as root:
            first, second = [Path(root) / name for name in ("private-fixture", "copy")]
            contents = synthetic_read()
            for path in (first, second):
                path.write_bytes(contents)
                path.chmod(0o600)
            code, text = self.invoke(first, second)
            self.assertEqual(code, 0, text)
            self.assertIn("CANDIDATE ONLY", text)
            self.assertEqual(self.invoke(first, first)[0], 1)
            second.chmod(0o644)
            self.assertEqual(self.invoke(first, second)[0], 1)
            second.chmod(0o600)
            with second.open("r+b") as f:
                f.write(b"\x00")
            self.assertIn("differ", self.invoke(first, second)[1])
            self.assertEqual(first.read_bytes(), contents)

    def test_fail_closed(self):
        fixture = synthetic_read()
        for offset, reason in ((0x8000, "layout"), (0x200031, "image"), (0x2000f0, "image"),
                               (0xe00000, "in use"), (0x10d01c, "records"), (0x10e000, "records"),
                               (0x110000, "models")):
            with self.subTest(offset=offset):
                old = fixture[offset]
                fixture[offset] = 255 if old != 255 else 0
                with patch.object(inspect, "load", side_effect=[(1, fixture), (2, fixture)]):
                    code, text = self.invoke("first", "second")
                self.assertEqual(code, 1)
                self.assertIn(reason, text)
                fixture[offset] = old


if __name__ == "__main__":
    unittest.main()

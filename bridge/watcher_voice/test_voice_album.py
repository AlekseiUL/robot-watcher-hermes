"""Album tests confined to temporary local projects, using synthetic frame bytes."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import voice_album as v


JPEG = b"\xff\xd8" + b"original with metadata " * 12 + b"\xff\xd9"
SECOND = JPEG.replace(b"original", b"another!")
IDENT = hashlib.sha256(JPEG).hexdigest()[:24]
UNSAFE = (OSError, ValueError)


class AlbumTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.project = self.tmp / "Watcher"
        self.project.mkdir(mode=0o700)
        self.album = v.Album(self.project)
        self.folder = self.project / "photos"
        self.verify = self.enterContext(
            patch("voice_sight.verified", side_effect=lambda data: data)
        )

    def legacy(self, jpeg=JPEG, timestamp=0):
        ident = hashlib.sha256(jpeg).hexdigest()[:24]
        path = self.album.ensure() / f"Watcher-{ident}.jpg"
        path.write_bytes(jpeg)
        path.chmod(0o600)
        os.utime(path, (timestamp, timestamp))
        return path

    def test_empty_read_only_and_ensure(self):
        self.assertEqual(self.album.entries(), [])
        self.assertIsNone(self.album.find(JPEG))
        self.assertFalse(self.folder.exists())
        self.assertEqual(self.album.ensure(), self.folder)
        self.assertEqual(self.album.ensure(), self.folder)
        self.assertEqual(self.folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_store_reuse_and_exact_read(self):
        entry = self.album.store(JPEG)
        self.assertEqual(entry.path.parent, self.folder)
        self.assertEqual(entry.ident, IDENT)
        self.assertEqual(entry.taken.tzinfo.key, v._TZ.key)
        self.assertEqual(entry.path.name, f"Watcher-{entry.taken:%Y-%m-%d_%H-%M-%S-%f}-{IDENT}.jpg")
        self.assertEqual(entry.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(entry.path.stat().st_nlink, 1)
        self.assertEqual(entry.path.read_bytes(), JPEG)
        self.assertEqual(v.Album(self.project).store(JPEG), entry)
        self.assertEqual(self.album.find(JPEG), entry)
        self.assertEqual(self.album.entries(), [entry])
        self.verify.assert_not_called()
        self.assertEqual(self.album.read(entry), JPEG)
        self.verify.assert_called_once_with(JPEG)

    def test_same_shutter_time_same_bytes_are_distinct(self):
        stamp = datetime(2020, 12, 14, 23, 59, 59, 999999, tzinfo=v._TZ)

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return stamp.astimezone(tz)

        with patch.object(v, "datetime", Frozen):
            a = self.album.store(JPEG, fresh=True)
            b = self.album.store(JPEG, fresh=True)
        self.assertNotEqual(a.path, b.path)
        self.assertEqual(b.taken, a.taken + timedelta(microseconds=1))
        self.assertEqual(self.album.entries(), [b, a])
        self.assertEqual(self.album.find(JPEG), b)
        self.assertEqual(self.album.store(JPEG), b)
        self.assertEqual(self.album.read(a), self.album.read(b))
        self.assertEqual(len(list(self.folder.iterdir())), 2)

    def test_legacy_mtime_and_midnight(self):
        ts = datetime(2020, 1, 1, 21, 10, tzinfo=timezone.utc).timestamp()
        old = self.legacy(JPEG, ts)
        other = self.legacy(SECOND, ts - 3)
        a, b = self.album.entries()
        self.assertEqual([a.path, b.path], [old, other])
        self.assertEqual(a.taken.isoformat(), datetime.fromtimestamp(ts, v._TZ).isoformat())
        self.assertEqual(self.album.store(JPEG), a)
        self.assertEqual(self.album.read(a), JPEG)
        new = self.album.store(JPEG, fresh=True)
        os.utime(new.path, (0, 0))
        self.assertEqual(self.album.entries()[0], new)
        self.assertEqual(self.album.find(JPEG), new)

    def test_threads_do_not_duplicate_replays(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            saved = list(pool.map(lambda _: v.Album(self.project).store(JPEG), range(10)))
        self.assertEqual(len(set(saved)), 1)
        self.assertEqual(self.album.entries(), [saved[0]])

    def test_threads_preserve_every_new_frame(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            saved = list(
                pool.map(lambda _: v.Album(self.project).store(JPEG, fresh=True), range(7))
            )
        self.assertEqual(len(set(saved)), 7)
        self.assertEqual(set(self.album.entries()), set(saved))
        self.assertEqual(self.album.store(JPEG), self.album.entries()[0])

    def test_scan_ignores_unfamiliar_files(self):
        self.album.ensure()
        for name in (
            "photo.jpg",
            "Watcher-" + IDENT + ".jpg.tmp",
            ".watcher-bad.part",
            "Watcher-" + IDENT.upper() + ".jpg",
            "Watcher-2020-02-30_12-00-00-123456-" + IDENT + ".jpg",
            "Watcher-xyz.jpg",
        ):
            path = self.folder / name
            path.write_bytes(JPEG)
            path.chmod(0o600)
        (self.folder / ("Watcher-" + "0" * 24 + ".jpg")).mkdir()
        self.assertEqual(self.album.entries(), [])
        self.verify.assert_not_called()

    def test_unsafe_permissions_and_owner(self):
        entry = self.album.store(JPEG)
        entry.path.chmod(0o644)
        self.assertEqual(self.album.entries(), [])
        with self.assertRaises(UNSAFE):
            self.album.read(entry)
        self.folder.chmod(0o755)
        with self.assertRaises(UNSAFE):
            self.album.store(SECOND)
        self.folder.chmod(0o700)
        with patch.object(v.os, "getuid", return_value=os.getuid() + 1), self.assertRaises(UNSAFE):
            self.album.ensure()

    def test_directory_symlink_or_traversal_rejected(self):
        alias = self.tmp / "alias"
        alias.symlink_to(self.project)
        with self.assertRaises(UNSAFE):
            v.Album(alias).store(JPEG)
        with self.assertRaises(UNSAFE):
            v.Album(self.project / ".." / "Watcher").store(JPEG)
        self.folder.symlink_to(self.tmp)
        with self.assertRaises(UNSAFE):
            self.album.store(JPEG)
        self.assertFalse(list(self.tmp.glob("*.jpg")))

    def test_refuse_symlink_hardlink_and_foreign_entry(self):
        entry = self.album.store(JPEG)
        foreign = self.tmp / entry.path.name
        entry.path.rename(foreign)
        with self.assertRaises(UNSAFE):
            self.album.read(replace(entry, path=foreign))
        entry.path.symlink_to(foreign)
        self.assertEqual(self.album.entries(), [])
        with self.assertRaises(UNSAFE):
            self.album.read(entry)
        entry.path.unlink()
        os.link(foreign, entry.path)
        self.assertEqual(self.album.entries(), [])
        with self.assertRaises(UNSAFE):
            self.album.read(entry)
        self.assertEqual(foreign.read_bytes(), JPEG)

    def test_changed_bytes_or_forged_metadata(self):
        entry = self.album.store(JPEG)
        for fake in (
            replace(entry, ident="0" * 24),
            replace(entry, taken=entry.taken - timedelta(days=1)),
        ):
            with self.assertRaises(UNSAFE):
                self.album.read(fake)
        entry.path.write_bytes(SECOND)
        with self.assertRaises(UNSAFE):
            self.album.read(entry)
        with self.assertRaises(UNSAFE):
            self.album.store(JPEG)
        self.assertEqual(entry.path.read_bytes(), SECOND)
        self.verify.assert_not_called()

    def test_decoder_refusal(self):
        entry = self.album.store(JPEG)
        self.verify.side_effect = ValueError("invalid jpeg")
        with self.assertRaises(ValueError):
            self.album.read(entry)

    def test_invalid_sizes(self):
        for bad in (b"", bytearray(JPEG), None, b"X" * (512 * 1024 + 1)):
            with self.assertRaises(ValueError):
                self.album.store(bad)
        self.assertFalse(self.folder.exists())

    def test_interrupted_write_never_publishes_partial_photo(self):
        prior = self.album.store(JPEG)
        for name in ("fsync", "link"):
            with (
                patch.object(v.os, name, side_effect=OSError("disk failure")),
                self.assertRaises(OSError),
            ):
                self.album.store(SECOND)
            self.assertEqual(list(self.folder.iterdir()), [prior.path])
            self.assertEqual(self.album.entries(), [prior])
            self.assertEqual(self.album.read(prior), JPEG)

    def test_reader_rejects_stale_legacy_mtime(self):
        path = self.legacy()
        (entry,) = self.album.entries()
        os.utime(path, (1234, 1234))
        with self.assertRaises(ValueError):
            self.album.read(entry)
        self.assertEqual(self.album.read(self.album.entries()[0]), JPEG)


if __name__ == "__main__":
    unittest.main()

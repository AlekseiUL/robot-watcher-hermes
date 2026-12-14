"""Private local Watcher album. The caller supplies already verified original JPEGs."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
import fcntl
import hashlib
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from zoneinfo import ZoneInfo


_TZ = ZoneInfo(os.environ.get("WATCHER_TIMEZONE") or "UTC")
_FOLDER = "photos"
_STAMP = "%Y-%m-%d_%H-%M-%S-%f"
_NAME = re.compile(
    r"Watcher-(?:([0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}-[0-9]{6})-)?([a-f0-9]{24})\.jpg"
)
_DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_LIMIT = 512 * 1024


@dataclass(frozen=True)
class Entry:
    path: Path
    taken: datetime
    ident: str


def _ident(data):
    if not isinstance(data, bytes) or not 0 < len(data) <= _LIMIT:
        raise ValueError("invalid frame")
    return hashlib.sha256(data).hexdigest()[:24]


def _project(root):
    # Do not resolve arbitrary symlinks. macOS spells /private/tmp and /private/var
    # as /tmp and /var when returning a temporary directory to an application.
    parts = root.parts[1:]
    if sys.platform == "darwin" and parts[:1] in (("tmp",), ("var",)):
        parts = ("private", *parts)
    fd = os.open("/", _DIR)
    try:
        for part in parts:
            child = os.open(part, _DIR, dir_fd=fd)
            os.close(fd)
            fd = child
        meta = os.fstat(fd)
        if meta.st_uid != os.getuid() or meta.st_mode & 0o022:
            raise ValueError("unsafe project")
        return fd
    except BaseException:
        os.close(fd)
        raise


def _safe(meta):
    return (
        stat.S_ISREG(meta.st_mode)
        and meta.st_uid == os.getuid()
        and meta.st_nlink == 1
        and stat.S_IMODE(meta.st_mode) in (0o400, 0o600)
        and 0 < meta.st_size <= _LIMIT
    )


def _write(fd, name, data):
    """Publish only complete bytes. link() fails if the destination already exists."""
    staging = ".watcher-" + secrets.token_hex(16) + ".part"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
    writer = os.open(staging, flags, 0o600, dir_fd=fd)
    try:
        with os.fdopen(writer, "wb") as f:
            if f.write(data) != len(data):
                raise OSError("incomplete photo")
            f.flush()
            os.fsync(f.fileno())
        os.link(staging, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
    finally:
        os.unlink(staging, dir_fd=fd)
    os.fsync(fd)


class Album:
    def __init__(self, root: Path):
        self.root = Path(root)
        if not self.root.is_absolute() or ".." in self.root.parts:
            raise ValueError("absolute project root required")
        self.folder = self.root / _FOLDER

    @contextmanager
    def _open(self, *, create=False):
        project = _project(self.root)
        try:
            if create:
                try:
                    os.mkdir(_FOLDER, mode=0o700, dir_fd=project)
                except FileExistsError:
                    pass
                else:
                    os.fsync(project)
            try:
                fd = os.open(_FOLDER, _DIR, dir_fd=project)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            try:
                meta = os.fstat(fd)
                if meta.st_uid != os.getuid() or stat.S_IMODE(meta.st_mode) != 0o700:
                    raise ValueError("unsafe album")
                # Serialize the lookup + publish pair across voice service and adapter.
                fcntl.flock(fd, fcntl.LOCK_EX if create else fcntl.LOCK_SH)
                yield fd
            finally:
                os.close(fd)
        finally:
            os.close(project)

    def ensure(self) -> Path:
        """Create the private album if absent and verify its ownership and mode."""
        with self._open(create=True):
            return self.folder

    def _entry(self, name, meta):
        match = _NAME.fullmatch(name)
        if not match or not _safe(meta):
            raise ValueError("invalid album item")
        stamp, ident = match.groups()
        taken = (
            datetime.strptime(stamp, _STAMP).replace(tzinfo=_TZ)
            if stamp
            else datetime.fromtimestamp(meta.st_mtime, _TZ)
        )
        return Entry(self.folder / name, taken, ident)

    def _scan(self, fd, ident=None):
        if fd is None:
            return []
        suffix = ident + ".jpg" if ident else ".jpg"
        items = []
        for name in os.listdir(fd):
            if not name.endswith(suffix) or not _NAME.fullmatch(name):
                continue
            try:
                meta = os.stat(name, dir_fd=fd, follow_symlinks=False)
                items.append(self._entry(name, meta))
            except (FileNotFoundError, ValueError, OverflowError):
                continue
        return sorted(items, key=lambda item: (item.taken, item.path.name), reverse=True)

    def entries(self) -> list[Entry]:
        """List safe metadata only. Expensive JPEG decoding happens on read."""
        with self._open() as fd:
            return self._scan(fd)

    def _bytes(self, fd, item):
        if (
            not isinstance(item, Entry)
            or item.path.parent != self.folder
            or not _NAME.fullmatch(item.path.name)
        ):
            raise ValueError("foreign item")
        if fd is None:
            raise FileNotFoundError("missing album")
        name = item.path.name
        before = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if self._entry(name, before) != item:
            raise ValueError("stale item")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(name, flags, dir_fd=fd), "rb") as f:
            opened = os.fstat(f.fileno())
            if not _safe(opened) or not os.path.samestat(before, opened):
                raise ValueError("item changed")
            data = f.read(_LIMIT + 1)
            after = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (
                not _safe(after)
                or not os.path.samestat(opened, after)
                or after.st_mtime_ns != before.st_mtime_ns
                or len(data) != after.st_size
                or _ident(data) != item.ident
            ):
                raise ValueError("unverified frame")
        return data

    def read(self, entry: Entry) -> bytes:
        with self._open() as fd:
            data = self._bytes(fd, entry)
        from voice_sight import verified

        return verified(data)

    def _find(self, fd, ident, jpeg):
        for item in self._scan(fd, ident):
            if self._bytes(fd, item) != jpeg:
                raise ValueError("different frame under same ID")
            return item
        return None

    def find(self, jpeg: bytes) -> Entry | None:
        ident = _ident(jpeg)
        with self._open() as fd:
            return self._find(fd, ident, jpeg)

    def store(self, jpeg: bytes, *, fresh=False) -> Entry:
        """Keep each confirmed shutter event. Reuse prior bytes for a later save."""
        ident = _ident(jpeg)
        with self._open(create=True) as fd:
            if not fresh:
                existing = self._find(fd, ident, jpeg)
                if existing is not None:
                    return existing
            taken = datetime.now(_TZ)
            for _ in range(64):
                name = f"Watcher-{taken.strftime(_STAMP)}-{ident}.jpg"
                try:
                    _write(fd, name, jpeg)
                except FileExistsError:
                    # Identical captures may share a system-clock tick.
                    taken += timedelta(microseconds=1)
                else:
                    break
            else:
                raise FileExistsError("photo name unavailable")
            entry = Entry(self.folder / name, taken, ident)
            if self._bytes(fd, entry) != jpeg:
                raise ValueError("write verification failed")
            return entry

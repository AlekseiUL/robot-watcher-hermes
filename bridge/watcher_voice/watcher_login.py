"""Foreground supervision and optional per-user macOS login startup."""

from __future__ import annotations

from contextlib import contextmanager
import ctypes
import os
from pathlib import Path
import plistlib
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import pairing
import watcher_config as config

LABEL = "local.robot-watcher-hermes.bridge"
SCRIPT = Path(__file__).resolve().parents[1] / "watcher.py"
PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
FLAGS = ("WATCHER_PROFILE_TOOLS", "WATCHER_ENABLE_TEAM", "WATCHER_ENABLE_TELEGRAM")
LOOPBACK = ("127.0.0.1", 8090)


class SetupError(Exception):
    """Only static, non-sensitive error messages may be displayed."""


def _file(value, *, executable=False):
    path = Path(value).expanduser()
    if (
        not path.is_absolute()
        or not path.is_file()
        or (executable and not os.access(path, os.X_OK))
    ):
        raise SetupError("Check the absolute paths of the selected programs and Whisper model.")
    return str(path)  # Keep the virtualenv interpreter's symlink.


def _server():
    value = os.environ.get("WATCHER_WHISPER_SERVER") or shutil.which("whisper-server")
    if not value:
        raise SetupError("Set WATCHER_WHISPER_SERVER to the trusted whisper-server executable.")
    return str(Path(_file(value, executable=True)).resolve(strict=True))


def _executable(pid):
    if sys.platform == "darwin":
        path = ctypes.create_string_buffer(4096)
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid, path, len(path)) < 1:
            raise SetupError("Cannot verify the Whisper executable.")
        return Path(os.fsdecode(path.value)).resolve(strict=True)
    return Path(f"/proc/{pid}/exe").resolve(strict=True)


def _listener():
    """Only accept one IPv4 listener bound exclusively to our loopback address."""
    lsof = shutil.which("lsof", path=PATH)
    if not lsof:
        raise SetupError("Install lsof to verify the Whisper listener.")
    result = subprocess.run(
        [lsof, "-nP", "-a", "-iTCP:8090", "-sTCP:LISTEN", "-Fpun"],
        capture_output=True,
        text=True,
        timeout=4,
    )
    if result.returncode == 1 and not result.stdout and not result.stderr:
        return None
    lines = result.stdout.splitlines()
    pids = [int(line[1:]) for line in lines if re.fullmatch(r"p\d+", line)]
    if (
        result.returncode
        or len(pids) != 1
        or [v for v in lines if v.startswith("u")] != [f"u{os.getuid()}"]
        or [v for v in lines if v.startswith("n")] != ["n127.0.0.1:8090"]
    ):
        raise SetupError("Port 8090 has an unexpected binding or owner.")
    return pids[0]


def verify_listener(pid, executable):
    if pid <= 0 or pid != _listener() or str(_executable(pid)) != executable:
        raise SetupError("Whisper listener changed. Restart the supervised bridge.")


def _available(address):
    try:
        with socket.socket() as probe:
            probe.bind(address)
    except OSError as exc:
        raise SetupError(
            "A required address is unavailable. Check LAN settings and duplicate services."
        ) from exc


def _stop(child):
    if child is not None and child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


@contextmanager
def local_asr():
    """Check a separately started server or own one for the duration of this block."""
    server = _server()
    model = os.environ.get("WATCHER_WHISPER_MODEL")
    child = None
    old = {k: os.environ.get(k) for k in ("WATCHER_ASR_PID", "WATCHER_ASR_EXE")}
    try:
        if model:
            _available(LOOPBACK)
            child = subprocess.Popen(
                [
                    server,
                    "--host",
                    LOOPBACK[0],
                    "--port",
                    str(LOOPBACK[1]),
                    "-m",
                    _file(model),
                    "-l",
                    "ru",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={"HOME": str(Path.home()), "PATH": PATH},
            )
        deadline = time.monotonic() + 60
        while True:
            if child and child.poll() is not None:
                raise SetupError("Whisper stopped. Check the model and executable.")
            pid = _listener()
            if pid:
                break
            if time.monotonic() >= deadline:
                raise SetupError("Whisper did not start on 127.0.0.1:8090 within 60 seconds.")
            time.sleep(0.5)
        verify_listener(child.pid if child else pid, server)
        os.environ.update(WATCHER_ASR_PID=str(pid), WATCHER_ASR_EXE=server)
        yield child
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        _stop(child)


def _supervise():
    cfg = pairing.read_config()
    _available((cfg["host"], cfg["port"]))

    # SIGTERM from launchd must also let the two owned children exit.
    def shutdown(*_):
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, shutdown)
    try:
        with local_asr() as whisper:
            process = subprocess.Popen([sys.executable, "-I", "-B", str(SCRIPT), "serve"])
            try:
                while process.poll() is None:
                    if whisper and whisper.poll() is not None:
                        raise SetupError("Managed Whisper stopped.")
                    time.sleep(1)
                return process.returncode
            finally:
                _stop(process)
    except KeyboardInterrupt:
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous)


def _spec():
    # No inherited shell environment, provider keys, chat details or pairing URL in the plist.
    zone = os.environ.get("WATCHER_TIMEZONE") or "UTC"
    ZoneInfo(zone)
    env = {
        "PATH": PATH,
        "WATCHER_STATE": str(config.STATE),
        "WATCHER_WORKSPACE": str(config.WORKSPACE),
        "WATCHER_HERMES_ROOT": str(config.HERMES_ROOT),
        "WATCHER_RUNTIME": str(config.RUNTIME),
        "WATCHER_PROFILE": config.PROFILE,
        "WATCHER_BOARD": config.BOARD,
        "WATCHER_TIMEZONE": zone,
        "WATCHER_WHISPER_SERVER": _server(),
    }
    for key in FLAGS:
        env[key] = "1" if config.flag(key) else "0"
    for key in ("WATCHER_HERMES_PYTHON", "WATCHER_TTS_PYTHON"):
        env[key] = _file(os.environ.get(key) or sys.executable, executable=True)
    if os.environ.get("WATCHER_WHISPER_MODEL"):
        env["WATCHER_WHISPER_MODEL"] = _file(os.environ["WATCHER_WHISPER_MODEL"])
    return {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-I", "-B", str(SCRIPT), "login", "run"],
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": 30,
        "Umask": 0o077,
    }


def _job_file():
    directory = Path.home() / "Library" / "LaunchAgents"
    for item in (directory.parent, directory):
        try:
            attrs = item.lstat()
        except FileNotFoundError:
            continue
        if (
            not stat.S_ISDIR(attrs.st_mode)
            or attrs.st_uid != os.getuid()
            or attrs.st_mode & 0o022
        ):
            raise SetupError("Unsafe LaunchAgents directory.")
    return directory / (LABEL + ".plist")


def _installed(path):
    try:
        attrs = path.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISREG(attrs.st_mode)
        or attrs.st_uid != os.getuid()
        or attrs.st_nlink != 1
        or attrs.st_mode & 0o077
        or attrs.st_size > 32768
    ):
        raise SetupError("Existing login file is not a private Watcher job.")
    item = plistlib.loads(path.read_bytes())
    if (
        not isinstance(item, dict)
        or item.get("Label") != LABEL
        or item.get("ProgramArguments")
        != [sys.executable, "-I", "-B", str(SCRIPT), "login", "run"]
    ):
        raise SetupError("A different job owns this label. Nothing changed.")
    return item


def _ctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=15)


def _loaded(target, path):
    job = _ctl("print", target)
    if job.returncode:
        if job.returncode == 113 or "Could not find service" in job.stderr:
            return False
        raise SetupError("Cannot inspect the login session. Run as the signed-in desktop user.")
    if "path = " + str(path) not in [line.strip() for line in job.stdout.splitlines()]:
        raise SetupError("Another job has this label. Nothing changed.")
    return True


def _manage(action):
    if sys.platform != "darwin" or os.geteuid() == 0:
        raise SetupError("Login jobs require a non-root macOS desktop session.")
    domain = f"gui/{os.getuid()}"
    target = domain + "/" + LABEL
    path = _job_file()
    installed = _installed(path)
    loaded = _loaded(target, path)
    if loaded and not installed:
        raise SetupError("A loaded service has no matching job file. Nothing changed.")
    if action == "status":
        print("Login job:", "loaded" if loaded else "installed" if installed else "absent")
        return 0
    if action == "disable":
        if loaded and _ctl("bootout", target).returncode:
            raise SetupError("Could not unload the job. Its file was preserved.")
        if installed:
            if _installed(path) != installed:
                raise SetupError("Job file changed. Leaving it in place.")
            path.unlink()
        print("Watcher login job disabled.")
        return 0
    if action != "enable":
        raise SetupError("Unknown login action.")
    spec = _spec()
    if installed:
        if installed != spec or not loaded:
            raise SetupError("Existing job differs or is unloaded. Review and disable it first.")
        print("The same job is already loaded.")
        return 0
    cfg = pairing.read_config()
    _available((cfg["host"], cfg["port"]))
    env = spec["EnvironmentVariables"]
    if "WATCHER_WHISPER_MODEL" in env:
        _available(LOOPBACK)
    else:
        verify_listener(_listener() or 0, env["WATCHER_WHISPER_SERVER"])
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        plistlib.dump(spec, tmp)
        tmp.flush()
        os.link(tmp.name, path)  # atomic create, never replace another file
    if _ctl("bootstrap", domain, str(path)).returncode:
        if not _loaded(target, path) and _installed(path) == spec:
            path.unlink()
        raise SetupError("Bootstrap failed. Check login status before retrying.")
    if not _loaded(target, path):
        raise SetupError("Registration could not be confirmed. Check login status.")
    print("Watcher job loaded. Verify a complete voice turn now and after signing in again.")
    return 0


def add_arguments(parser):
    parser.add_argument(
        "action",
        nargs="?",
        default="preview",
        choices=("preview", "run", "status", "enable", "disable"),
    )


def run(args):
    try:
        if args.action in ("enable", "run") and config.flag("WATCHER_LOCAL_ONLY"):
            raise SetupError("No Hermes profile. Use ./setup.sh --configure.")
        if args.action == "preview":
            print("Foreground or macOS login job. No changes made.")
            print(
                "Whisper:",
                "managed child"
                if os.environ.get("WATCHER_WHISPER_MODEL")
                else "external, same user, verified executable",
                "on 127.0.0.1:8090",
            )
            print(
                "Optional permissions enabled:",
                ", ".join(k for k in FLAGS if config.flag(k)) or "none",
            )
            return 0
        if args.action == "run":
            return _supervise()
        return _manage(args.action)
    except SetupError as exc:
        print(str(exc), file=sys.stderr)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ZoneInfoNotFoundError,
        subprocess.SubprocessError,
        plistlib.InvalidFileException,
    ):
        print("Login command failed. Check private setup and docs/autostart.md.", file=sys.stderr)
    return 1

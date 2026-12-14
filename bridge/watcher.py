#!/usr/bin/env python3
"""Prepare and run a single Watcher bridge. Secrets stay in the terminal."""

import argparse
import getpass
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "watcher_voice"))
import pairing
from watcher_config import STATE, PROFILE_HOME, RUNTIME, WORKSPACE, flag
from warm_silero import _MODEL56, _SHA56


def install_voice(source):
    pairing.private_dir(STATE)
    pairing.private_dir(_MODEL56.parent)
    with tempfile.NamedTemporaryFile(dir=_MODEL56.parent) as tmp:
        with source.open("rb") as f:
            shutil.copyfileobj(f, tmp)
        tmp.flush()
        tmp.seek(0)
        if hashlib.file_digest(tmp, "sha256").hexdigest() != _SHA56:
            raise ValueError("Silero package checksum mismatch")
        os.link(tmp.name, _MODEL56)
    print("Installed voice package after SHA-256 verification.")


def doctor():
    from voice_audio import _opus

    def package():
        with _MODEL56.open("rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() == _SHA56

    def whisper():
        with socket.create_connection(("127.0.0.1", 8090), 1):
            return True

    def interpreter(env, code):
        return (
            subprocess.run(
                [os.environ.get(env) or sys.executable, "-I", "-B", "-c", code],
                capture_output=True,
                timeout=30,
            ).returncode
            == 0
        )

    managed = os.environ.get("WATCHER_WHISPER_MODEL")

    def recognizer():
        if not managed:
            return whisper()
        from watcher_login import _server

        path = Path(managed)
        return _server() and path.is_file() and path.stat().st_size > 0

    checks = [
        (
            "bridge packages",
            lambda: all(importlib.util.find_spec(m) for m in ("aiohttp", "PIL", "httpx", "yaml")),
        ),
        ("libopus", _opus),
        ("ffmpeg", lambda: shutil.which("ffmpeg")),
        ("Silero checksum", package),
        (
            "voice Python",
            lambda: interpreter("WATCHER_TTS_PYTHON", "import torch, soundfile, omegaconf, numpy"),
        ),
        ("Whisper files (managed)" if managed else "Whisper TCP listener", recognizer),
        ("Hermes checkout", lambda: (RUNTIME / "run_agent.py").is_file()),
        ("Hermes profile", lambda: (PROFILE_HOME / "config.yaml").is_file()),
        (
            "Hermes Python",
            lambda: interpreter(
                "WATCHER_HERMES_PYTHON", "import yaml, httpx, openai, PIL, aiohttp"
            ),
        ),
        ("pairing", pairing.read_config),
        ("workspace", WORKSPACE.is_dir),
    ]
    failed = False
    if flag("WATCHER_LOCAL_ONLY"):
        print("Local audio mode. Hermes and device readiness are not checked.")
        checks = [
            (label, check)
            for label, check in checks
            if not label.startswith("Hermes") and label != "pairing"
        ]
    for label, check in checks:
        try:
            ok = bool(check())
        except Exception:
            ok = False
        print("ok     " if ok else "missing", label)
        failed |= not ok
    for key in ("WATCHER_PROFILE_TOOLS", "WATCHER_ENABLE_TEAM", "WATCHER_ENABLE_TELEGRAM"):
        print(key, "on" if flag(key) else "off")
    print("Inventory only. Run self-test for a real audio check.")
    return int(failed)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("doctor", "serve", "show-url"):
        commands.add_parser(name)
    pair = commands.add_parser("pair")
    pair.add_argument("--host", required=True)
    pair.add_argument("--port", type=int, default=18865)
    commands.add_parser("install-voice").add_argument("package", type=Path)
    import voice_preflight
    import watcher_login

    voice_preflight.add_arguments(
        commands.add_parser("self-test", help="Test speech without pairing")
    )
    watcher_login.add_arguments(
        commands.add_parser("login", help="Control foreground or login startup")
    )
    args = parser.parse_args()
    if args.command == "login":
        return watcher_login.run(args)
    if args.command == "self-test":
        # Do not pass diagnostic credentials to the recognizer.
        key = os.environ.pop("WATCHER_TEST_API_KEY", None)
        try:
            with watcher_login.local_asr():
                if key and args.with_hermes:
                    os.environ["WATCHER_TEST_API_KEY"] = key
                return voice_preflight.run(args)
        except watcher_login.SetupError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            if key is not None:
                os.environ["WATCHER_TEST_API_KEY"] = key
    if args.command == "pair":
        if not sys.stdin.isatty():
            raise ValueError("Pair from a private interactive terminal")
        pairing.create(args.host, args.port, getpass.getpass("Watcher station MAC (hidden): "))
        print("Pairing saved. Run show-url privately to configure the device.")
    elif args.command == "show-url":
        if not sys.stdout.isatty():
            raise ValueError("Display the URL in a private terminal")
        print(pairing.url())
    elif args.command == "install-voice":
        install_voice(args.package)
    elif args.command == "doctor":
        return doctor()
    else:
        import direct_voice

        direct_voice.main()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except FileExistsError:
        sys.exit(
            "An installation already exists. Move the existing record aside privately before replacing it."
        )
    except (ValueError, OSError, KeyError, TypeError) as exc:
        sys.exit("Setup failed (" + type(exc).__name__ + "). See docs/setup.md and run doctor.")

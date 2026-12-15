"""Host setup only. No firmware, network credentials, provider login or launchd changes."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
BRIDGE = ROOT / "bridge"
sys.path.insert(0, str(BRIDGE / "watcher_voice"))
from voice_camera_intent import MODEL_FILES  # noqa: E402
from warm_silero import _SHA56  # noqa: E402

CAMERA_BASE = (
    "https://huggingface.co/qdrant/paraphrase-multilingual-MiniLM-L12-v2-onnx-Q/"
    "resolve/faf4aa4225822f3bc6376869cb1164e8e3feedd0/"
)
WHISPER_REV = "96ec4d9823e9d0211944172da35f9f29134af990"
BASE_REV = "5359861c739e955e79d9a303bcbc70fb988958b1"
BASE_SHA = "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe"
SPEECH = ("v5_6_ru.pt", _SHA56, "https://models.silero.ai/models/tts/ru/v5_6_ru.pt")
RECOGNITION = (
    "ggml-base.bin",
    BASE_SHA,
    f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{BASE_REV}/ggml-base.bin",
)
SETTINGS = "host.json"
PREVIOUS = "host.previous.json"
PROFILE_FIELDS = {"profile", "runtime", "hermes_python", "hermes_root"}
FIELDS = {"server", "zone", "version"}
LANG = "ru" if os.environ.get("LANG", "").startswith("ru") else "en"


class Problem(Exception):
    """Only static user-facing messages belong here."""


def text(en, ru):
    return ru if LANG == "ru" else en


def fail(en, ru):
    raise Problem(text(en, ru))


def private_location(path):
    if not path.is_absolute() or path.is_symlink():
        fail("Use an absolute, private directory.", "Укажите абсолютный путь к закрытой папке.")
    path = path.resolve()
    if (
        path == ROOT
        or path.is_relative_to(ROOT)
        or any((part / ".git").exists() for part in (path, *path.parents))
    ):
        fail("Keep WATCHER_STATE outside Git.", "Папка WATCHER_STATE должна быть вне Git.")
    return path


def location():
    return private_location(
        Path(
            os.environ.get("WATCHER_STATE") or Path.home() / ".config/robot-watcher-hermes"
        ).expanduser()
    )


def protect(path, *, create=False):
    if create:
        path.mkdir(parents=True, mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        fail(
            "Use a private directory you own (0700).", "Нужна ваша закрытая папка с правами 0700."
        )
    return path


@contextmanager
def lock(state):
    # Lock the directory, never a path that could replace an existing user file.
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def executable(path):
    return path.is_absolute() and path.is_file() and os.access(path, os.X_OK)


def validate(cfg, *, check_paths=True):
    if not isinstance(cfg, dict) or set(cfg) not in (FIELDS, FIELDS | PROFILE_FIELDS):
        raise ValueError("Invalid host settings")
    if cfg["version"] != 1 or not all(
        isinstance(v, str) and v and not re.search(r"[\x00-\x1f]", v)
        for k, v in cfg.items()
        if k != "version"
    ):
        raise ValueError("Invalid host settings")
    ZoneInfo(cfg["zone"])
    if not Path(cfg["server"]).is_absolute() or (
        check_paths and not executable(Path(cfg["server"]))
    ):
        fail("Check --whisper-server.", "Проверьте путь --whisper-server.")
    if "profile" in cfg:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", cfg["profile"]):
            fail("Use a valid Hermes profile ID.", "Укажите корректное имя профиля Hermes.")
        root, runtime = Path(cfg["hermes_root"]), Path(cfg["runtime"])
        if not root.is_absolute() or not runtime.is_absolute():
            raise ValueError("Absolute paths required")
        home = root if cfg["profile"] == "default" else root / "profiles" / cfg["profile"]
        if check_paths and (
            not (home / "config.yaml").is_file()
            or not (runtime / "run_agent.py").is_file()
            or not executable(Path(cfg["hermes_python"]))
        ):
            fail(
                "Hermes profile, Python or checkout missing. See docs/setup.md.",
                "Не найден профиль, интерпретатор или исходники Hermes. См. docs/setup.ru.md.",
            )
    return cfg


def trusted_settings(path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_size > 8192
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Untrusted host file")


def saved(path, *, check_paths=True):
    trusted_settings(path)
    return validate(json.loads(path.read_text()), check_paths=check_paths)


def atomic(path, cfg):
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(validate(cfg, check_paths=False), stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def bind_identity(state, cfg, *, create=False):
    """A device, photo album and workspace belong to just one profile, even after restore."""
    if "profile" not in cfg:
        return
    root = Path(cfg["hermes_root"])
    name = cfg["profile"]
    home = root if name == "default" else root / "profiles" / name
    digest_id = hashlib.sha256(json.dumps([name, str(home.resolve())]).encode()).hexdigest()
    key = state / ".profile-id"
    if create and not os.path.lexists(key):
        with tempfile.NamedTemporaryFile(dir=state) as tmp:
            tmp.write(digest_id.encode())
            tmp.flush()
            os.link(tmp.name, key)
    if os.path.lexists(key):
        trusted_settings(key)
        if key.read_bytes() == digest_id.encode():
            return
    fail(
        "Use a separate WATCHER_STATE for each Hermes profile.",
        "Для каждого профиля Hermes нужна отдельная папка WATCHER_STATE.",
    )


def restore(state):
    previous = saved(state / PREVIOUS)
    current = state / SETTINGS
    if os.path.lexists(current):
        trusted_settings(current)
        try:
            saved(current, check_paths=False)
        except (ValueError, TypeError, KeyError, ZoneInfoNotFoundError, Problem):
            # Only replace a malformed private settings file on an explicit restore.
            # Preserve the known good previous file instead of swapping in broken data.
            bind_identity(state, previous)
            atomic(current, previous)
            return previous
    bind_identity(state, previous)
    commit(state, previous)
    return previous


def commit(state, cfg):
    validate(cfg)
    dest = state / SETTINGS
    if os.path.lexists(dest):
        previous = saved(dest, check_paths=False)
        bind_identity(state, previous)
        if cfg == previous:
            return
        if os.path.lexists(state / PREVIOUS):
            saved(state / PREVIOUS, check_paths=False)
    bind_identity(state, cfg, create=True)
    if os.path.lexists(dest):
        atomic(state / PREVIOUS, previous)
    atomic(dest, cfg)


def command(argv, error, *, cwd=None, env=None):
    res = subprocess.run(
        [str(s) for s in argv],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        cwd=cwd,
        env=env,
    )
    if res.returncode:
        raise Problem(error)


def check_native(server):
    import ctypes
    import ctypes.util

    lib = ctypes.util.find_library("opus")
    lib = lib or next(
        (
            str(p)
            for p in map(
                Path, ("/opt/homebrew/lib/libopus.0.dylib", "/usr/local/lib/libopus.0.dylib")
            )
            if p.is_file()
        ),
        None,
    )
    if not lib or not shutil.which("ffmpeg") or not shutil.which("lsof"):
        fail(
            "Install ffmpeg, libopus and lsof first. See docs/first-run.md.",
            "Сначала установите ffmpeg, libopus и lsof. См. docs/first-run.ru.md.",
        )
    ctypes.CDLL(lib)
    if not server and not all(shutil.which(p) for p in ("cmake", "git", "c++")):
        fail(
            "Install CMake, Git and a C++ compiler or supply --whisper-server.",
            "Установите CMake, Git и компилятор C++ или укажите --whisper-server.",
        )


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def model(folder, spec, source=None, *, offline=False):
    name, sha, url = spec
    target = folder / name
    if os.path.lexists(target):
        info = target.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or digest(target) != sha
        ):
            raise Problem(
                text(
                    "Unsafe or damaged model. Move aside and retry: ",
                    "Проверьте файл модели и повторите установку: ",
                )
                + name
            )
        return target
    if offline and not source:
        raise Problem(text("Offline file missing: ", "Не найден локальный файл: ") + name)
    with tempfile.NamedTemporaryFile(dir=folder) as f:
        if source:
            if not source.is_file():
                raise Problem(text("File missing: ", "Не найден файл: ") + name)
            with source.open("rb") as src:
                shutil.copyfileobj(src, f)
            f.flush()
        else:
            print(text("Downloading ", "Загрузка ") + name, flush=True)
            command(
                [
                    "curl",
                    "-q",
                    "-fsSL",
                    "--proto",
                    "=https",
                    "--proto-redir",
                    "=https",
                    "--max-time",
                    "1200",
                    "--retry",
                    "2",
                    "-o",
                    f.name,
                    url,
                ],
                text(
                    "Download failed. Retry or supply local files.",
                    "Загрузка не удалась. Повторите или укажите локальные файлы.",
                ),
            )
        if digest(Path(f.name)) != sha:
            raise Problem(text("Wrong SHA-256: ", "Не совпала сумма SHA-256: ") + name)
        os.link(f.name, target)
    return target


def environment(state, wheels=None):
    requirements = [BRIDGE / "requirements.txt", BRIDGE / "requirements-voice.txt"]
    env = state / "host-env"
    exe = env / "bin/python"
    stamp = env / ".watcher-ready"
    revision = hashlib.sha256(b"".join(p.read_bytes() for p in requirements)).hexdigest()
    if os.path.lexists(env):
        protect(env)
        if not (env / ".watcher-owned").is_file() or (env / ".watcher-owned").is_symlink():
            fail(
                "Refusing to modify an unknown Python environment.",
                "Не буду изменять неизвестное окружение Python.",
            )
    else:
        protect(env, create=True)
        (env / ".watcher-owned").touch(exist_ok=False)
    if not executable(exe):
        command(
            [sys.executable, "-I", "-m", "venv", env],
            text("Install Python venv support.", "Установите модуль venv для Python."),
        )
    probe = [
        exe,
        "-I",
        "-B",
        "-c",
        "import aiohttp, httpx, PIL, yaml, torch, soundfile, omegaconf, numpy",
    ]
    if stamp.is_file() and not stamp.is_symlink() and stamp.read_text() == revision:
        if not subprocess.run(probe, capture_output=True).returncode:
            return exe
    packages(exe, requirements, wheels)
    command(
        probe,
        text(
            "Python package check failed. See docs/first-run.md.",
            "Ошибка проверки Python. См. docs/first-run.ru.md.",
        ),
    )
    if stamp.is_symlink():
        raise ValueError
    stamp.write_text(revision)
    return exe


def packages(exe, requirements, wheels):
    print(
        text(
            "Installing isolated Python packages…",
            "Устанавливаю пакеты Python в отдельное окружение…",
        ),
        flush=True,
    )
    cmd = [
        exe,
        "-I",
        "-m",
        "pip",
        "--isolated",
        "--require-virtualenv",
        "--disable-pip-version-check",
        "install",
        "--no-input",
    ]
    if wheels:
        cmd.extend(["--no-index", "--only-binary=:all:", "--find-links", wheels.resolve()])
    for file in requirements:
        cmd.extend(["-r", file])
    command(
        cmd,
        text(
            "Package installation failed. Check Python, wheels or network, then retry.",
            "Ошибка установки пакетов. Проверьте Python, локальные пакеты или сеть и повторите.",
        ),
    )


def camera_intent(state, args):
    """Install and probe the local encoder in the wizard's bridge environment only."""
    source = args.camera_model_dir
    if args.offline and not (args.wheelhouse and source):
        fail(
            "Offline camera setup needs --wheelhouse and --camera-model-dir.",
            "Для установки без сети нужны --wheelhouse и --camera-model-dir.",
        )
    if any(p and not p.is_dir() for p in (source, args.wheelhouse)):
        raise ValueError
    env = protect(state / "host-env")
    exe = env / "bin/python"
    if (
        not (env / ".watcher-owned").is_file()
        or (env / ".watcher-owned").is_symlink()
        or not (env / "pyvenv.cfg").is_file()
        or (env / "bin").is_symlink()
        or not executable(exe)
    ):
        fail(
            "Use an existing wizard installation. See docs/camera.md.",
            "Нужна установка через мастер. См. docs/camera.ru.md.",
        )
    folder = protect(state / "camera-model-v1", create=True)
    for name, sha in MODEL_FILES.items():
        spec = (name, sha, CAMERA_BASE + name)
        model(folder, spec, source / name if source else None, offline=args.offline)
    packages(exe, [BRIDGE / "requirements-camera.txt"], args.wheelhouse)
    command(
        [
            exe,
            "-I",
            "-B",
            "-c",
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from voice_camera_intent import warm; sys.exit(warm() is None)",
            BRIDGE / "watcher_voice",
        ],
        text(
            "Local camera model check failed. See docs/camera.md.",
            "Не удалось загрузить модель на компьютере. См. docs/camera.ru.md.",
        ),
        env={**os.environ, "WATCHER_STATE": str(state)},
    )
    print(text("Local camera intent model ready.", "Локальная модель команд камеры готова."))


def build_server(state):
    dest = state / ("whisper-" + WHISPER_REV[:10])
    exe = dest / "build/bin/whisper-server"
    if os.path.lexists(dest):
        protect(dest)
        if executable(exe) and (dest / ".watcher-ready").read_text() == WHISPER_REV:
            return exe
        fail(
            "Refusing to overwrite a Whisper build.",
            "Существующую сборку Whisper перезаписывать нельзя.",
        )
    print(
        text(
            "Building whisper-server from pinned source…",
            "Собираю whisper-server из зафиксированной версии…",
        ),
        flush=True,
    )
    err = text(
        "Whisper build failed. Check Git, CMake and the compiler or supply --whisper-server.",
        "Сборка Whisper не удалась. Проверьте Git, CMake и компилятор или укажите --whisper-server.",
    )
    # Static ggml/whisper linkage keeps the server relocatable after staging.
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        cwd = Path(tmp)
        for args in (
            ["init", "-q"],
            [
                "fetch",
                "--quiet",
                "--no-tags",
                "--depth=1",
                "https://github.com/ggml-org/whisper.cpp.git",
                WHISPER_REV,
            ],
            ["checkout", "--quiet", "--detach", WHISPER_REV],
        ):
            command(
                ["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", *args],
                err,
                cwd=cwd,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            )
        command(
            [
                "cmake",
                "-S",
                ".",
                "-B",
                "build",
                "-DCMAKE_BUILD_TYPE=Release",
                "-DGGML_METAL=OFF",
                "-DBUILD_SHARED_LIBS=OFF",
                "-DWHISPER_BUILD_SERVER=ON",
                "-DWHISPER_BUILD_TESTS=OFF",
                "-DWHISPER_BUILD_EXAMPLES=ON",
            ],
            err,
            cwd=cwd,
        )
        command(
            ["cmake", "--build", "build", "--target", "whisper-server", "-j", "4"], err, cwd=cwd
        )
        command([cwd / "build/bin/whisper-server", "--help"], err, cwd=cwd)
        (cwd / ".watcher-ready").write_text(WHISPER_REV)
        cwd.rename(dest)
    return exe


def prompt(label, default=""):
    value = input(label + (f" [{default}]" if default else "") + " ").strip()
    return value or default


def absolute(raw):
    path = Path(raw).expanduser()
    if not path.is_absolute() or "\n" in raw:
        fail("Use an absolute path.", "Укажите абсолютный путь.")
    return path


def profile_config(args, interactive):
    profile = args.profile
    if interactive and profile is None:
        profile = prompt(
            text(
                "Existing Hermes profile ID (Enter to try local audio only):",
                "Имя существующего профиля Hermes (Enter для проверки без агента):",
            )
        )
    if not profile:
        return {}
    root = absolute(args.hermes_root) if args.hermes_root else Path.home() / ".hermes"
    choices = (root / "hermes-agent", root / "runtime/current")
    runtime = next((p for p in choices if (p / "run_agent.py").is_file()), choices[0])
    if args.runtime:
        runtime = absolute(args.runtime)
    elif interactive:
        runtime = absolute(
            prompt(text("Hermes source directory", "Папка исходников Hermes"), str(runtime))
        )
    candidates = (runtime / "venv/bin/python", runtime / ".venv/bin/python")
    exe = next((item for item in candidates if executable(item)), candidates[0])
    if args.hermes_python:
        exe = absolute(args.hermes_python)
    elif interactive:
        exe = absolute(prompt(text("Hermes Python", "Python окружения Hermes"), str(exe)))
    return dict(
        hermes_root=str(root), profile=profile, runtime=str(runtime), hermes_python=str(exe)
    )


def describe(cfg):
    print(
        text(
            "Saved locally. Hardware, microphone and real delivery remain unverified.",
            "Настройки сохранены локально. Устройство, микрофон и доставка не проверены.",
        )
    )
    print(
        text("Check local audio without a device:", "Проверка звука без устройства:"),
        "./watcher self-test",
    )
    if "profile" not in cfg:
        print(
            text(
                "Hermes is off. To connect an existing profile use ./setup.sh --configure",
                "Hermes отключён. Для подключения профиля используйте ./setup.sh --configure",
            )
        )
    else:
        print(
            text(
                "Profile files found. Model response has not been tested.",
                "Файлы профиля найдены. Ответ модели ещё не проверен.",
            )
        )
        print(
            text(
                "Next: review firmware/start.md before pairing.",
                "Далее откройте firmware/start.ru.md до привязки.",
            )
        )


def seed_workspace(state):
    workspace = state / "workspace"
    if os.path.lexists(workspace):
        protect(workspace)
        return
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        src = ROOT / "examples/workspace"
        for file in src.rglob("*"):
            if file.is_symlink():
                raise ValueError("Unsafe example")
            if file.is_file() and (file.name == "team.json" or file.suffix == ".md"):
                target = Path(tmp) / file.relative_to(src)
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                shutil.copyfile(file, target)
        Path(tmp).rename(workspace)


def install(args, state):
    global LANG
    interactive = not args.install
    if interactive and not sys.stdin.isatty():
        fail(
            "Use an interactive terminal, --plan or --install.",
            "Нужен терминал, --plan или --install.",
        )
    exists = os.path.lexists(state / SETTINGS)
    if exists:
        if args.camera_model_dir:
            fail(
                "For an existing installation use --camera-intent with --camera-model-dir.",
                "Для готовой установки используйте --camera-intent вместе с --camera-model-dir.",
            )
        protect(state)
        current = saved(state / SETTINGS, check_paths=not args.configure)
        bind_identity(state, current)
        if not args.configure:
            if (
                args.local_only
                and "profile" in current
                or args.profile is not None
                and args.profile != current.get("profile")
                or args.timezone is not None
                and args.timezone != current["zone"]
                or any((args.hermes_root, args.hermes_python, args.runtime, args.whisper_server))
            ):
                fail(
                    "Settings differ. Use --configure or a separate WATCHER_STATE.",
                    "Настройки отличаются. Используйте --configure или другую папку WATCHER_STATE.",
                )
            for spec in (SPEECH, RECOGNITION):
                model(protect(state / "models"), spec, offline=True)
            if not executable(protect(state / "host-env") / "bin/python"):
                raise ValueError
            protect(state / "workspace")
            print(
                text(
                    "Reusing existing configuration. To edit, use --configure.",
                    "Использую сохранённые параметры. Для изменения укажите --configure.",
                )
            )
            describe(current)
            return
    if args.configure and not exists:
        fail("Run setup first.", "Сначала запустите установку.")
    if not exists and os.path.lexists(state / "pairing.json"):
        fail(
            "Existing manual pairing found. Choose a new WATCHER_STATE.",
            "Здесь уже есть ручная привязка. Выберите новую папку WATCHER_STATE.",
        )
    if interactive:
        lang = prompt("Language / Язык (en, ru)", LANG)
        if lang not in ("en", "ru"):
            raise ValueError
        LANG = lang
    zone = args.timezone or (current["zone"] if exists else "UTC")
    if interactive:
        zone = prompt(text("Photo time zone (IANA)", "Часовой пояс фотографий (IANA)"), zone)
    ZoneInfo(zone)
    if exists and not interactive and args.profile is None and not args.local_only:
        profile = {k: current[k] for k in PROFILE_FIELDS if k in current}
    elif args.local_only:
        profile = {}
    else:
        profile = profile_config(args, interactive)
    server = args.whisper_server or (
        current["server"] if exists else shutil.which("whisper-server")
    )
    if server:
        server = str(absolute(server).resolve(strict=True))
        if not executable(Path(server)):
            raise ValueError
    if exists:
        if (
            interactive
            and prompt(
                text("Save this configuration? Type SAVE.", "Сохранить настройки? Введите SAVE.")
            )
            != "SAVE"
        ):
            fail("Cancelled.", "Отменено.")
        with lock(state):
            cfg = dict(server=server, zone=zone, version=1, **profile)
            commit(state, cfg)
        describe(cfg)
        return
    if args.offline and (
        not args.wheelhouse or not args.silero or not args.whisper_model or not server
    ):
        fail(
            "Offline mode needs a wheelhouse, both models and whisper-server.",
            "Без сети нужны папка с пакетами, обе модели и whisper-server.",
        )
    if args.wheelhouse and not args.wheelhouse.is_dir():
        raise ValueError
    check_native(server)
    if profile:
        # Check identity, paths and profile existence before downloading any inputs.
        validate(dict(version=1, zone=zone, server=server or sys.executable, **profile))
    if interactive:
        print(
            text(
                "Files stay outside Git. No pairing, launch agents or device updates.",
                "Файлы останутся вне Git. Привязка, автозапуск и прошивка не меняются.",
            )
        )
        if not args.offline:
            print(
                text(
                    "Allow downloads of Python packages, Silero, MiniLM (~252 MB), Whisper and its source as needed.",
                    "Понадобятся пакеты Python, Silero, MiniLM (около 252 МБ), Whisper и при необходимости его исходники.",
                )
            )
        if (
            prompt(text("Type INSTALL to proceed.", "Для продолжения введите INSTALL."))
            != "INSTALL"
        ):
            fail("Cancelled.", "Отменено.")
    protect(state, create=True)
    with lock(state):
        if os.path.lexists(state / SETTINGS):
            raise ValueError
        models = protect(state / "models", create=True)
        model(models, SPEECH, args.silero, offline=args.offline)
        model(models, RECOGNITION, args.whisper_model, offline=args.offline)
        environment(state, args.wheelhouse)
        if not args.offline or args.camera_model_dir:
            camera_intent(state, args)
        server = server or str(build_server(state))
        command(
            [server, "--help"],
            text("Cannot run whisper-server.", "Не удалось запустить whisper-server."),
        )
        cfg = dict(version=1, server=server, zone=zone, **profile)
        seed_workspace(state)
        commit(state, cfg)
    describe(cfg)


def launch(state, argv):
    if not argv or argv in (["--help"], ["-h"]):
        print("""./watcher [--profile-tools] [--team] [--telegram] [--board NAME] COMMAND
  doctor                         Check installation / Проверить установку
  self-test [--play]              Local audio / Локальный тест звука
  self-test --with-hermes         Model request, may cost money / Возможна оплата
  pair --host LAN_IP              Private pairing / Привязать устройство
  show-url                        Secret URL / Секретный адрес
  start                           Foreground service / Запуск в терминале
  login preview|enable|status|disable
See docs/first-run.md / Инструкция в docs/first-run.ru.md""")
        return
    if "--" in argv:
        fail("Unexpected argument separator.", "Неожиданный разделитель параметров.")
    protect(state)
    maintenance = argv[:2] in (["login", "status"], ["login", "disable"])
    cfg = saved(state / SETTINGS, check_paths=not maintenance)
    # Optional permissions must be given explicitly on this command, never inherited.
    options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    for option in ("profile-tools", "team", "telegram"):
        options.add_argument("--" + option, action="store_true")
    options.add_argument("--board")
    options.add_argument("command", nargs=argparse.REMAINDER)
    opts = options.parse_args(argv)
    argv = opts.command or ["--help"]
    if argv[0] in ("start", "serve"):
        argv = ["login", "run", *argv[1:]]
    active = argv[:2] in (["login", "enable"], ["login", "run"])
    bind_identity(state, cfg)
    # Approve complete local commands, including their arguments, before starting Python.
    local = argv in (
        ["doctor"],
        ["self-test"],
        ["self-test", "--play"],
        ["login"],
        ["login", "preview"],
        ["login", "status"],
        ["login", "disable"],
    )
    if "profile" not in cfg and (
        not local or opts.profile_tools or opts.team or opts.telegram or opts.board
    ):
        fail(
            "No Hermes profile. Use ./setup.sh --configure.",
            "Профиль Hermes не подключён. Используйте ./setup.sh --configure.",
        )
    env = {
        key: os.environ[key]
        for key in ("HOME", "LANG", "PATH", "TMPDIR", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME")
        if key in os.environ
    }
    if opts.profile_tools:
        env["WATCHER_PROFILE_TOOLS"] = "1"
    if opts.team:
        env["WATCHER_ENABLE_TEAM"] = "1"
    if opts.telegram:
        env["WATCHER_ENABLE_TELEGRAM"] = "1"
    if opts.board:
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", opts.board):
            raise ValueError
        env["WATCHER_BOARD"] = opts.board
    if (
        argv[0] == "self-test"
        and "--with-hermes" in argv
        and "WATCHER_TEST_API_KEY" in os.environ
    ):
        env["WATCHER_TEST_API_KEY"] = os.environ["WATCHER_TEST_API_KEY"]
    exe = protect(state / "host-env") / "bin/python"
    env.update(
        WATCHER_STATE=str(state),
        WATCHER_WORKSPACE=str(
            state / "workspace" if maintenance else protect(state / "workspace")
        ),
        WATCHER_TTS_PYTHON=str(exe),
        WATCHER_TIMEZONE=cfg["zone"],
        WATCHER_WHISPER_SERVER=cfg["server"],
        WATCHER_WHISPER_MODEL=str(state / "models" / RECOGNITION[0]),
    )
    if "profile" in cfg:
        env.update(
            WATCHER_PROFILE=cfg["profile"],
            WATCHER_HERMES_ROOT=cfg["hermes_root"],
            WATCHER_RUNTIME=cfg["runtime"],
            WATCHER_HERMES_PYTHON=cfg["hermes_python"],
        )
    if "profile" not in cfg:
        env["WATCHER_LOCAL_ONLY"] = "1"
    if active or argv[0] == "self-test":
        for spec in (SPEECH, RECOGNITION):
            model(protect(state / "models"), spec, offline=True)
    os.execve(exe, [str(exe), "-I", "-B", str(BRIDGE / "watcher.py"), *argv], env)


def main(argv):
    global LANG
    os.umask(0o077)
    if argv[:1] == ["--run"]:
        return launch(location(), argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--plan", action="store_true", help="Show the plan without creating files")
    modes.add_argument("--restore", action="store_true", help="Restore previous wizard settings")
    modes.add_argument(
        "--camera-intent",
        action="store_true",
        help="Add the local camera model to an existing installation. Permits downloads unless --offline.",
    )
    modes.add_argument(
        "--configure", action="store_true", help="Change a saved profile or time zone"
    )
    parser.add_argument(
        "--install",
        action="store_true",
        help="Noninteractive installation. Permits downloads unless --offline.",
    )
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--lang", choices=("en", "ru"), default=LANG)
    parser.add_argument("--timezone")
    agent = parser.add_mutually_exclusive_group()
    agent.add_argument("--profile")
    agent.add_argument(
        "--local-only", action="store_true", help="Install without a Hermes profile"
    )
    parser.add_argument("--hermes-root")
    parser.add_argument("--runtime")
    parser.add_argument("--hermes-python")
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--whisper-server")
    parser.add_argument("--silero", type=Path)
    parser.add_argument("--whisper-model", type=Path)
    parser.add_argument(
        "--camera-model-dir",
        type=Path,
        help="Local folder with model_optimized.onnx and tokenizer.json",
    )
    args = parser.parse_args(argv)
    LANG = args.lang
    state = location()
    if args.plan:
        print(
            text(
                "Private Python environment, verified Silero 5.6 and Whisper base, local whisper-server, example notes. Online installation includes MiniLM (~252 MB) for camera commands. Uses an existing Hermes profile only if selected. No system install or board access.",
                "Отдельное окружение Python, проверенные модели Silero 5.6 и Whisper base, локальный whisper-server и вымышленные заметки. При установке из сети загружается MiniLM для команд камеры (около 252 МБ). Существующий профиль Hermes подключается по выбору. Систему и робота не меняю.",
            )
        )
        return
    if args.camera_intent:
        if any(
            v is not False and v is not None
            for k, v in vars(args).items()
            if k not in ("camera_intent", "camera_model_dir", "wheelhouse", "offline", "lang")
        ):
            fail(
                "Use --camera-intent separately from host setup.",
                "Запускайте --camera-intent отдельно от настройки компьютера.",
            )
        if not os.path.lexists(state / SETTINGS):
            fail("Run setup first.", "Сначала запустите установку.")
        with lock(protect(state)):
            bind_identity(state, saved(state / SETTINGS, check_paths=False))
            camera_intent(state, args)
        return
    if args.restore:
        if any(
            v is not False and v is not None
            for k, v in vars(args).items()
            if k not in ("restore", "lang")
        ):
            fail("Use --restore by itself.", "Запускайте --restore отдельно от других команд.")
        with lock(protect(state)):
            describe(restore(state))
        return
    install(args, state)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Problem as exc:
        sys.exit(str(exc))
    except (EOFError, KeyboardInterrupt):
        sys.exit(text("Cancelled.", "Отменено."))
    except (
        ValueError,
        TypeError,
        KeyError,
        OSError,
        ZoneInfoNotFoundError,
        subprocess.SubprocessError,
    ) as exc:
        sys.exit(
            text(
                "Check your paths, private permissions and time zone. See docs/first-run.md.",
                "Проверьте пути, права на закрытую папку и часовой пояс. См. docs/first-run.ru.md.",
            )
            + " ("
            + type(exc).__name__
            + ")"
        )

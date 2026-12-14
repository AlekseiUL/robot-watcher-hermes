"""Installation-specific paths. No secrets, live network addresses or personal defaults."""

import os
from pathlib import Path
import re


def flag(name: str) -> bool:
    return os.environ.get(name) == "1"


def location(name, default):
    value = Path(os.environ.get(name) or default).expanduser()
    if not value.is_absolute():
        raise ValueError(f"{name} must be an absolute path")
    return value.resolve()


def identifier(name, default):
    value = os.environ.get(name, default)
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value):
        raise ValueError(f"Invalid {name}")
    return value


STATE = location("WATCHER_STATE", Path.home() / ".config/robot-watcher-hermes")
WORKSPACE = location("WATCHER_WORKSPACE", STATE / "workspace")
HERMES_ROOT = location("WATCHER_HERMES_ROOT", Path.home() / ".hermes")
PROFILE = identifier("WATCHER_PROFILE", "watcher")
PROFILE_HOME = HERMES_ROOT if PROFILE == "default" else HERMES_ROOT / "profiles" / PROFILE
BOARD = identifier("WATCHER_BOARD", "watcher-team")
AGENT_NAME = "Hermes"
RUNTIME = location("WATCHER_RUNTIME", HERMES_ROOT / "hermes-agent")

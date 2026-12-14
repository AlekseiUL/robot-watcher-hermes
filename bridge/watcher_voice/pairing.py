"""A local pairing record for one board on one trusted IPv4 LAN."""

import hashlib
import ipaddress
import json
import os
import re
import secrets
import stat
from watcher_config import STATE, WORKSPACE

RECORD = STATE / "pairing.json"


def private_dir(directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    attrs = directory.lstat()
    if not stat.S_ISDIR(attrs.st_mode) or attrs.st_uid != os.getuid() or attrs.st_mode & 0o077:
        raise ValueError("Expected an owner-only state directory (mode 0700)")


def validate(cfg):
    addr = ipaddress.IPv4Address(cfg["host"])
    if not any(
        addr in ipaddress.IPv4Network(net)
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    ) or addr.packed[-1] in (0, 255):
        raise ValueError("Use the server's private LAN IPv4 address on a /24")
    if type(cfg["port"]) is not int or not 1024 <= cfg["port"] <= 65535:
        raise ValueError("Port must be between 1024 and 65535")
    if not re.fullmatch("[a-f0-9]{64}", cfg["device"]) or not re.fullmatch(
        "[A-Za-z0-9_-]{32,80}", cfg["pair"]
    ):
        raise ValueError("Invalid pairing data")
    return cfg


def create(host, port, device_id):
    mac = device_id.strip().lower().replace("-", ":")
    if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
        raise ValueError("Expected the station MAC as six colon-separated hex pairs")
    cfg = validate(
        dict(
            host=host,
            port=port,
            pair=secrets.token_urlsafe(32),
            device=hashlib.sha256(mac.encode("ascii")).hexdigest(),
        )
    )
    private_dir(STATE)
    WORKSPACE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(RECORD, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(cfg, f)


def read_config():
    private_dir(STATE)
    with os.fdopen(os.open(RECORD, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        attrs = os.fstat(f.fileno())
        if (
            not stat.S_ISREG(attrs.st_mode)
            or attrs.st_uid != os.getuid()
            or attrs.st_mode & 0o077
            or attrs.st_size > 2048
        ):
            raise ValueError("Expected an owner-only pairing record")
        return validate(json.load(f))


def url():
    cfg = read_config()
    return "http://{host}:{port}/xiaozhi/ota/{pair}/".format(**cfg)

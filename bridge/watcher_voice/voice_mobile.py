"""Optional loopback origin for a private tunnel. No provisioning routes."""

from dataclasses import dataclass
import json
import logging
import os
import re
import stat

from aiohttp import web

LOG = logging.getLogger("watcher.direct")
LOOPBACK = "127.0.0.1"
VOICE_PATH = "/xiaozhi/v1/"


@dataclass(frozen=True, repr=False)
class Mobile:
    hostname: str
    token: str
    port: int


def load_mobile(state):
    """Invalid or missing settings leave the service in LAN-only mode."""
    try:
        fd = os.open(state / "mobile.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        LOG.warning("mobile disabled: cannot open private settings")
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600
                or info.st_uid != os.geteuid()
                or info.st_size > 2048
            ):
                raise ValueError
            data = handle.read(2049)
            if len(data) > 2048:
                raise ValueError
            body = json.loads(data)
        if not isinstance(body, dict) or set(body) != {"hostname", "token", "port"}:
            raise ValueError
        host, token, port = body["hostname"], body["token"], body["port"]
        if (
            not isinstance(host, str)
            or len(host) > 253
            or "." not in host
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in host.split(".")
            )
            or host.split(".")[-1].isdigit()
            or not isinstance(token, str)
            or not re.fullmatch(r"[0-9a-f]{64}", token)
            or type(port) is not int
            or not 1024 <= port <= 65535
        ):
            raise ValueError
        return Mobile(host, token, port)
    except (ValueError, OSError, TypeError, RecursionError):
        LOG.warning("mobile disabled: invalid private settings or permissions")
        return None


def home_ssid(raw):
    """Accept only the SSID in a paired board's LAN provisioning report."""
    try:
        report = json.loads(raw)
        board = report.get("board") if isinstance(report, dict) else None
        ssid = board.get("ssid") if isinstance(board, dict) else None
        if (
            isinstance(ssid, str)
            and 0 < len(ssid.encode("utf-8")) <= 32
            and not any(ord(c) < 32 or ord(c) == 127 for c in ssid)
        ):
            return ssid
    except (ValueError, RecursionError):
        pass
    return None


def mobile_app(config, voice, cameras):
    @web.middleware
    async def origin(request, handler):
        # Forwarded headers never determine the peer, host or camera URL.
        if (
            request.remote != LOOPBACK
            or request.headers.getall("Host", []) != [config.hostname]
            or "Origin" in request.headers
            or "Content-Encoding" in request.headers
            or request.query_string
            or request.raw_path != request.path
        ):
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(
        client_max_size=32768, middlewares=[origin], handler_args={"auto_decompress": False}
    )
    app.router.add_get(VOICE_PATH, voice, allow_head=False)
    cameras.install(app)
    return app


def attach_origin(service):
    """Run both listeners on the same event loop with one active session."""

    async def lifespan(_app):
        runner = web.AppRunner(service.mobile_app, access_log=None, shutdown_timeout=2)
        try:
            await runner.setup()
            site = web.TCPSite(runner, LOOPBACK, service.mobile.port)
            try:
                await site.start()
            except OSError:
                LOG.warning("mobile disabled: loopback listener unavailable")
            else:
                service.mobile_ready = True
                LOG.info("mobile loopback ready")
            yield
        finally:
            service.mobile_ready = False
            await runner.cleanup()

    service.app.cleanup_ctx.append(lifespan)

"""One requested JPEG over Xiaozhi 1.8.5 MCP. No camera polling or persistence.

Wire format: 78/xiaozhi-esp32, tag v1.8.5, main/mcp_server.cc and
main/boards/sensecap-watcher/sscma_camera.cc (SscmaCamera::Explain).
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import ipaddress
import logging
import re
import secrets

from aiohttp import web
from aiohttp.helpers import parse_mimetype

_LOG = logging.getLogger("watcher.direct")
_PATH = "/xiaozhi/vision/v1/"
_TOOL = "self.camera.take_photo"
_VERSION = "2024-11-05"
_MAX_JPEG = 512 * 1024
_CAPTURE_TIMEOUT = 9


class CameraError(RuntimeError):
    pass


def _jpeg(data):
    # Run decoding off the audio event loop. The board sends a single plain JPEG.
    from PIL import Image

    eoi = data.rfind(b"\xff\xd9")
    if (
        not data.startswith(b"\xff\xd8\xff")
        or eoi < 2
        or b"\xff\xd8" in data[2:]
        or b"\xff\xd9" in data[:eoi]
        or len(data) - eoi > 66
    ):
        _LOG.warning(
            "camera jpeg envelope rejected bytes=%d start=%d end=%d tail=%d",
            len(data),
            data.find(b"\xff\xd8"),
            eoi,
            len(data) - eoi - 2,
        )
        raise ValueError("expected one JPEG")
    if len(data) > eoi + 2:
        _LOG.info("camera removed padding bytes=%d", len(data) - eoi - 2)
        data = data[: eoi + 2]
    with Image.open(io.BytesIO(data), formats=("JPEG",)) as image:
        if max(image.size) > 2048 or image.width * image.height > 2048 * 1536:
            raise ValueError("invalid dimensions")
        image.load()
    return data


async def _read_upload(request, challenge):
    # Match the two fields actually emitted by the Watcher. Reading the raw
    # stream avoids request.post()'s temporary file and preserves the OTA cap.
    content = parse_mimetype(request.headers.get("Content-Type", ""))
    boundary = content.parameters.get("boundary")
    if (
        request.content_type != "multipart/form-data"
        or not boundary
        or not boundary.isascii()
        or len(boundary) > 70
        or "Content-Encoding" in request.headers
    ):
        raise ValueError("bad content type")
    marker = b"--" + boundary.encode("ascii")
    limit = _MAX_JPEG + 4096
    if (request.content_length or 0) > limit:
        raise ValueError("too large")
    body = bytearray()
    async for part in request.content.iter_chunked(16384):
        if len(body) + len(part) > limit:
            raise ValueError("too large")
        body.extend(part)
    fields = {}
    parts = bytes(body).split(marker)
    if len(parts) != 4 or parts[0].strip() or parts[-1].strip() != b"--":
        _LOG.warning("camera boundary rejected parts=%d length=%d", len(parts), len(body))
        raise ValueError("unexpected parts")
    for part in parts[1:-1]:
        header, sep, value = part.lstrip(b"\r\n").partition(b"\r\n\r\n")
        field = re.search(rb'(?i)(?:^|;)\s*name="?(\w+)"?', header)
        if not sep or not field or len(header) > 1024 or not value.endswith(b"\r\n"):
            raise ValueError("invalid field")
        name = field[1].lower()
        if name == b"question":
            key = "question"
        elif name in (b"file", b"image", b"photo") and re.search(
            rb"(?im)^content-type:\s*image/jpe?g\s*$", header
        ):
            key = "image"
        else:
            _LOG.warning("camera unknown multipart field")
            raise ValueError("invalid field")
        if key in fields:
            raise ValueError("duplicate field")
        fields[key] = value[:-2]
    if not hmac.compare_digest(fields.get("question", b"").strip(), challenge.encode("ascii")):
        _LOG.warning("camera mismatched ticket")
        raise ValueError("invalid challenge")
    data = fields["image"]
    if len(data) > _MAX_JPEG:
        raise ValueError("too large")
    return await asyncio.to_thread(_jpeg, data)


class CameraServer:
    """One authenticated voice connection at a time, like direct_voice.Service."""

    def __init__(self, cfg, network, *, https_host=None):
        self.https_host = https_host
        self.cfg = cfg
        self.network = network
        self.device = cfg["device"]
        self.active = None

    @property
    def url(self):
        if self.https_host:
            return f"https://{self.https_host}{_PATH}"
        return f"http://{self.cfg['host']}:{self.cfg['port']}{_PATH}"

    def install(self, app):
        app.router.add_post(_PATH, self._upload)

    def session(self, send, peer_ip, client_id=None):
        peer = ipaddress.ip_address(peer_ip)
        if peer not in self.network:
            raise CameraError("invalid peer")
        if self.active:
            self.active.close()
        self.active = _CameraSession(self, send, peer, client_id)
        return self.active

    async def _upload(self, request):
        session = self.active
        headers = request.headers
        device = headers.get("Device-Id", "").lower()
        client = headers.get("Client-Id")
        if (
            not session
            or not session.pending
            or session.pending.done()
            or session.claimed
            or request.remote != str(session.peer)
            or "Origin" in headers
            or request.query_string
            or any(
                len(headers.getall(k, [])) > 1
                for k in ("Authorization", "Client-Id", "Device-Id", "Content-Type")
            )
            or not device
            or not device.isascii()
            or not hmac.compare_digest(hashlib.sha256(device.encode()).hexdigest(), self.device)
            or (client and session.client_id and client != session.client_id)
            or not hmac.compare_digest(
                headers.get("Authorization", "").encode("utf8", "replace"),
                b"Bearer " + session.token.encode(),
            )
        ):
            raise web.HTTPForbidden()
        # Reserve before the first await. A failed/late POST cannot satisfy a
        # subsequent command, even over the same WebSocket.
        _LOG.info("camera upload accepted for validation")
        session.claimed = True
        pending = session.pending
        try:
            frame = await asyncio.wait_for(_read_upload(request, session.challenge), 5)
        except Exception as exc:
            _LOG.warning("camera payload rejected %s", type(exc).__name__)
            if not pending.done():
                pending.set_result(None)
            raise web.HTTPBadRequest() from None
        if pending.done() or pending is not session.pending or session is not self.active:
            raise web.HTTPForbidden()
        _LOG.info("camera verified single JPEG")
        pending.set_result(frame)
        return web.json_response(
            {"success": True, "result": "ok"}, headers={"Cache-Control": "no-store"}
        )


class _CameraSession:
    def __init__(self, server, send, peer, client_id):
        self.server, self.send, self.peer, self.client_id = server, send, peer, client_id
        self.token = secrets.token_urlsafe(32)
        self.stage = "new"
        self.discovered = asyncio.Event()
        self.pending = None
        self.claimed = False
        self.challenge = None
        self.call_id = None

    async def start(self):
        """Called after hello. Only announce a private upload endpoint here."""
        if self.stage != "new":
            return
        self.stage = "initialize"
        await self.send(
            "mcp",
            payload={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": _VERSION,
                    "clientInfo": {"name": "watcher-hermes", "version": "1"},
                    "capabilities": {"vision": {"url": self.server.url, "token": self.token}},
                },
            },
        )

    async def handle(self, cmd):
        payload = cmd.get("payload")
        if (
            cmd.get("type") != "mcp"
            or not isinstance(payload, dict)
            or payload.get("jsonrpc") != "2.0"
            or "method" in payload
            or type(payload.get("id")) is not int
        ):
            return
        rid = payload["id"]
        result = payload.get("result") if "error" not in payload else None
        if self.stage == "initialize" and rid == 1:
            if not isinstance(result, dict) or result.get("protocolVersion") != _VERSION:
                self.close()
                return
            self.stage = "list"
            await self.send(
                "mcp", payload={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}
            )
        elif self.stage == "list" and rid == 2:
            tools = result.get("tools") if isinstance(result, dict) else None
            if not isinstance(tools, list) or not any(
                isinstance(t, dict) and t.get("name") == _TOOL for t in tools
            ):
                self.close()
                return
            self.stage = "ready"
            self.discovered.set()
        elif rid == self.call_id and self.pending and not self.pending.done():
            # The firmware can only return from Explain AFTER the HTTP exchange.
            # An RPC reply without an accepted POST is a failure, even if it
            # contains nominally successful text. Never retry a camera call.
            _LOG.info("camera RPC ended before upload, claimed=%s", self.claimed)
            self.pending.set_result(None)

    async def capture(self):
        """The only operation issuing tools/call. One explicit turn, one POST."""
        if self.stage in ("closed", "new") or self.pending:
            raise CameraError("camera unavailable")
        try:
            await asyncio.wait_for(self.discovered.wait(), 2)
        except asyncio.TimeoutError:
            raise CameraError("camera discovery timeout") from None
        if self.stage != "ready" or self.pending:
            raise CameraError("camera unavailable")
        self.pending = asyncio.get_running_loop().create_future()
        self.claimed = False
        self.call_id = 3 + secrets.randbelow(2**30)
        # The device logs question, so only send an opaque per-command ID.
        # This binds the POST to this request even after an earlier timeout.
        self.challenge = secrets.token_hex(16)
        try:
            async with asyncio.timeout(_CAPTURE_TIMEOUT):
                await self.send(
                    "mcp",
                    payload={
                        "jsonrpc": "2.0",
                        "id": self.call_id,
                        "method": "tools/call",
                        "params": {"name": _TOOL, "arguments": {"question": self.challenge}},
                    },
                )
                frame = await self.pending
            if not frame or self.stage != "ready":
                raise CameraError("no verified frame")
            return frame
        except asyncio.TimeoutError:
            raise CameraError("camera timeout") from None
        finally:
            self.pending.cancel()
            self.pending = self.call_id = self.challenge = None

    def close(self):
        self.stage = "closed"
        self.token = ""
        self.discovered.set()
        if self.pending and not self.pending.done():
            self.pending.set_result(None)
        if self.server.active is self:
            self.server.active = None

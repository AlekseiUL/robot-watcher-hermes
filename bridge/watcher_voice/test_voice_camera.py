"""Network-free Watcher wire tests with synthetic pixels and aiohttp mocks."""

import asyncio
import hashlib
import io
import ipaddress
import unittest
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from PIL import Image

from voice_camera import CameraServer, CameraError

_DEVICE = "watcher-camera-fixture"
# TEST-NET-1 is used only as mock request metadata. No socket is opened.
_PEER = "192.0.2.20"
_CLIENT = "camera-test-client"
_TOOL = "self.camera.take_photo"
_PATH = "/xiaozhi/vision/v1/"


class Chunks:
    def __init__(self, content):
        self.data = content

    async def iter_chunked(self, n):
        for pos in range(0, len(self.data), min(1231, n)):
            yield self.data[pos : pos + min(1231, n)]


class CameraTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        cfg = dict(
            host="192.0.2.10", port=8123, device=hashlib.sha256(_DEVICE.encode()).hexdigest()
        )
        self.server = CameraServer(cfg, ipaddress.ip_network("192.0.2.0/24"))
        self.app = web.Application(client_max_size=32768)
        self.server.install(self.app)
        self.sent = []
        self.started = asyncio.Event()

        async def send(kind, **fields):
            self.assertEqual(kind, "mcp")
            payload = fields["payload"]
            self.sent.append(payload)
            if payload["method"] == "tools/call":
                self.assertEqual(payload["params"]["name"], _TOOL)
                self.started.set()

        self.send = send
        self.session = self.server.session(send, _PEER, _CLIENT)
        self.addCleanup(self.session.close)
        await asyncio.wait_for(self.session.start(), 1)
        vision = self.sent[0]["params"]["capabilities"]["vision"]
        self.assertEqual(vision["url"], "http://192.0.2.10:8123" + _PATH)
        self.auth = "Bearer " + vision["token"]
        buf = io.BytesIO()
        Image.new("RGB", (60, 36), "green").save(buf, format="JPEG")
        self.jpeg = buf.getvalue()

    async def reply(self, ident, result):
        await self.session.handle(
            {"type": "mcp", "payload": {"jsonrpc": "2.0", "id": ident, "result": result}}
        )

    async def discover(self, tool=_TOOL):
        await self.reply(1, {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}})
        await self.reply(2, {"tools": [{"name": tool}]})

    async def start_capture(self):
        self.started.clear()
        task = asyncio.create_task(self.session.capture())
        self.addCleanup(task.cancel)
        await asyncio.wait_for(self.started.wait(), 1)
        return task

    async def post(
        self, data=None, question=None, peer=_PEER, headers=None, content_type="image/jpeg"
    ):
        if question is None:
            question = self.sent[-1].get("params", {}).get("arguments", {}).get("question", "")
        meta = {
            "Content-Type": "multipart/form-data; boundary=----ESP32_CAMERA_BOUNDARY",
            "Device-Id": _DEVICE,
            "Client-Id": _CLIENT,
            "Authorization": self.auth,
            "Transfer-Encoding": "chunked",
        }
        for k, v in (headers or {}).items():
            if v is None:
                meta.pop(k)
            else:
                meta[k] = v
        body = (
            b'------ESP32_CAMERA_BOUNDARY\r\nContent-Disposition: form-data; name="question"\r\n\r\n'
            + question.encode()
            + b"\r\n------ESP32_CAMERA_BOUNDARY\r\n"
            b'Content-Disposition: form-data; name="file"; filename="camera.jpg"\r\n'
            b"Content-Type: "
            + content_type.encode()
            + b"\r\n\r\n"
            + (self.jpeg if data is None else data)
            + b"\r\n------ESP32_CAMERA_BOUNDARY--\r\n"
        )
        transport = Mock()
        transport.get_extra_info.return_value = (peer, 5000)
        req = make_mocked_request(
            "POST",
            _PATH,
            headers=meta,
            payload=Chunks(body),
            transport=transport,
            client_max_size=32768,
            app=self.app,
        )
        route = await self.app.router.resolve(req)
        try:
            return (await route.handler(req)).status
        except web.HTTPException as exc:
            return exc.status

    async def test_handshake_is_passive_and_only_invokes_camera_on_demand(self):
        await self.session.start()
        await self.discover()
        await self.session.handle(
            {
                "type": "mcp",
                "payload": {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "other"},
                },
            }
        )
        self.assertEqual([x["method"] for x in self.sent], ["initialize", "tools/list"])
        self.assertEqual(await self.post(), 403)
        task = await self.start_capture()
        with self.assertRaises(CameraError):
            await self.session.capture()
        self.assertEqual(await self.post(), 200)
        self.assertEqual(await task, self.jpeg)
        self.assertEqual(await self.post(), 403)
        self.assertEqual(len(self.sent), 3)

    async def test_no_camera_no_call(self):
        await self.discover("self.get_device_status")
        with self.assertRaises(CameraError):
            await self.session.capture()
        self.assertEqual(len(self.sent), 2)

    async def test_headers_and_remote_must_match(self):
        await self.discover()
        task = await self.start_capture()
        self.assertEqual(await self.post(peer="192.0.2.21"), 403)
        for key, value in [
            ("Authorization", None),
            ("Authorization", "Bearer wrong"),
            ("Device-Id", "wrong"),
            ("Device-Id", None),
            ("Client-Id", "wrong"),
            ("Origin", "http://not-the-device"),
        ]:
            self.assertEqual(await self.post(headers={key: value}), 403)
        self.assertEqual(await self.post(headers={"Client-Id": None}), 200)
        self.assertEqual(await task, self.jpeg)

    async def test_one_failed_upload_burns_the_ticket(self):
        await self.discover()
        for details in (
            {"data": self.jpeg + self.jpeg},
            {"data": b"\xff\xd8\xffbad\xff\xd9"},
            {"data": b"X" * (512 * 1024 + 1)},
            {"content_type": "image/png"},
            {"headers": {"Content-Encoding": "gzip"}},
            {"question": "stale-id"},
        ):
            task = await self.start_capture()
            self.assertEqual(await self.post(**details), 400)
            self.assertEqual(await self.post(), 403)
            with self.assertRaises(CameraError):
                await task

    async def test_firmware_sized_image_exceeds_ota_limit(self):
        await self.discover()
        # A legal JPEG COM marker large enough to exceed the OTA request cap.
        data = (
            self.jpeg[:2] + b"\xff\xfe" + (39002).to_bytes(2, "big") + b"x" * 39000 + self.jpeg[2:]
        )
        task = await self.start_capture()
        self.assertEqual(await self.post(data=data), 200)
        self.assertEqual(await task, data)

    async def test_capture_discards_alignment(self):
        await self.discover()
        task = await self.start_capture()
        self.assertEqual(await self.post(data=self.jpeg + b"\x00\x00\x00"), 200)
        self.assertEqual(await task, self.jpeg)

    async def test_timeout_or_negative_rpc_never_retries(self):
        await self.discover()
        with patch("voice_camera._CAPTURE_TIMEOUT", 0.01), self.assertRaises(CameraError):
            await self.session.capture()
        self.assertEqual(await self.post(), 403)
        task = await self.start_capture()
        await self.reply(self.sent[-1]["id"], {"isError": True})
        with self.assertRaises(CameraError):
            await task
        self.assertEqual(len(self.sent), 4)

    async def test_disconnect_cancels_and_revokes_token(self):
        await self.discover()
        task = await self.start_capture()
        self.session.close()
        with self.assertRaises(CameraError):
            await task
        self.assertEqual(await self.post(), 403)
        self.session = self.server.session(self.send, _PEER)
        self.addCleanup(self.session.close)
        await self.session.start()
        new_auth = "Bearer " + self.sent[-1]["params"]["capabilities"]["vision"]["token"]
        self.assertNotEqual(new_auth, self.auth)
        await self.discover()
        task = await self.start_capture()
        self.assertEqual(await self.post(), 403)
        self.assertEqual(await self.post(headers={"Authorization": new_auth}), 200)
        self.assertEqual(await task, self.jpeg)


if __name__ == "__main__":
    unittest.main()

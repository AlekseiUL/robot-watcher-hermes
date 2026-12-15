"""Offline provisioning and loopback tunnel tests with synthetic credentials and JPEG."""

import asyncio
import hashlib
import io
import json
from pathlib import Path
import secrets
import socket
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import ClientSession, FormData, WSServerHandshakeError
from aiohttp.test_utils import TestServer, unused_port
from PIL import Image

import direct_voice as voice
from voice_camera import _PATH
from voice_mobile import LOOPBACK, VOICE_PATH, home_ssid, load_mobile


def fixture(root, **changes):
    data = dict(hostname="watcher.example.org", token=secrets.token_hex(32), port=18866)
    data.update(changes)
    path = root / "mobile.json"
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    return path


class Settings(unittest.TestCase):
    def test_optional_and_private(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertIsNone(load_mobile(root))
        path = fixture(root)
        valid = load_mobile(root)
        self.assertEqual(valid.port, 18866)
        self.assertNotIn(valid.token, repr(valid))
        with self.assertLogs(voice.LOG, level="WARNING") as logs:
            path.chmod(0o644)
            self.assertIsNone(load_mobile(root))
            for change in (
                dict(hostname="host.example/path"),
                dict(hostname="host.example:443"),
                dict(hostname=LOOPBACK),
                dict(token="x" * 64),
                dict(token="a" * 63),
                dict(port=80),
                dict(port=True),
                dict(port=65536),
                dict(extra=1),
            ):
                fixture(root, **change)
                self.assertIsNone(load_mobile(root))
            path.write_text("invalid json")
            self.assertIsNone(load_mobile(root))
            fixture(root).rename(root / "settings")
            path.symlink_to("settings")
            self.assertIsNone(load_mobile(root))
        self.assertNotIn(valid.token, str(logs.output))
        self.assertNotIn(valid.hostname, str(logs.output))

    def test_only_a_valid_board_ssid(self):
        def report(ssid):
            return json.dumps({"board": {"ssid": ssid}}).encode()

        self.assertEqual(home_ssid(report(" Тест ")), " Тест ")
        self.assertEqual(home_ssid(report("а" * 16)), "а" * 16)
        for invalid in ("", "а" * 17, "\n", "\ud800", False, None, {}):
            self.assertIsNone(home_ssid(report(invalid)))
        for body in (b"", b"bad", b'{"ssid":"outside-board"}', b"[]"):
            self.assertIsNone(home_ssid(body))


class MobileOrigin(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = dict(
            host=LOOPBACK,
            pair=secrets.token_urlsafe(24),
            device=hashlib.sha256(b"demo-board").hexdigest(),
        )
        self.headers = {"Device-Id": "demo-board", "Client-Id": "demo-client"}
        self.agent = AsyncMock()
        self.client = ClientSession(trust_env=False)
        self.addAsyncCleanup(self.client.close)

    async def asyncTearDown(self):
        self.agent.ask.assert_not_awaited()

    async def start(self, **changes):
        fixture(self.home, port=unused_port(), **changes)
        await self.serve()
        self.assertTrue(self.service.mobile_ready)
        config = self.service.mobile
        self.remote = f"http://{LOOPBACK}:{config.port}"
        self.origin = {**self.headers, "Host": config.hostname}
        self.auth = {"Authorization": "Bearer " + config.token}
        self.home_auth = {"Authorization": "Bearer " + self.service.token}

    async def serve(self):
        self.service = voice.Service(
            self.cfg, self.agent, AsyncMock(), AsyncMock(), mobile=load_mobile(self.home)
        )
        self.lan = TestServer(self.service.app, host=LOOPBACK)
        await self.lan.start_server(access_log=None)
        self.addAsyncCleanup(self.lan.close)
        self.cfg["port"] = self.lan.port

    async def provision(self):
        report = {"application": {"version": "1.8.6"}, "board": {"ssid": "demo-network"}}
        async with self.client.post(
            self.lan.make_url(self.service.route), headers=self.headers, json=report
        ) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers["Cache-Control"], "no-store")
            response = await r.json()
            self.assertEqual(set(response), {"server_time", "websocket"})
            self.assertEqual(response["websocket"]["home_ssid"], "demo-network")
            return response["websocket"]

    async def blocked(self, url, headers, status=403):
        with self.assertRaises(WSServerHandshakeError) as failure:
            await self.client.ws_connect(url, headers=headers)
        self.assertEqual(failure.exception.status, status)

    async def test_default_before_upgrade_has_no_mobile_credentials(self):
        await self.serve()
        self.assertIsNone(self.service.mobile_app)
        self.assertEqual(set(await self.provision()), {"home_ssid", "url", "token", "version"})

    async def test_occupied_port_does_not_break_lan_or_publish_away_url(self):
        with socket.socket() as occupied:
            occupied.bind((LOOPBACK, 0))
            occupied.listen()
            fixture(self.home, port=occupied.getsockname()[1])
            with self.assertLogs(voice.LOG, level="WARNING"):
                await self.serve()
            self.assertFalse(self.service.mobile_ready)
            self.assertNotIn("away_url", await self.provision())

    async def test_provisioning_only_on_paired_lan_post(self):
        await self.start()
        url = self.lan.make_url(self.service.route)
        ws = await self.provision()
        self.assertEqual(ws["away_url"], "wss://" + self.service.mobile.hostname + VOICE_PATH)
        self.assertTrue(ws["away_token"] == self.service.mobile.token)
        self.assertTrue(ws["token"] == self.service.token)
        async with self.client.get(url, headers=self.headers) as r:
            self.assertFalse({"away_url", "away_token"} & (await r.json())["websocket"].keys())
        async with self.client.post(url, headers={"Device-Id": "unknown"}) as r:
            self.assertEqual(r.status, 403)
        for verb in (self.client.get, self.client.post):
            async with verb(
                self.remote + self.service.route, headers={**self.origin, **self.auth}
            ) as r:
                self.assertEqual(r.status, 404)

    async def test_refuse_wrong_key_host_and_device(self):
        await self.start()
        url = self.remote + VOICE_PATH
        for invalid in (
            {},
            self.home_auth,
            {"Authorization": "Bearer invalid"},
            {**self.auth, "Device-Id": "unknown"},
            {**self.auth, "Origin": "https://example.org"},
            {
                **self.auth,
                "Host": "wrong.example.org",
                "X-Forwarded-Host": self.service.mobile.hostname,
            },
            {**self.auth, "Host": self.service.mobile.hostname + ":443"},
        ):
            await self.blocked(url, {**self.origin, **invalid})
        await self.blocked(url + "?extra=1", {**self.origin, **self.auth})
        await self.blocked(url, [*self.origin.items(), *self.auth.items(), *self.home_auth.items()])
        await self.blocked(self.lan.make_url(VOICE_PATH), {**self.headers, **self.auth})

    async def test_shared_session_and_single_use_upload(self):
        await self.start()
        ws = await self.client.ws_connect(
            self.remote + VOICE_PATH, headers={**self.origin, **self.auth}
        )
        self.addAsyncCleanup(ws.close)
        await ws.send_json(dict(type="hello", features=dict(mcp=True)))
        self.assertEqual((await ws.receive_json(timeout=2))["type"], "hello")
        init = (await ws.receive_json(timeout=2))["payload"]
        vision = init["params"]["capabilities"]["vision"]
        self.assertEqual(vision["url"], "https://" + self.service.mobile.hostname + _PATH)
        self.assertFalse(vision["token"] == self.service.mobile.token)
        await self.blocked(self.lan.make_url(VOICE_PATH), {**self.headers, **self.home_auth}, 409)
        await self.blocked(self.remote + VOICE_PATH, {**self.origin, **self.auth}, 409)

        async def respond(rid, result):
            await ws.send_json(dict(type="mcp", payload=dict(jsonrpc="2.0", id=rid, result=result)))

        await respond(
            1,
            dict(
                protocolVersion=init["params"]["protocolVersion"], serverInfo=dict(version="1.8.7")
            ),
        )
        self.assertEqual((await ws.receive_json(timeout=2))["payload"]["method"], "tools/list")
        await respond(2, dict(tools=[dict(name="self.camera.take_photo")]))
        session = self.service.mobile_cameras.active
        await asyncio.wait_for(session.discovered.wait(), 1)
        pending = asyncio.create_task(session.capture())
        call = (await ws.receive_json(timeout=2))["payload"]
        question = call["params"]["arguments"]["question"]
        data = io.BytesIO()
        Image.new("RGB", (32, 32), "green").save(data, format="JPEG")
        jpeg = data.getvalue()
        auth = {**self.origin, "Authorization": "Bearer " + vision["token"]}

        async def upload(url, headers):
            form = FormData()
            form.add_field("question", question)
            form.add_field("file", jpeg, filename="sample.jpg", content_type="image/jpeg")
            async with self.client.post(url, headers=headers, data=form) as r:
                return r.status

        target = self.remote + _PATH
        self.assertEqual(await upload(target, {**self.origin, **self.auth}), 403)
        self.assertEqual(await upload(target, {**auth, "Host": "wrong.example.org"}), 403)
        self.assertEqual(await upload(target, {**auth, "Device-Id": "unknown"}), 403)
        self.assertEqual(await upload(self.lan.make_url(_PATH), auth), 403)
        self.assertEqual(await upload(target, auth), 200)
        self.assertEqual(await asyncio.wait_for(pending, 2), jpeg)
        self.assertEqual(await upload(target, auth), 403)
        await ws.close()
        for _ in range(100):
            if not self.service.active:
                break
            await asyncio.sleep(0.01)
        self.assertIsNone(self.service.mobile_cameras.active)
        home = await self.client.ws_connect(
            self.lan.make_url(VOICE_PATH), headers={**self.headers, **self.home_auth}
        )
        self.addAsyncCleanup(home.close)
        await home.send_json(dict(type="hello", features=dict(mcp=True)))
        await home.receive_json(timeout=2)
        init = (await home.receive_json(timeout=2))["payload"]
        self.assertEqual(
            init["params"]["capabilities"]["vision"]["url"], str(self.lan.make_url(_PATH))
        )
        await self.blocked(self.remote + VOICE_PATH, {**self.origin, **self.auth}, 409)
        await home.close()

    async def test_187_echo_control_and_extra_playout_only_away(self):
        for away in (False, True):
            ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
            dialog = voice.Conversation(ws, self.agent, AsyncMock(), AsyncMock(), away=away)
            self.addCleanup(dialog.decoder.close)
            dialog.screen.handle(
                "initialize",
                dict(jsonrpc="2.0", id=1, result=dict(serverInfo=dict(version="1.8.7"))),
            )
            self.assertEqual(dialog.screen.firmware, "1.8.7")
            queue = asyncio.Queue()
            queue.put_nowait(("Фраза.", [b"frame"], None))
            queue.put_nowait(None)
            sleep = AsyncMock()
            with (
                patch.object(voice, "time", SimpleNamespace(monotonic=lambda: 0.0)),
                patch.object(voice, "asyncio", SimpleNamespace(sleep=sleep)),
            ):
                await dialog._transmit(queue, 0.0)
            self.assertAlmostEqual(
                sleep.await_args.args[0],
                voice.FRAME_SECONDS + voice.DRAIN_MARGIN + (0.50 if away else 0.0),
            )
            with patch.object(dialog, "abort", AsyncMock()) as abort:
                await dialog.command(dict(type="abort", reason="wake_word_detected"))
                abort.assert_not_awaited()
                await dialog.command(dict(type="abort"))
                abort.assert_awaited_once()
            await dialog.abort()

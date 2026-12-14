import hashlib, unittest
from aiohttp import ClientSession, WSServerHandshakeError, WSMsgType
from aiohttp.test_utils import TestServer
import direct_voice as v
from voice_audio import encode_frames
from unittest.mock import AsyncMock


class SessionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.headers = {"Device-Id": "test-board"}
        self.cfg = {
            "host": "127.0.0.1",
            "pair": "test-pairing-only",
            "device": hashlib.sha256(b"test-board").hexdigest(),
        }
        self.agent = AsyncMock()
        self.agent.ask.return_value = "Тест"
        self.stt = AsyncMock(return_value="Вопрос")
        self.tts = AsyncMock(return_value=bytes(2880))
        self.s = v.Service(self.cfg, self.agent, self.stt, self.tts)
        self.serv = TestServer(self.s.app)
        await self.serv.start_server()
        self.cfg["port"] = self.serv.port
        self.client = ClientSession()

    async def asyncTearDown(self):
        await self.client.close()
        await self.serv.close()

    async def connect(self):
        async with self.client.post(
            self.serv.make_url(self.s.route), headers=self.headers, json={}
        ) as r:
            self.assertEqual(r.status, 200)
            data = await r.json()
            self.assertEqual(set(data), {"websocket", "server_time"})
        ws = await self.client.ws_connect(
            data["websocket"]["url"],
            headers={**self.headers, "Authorization": "Bearer " + data["websocket"]["token"]},
        )
        await ws.send_json(
            {"type": "hello", "audio_params": {"format": "opus", "sample_rate": 16000}}
        )
        self.assertEqual((await ws.receive_json(timeout=2))["audio_params"]["sample_rate"], 24000)
        return ws

    async def test_authorization(self):
        async with self.client.post(
            self.serv.make_url(self.s.route), headers={"Device-Id": "other"}
        ) as r:
            self.assertEqual(r.status, 403)
        with self.assertRaises(WSServerHandshakeError):
            await self.client.ws_connect(self.serv.make_url("/xiaozhi/v1/"), headers=self.headers)

    async def test_auto_twice(self):
        import math, array

        ws = await self.connect()
        raw = array.array(
            "h", (int(8500 * math.sin(2 * math.pi * i / 80)) for i in range(12000))
        ).tobytes()
        for _ in range(2):
            await ws.send_json({"type": "listen", "state": "start", "mode": "auto"})
            for p in encode_frames(raw + bytes(28000), rate=16000):
                await ws.send_bytes(p)
            n = 0
            while True:
                m = await ws.receive(timeout=3)
                if m.type == WSMsgType.BINARY:
                    n += 1
                elif m.type == WSMsgType.TEXT:
                    if m.json().get("state") == "stop":
                        break
                else:
                    self.fail("closed")
            self.assertGreater(n, 0)
        self.assertEqual(self.agent.ask.await_count, 2)
        self.agent.ask.assert_awaited_with("Вопрос")
        await ws.close()

    async def test_cancel(self):
        ws = await self.connect()
        await ws.send_json({"type": "listen", "state": "start", "mode": "manual"})
        for p in encode_frames(bytes(12000), rate=16000):
            await ws.send_bytes(p)
        await ws.send_json({"type": "listen", "state": "stop"})
        while True:
            if (await ws.receive_json(timeout=2)).get("state") == "start":
                break
        await ws.send_json({"type": "abort"})
        while True:
            m = await ws.receive(timeout=2)
            if m.type == WSMsgType.TEXT and m.json().get("state") == "stop":
                break
        await ws.close()

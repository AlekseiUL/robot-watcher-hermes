"""One loopback Watcher session with real MCP framing, Opus and mocked speech."""

import hashlib
import unittest
from unittest.mock import AsyncMock

from aiohttp import ClientSession, WSMsgType
from aiohttp.test_utils import TestServer

from direct_voice import Service
from voice_audio import encode_frames


class DisplaySocket(unittest.IsolatedAsyncioTestCase):
    async def test_screen_success_error_then_conversation(self):
        device = "display-test-board"
        cfg = dict(
            host="127.0.0.1",
            pair="loopback-only",
            device=hashlib.sha256(device.encode()).hexdigest(),
        )
        agent = AsyncMock()
        agent.ask.return_value = "Я здесь."
        stt = AsyncMock(
            side_effect=[
                "Гермес, включи тёмную тему",
                "Поставь яркость экрана на 65 процентов",
                "Гермес, ты здесь?",
            ]
        )
        tts = AsyncMock(return_value=bytes(2880))
        service = Service(cfg, agent, stt, tts)
        async with TestServer(service.app) as board, ClientSession() as client:
            cfg["port"] = board.port
            headers = {"Device-Id": device, "Authorization": "Bearer " + service.token}
            async with client.ws_connect(board.make_url("/xiaozhi/v1/"), headers=headers) as ws:
                await ws.send_json(
                    {
                        "type": "hello",
                        "features": {"mcp": True},
                        "audio_params": {"format": "opus", "sample_rate": 16000},
                    }
                )
                hello = await ws.receive_json(timeout=2)
                self.assertEqual(hello["type"], "hello")

                async def respond(payload, **body):
                    await ws.send_json(
                        {
                            "type": "mcp",
                            "session_id": hello["session_id"],
                            "payload": {"jsonrpc": "2.0", "id": payload["id"], **body},
                        }
                    )

                tools = [
                    {"name": name}
                    for name in (
                        "self.screen.set_theme",
                        "self.screen.set_brightness",
                        "self.camera.take_photo",
                    )
                ]
                for method, result in [
                    (
                        "initialize",
                        {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}},
                    ),
                    ("tools/list", {"tools": tools}),
                ]:
                    message = await ws.receive_json(timeout=2)
                    while message["type"] == "llm":
                        message = await ws.receive_json(timeout=2)
                    self.assertEqual(message["type"], "mcp")
                    self.assertEqual(message["payload"]["method"], method)
                    await respond(message["payload"], result=result)

                async def turn(tool=None, arguments=None, fail=False):
                    await ws.send_json({"type": "listen", "state": "start", "mode": "manual"})
                    for packet in encode_frames(bytes(16000), rate=16000):
                        await ws.send_bytes(packet)
                    await ws.send_json({"type": "listen", "state": "stop"})
                    called = False
                    audio = 0
                    spoken = []
                    while True:
                        frame = await ws.receive(timeout=3)
                        if frame.type == WSMsgType.BINARY:
                            audio += len(frame.data)
                            continue
                        self.assertEqual(frame.type, WSMsgType.TEXT)
                        message = frame.json()
                        if message["type"] == "mcp":
                            self.assertIsNotNone(tool, "unexpected MCP call during conversation")
                            self.assertFalse(called, "unexpected retry")
                            payload = message["payload"]
                            self.assertEqual(payload["method"], "tools/call")
                            self.assertEqual(payload["params"]["name"], tool)
                            self.assertEqual(payload["params"]["arguments"], arguments)
                            called = True
                            if fail:
                                await respond(
                                    payload, error={"code": -32000, "message": "rejected"}
                                )
                            else:
                                await respond(
                                    payload, result={"content": [{"type": "text", "text": "true"}]}
                                )
                        elif message["type"] == "tts":
                            self.assertEqual(
                                called, tool is not None, "speech before device response"
                            )
                            if message["state"] == "sentence_start":
                                spoken.append(message["text"])
                            elif message["state"] == "stop":
                                break
                    self.assertGreater(audio, 0)
                    self.assertTrue(spoken)
                    return " ".join(spoken)

                theme = await turn("self.screen.set_theme", {"theme": "dark"})
                agent.ask.assert_not_awaited()
                self.assertRegex(theme.lower(), r"т[её]мн|тем[ауы]|готово")
                self.assertNotRegex(theme.lower(), r"\bне\b|ошиб")
                error = await turn("self.screen.set_brightness", {"brightness": 65}, fail=True)
                agent.ask.assert_not_awaited()
                self.assertRegex(error.lower(), r"\bне\b|ошиб|отклон|отказ")
                self.assertEqual(await turn(), "Я здесь.")
                agent.ask.assert_awaited_once_with("Гермес, ты здесь?")

"""The hardware can send listen/start a few ms after tts/stop."""

import asyncio
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch, AsyncMock

from PIL import Image
from direct_voice import ProfileAgent, Conversation, encode_frames
import voice_sight
import voice_photo_actions as actions


class Transition(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.stopped = asyncio.Event()
        self.closing = asyncio.Event()
        self.release = asyncio.Event()
        self.sent = []
        self.frame = io.BytesIO()
        Image.new("RGB", (64, 64), "navy").save(self.frame, "JPEG")
        self.mock_camera = AsyncMock(return_value=self.frame.getvalue())
        self.agent = ProfileAgent(self.folder)
        self.stt = AsyncMock(
            side_effect=[
                "Сфотографируй меня.",
                "Да, отправь мне её в Телеграм.",
                "Отправь в Телеграм.",
            ]
        )

        async def send(message, **kw):
            self.sent.append(message)
            if message.get("state") == "stop":
                self.stopped.set()

        ws = SimpleNamespace(closed=False, send_json=send, send_bytes=AsyncMock())
        self.conv = Conversation(ws, self.agent, self.stt, AsyncMock(return_value=bytes(2880)))
        self.conv.camera = SimpleNamespace(capture=self.mock_camera)
        root = "watcher-agent-" + "0" * 32
        self.req = dict(session_id=root, root_session_id=root, kind="direct_voice", voice_live=True)
        (self.folder / "dialog.json").write_text(json.dumps(self.req))
        enter = self.enterContext
        enter(patch.object(actions.queue, "STATE", self.folder))
        enter(
            patch.dict(
                os.environ,
                WATCHER_ENABLE_TELEGRAM="1",
                HERMES_HOME=str(actions.PROFILE_HOME),
                TELEGRAM_BOT_TOKEN="123456:" + "x" * 30,
            )
        )
        enter(patch.object(actions.queue, "configuration", return_value={}))
        enter(
            patch.object(actions.queue, "board", side_effect=lambda: contextlib.nullcontext(None))
        )
        enter(patch.object(actions.queue, "confirmed_home", return_value="1234567"))
        receipt = {
            "ok": True,
            "result": {
                "chat": {"id": 1234567, "type": "private"},
                "from": {"id": 123456, "is_bot": True},
                "message_id": 5,
                "photo": [{"file_id": "simulated"}],
            },
        }
        self.bot = enter(patch.object(actions, "_send", return_value=receipt))
        enter(
            patch("socket.socket.connect", side_effect=AssertionError("No live network permitted"))
        )

        @contextlib.asynccontextmanager
        async def delayed():
            try:
                yield object()
            finally:
                self.closing.set()
                await self.release.wait()

        self.agent.preload = delayed

        async def ask(text, engine, *, emit, photo):
            emit(voice_sight.handle(dict(self.req, text=text, watcher_photo=photo)))

        self.agent.ask = ask
        await self.conv.command(dict(type="listen", state="start", mode="manual"))
        self.packets = encode_frames(bytes(16000), rate=16000)

    async def tearDownTurn(self):
        self.release.set()
        await self.conv.abort()
        self.conv.recent.clear()
        self.conv.decoder.close()

    async def asyncTearDown(self):
        await self.tearDownTurn()

    async def talk(self):
        self.assertTrue(self.conv.listening)
        self.stopped.clear()
        for p in self.packets:
            self.conv.audio(p)
        self.assertGreater(len(self.conv.pcm), 8000)
        await self.conv.command(dict(type="listen", state="stop"))
        await asyncio.wait_for(self.stopped.wait(), 2)

    async def test_immediate_next_turn(self):
        await self.talk()
        await asyncio.wait_for(self.closing.wait(), 1)
        self.assertTrue(self.conv.busy())

        async def second():
            await self.conv.command(dict(type="listen", state="start", mode="manual"))
            await self.talk()

        second_turn = asyncio.create_task(second())
        await asyncio.sleep(0)
        self.release.set()
        await asyncio.wait_for(second_turn, 3)
        await self.conv.task
        self.bot.assert_called_once()
        self.assertEqual(self.bot.call_args.args[1], "1234567")
        self.assertTrue(voice_sight.verified(self.bot.call_args.args[2]))
        self.assertIn("подтвердил отправку", str(self.sent))
        await self.conv.command(dict(type="listen", state="start", mode="manual"))
        await self.talk()
        await self.conv.task
        # This is a new utterance asking for the same picture, not a transport retry.
        self.assertEqual(str(self.sent).count("подтвердил отправку"), 2)
        self.mock_camera.assert_awaited_once()
        self.assertEqual(self.bot.call_count, 2)
        self.assertEqual(self.bot.call_args_list[0], self.bot.call_args_list[1])
        self.assertEqual(self.stt.await_count, 3)

    async def test_abort_during_cleanup(self):
        await self.talk()
        await asyncio.wait_for(self.closing.wait(), 1)
        stop = asyncio.create_task(self.conv.abort())
        await asyncio.sleep(0)
        self.release.set()
        await asyncio.wait_for(stop, 1)
        self.assertFalse(self.conv.busy())
        self.assertFalse(self.conv.listening)
        self.assertFalse(self.conv.finishing)
        self.bot.assert_not_called()
        self.assertEqual(sum(m.get("state") == "stop" for m in self.sent), 1)

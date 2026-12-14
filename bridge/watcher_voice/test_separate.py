"""A blocked first question, independent follow-ups and session shutdown."""

import asyncio, contextlib, unittest, time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from test_voice_audio import quiet, tone
import test_direct_voice
from voice_audio import encode_frames
from direct_voice import Conversation


class SeparateQuestions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.wait = asyncio.Event()
        self.entered = asyncio.Event()
        self.called = []
        self.replies = []
        self.stt = AsyncMock(side_effect=["Второй вопрос?", "Третий вопрос?"])
        self.ws = SimpleNamespace(
            closed=False, send_json=AsyncMock(), send_bytes=AsyncMock(), close=AsyncMock()
        )

        async def tts(s):
            self.replies.append(s)
            return quiet(100)

        async def ask(text, engine, *, emit, photo):
            self.called.append(text)
            if len(self.called) == 1:
                self.entered.set()
                await self.wait.wait()
            emit("Ответ " + str(len(self.called)))

        self.c = Conversation(self.ws, SimpleNamespace(ask=ask), self.stt, tts)

        async def warm(stack):
            return None, object()

        self.c._warm = warm
        self.c.screen.firmware = "1.8.6"
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)

    async def begin(self):
        self.c.submit(("Первый вопрос?", time.monotonic(), None), pcm=tone(720) + quiet(660))
        await asyncio.wait_for(self.entered.wait(), 1)

    async def speak(self):
        for p in encode_frames(tone(550) + quiet(820), 16000):
            await self.c.receive_audio(p)
        if self.c.follow_task:
            await asyncio.wait_for(self.c.follow_task, 2)

    async def resume(self):
        await self.c.command(dict(type="listen", state="start", mode="auto"))
        await asyncio.wait_for(self.c.task, 3)

    async def test_fifo_across_three_questions(self):
        await self.begin()
        first = self.c.task
        for _ in range(2):
            await self.speak()
        self.assertEqual(len(self.c.follow), 2)
        self.assertIs(first, self.c.task)
        self.assertEqual(self.called, ["Первый вопрос?"])
        self.wait.set()
        await asyncio.wait_for(first, 2)
        await self.resume()
        await self.resume()
        self.assertEqual(self.called, ["Первый вопрос?", "Второй вопрос?", "Третий вопрос?"])
        self.assertEqual(self.replies, ["Ответ 1", "Ответ 2", "Ответ 3"])
        self.assertFalse(self.c.follow)

    async def test_stop_wins_while_waiting(self):
        self.stt.side_effect = ["Замолчи."]
        await self.begin()
        await self.speak()
        self.ws.close.assert_awaited_once()
        self.assertFalse(self.c.follow)
        self.assertFalse(self.replies)

    async def test_abort_drops_followups(self):
        await self.begin()
        await self.speak()
        self.assertTrue(self.c.follow)
        await self.c.command(dict(type="abort"))
        self.assertFalse(self.c.follow)
        self.assertEqual(self.called, ["Первый вопрос?"])

    async def test_wait_hint_and_hard_deadline(self):
        with patch("direct_voice.WAIT_HINT", 0.04), patch("direct_voice.NO_ACTION_LIMIT", 0.15):
            await self.begin()
            await asyncio.wait_for(self.c.task, 2)
        texts = [c.args[0].get("text") for c in self.ws.send_json.await_args_list]
        self.assertIn("Жду ответ…", texts)
        self.assertEqual(self.replies, ["Ответ не пришёл вовремя."])
        self.assertFalse(self.c.busy())

    async def test_normal_stop_no_model_or_audio(self):
        self.stt.side_effect = ["Выключись."]
        await self.c.command(dict(type="listen", state="start", mode="auto"))
        for p in encode_frames(tone(550) + quiet(820), 16000):
            await self.c.receive_audio(p)
        await asyncio.wait_for(self.c.pending, 1)
        self.ws.close.assert_awaited_once()
        self.assertEqual(self.called, [])
        self.assertFalse(self.replies)


class VoiceSocket(unittest.IsolatedAsyncioTestCase):
    async def test_real_close(self):
        fixture = test_direct_voice.SessionTest()
        await fixture.asyncSetUp()
        try:
            fixture.stt.return_value = "Выключись."
            ws = await fixture.connect()
            await ws.send_json(dict(type="listen", state="start", mode="auto"))
            for p in encode_frames(tone(560) + quiet(850), 16000):
                await ws.send_bytes(p)
            async with asyncio.timeout(3):
                async for m in ws:
                    self.assertNotIn("sentence_start", str(m.data))
            self.assertTrue(ws.closed)
            fixture.agent.ask.assert_not_awaited()
            fixture.tts.assert_not_awaited()
        finally:
            await fixture.asyncTearDown()

    async def test_disconnect_and_new_session(self):
        fixture = test_direct_voice.SessionTest()
        await fixture.asyncSetUp()
        try:
            fixture.stt.return_value = "Замолчи."
            ws = await fixture.connect()
            await ws.send_json(dict(type="listen", state="start", mode="auto"))
            for p in encode_frames(tone(560) + quiet(850), 16000):
                await ws.send_bytes(p)
            async with asyncio.timeout(3):
                async for m in ws:
                    pass
                while fixture.s.active:
                    await asyncio.sleep(0.025)
            fixture.stt.return_value = "Новый вопрос?"
            fresh = await fixture.connect()
            await fresh.send_json(dict(type="listen", state="start", mode="auto"))
            for p in encode_frames(tone(560) + quiet(850), 16000):
                await fresh.send_bytes(p)
            async with asyncio.timeout(4):
                async for msg in fresh:
                    if msg.type.name == "TEXT" and msg.json().get("state") == "stop":
                        break
            fixture.agent.ask.assert_awaited_once_with("Новый вопрос?")
            await fresh.close()
        finally:
            await fixture.asyncTearDown()


class ProgressAudio(unittest.IsolatedAsyncioTestCase):
    async def test_interim_reopens_mic_without_restarting_work(self):
        ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        c = Conversation(ws, object(), AsyncMock(return_value="Ещё один вопрос."), AsyncMock())
        self.addCleanup(c.decoder.close)
        self.addAsyncCleanup(c.abort)
        c.screen.firmware = "1.8.6"
        q = asyncio.Queue()
        q.put_nowait(("Работаю.", [b"x"], "thinking"))
        c.task = asyncio.create_task(c._transmit(q, time.monotonic()))
        async with asyncio.timeout(2):
            while not c.progress_listen:
                await asyncio.sleep(0.01)
        await c.command(dict(type="listen", state="start", mode="auto"))
        self.assertFalse(c.speaking)
        self.assertTrue(c.busy())
        for p in encode_frames(tone(520) + quiet(840), 16000):
            await c.receive_audio(p)
        await c.follow_task
        self.assertEqual(len(c.follow), 1)
        q.put_nowait(("Ответ.", [b"y"], "relaxed"))
        q.put_nowait(None)
        await asyncio.wait_for(c.task, 2)
        events = [
            a.args[0].get("state")
            for a in ws.send_json.await_args_list
            if a.args[0].get("state") in ("start", "stop")
        ]
        self.assertEqual(events, ["start", "stop", "start"])


class WarmQueue(unittest.IsolatedAsyncioTestCase):
    async def test_reserve_is_unused_until_new_listen_and_reaped(self):
        import direct_voice as v
        from pathlib import Path
        import tempfile

        with tempfile.TemporaryDirectory() as folder, patch("direct_voice.STATE", Path(folder)):
            ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
            c = Conversation(
                ws,
                object(),
                AsyncMock(return_value="Другой вопрос?"),
                AsyncMock(return_value=quiet(100)),
            )
            self.addCleanup(c.decoder.close)
            c.agent = v.ProfileAgent(Path(folder))
            states = []

            @contextlib.asynccontextmanager
            async def child():
                states.append("spawned")
                try:
                    yield object()
                finally:
                    states.append("cleaned")

            c.agent.preload = child

            async def ask(text, engine, emit, photo, **kw):
                states.append("sent")
                emit("Ответ.")

            c.agent.ask = ask
            try:
                c.follow.append((time.monotonic(), tone(600), "Второй вопрос?"))
                c._prime_next()
                c._prime_next()
                await asyncio.sleep(0.02)
                self.assertEqual(states, ["spawned"])
                await c.command(dict(type="listen", state="start", mode="auto"))
                await asyncio.wait_for(c.task, 3)
                self.assertEqual(states, ["spawned", "sent", "cleaned"])
                c.follow.append((time.monotonic(), tone(500), "Третий вопрос?"))
                c._prime_next()
                await c.abort()
                self.assertEqual(states[-2:], ["spawned", "cleaned"])
                self.assertEqual(states.count("sent"), 1)
            finally:
                await c.abort()

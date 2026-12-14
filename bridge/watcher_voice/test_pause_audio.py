"""Real Opus and VAD with in-memory speech, agent and socket doubles."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from direct_voice import Conversation
from test_voice_audio import quiet, tone
from voice_audio import encode_frames


class PauseAudio(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.started = asyncio.Event()
        self.asked = asyncio.Event()
        self.ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        self.recognized = ["Который час?"]

        async def recognize(pcm):
            self.started.set()
            return self.recognized.pop(0)

        async def answer(text):
            self.asked.set()
            return "Готово."

        self.agent = SimpleNamespace(ask=AsyncMock(side_effect=answer))
        self.stt = AsyncMock(side_effect=recognize)
        self.tts = AsyncMock(return_value=quiet(120))
        self.c = Conversation(self.ws, self.agent, self.stt, self.tts)
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)
        await self.listen()

    async def listen(self, mode="auto"):
        await self.c.command(dict(type="listen", state="start", mode=mode))

    def feed(self, pcm):
        for packet in encode_frames(pcm, rate=16000):
            self.c.audio(packet)

    async def candidate(self):
        # Stop sending packets after the threshold. A real socket can go quiet.
        self.feed(tone(540) + quiet(780))
        await asyncio.wait_for(self.started.wait(), 0.5)
        self.assertTrue(self.c.listening)
        self.assertFalse(self.c.busy())
        self.assertIsNotNone(self.c.pending)
        self.agent.ask.assert_not_called()
        self.tts.assert_not_called()
        self.assertEqual(self.captions(), [])

    def captions(self):
        return [
            c.args[0]["text"]
            for c in self.ws.send_json.await_args_list
            if c.args[0].get("type") == "stt"
        ]

    async def check_ask(self, expected, timeout=1.5):
        await asyncio.wait_for(self.asked.wait(), timeout)
        self.agent.ask.assert_awaited_once_with(expected)
        self.assertEqual(self.captions(), [expected])

    async def test_complete_waits_only_for_remaining_quiet(self):
        await self.candidate()
        await asyncio.sleep(0.2)
        self.agent.ask.assert_not_called()
        await self.check_ask("Который час?", timeout=1.0)
        self.stt.assert_awaited_once()

    async def test_incomplete_draft_expires_without_more_audio_packets(self):
        self.recognized = ["Гермес, ты можешь…"]
        await self.candidate()
        await asyncio.sleep(1.1)
        self.agent.ask.assert_not_called()
        await self.check_ask("Гермес, ты можешь…", timeout=1.4)
        self.stt.assert_awaited_once()

    async def test_incomplete_then_continuation_is_one_request(self):
        combined = "Ты можешь эту задачу показать на доске?"
        self.recognized = ["Ты можешь эту задачу", combined]
        await self.candidate()
        await asyncio.sleep(0.85)
        self.agent.ask.assert_not_called()
        self.feed(quiet(480) + tone(420) + quiet(840))
        await self.check_ask(combined)
        self.assertEqual(self.stt.await_count, 2)
        first, last = (c.args[0] for c in self.stt.await_args_list)
        # A 350 ms idle pre-roll must not replace the beginning of the request.
        self.assertTrue(last.startswith(first[: len(tone(540))]))
        self.assertGreater(len(last), len(first))

    async def test_blocked_recognizer_cannot_commit_late_result(self):
        cancelled = asyncio.Event()
        combined = "Назови точное время."

        async def slow(pcm):
            if self.started.is_set():
                return combined
            self.started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                # Simulate a recognizer racing cancellation with a stale reply.
                return "Отправь фотографию."

        self.stt.side_effect = slow
        await self.candidate()
        self.feed(tone(420) + quiet(840))
        await asyncio.wait_for(cancelled.wait(), 0.6)
        await self.check_ask(combined)
        self.assertEqual(self.stt.await_count, 2)

    async def test_abort_discards_provisional_action(self):
        self.recognized = ["Отправь снимок."]
        await self.candidate()
        await self.c.command(dict(type="abort"))
        await asyncio.sleep(0.75)
        self.assertFalse(self.c.listening)
        self.assertIsNone(self.c.pending)
        self.agent.ask.assert_not_called()
        self.tts.assert_not_called()
        self.assertEqual(self.captions(), [])

    async def test_spoken_retraction_precedes_dispatch(self):
        self.recognized = ["Отправь снимок.", "Отправь снимок. Нет, не надо."]
        reply = asyncio.Event()

        async def speak(text):
            reply.set()
            return quiet(120)

        self.tts.side_effect = speak
        await self.candidate()
        await asyncio.sleep(0.06)
        self.feed(tone(420) + quiet(840))
        await asyncio.wait_for(reply.wait(), 1.5)
        self.assertEqual(self.stt.await_count, 2)
        self.agent.ask.assert_not_called()
        self.assertIn("не выполняю", self.tts.await_args.args[0])

    async def test_repeated_start_invalidates_old_candidate(self):
        self.recognized = ["Сделай фото.", "Как дела?"]
        await self.candidate()
        await self.listen()
        self.feed(tone(420) + quiet(840))
        await self.check_ask("Как дела?")
        self.assertEqual(self.stt.await_count, 2)
        self.assertLess(len(self.stt.await_args.args[0]), len(quiet(1400)))

    async def test_manual_stays_open_until_explicit_stop(self):
        await self.listen("manual")
        self.feed(tone(540) + quiet(2700) + tone(420) + quiet(840))
        await asyncio.sleep(0.05)
        self.stt.assert_not_called()
        self.assertIsNone(self.c.pending)
        await self.c.command(dict(type="listen", state="stop"))
        await self.check_ask("Который час?", timeout=0.5)
        self.stt.assert_awaited_once()
        self.assertGreaterEqual(len(self.stt.await_args.args[0]), len(quiet(4500)))

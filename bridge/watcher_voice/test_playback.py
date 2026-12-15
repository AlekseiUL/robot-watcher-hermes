"""Synthetic playback through real Opus and an in-memory Watcher socket."""

import asyncio
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import direct_voice as voice
from test_voice_audio import tone
from voice_audio import encode_frames


class Playback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sent = asyncio.Event()
        self.pcm = tone(420, 24000)
        self.ws = SimpleNamespace(
            closed=False, send_json=AsyncMock(), send_bytes=AsyncMock(side_effect=self._packet)
        )
        self.agent = SimpleNamespace(ask=AsyncMock(return_value="Проверочный ответ."))
        self.c = voice.Conversation(
            self.ws, self.agent, AsyncMock(), AsyncMock(return_value=self.pcm)
        )
        self.c.screen.firmware = "1.8.6"
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)

    async def _packet(self, data):
        self.sent.set()

    def events(self):
        return [
            call.args[0]
            for call in self.ws.send_json.await_args_list
            if call.args[0]["type"] == "tts"
        ]

    async def begin(self):
        self.c.submit(("Вопрос.", time.monotonic(), None))
        await asyncio.wait_for(self.sent.wait(), 2)
        self.assertTrue(self.c.speaking)
        return self.c.task

    async def wake(self):
        await self.c.command(dict(type="abort", reason="wake_word_detected"))

    async def test_echo_leaves_last_packet_and_next_turn_intact(self):
        task = await self.begin()
        await self.wake()
        await self.c.command(dict(type="listen", state="start"))
        self.assertTrue(self.c.speaking)
        self.assertFalse(self.c.listening)
        await asyncio.wait_for(task, 2)
        self.assertEqual(
            [call.args[0] for call in self.ws.send_bytes.await_args_list],
            encode_frames(self.pcm),
        )
        self.assertEqual([m["state"] for m in self.events()], ["start", "sentence_start", "stop"])
        await self.c.command(dict(type="listen", state="start"))
        self.assertTrue(self.c.listening)
        self.agent.ask.assert_awaited_once()

    async def test_untagged_manual_interrupt_remains_immediate(self):
        self.c.screen.firmware = None
        task = await self.begin()
        await self.wake()
        self.assertFalse(task.done())
        await self.c.command(dict(type="abort"))
        self.assertTrue(task.cancelled())
        self.assertLess(self.ws.send_bytes.await_count, len(encode_frames(self.pcm)))
        self.assertEqual(self.events()[-1]["state"], "stop")

    async def test_untrusted_abort_reason_is_not_logged(self):
        task = await self.begin()
        with self.assertLogs(voice.LOG, level="INFO") as log:
            await self.c.command(dict(type="abort", reason="private synthetic marker"))
        self.assertTrue(task.cancelled())
        self.assertNotIn("synthetic marker", str(log.output))

    async def test_realtime_and_other_firmware_preserve_wake_control(self):
        for mode, version in [("realtime", "1.8.6"), ("auto", "2.0.0")]:
            self.sent.clear()
            self.c.mode = mode
            self.c.screen.firmware = version
            task = await self.begin()
            await self.wake()
            self.assertTrue(task.cancelled())

    async def test_wake_before_playback_can_cancel(self):
        waiting = asyncio.Event()

        async def wait(_):
            waiting.set()
            await asyncio.Event().wait()

        self.agent.ask.side_effect = wait
        self.c.submit(("Вопрос.", time.monotonic(), None))
        task = self.c.task
        await asyncio.wait_for(waiting.wait(), 2)
        await self.wake()
        self.assertTrue(task.cancelled())
        self.ws.send_bytes.assert_not_awaited()

    async def test_only_isolated_post_interrupt_subtitle_is_discarded(self):
        for text, discard in [("Продолжение следует...", True), ("А что дальше?", False)]:
            self.agent.ask.reset_mock()
            await self.c.command(dict(type="listen", state="start", mode="auto"))
            now = time.monotonic()
            self.c.interrupted_at = now
            self.c.stt.return_value = text
            with patch.object(voice, "turn_pause", return_value=voice.CANDIDATE):
                self.c.pending = asyncio.create_task(self.c._candidate(bytes(32000), now, 660))
                await self.c.pending
                if discard:
                    self.assertFalse(self.c.busy())
                    self.agent.ask.assert_not_called()
                else:
                    await asyncio.wait_for(self.c.task, 2)
                    self.agent.ask.assert_awaited_once_with(text)

    async def test_stalled_write_never_bursts_or_shortens_a_long_reply(self):
        now = 0.0
        times = []

        async def delay(seconds):
            nonlocal now
            now += seconds

        async def write(data):
            if len(times) in (50, 2070):
                await delay(1.0)
            times.append(now)

        frames = asyncio.Queue()
        for _ in range(4):
            frames.put_nowait(("Предложение.", [b"packet"] * 520, None))
        frames.put_nowait(None)
        self.ws.send_bytes = write
        # Limit clock overrides to the bridge. The event loop retains its own clock.
        with (
            patch.object(voice, "time", SimpleNamespace(monotonic=lambda: now)),
            patch.object(voice, "asyncio", SimpleNamespace(sleep=delay)),
        ):
            await self.c._transmit(frames, 0.0)
        self.assertEqual(len(times), 2080)
        self.assertTrue(all(b - a >= 0.059 for a, b in zip(times, times[3:])))
        self.assertGreaterEqual(now, 2080 * 0.06 + 1.7)
        self.assertGreaterEqual(now - times[-1], 0.26)

    async def test_late_tts_error_does_not_cancel_already_rendered_audio(self):
        async def warm(stack):
            return None, object()

        async def ask(question, engine, *, emit, **kw):
            for text in ("Первая часть.", "Вторая часть.", "Третья часть."):
                emit(text)

        self.c._warm = warm
        self.agent.ask.side_effect = ask
        first, second = tone(170, 24000), tone(135, 24000)
        self.c.tts.side_effect = [first, second, RuntimeError("synthesis failure")]
        self.c.submit(("Вопрос.", time.monotonic(), None))
        with self.assertLogs(voice.LOG, level="WARNING"):
            await asyncio.wait_for(self.c.task, 3)
        expected = encode_frames(first + bytes(4800) + second + bytes(4800))
        self.assertEqual([c.args[0] for c in self.ws.send_bytes.await_args_list], expected)
        self.agent.ask.assert_awaited_once()
        self.assertEqual(self.c.tts.await_count, 3)
        self.assertEqual(self.events()[-1]["state"], "stop")
        self.assertIn("до конца", self.events()[-2]["text"])

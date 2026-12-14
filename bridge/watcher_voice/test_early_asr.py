"""Real Opus and VAD. No network, device, model or microphone."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import direct_voice as direct
from test_voice_audio import quiet, tone
from voice_audio import EnergyVad, encode_frames


class EarlyASR(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stt = AsyncMock(return_value="Который час?")
        self.enterContext(patch.object(direct, "transcribe", self.stt))
        self.ws = SimpleNamespace(
            closed=False, send_json=AsyncMock(), send_bytes=AsyncMock(), close=AsyncMock()
        )
        self.ask = AsyncMock(return_value="Полдень.")
        self.c = direct.Conversation(
            self.ws, SimpleNamespace(ask=self.ask), self.stt, AsyncMock(return_value=quiet(120))
        )
        self.c.pauses = (0.8, 2.5)
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)
        await self.listen()

    async def listen(self, mode="auto"):
        await self.c.command(dict(type="listen", state="start", mode=mode))

    def feed(self, pcm):
        for packet in encode_frames(pcm, rate=16000):
            self.c.audio(packet)

    async def dispatched(self, expected):
        await asyncio.wait_for(self.c.pending, 1)
        await asyncio.sleep(0)
        self.ask.assert_awaited_once_with(expected)

    def test_quiet_clock_resets_on_one_voiced_block(self):
        vad = EnergyVad()
        self.assertEqual(vad.feed(tone(200) + quiet(300)), "start")
        self.assertEqual(vad.quiet_ms, 300)
        self.assertEqual(vad.feed(tone(10) + quiet(40)), "voice")
        self.assertEqual(vad.quiet_ms, 40)
        self.assertEqual(vad.feed(quiet(610)), "end")
        self.assertEqual(vad.quiet_ms, 650)

    async def test_early_once_without_early_action_or_transcript_log(self):
        self.ws.send_json.reset_mock()
        packets = encode_frames(tone(540) + quiet(840), rate=16000)
        with self.assertLogs(direct.LOG, "INFO") as logs:
            for packet in packets:
                self.c.audio(packet)
                if self.c._early_asr is not None:
                    break
                self.assertLess(self.c.vad.quiet_ms, 300)
            pause = self.c.vad.quiet_ms
            self.assertTrue(300 <= pause < 360)
            await asyncio.wait_for(self.c._early_asr, 0.5)
            self.assertTrue(self.c.vad.active)
            self.assertIsNone(self.c.pending)
            self.ask.assert_not_called()
            self.ws.send_json.assert_not_called()
            self.feed(quiet(420))
            self.assertIsNotNone(self.c.pending)
            await asyncio.sleep(0.04)
            self.ask.assert_not_called()
            await self.dispatched("Который час?")
        self.stt.assert_awaited_once()
        report = "\n".join(logs.output)
        self.assertRegex(report, rf"whisper quiet_ms={pause} elapsed=[0-9.]+ early=1 result=ok")
        self.assertNotIn("Который час", report)

    async def test_completed_early_result_discarded_on_short_continuation(self):
        self.stt.side_effect = ["Выключись.", "Расскажи о проекте."]
        self.feed(tone(540) + quiet(420))
        await asyncio.wait_for(self.c._early_asr, 0.5)
        self.feed(tone(60))
        self.assertIsNone(self.c._early_asr)
        self.feed(tone(300) + quiet(840))
        await self.dispatched("Расскажи о проекте.")
        self.ws.close.assert_not_called()
        first, full = [call.args[0] for call in self.stt.await_args_list]
        self.assertTrue(full.startswith(first))
        self.assertGreater(len(full), len(first))

    async def blocked(self):
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def slow(pcm):
            if started.is_set():
                return "Какая погода?"
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                return "Отправь фотографию."  # Late result must be discarded.

        self.stt.side_effect = slow
        self.feed(tone(540) + quiet(420))
        await asyncio.wait_for(started.wait(), 0.5)
        return cancelled

    async def test_running_request_cancelled_before_end(self):
        cancelled = await self.blocked()
        self.feed(tone(120))
        await asyncio.wait_for(cancelled.wait(), 0.5)
        self.feed(tone(240) + quiet(840))
        await self.dispatched("Какая погода?")
        self.assertEqual(self.stt.await_count, 2)

    async def test_continuation_after_end_cancels_candidate_and_early_request(self):
        cancelled = await self.blocked()
        self.feed(quiet(420))
        self.assertIsNotNone(self.c.pending)
        await asyncio.sleep(0)
        self.feed(tone(300) + quiet(840))
        await asyncio.wait_for(cancelled.wait(), 0.5)
        await self.dispatched("Какая погода?")

    async def test_abort_before_candidate_can_take_ownership(self):
        cancelled = await self.blocked()
        self.feed(quiet(420))
        self.assertIsNotNone(self.c.pending)
        await self.c.abort()
        self.assertTrue(cancelled.is_set())
        self.assertIsNone(self.c.pending)
        self.assertIsNone(self.c._early_asr)
        self.ask.assert_not_called()

    async def test_control_commands_and_reset_discard_running_request(self):
        for cmd in (
            dict(type="abort"),
            dict(type="listen", state="start"),
            dict(type="listen", state="stop"),
            dict(type="goodbye"),
            None,
        ):
            with self.subTest(command=cmd):
                await self.listen()
                cancelled = await self.blocked()
                if cmd:
                    await self.c.command(cmd)
                else:
                    self.c.reset()
                await asyncio.wait_for(cancelled.wait(), 0.5)
                self.assertIsNone(self.c._early_asr)
                self.assertIsNone(self.c.pending)
                # Explicit stop may start a fresh transcription on the full PCM.
                self.assertNotIn(
                    "Отправь фотографию.", [a.args[0] for a in self.ask.await_args_list]
                )
                await self.c.abort()

    async def test_failed_early_request_retries_full_candidate(self):
        self.stt.side_effect = [OSError("mock"), "Какая погода?"]
        self.feed(tone(540) + quiet(840))
        await self.dispatched("Какая погода?")
        first, full = [call.args[0] for call in self.stt.await_args_list]
        self.assertGreater(len(full), len(first))
        self.assertTrue(full.startswith(first))

    async def test_manual_realtime_and_injected_stt_do_not_speculate(self):
        for mode in ("manual", "realtime", "auto"):
            with self.subTest(mode=mode):
                await self.listen(mode)
                if mode == "auto":
                    self.c.stt = AsyncMock()
                self.feed(tone(540) + quiet(420))
                self.assertIsNone(self.c._early_asr)
                self.c.stt.assert_not_called()

"""Offline checks for transcription, cancellation, routing and the worker pipe."""

import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

import direct_voice as voice
import voice_agent
import voice_work
from test_voice_agent import request
from test_voice_audio import quiet, tone
from voice_audio import encode_frames
from voice_long import LongSpeech, MAX_TEXT, RATE, merge, subtitle
from voice_turns import clarification, turn_pause


class LongTurnPolicy(unittest.TestCase):
    def test_deadlines_and_retractions(self):
        for text, short, long in (("Какая погода?", 1.2, 2.5), ("Я думаю, что…", 2.5, 3.5)):
            self.assertEqual(turn_pause(text, (1.2, 2.5), False), short)
            self.assertEqual(turn_pause(text, (1.2, 2.5), True), long)
            self.assertEqual(turn_pause(text, (1.2, 2.5), True, seconds=30), long + 0.5)
        for ending in (
            "Стоп.",
            "Я передумал!",
            "Отмени поручение.",
            "Ничего не отправляй, пожалуйста.",
            "Не выполняй это, спасибо.",
        ):
            result = clarification("Отправь фотографию. " + ending, False, "", long_voice=True)
            self.assertIn("не выполняю", result)
        self.assertIsNone(
            clarification("Я передумал. Где сейчас Луна?", False, "", long_voice=True)
        )

    def test_only_paired_non_photo_dictation_has_higher_limit(self):
        transcript = "я" * MAX_TEXT
        q = request(long_voice=True, text=transcript)
        with patch("voice_owner.trusted", return_value=True) as trusted:
            voice_agent.access(q)
            self.assertFalse(voice_agent.fast(q))
            with patch.object(voice_work, "select") as select:
                self.assertEqual(voice_agent.context(q, []), ("native", [], None))
                select.assert_not_called()
            for change in (
                dict(text=transcript + "я"),
                dict(voice_live=False),
                dict(long_voice=False),
                dict(long_voice="true"),
                dict(watcher_photo={}),
                dict(profile_turn="wrong"),
            ):
                with self.assertRaises(RuntimeError):
                    voice_agent.access({**q, **change})
            trusted.return_value = False
            with self.assertRaises(RuntimeError):
                voice_agent.access(q)

    def test_restricted_profile_does_not_handoff_part_of_a_monologue(self):
        text = "Поручи подготовить план. " + "Я ещё уточню детали. " * 120
        q = request(long_voice=True, text=text)
        memory = Mock(return_value=[])
        web = Mock()
        with patch("voice_consult.consult") as consult:
            self.assertEqual(voice_work.select(q, [], memory, web), ("memory", [], None))
            consult.assert_not_called()
        web.assert_not_called()
        memory.assert_called_once_with(text)

    def test_overlap_keeps_negations_and_natural_repeats(self):
        self.assertEqual(merge("Карта на сто", "Карта на столе."), "Карта на столе.")
        self.assertEqual(merge("Весной река полна", "река полна воды."), "Весной река полна воды.")
        self.assertIsNone(merge("Я сказал тебе не", "сказал тебе отправляй файл"))
        self.assertIsNone(merge("Только не отправляй", "не не отправляй файл"))
        self.assertIsNone(merge("да да", "да да да"))


class Intervals(unittest.IsolatedAsyncioTestCase):
    def make(self, values):
        read = AsyncMock(side_effect=[(text, None) for text in values])
        blocks = LongSpeech(read, set())
        self.addCleanup(blocks.close)
        return blocks, read

    async def test_five_minutes_without_gaps(self):
        blocks, read = self.make([f"глава {i} рассказ глава {i + 1}" for i in range(20)])
        data = bytearray()
        for _ in range(20):
            data.extend(bytes(15 * RATE))
            blocks.feed(data, 0)
        text, error = await blocks.finish(data)
        self.assertIsNone(error)
        self.assertEqual(text.count("рассказ"), 20)
        self.assertTrue(text.startswith("глава 0"))
        self.assertTrue(text.endswith("глава 20"))
        self.assertLessEqual(max(len(c.args[0]) for c in read.await_args_list), 17 * RATE)

    async def test_recheck_after_multiple_hard_cuts_keeps_prefix(self):
        blocks, read = self.make(
            [
                "В начале первая глава",
                "первая глава вторая глава",
                "вторая глава не",
                "повторяй задачу",
                "вторая глава не повторяй задачу",
            ]
        )
        data = bytearray()
        for _ in range(4):
            data.extend(bytes(15 * RATE))
            blocks.feed(data, 0)
        self.assertEqual(
            await blocks.finish(data),
            ("В начале первая глава вторая глава не повторяй задачу", None),
        )
        self.assertEqual(len(read.await_args.args[0]), 32 * RATE)

    async def test_natural_gap_does_not_remove_an_intentional_repeat(self):
        blocks, read = self.make(["Спасибо большое.", "Спасибо большое."])
        buf = bytearray(11 * RATE)
        blocks.feed(buf, 230)
        buf.extend(bytes(5 * RATE))
        blocks.feed(buf, 660)
        self.assertEqual(await blocks.finish(buf), ("Спасибо большое. Спасибо большое.", None))
        self.assertEqual(sum(len(c.args[0]) for c in read.await_args_list), len(buf))

    async def test_missing_interval_never_returns_a_partial_request(self):
        for pair in (("Сними фото.", ""), ("", "Нет."), ("Сними фото.", None)):
            blocks, _ = self.make(pair)
            data = bytearray(11 * RATE)
            blocks.feed(data, 230)
            data.extend(bytes(RATE))
            blocks.feed(data, 650)
            text, error = await blocks.finish(data)
            self.assertEqual(text, "")
            self.assertTrue(error)


class LongTurn(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        self.agent = SimpleNamespace(ask=AsyncMock(return_value="Понял."))
        self.stt = AsyncMock()
        self.tts = AsyncMock(return_value=bytes(2880))
        self.c = voice.Conversation(self.ws, self.agent, self.stt, self.tts)
        self.c.screen.firmware = "1.8.6"
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)
        await self.c.command(dict(type="listen", state="start", mode="auto"))

    async def feed(self, data):
        for packet in encode_frames(data, 16000):
            await self.c.receive_audio(packet)

    async def finish(self):
        if self.c.pending:
            await asyncio.wait_for(self.c.pending, 3)
        self.assertIsNotNone(self.c.task)
        await asyncio.wait_for(self.c.task, 3)

    async def test_resumed_phrase_keeps_only_the_final_version(self):
        self.stt.side_effect = ["На встречу в пятницу.", "Поправка. В субботу."]
        await self.feed(tone(600) * 18 + quiet(850))
        await asyncio.sleep(1.44)  # plus the 650 ms already buffered by the VAD
        self.agent.ask.assert_not_called()
        self.assertIsNotNone(self.c.pending)
        with patch.object(voice, "turn_pause", return_value=voice.CANDIDATE):
            await self.feed(tone(600) + quiet(850))
            await self.finish()
        self.agent.ask.assert_awaited_once_with("На встречу в пятницу. Поправка. В субботу.")
        self.assertEqual(self.stt.await_count, 2)
        self.assertLess(len(self.stt.await_args.args[0]), 3 * RATE)

    async def test_late_retraction_prevents_camera_and_agent_dispatch(self):
        self.stt.side_effect = ["Отправь фото.", "Нет, ничего не отправляй."]
        with (
            patch.object(voice, "turn_pause", return_value=voice.CANDIDATE),
            patch.object(voice, "prepare") as camera,
        ):
            await self.feed(tone(600) * 18 + quiet(420) + tone(600) + quiet(820))
            await self.finish()
            camera.assert_not_called()
        self.agent.ask.assert_not_called()
        self.assertIn("не выполняю", self.tts.await_args.args[0])

    async def test_error_in_tail_blocks_earlier_action(self):
        self.stt.side_effect = ["Включи камеру.", OSError("synthetic failure")]
        with patch.object(voice, "turn_pause", return_value=voice.CANDIDATE):
            await self.feed(tone(600) * 18 + quiet(420) + tone(600) + quiet(820))
            await self.finish()
        self.agent.ask.assert_not_called()
        self.assertIn("разобрать речь", self.tts.await_args.args[0])

    async def test_full_transcript_reaches_profile_while_caption_is_bounded(self):
        text = "Речь о фотосъёмке. " * 130 + "Какая гора самая высокая?"
        self.stt.return_value = text
        self.c.agent = voice.ProfileAgent(voice.STATE)

        async def ask(question, engine, *, emit, photo, **options):
            self.assertIsNone(photo)
            self.assertTrue(options["long_voice"])
            emit("Эверест.")
            return "Эверест."

        self.c.agent.ask = AsyncMock(side_effect=ask)
        self.c._warm = AsyncMock(return_value=(None, object()))
        with (
            patch.object(voice, "turn_pause", return_value=voice.CANDIDATE),
            patch.object(voice, "prepare") as camera,
        ):
            await self.feed(tone(600) * 18 + quiet(850))
            await self.finish()
            camera.assert_not_called()
        self.c.agent.ask.assert_awaited_once()
        self.assertEqual(self.c.agent.ask.await_args.args[0], text)
        captions = [
            c.args[0]["text"]
            for c in self.ws.send_json.await_args_list
            if c.args[0]["type"] == "stt"
        ]
        self.assertEqual(captions[-1], subtitle(text))
        self.assertLessEqual(len(captions[-1]), 92)

    async def test_manual_stop_can_be_interrupted_while_asr_finishes(self):
        started = asyncio.Event()

        async def blocked(pcm):
            started.set()
            await asyncio.Event().wait()

        self.stt.side_effect = blocked
        await self.c.command(dict(type="listen", state="start", mode="manual"))
        await self.feed(tone(600) * 18)
        await asyncio.wait_for(self.c.command(dict(type="listen", state="stop")), 1)
        await asyncio.wait_for(started.wait(), 1)
        await self.c.command(dict(type="abort"))
        self.assertFalse(self.c.pending)
        self.assertIsNone(self.c.progressive)
        self.agent.ask.assert_not_called()

    async def test_abort_discards_late_stable_interval(self):
        started = asyncio.Event()

        async def delayed(pcm):
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return "Включи камеру."

        self.stt.side_effect = delayed
        await self.feed(tone(600) * 18 + quiet(820))
        await asyncio.wait_for(started.wait(), 1)
        await self.c.command(dict(type="abort"))
        self.assertFalse(self.c.discarded)
        self.assertFalse(self.c.busy())
        self.assertIsNone(self.c.progressive)
        self.agent.ask.assert_not_called()
        self.assertFalse(
            [c for c in self.ws.send_json.await_args_list if c.args[0]["type"] == "stt"]
        )

    async def test_overflow_ignores_the_remainder_in_both_modes(self):
        with patch.object(voice, "MAX_SPEECH", 2 * RATE):
            for mode in ("auto", "manual"):
                await self.c.command(dict(type="listen", state="start", mode=mode))
                await self.feed(tone(600) * 6)
                self.assertTrue(self.c.over_limit)
                self.assertFalse(self.c.busy())
                await self.feed(tone(600) * 2 + quiet(920))
                if mode == "manual":
                    await self.c.command(dict(type="listen", state="stop"))
                await self.finish()
                self.assertIn("пять минут", self.tts.await_args.args[0])
                self.assertFalse(self.c.follow)
                self.assertIsNone(self.c.follow_task)
        self.agent.ask.assert_not_called()
        self.stt.assert_not_called()

    async def test_followup_overflow_discards_prefix_and_suffix(self):
        with patch.object(voice, "MAX_SPEECH", 2 * RATE):
            for packet in encode_frames(tone(600) * 7 + quiet(850), 16000):
                self.c._next_audio(self.c.decoder.decode(packet))
        self.assertTrue(self.c.quiet.is_set())
        self.assertEqual(len(self.c.follow), 1)
        self.assertIsNone(self.c.follow[0][2])
        self.stt.assert_not_called()

    async def test_followup_joins_intervals_before_queueing(self):
        self.stt.side_effect = ["Первая мысль.", "Вторая мысль."]
        with patch.object(voice, "turn_pause", return_value=voice.CANDIDATE):
            for packet in encode_frames(
                tone(600) * 18 + quiet(420) + tone(600) + quiet(820), 16000
            ):
                self.c._next_audio(self.c.decoder.decode(packet))
            await asyncio.wait_for(self.c.follow_task, 2)
        self.assertEqual(self.c.follow[0][2], "Первая мысль. Вторая мысль.")
        self.assertTrue(self.c.quiet.is_set())
        self.agent.ask.assert_not_called()

    async def test_worker_pipe_preserves_the_last_character_and_verifies_turn(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(voice, "STATE", home))
        agent = voice.ProfileAgent(home)
        read = asyncio.StreamReader()
        transcript = "я" * (MAX_TEXT - 1) + "!"
        sent = []

        def write(data):
            message = json.loads(data)
            sent.append(message)
            result = voice_agent.reply(message, message["session_id"], "Готово.")
            read.feed_data(json.dumps(result).encode() + b"\n")
            read.feed_eof()

        proc = SimpleNamespace(
            returncode=0,
            stdout=read,
            wait=AsyncMock(),
            stdin=SimpleNamespace(write=write, drain=AsyncMock(), close=Mock()),
        )
        chunks = []
        await agent.ask(transcript, proc, emit=chunks.append, phase=Mock(), long_voice=True)
        self.assertEqual(chunks, ["Готово."])
        self.assertEqual(sent[0]["text"], transcript)
        self.assertTrue(sent[0]["long_voice"])
        self.assertTrue(sent[0]["profile_turn"])

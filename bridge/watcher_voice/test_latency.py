"""Watcher latency controls. No actual client, tool, network, speech or task invocation."""

import asyncio
import io
import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import sys
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import direct_voice as voice
import voice_agent as agent
from voice_stream import SpeechDraft


class Preview(unittest.IsolatedAsyncioTestCase):
    def request(self):
        return dict(
            stream_key="a" * 32, root_session_id="watcher-agent-" + "b" * 32, profile_turn="c" * 32
        )

    def test_no_markdown_or_unfinished_draft(self):
        for text in (
            "Один кусок",
            "<think>Приватно.</think> Отвечаю.",
            "Ответ содержит [ссылку]. Дальше.",
        ):
            out = io.StringIO()
            SpeechDraft(self.request(), out)(text)
            self.assertFalse(out.getvalue())

    def test_first_boundary_only(self):
        out = io.StringIO()
        stream = SpeechDraft(self.request(), out)
        stream("Говорю по частям.")
        self.assertFalse(out.getvalue())
        stream(" Ещё одна фраза. И ещё одна.")
        stream(" Ещё одно предложение.")
        event = json.loads(out.getvalue())
        self.assertEqual(event["prepare_speech"], "Говорю по частям.")
        self.assertNotIn("speech_delta", event)

    async def test_only_exact_confirmed_prefix_reuses_audio(self):
        for candidate, verified, reset, n in [
            ("Море.", "Море.", False, 1),
            ("Море.", "Озеро.", False, 2),
            ("Море.", "Море.", True, 2),
        ]:

            async def speak(_, text):
                return text.encode()

            with patch.object(voice, "speaker_chunk", side_effect=speak) as synth:
                buf = voice.SpeechBuffer(object())
                async with asyncio.TaskGroup() as group:
                    buf.offer(group, candidate)
                    if reset:
                        buf.offer(group, None)
                    buf.offer(group, verified)
                    self.assertEqual(await buf.render(verified), verified.encode())
                self.assertEqual(synth.await_count, n)

    async def test_bad_draft_is_inert(self):
        with patch.object(voice, "speaker_chunk", side_effect=[ValueError("draft"), b"final"]):
            buf = voice.SpeechBuffer(object())
            async with asyncio.TaskGroup() as group:
                buf.offer(group, "Пример.")
                self.assertEqual(await buf.render("Пример."), b"final")

    async def pipe(self, invalid="", rc=0):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(voice, "STATE", tmp))
        sender = voice.ProfileAgent(tmp)
        read = asyncio.StreamReader()

        def write(line):
            q = json.loads(line)
            event = dict(
                key=q["stream_key"],
                root_session_id=q["root_session_id"],
                profile_turn=q["profile_turn"],
                prepare_speech="Черновик.",
            )
            if invalid:
                event[invalid] = "wrong"
            read.feed_data(json.dumps(event).encode() + b"\n")
            if not invalid:
                read.feed_data(
                    json.dumps(agent.reply(q, q["session_id"], "Финальная фраза.")).encode() + b"\n"
                )
            read.feed_eof()

        proc = SimpleNamespace(
            returncode=rc,
            stdin=SimpleNamespace(write=write, drain=AsyncMock(), close=Mock()),
            stdout=read,
            wait=AsyncMock(),
        )
        self.heard = []
        self.phases = []
        self.prepared = []
        return await sender.ask(
            "Вопрос",
            proc,
            emit=self.heard.append,
            phase=self.phases.append,
            preview=self.prepared.append,
        )

    async def test_preview_has_no_playback_or_phase(self):
        self.assertEqual(await self.pipe(), "Финальная фраза.")
        self.assertEqual(self.heard, ["Финальная фраза."])
        self.assertEqual(self.phases, ["closed"])
        self.assertEqual(self.prepared[0], "Черновик.")

    async def test_reject_unbound_preview(self):
        for wrong in ("key", "profile_turn", "root_session_id", "speech_delta", "tool_start"):
            with self.assertRaises(RuntimeError):
                await self.pipe(invalid=wrong)
            self.assertEqual(self.heard, [])
            self.assertEqual(self.prepared, [])

    async def test_failed_child_never_plays(self):
        with self.assertRaises(RuntimeError):
            await self.pipe(rc=1)
        self.assertEqual(self.heard, [])


class NativeContext(unittest.TestCase):
    def test_memory_search_still_runs_for_general_questions(self):
        def choose(req, history, search, *a, **kw):
            return "memory", search(req["text"]), None

        item = {"text": "Полное содержимое источника"}
        with (
            patch("voice_work.select", side_effect=choose),
            patch("voice_owner.index", return_value=[item]) as index,
        ):
            self.assertEqual(
                agent.context(dict(text="Почему у радуги несколько цветов?"), []),
                ("native", [item], None),
            )
            index.assert_called_once()

    def test_project_and_receipt(self):
        item = {"text": "проверено"}
        for route in ("team", "project", "board", "owner"):
            with patch("voice_work.select", return_value=(route, [item], None)):
                self.assertEqual(
                    agent.context(dict(text="Расскажи подробнее"), []), ("native", [item], None)
                )
        with patch("voice_work.select", return_value=("handoff", [], "Готово.")):
            self.assertEqual(
                agent.context(dict(text="Поручи задачу"), []), ("handoff", [], "Готово.")
            )

"""Synthetic turns only. A preview must never become audible by itself."""

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import direct_voice as voice
import voice_agent as adapter
from voice_delivery import ImportSlot, accept, publish, stored_pair


class VerifiedDelivery(unittest.TestCase):
    def setUp(self):
        self.sid = "watcher-agent-" + "a" * 32
        self.request = dict(
            session_id=self.sid,
            root_session_id=self.sid,
            text="Где яблоки?",
            profile_turn="b" * 32,
            stream_key="c" * 32,
            voice_gate=True,
            voice_handoff=True,
            _watcher_tool_started=SimpleNamespace(started=False),
        )
        self.answer = "Яблоки в корзине."
        self.db = Mock()
        self.db.get_messages.return_value = [
            dict(role="user", content=self.request["text"]),
            dict(role="assistant", content=self.answer),
        ]

    def test_pair_uses_only_tail(self):
        self.assertTrue(stored_pair(self.db, self.request, self.sid, self.answer, {}))
        self.db.get_messages.assert_called_once_with(self.sid, limit=2, latest=True)
        self.db.get_messages_as_conversation.assert_not_called()

    def test_exclusions(self):
        for change in (
            dict(voice_gate=False),
            dict(voice_handoff=False),
            dict(watcher_photo={}),
            dict(_watcher_tool_started=None),
            dict(_watcher_tool_started={"started": False}),
            dict(_watcher_tool_started=SimpleNamespace(started=True)),
        ):
            self.assertFalse(stored_pair(self.db, self.request | change, self.sid, self.answer, {}))
        for flag in ("failed", "interrupted", "partial", "error", "user_intervened"):
            self.assertFalse(
                stored_pair(self.db, self.request, self.sid, self.answer, {flag: True})
            )
        self.assertFalse(
            stored_pair(self.db, self.request, self.sid, self.answer, {"completed": False})
        )
        self.assertFalse(stored_pair(self.db, self.request, "rotated", self.answer, {}))
        self.db.get_messages.assert_not_called()

    def test_unsupported_or_changed_history_falls_back(self):
        user, reply = self.db.get_messages.return_value
        for pair in (
            [],
            [reply],
            [reply, user],
            [user, reply | {"content": "Черновик."}],
            [user | {"content": "Другой вопрос"}, reply],
            [user, reply | {"tool_calls": [{}]}],
        ):
            self.db.get_messages.return_value = pair
            self.assertFalse(stored_pair(self.db, self.request, self.sid, self.answer, {}))
        self.db.get_messages.side_effect = TypeError("unsupported")
        self.assertFalse(stored_pair(self.db, self.request, self.sid, self.answer, {}))

    def test_binding(self):
        out = io.StringIO()
        publish(self.request, adapter.reply(self.request, self.sid, self.answer), out)
        event = json.loads(out.getvalue())
        key = self.request["stream_key"]

        def check(row):
            return accept(row, key, self.request, "profile_agent")

        self.assertEqual(check(event)["answer"], self.answer)
        for change in (
            dict(session_id="other"),
            dict(root_session_id="other"),
            dict(profile_turn="x"),
            dict(answer=" "),
            dict(voice_route="consult"),
            dict(tool_scope="other"),
            dict(remember_short=True),
            dict(zero_tools=True),
            dict(extra=1),
        ):
            with self.assertRaises(RuntimeError):
                check(event | {"voice_final": event["voice_final"] | change})
        for change in (dict(key="other"), dict(extra=1)):
            with self.assertRaises(RuntimeError):
                check(event | change)


class DeliveryPipeline(unittest.IsolatedAsyncioTestCase):
    async def test_only_verified_text_before_exit(self):
        await self.verify_handoff(None)
        await self.verify_handoff(1)

    async def verify_handoff(self, exit_code):
        reader = asyncio.StreamReader()
        phases, speech, drafts = [], [], []
        proc = SimpleNamespace(
            returncode=exit_code,
            stdin=Mock(drain=AsyncMock()),
            stdout=reader,
            wait=AsyncMock(return_value=exit_code or 0),
        )

        def send(data):
            req = json.loads(data)
            self.assertTrue(req["voice_handoff"])
            buf = io.StringIO()
            key = req["stream_key"]
            root = req["root_session_id"]
            print(json.dumps(dict(voice_ready=True, key=key, root_session_id=root)), file=buf)
            print(
                json.dumps(
                    dict(
                        prepare_speech="Черновик.",
                        key=key,
                        root_session_id=root,
                        profile_turn=req["profile_turn"],
                    )
                ),
                file=buf,
            )
            publish(req, adapter.reply(req, req["session_id"], "Яблоки в корзине."), buf)
            reader.feed_data(buf.getvalue().encode())

        proc.stdin.write.side_effect = send
        with tempfile.TemporaryDirectory() as tmp, patch.object(voice, "STATE", Path(tmp)):
            worker = voice.ProfileAgent(Path(tmp))
            reply = await asyncio.wait_for(
                worker.ask(
                    "Где яблоки?",
                    proc,
                    emit=speech.append,
                    phase=phases.append,
                    preview=drafts.append,
                ),
                1,
            )
            self.assertEqual(phases, ["ready", "closed"])
            self.assertEqual(drafts, ["Черновик."])
            self.assertEqual(speech, ["Яблоки в корзине."])
            self.assertEqual(reply, speech[0])
            self.assertFalse(proc.voice_cleanup.done())
            reader.feed_data(b"{}\n")
            reader.feed_eof()
            await asyncio.wait_for(proc.voice_cleanup, 1)
            proc.wait.assert_awaited_once()
            self.assertEqual(speech, ["Яблоки в корзине."])

    async def test_single_use_and_disconnect(self):
        opened, closed = [], []

        @contextlib.asynccontextmanager
        async def preload():
            i = len(opened)
            opened.append(i)
            try:
                yield SimpleNamespace(returncode=None, index=i)
            finally:
                closed.append(i)

        slot = ImportSlot()
        agent = SimpleNamespace(preload=preload)
        slot.start(agent)
        slot.start(agent)
        async with contextlib.AsyncExitStack() as stack:
            self.assertEqual((await slot.take(stack, agent)).index, 0)
            self.assertEqual(opened, [0])
            self.assertEqual(closed, [])
        self.assertEqual(closed, [0])
        slot.start(agent)
        await slot.close()
        await slot.close()
        self.assertEqual(closed, [0, 1])

    async def test_cancellation_while_updating_screen_reaps_import(self):
        started, stopped = asyncio.Event(), asyncio.Event()

        @contextlib.asynccontextmanager
        async def preload():
            try:
                started.set()
                await asyncio.Event().wait()
                yield SimpleNamespace(returncode=None)
            finally:
                stopped.set()

        agent = SimpleNamespace(preload=preload)
        slot = ImportSlot()
        slot.start(agent)
        stack = contextlib.AsyncExitStack()
        job = asyncio.create_task(slot.take(stack, agent))

        async def pending(*args):
            await asyncio.Event().wait()

        conversation = SimpleNamespace(
            warming=(stack, job), _prepare=Mock(), _prime_next=Mock(), _reply=pending
        )
        busy = asyncio.create_task(voice.Conversation.finish_turn(conversation, b""))
        await started.wait()
        await asyncio.sleep(0)
        busy.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await busy
        self.assertTrue(job.done())
        self.assertTrue(stopped.is_set())
        await slot.close()

    async def test_stale_tool_notice_never_precedes_a_ready_answer(self):
        # Another utterance keeps the mic open until after the tool finishes.
        sent = []
        timer = asyncio.Event()

        async def notice(_):
            timer.set()
            return 0, "Жду результат."

        async def answer(question, engine, *, emit, **kwargs):
            await timer.wait()
            await asyncio.sleep(0.035)
            emit("Нашёл три совпадения.")

        async def capture(frames, now):
            while (row := await frames.get()) is not None:
                if row[0]:
                    sent.append(row[0])

        socket = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        synth = AsyncMock(return_value=bytes(5760))
        conv = voice.Conversation(socket, SimpleNamespace(ask=answer), AsyncMock(), synth)
        self.addCleanup(conv.decoder.close)
        conv.quiet.clear()
        with (
            patch.object(voice, "progress_notice", notice),
            patch.object(conv, "_transmit", capture),
        ):
            await asyncio.wait_for(
                conv.stream_reply("Сколько совпадений?", object(), None, 0, None), 1
            )
        self.assertEqual(sent, ["Нашёл три совпадения."])
        synth.assert_awaited_once_with("Нашёл три совпадения.")

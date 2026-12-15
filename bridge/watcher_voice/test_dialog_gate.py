"""Real child pipes, fake tool/model, in-memory audio. No real tasks, photos or messages."""

import asyncio
import contextlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace
from direct_voice import Conversation, ProfileAgent, progress_notice
from test_voice_audio import tone, quiet
from voice_audio import encode_frames
from voice_turns import wait_seconds, clarification

CHILD = """
import json, sys,time
from voice_stream import ToolStart
q=json.loads(sys.stdin.readline())
key=q['stream_key']
root=q['root_session_id']
assert q['voice_gate']
if sys.argv[1]=='silent': time.sleep(5)
print(json.dumps(dict(voice_ready=True,key=key,root_session_id=root)),flush=True)
if sys.argv[1]=='bad':
 print(json.dumps(dict(tool_start=True,key='wrong',root_session_id=root)),flush=True)
 sys.exit()
if sys.argv[1]=='wait': time.sleep(.6)
if sys.argv[1]=='delayed': time.sleep(.55)
if sys.argv[1]=='repeat':
 for i in range(10):
  time.sleep(.13)
  print(json.dumps(dict(voice_ready=True,key=key,root_session_id=root)),flush=True)
if sys.argv[1] not in ('plain','delayed','repeat'):
 gate=ToolStart(q,sys.stdin,sys.stdout)
 gate('123','not-for-output',dict(value='private'))
 gate('124','not-for-output',{})
 with open(sys.argv[2],'a') as f: f.write('1')
 if sys.argv[1]=='slow':time.sleep(.5)
print(json.dumps(dict(voice_route='native',zero_tools=False,tool_scope='profile_agent',
      profile_turn=q['profile_turn'],session_id=q['session_id'],root_session_id=root,
      answer='Тест выполнен.')),flush=True)
"""


class Pipe(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.marker = self.tmp / "invoked"
        self.enterContext(patch("direct_voice.STATE", self.tmp))
        self.ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        self.c = Conversation(
            self.ws,
            object(),
            AsyncMock(return_value="И ещё вопрос."),
            AsyncMock(return_value=quiet(100)),
        )
        self.c.agent = ProfileAgent(self.tmp)
        self.c.agent.preload = self.child
        self.c.screen.firmware = "1.8.6"
        self.addCleanup(self.c.decoder.close)
        self.addAsyncCleanup(self.c.abort)
        self.mode = "normal"

    @contextlib.asynccontextmanager
    async def child(self):
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-B",
            "-c",
            CHILD,
            self.mode,
            str(self.marker),
            cwd=str(Path(__file__).resolve().parent),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            yield proc
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await proc.wait()

    async def ask(self, events):
        async with self.child() as child:
            return await asyncio.wait_for(
                self.c.agent.ask("Тест.", child, emit=lambda x: None, phase=events.append), 4
            )

    async def test_real_gate_once(self):
        events = []
        self.assertEqual(await self.ask(events), "Тест выполнен.")
        self.assertEqual([x for x in events if x != "onset"], ["ready", "tool", "closed"])
        self.assertEqual(events.count("tool"), 1)
        self.assertEqual(self.marker.read_text(), "1")

    async def test_forgery_blocked(self):
        self.mode = "bad"
        with self.assertRaises(RuntimeError):
            await self.ask([])
        self.assertFalse(self.marker.exists())

    async def test_voice_before_tool_reopens_and_does_not_execute(self):
        self.mode = "wait"
        self.c.task = asyncio.create_task(self._run())
        async with asyncio.timeout(3):
            while not self.c.draft:
                await asyncio.sleep(0.005)
        self.mode = "plain"
        for p in encode_frames(tone(490) + quiet(940), 16000):
            await self.c.receive_audio(p)
        self.assertTrue(self.c.extended)
        self.assertTrue(self.c.listening)
        self.assertEqual(self.c.prior, "Гермес, ты можешь…")
        await asyncio.wait_for(self.c.pending, 2)
        await asyncio.wait_for(self.c.task, 4)
        self.assertFalse(self.marker.exists())
        self.assertGreater(len(self.c.stt.await_args.args[0]), len(tone(900)))
        utterances = [
            c.args[0]["text"]
            for c in self.ws.send_json.await_args_list
            if c.args[0].get("state") == "sentence_start"
        ]
        self.assertEqual(utterances, ["Тест выполнен."])

    async def _run(self):
        async with self.child() as child:
            await self.c.stream_reply(
                "Гермес, ты можешь…",
                child,
                None,
                asyncio.get_running_loop().time(),
                None,
                pcm=tone(550) + quiet(680),
            )

    async def timed_turn(self, mode, budget):
        self.mode = mode
        with (
            patch("direct_voice.NO_ACTION_LIMIT", 0.30),
            patch("direct_voice.READY_REPLY_LIMIT", budget),
        ):
            self.c.task = asyncio.create_task(self._run())
            await asyncio.wait_for(self.c.task, 3)
        return [a.args[0] for a in self.c.tts.await_args_list]

    async def test_authenticated_agent_may_finish_after_startup_budget(self):
        self.assertEqual(await self.timed_turn("delayed", 1.5), ["Тест выполнен."])
        self.assertFalse(self.marker.exists())

    async def test_slow_first_tool_is_acknowledged_once(self):
        self.assertEqual(await self.timed_turn("wait", 1.5), ["Тест выполнен."])
        self.assertEqual(self.marker.read_text(), "1")

    async def test_local_listen_does_not_extend_stalled_startup(self):
        self.assertEqual(await self.timed_turn("silent", 8), ["Ответ не пришёл вовремя."])
        self.assertFalse(self.marker.exists())

    async def test_repeated_ready_cannot_keep_turn_alive(self):
        spoken = await self.timed_turn("repeat", 0.62)
        self.assertEqual(len(spoken), 1)
        self.assertIn("не успел", spoken[0].lower())
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.c.agent.lock.locked())
        self.c.tts.reset_mock()
        self.assertEqual(await self.timed_turn("plain", 1.5), ["Тест выполнен."])

    async def test_after_tool_no_restart(self):
        self.mode = "slow"
        self.c.task = asyncio.create_task(self._run())
        async with asyncio.timeout(3):
            while not self.marker.exists():
                await asyncio.sleep(0.005)
        self.assertIsNone(self.c.draft)
        for p in encode_frames(tone(490) + quiet(940), 16000):
            await self.c.receive_audio(p)
        await asyncio.wait_for(self.c.task, 4)
        self.assertEqual(self.marker.read_text(), "1")
        self.c.stt.assert_awaited_once()
        self.assertEqual(len(self.c.follow), 1)
        self.assertEqual(self.c.tts.await_count, 1)

    async def test_progress_only_after_action(self):
        actual = asyncio.Event()
        timer = asyncio.create_task(progress_notice(actual))
        await asyncio.sleep(0.02)
        self.assertFalse(timer.done())
        actual.set()
        delay, line = await timer
        self.assertGreater(delay, 0)
        self.assertNotIn("проверил", line.lower())


class Timing(unittest.TestCase):
    def test_natural_boundaries(self):
        for s in (
            "Гермес, ты можешь",
            "как ты считаешь",
            "ты можешь эту задачу",
            "Мне кажется, что если",
            "А теперь по",
        ):
            self.assertEqual(wait_seconds(s), 2.5, s)
        for s in (
            "Сделай фото.",
            "Подмигни мне!",
            "Какая сейчас погода?",
            "Нет.",
            "Проверка!",
            "Проверь.",
        ):
            self.assertEqual(wait_seconds(s), 1.2, s)
        self.assertTrue(clarification("Отправь. Стоп!", True, "Отправь."))
        self.assertTrue(clarification("Сделай фото.", True, "Сделай фото!"))
        self.assertTrue(clarification("очень длинный вопрос " * 100, False, ""))
        self.assertTrue(clarification("", False, "", True))
        self.assertIsNone(clarification("Проверь.", False, ""))

    def test_adjustable_range(self):
        from voice_turns import pause_settings

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "timing.json"
            self.assertEqual(pause_settings(path), (1.2, 2.5))
            for a, b in [(1, 1), (1500, 1000), (True, 2500), (1200, 20000)]:
                path.write_text(json.dumps(dict(normal_ms=a, unfinished_ms=b)))
                self.assertEqual(pause_settings(path), (1.2, 2.5))
            path.write_text(json.dumps(dict(normal_ms=1400, unfinished_ms=2800)))
            self.assertEqual(wait_seconds("Ты можешь эту задачу", pause_settings(path)), 2.8)
            self.assertEqual(wait_seconds("Покажи доску", pause_settings(path)), 1.4)


class Indicator(unittest.IsolatedAsyncioTestCase):
    async def test_preview_is_not_dispatched(self):
        ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        agent = SimpleNamespace(ask=AsyncMock())
        c = Conversation(ws, agent, AsyncMock(return_value="Ты можешь эту задачу."), AsyncMock())
        self.addCleanup(c.decoder.close)
        self.addAsyncCleanup(c.abort)
        c.screen.handle(
            "initialize", dict(jsonrpc="2.0", id=1, result={"serverInfo": {"version": "1.8.6"}})
        )
        await c.command(dict(type="listen", state="start", mode="auto"))
        for p in encode_frames(tone(520) + quiet(820), 16000):
            c.audio(p)
        await asyncio.sleep(0.08)
        self.assertTrue(c.listening)
        captions = [
            x.args[0]["text"] for x in ws.send_json.await_args_list if x.args[0]["type"] == "stt"
        ]
        self.assertEqual(captions, ["Ты можешь эту задачу…"])
        agent.ask.assert_not_called()
        await c.abort()
        agent.ask.assert_not_called()

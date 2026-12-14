"""Display state, Russian commands, camera preview and board receipt tests."""

import asyncio
import json
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import direct_voice as voice
from voice_display import Screen, expression, intent


class Vocabulary(unittest.TestCase):
    def test_local(self):
        for text, expected in (
            ("Гермес, включи тёмную тему!", ("theme", "dark")),
            ("Включи, пожалуйста, светлую тему экрана.", ("theme", "light")),
            ("Переключи тему на тёмную.", ("theme", "dark")),
            ("Поменяй тему экрана на светлую.", ("theme", "light")),
            ("Назови текущую яркость экрана.", ("status", None)),
            ("Какие сейчас настройки экрана?", ("status", None)),
            ("Сделай экран чуть поярче!", ("step", 10)),
            ("Гермес, убавь яркость.", ("step", -10)),
            ("Поставь яркость дисплея на девяносто два процента.", ("brightness", 92)),
            ("Поставь на пятьдесят процентов яркость экрана.", ("brightness", 50)),
            ("Яркость экрана 71%.", ("brightness", 71)),
            ("Гермес, подмигни мне!", ("wink", None)),
        ):
            with self.subTest(text=text):
                self.assertEqual(intent(text), expected)

    def test_only_explicit_commands(self):
        for text in (
            "Не включай тёмную тему",
            "Ты можешь включать тёмную тему?",
            "Прочти «Гермес, включи тёмную тему»",
            "«Увеличь яркость»",
            "Если я скажу включи светлую тему",
            "Включи тёмную тему в браузере",
            "Сделай фото",
            "Открой альбом",
            "Покажи экран на снимке",
            "Сделай экран ярче и отправь фото",
            "Тема проекта",
            "Привет",
            "Сделай фото поярче",
            "Пришли мне файл с названием подмигни",
            "Поставь яркость на 5,5 процента",
            "Яркость экрана на Макбуке 50",
        ):
            with self.subTest(text=text):
                self.assertIsNone(intent(text))

    def test_receipt_faces(self):
        receipt = "Телеграм подтвердил отправку фотографии в наш личный чат."
        self.assertEqual(expression(receipt, photo={"mode": "telegram"}), "cool")
        self.assertNotEqual(expression(receipt), "cool")
        self.assertEqual(
            expression("Подтверждения отправки нет.", photo={"mode": "telegram"}), "sad"
        )


class Board(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.s = Screen(self.send)
        self.actions = []
        self.state = dict(theme="dark", brightness=70)
        self.error = self.hold = self.stale = False
        self.s.handle(
            "list",
            dict(
                id=2,
                jsonrpc="2.0",
                result={
                    "tools": [
                        {"name": n}
                        for n in (
                            "self.screen.set_theme",
                            "self.screen.set_brightness",
                            "self.camera.take_photo",
                            "self.get_device_status",
                            "self.audio_speaker.set_volume",
                        )
                    ]
                },
            ),
        )

    def answer(self, rid, text):
        self.s.handle(
            "ready",
            dict(
                id=rid,
                jsonrpc="2.0",
                result={"content": [dict(type="text", text=text)], "isError": self.error},
            ),
        )

    async def send(self, kind, *, payload):
        self.assertEqual(kind, "mcp")
        self.assertLess(payload["id"], 2**31)
        self.assertGreater(payload["id"], 2**30 + 2)
        params = payload["params"]
        self.actions.append(params["name"])
        if self.hold:
            return
        if params["name"] == "self.get_device_status":
            answer = json.dumps(dict(screen=self.state, network=dict(ssid="hidden-test-network")))
        else:
            if not self.stale:
                self.state.update(params["arguments"])
            answer = "true"
        self.answer(payload["id"], answer)

    async def test_status_is_display_only(self):
        self.assertEqual(self.actions, [])
        self.assertEqual(len(self.s.tools), 3)
        self.assertEqual(
            (await self.s.apply(("status", None)))[0], "Тёмная тема. Яркость 70 процентов."
        )
        self.assertEqual(self.actions, ["self.get_device_status"])

    async def test_no_blank_or_overflow(self):
        for level in (0, 101, 1500):
            self.assertEqual((await self.s.apply(("brightness", level)))[1], "confused")
        self.assertFalse(self.actions)

    async def test_theme_and_readback(self):
        self.assertEqual(await self.s.apply(("theme", "light")), ("Светлая тема.", "happy"))
        self.assertEqual(self.actions, ["self.screen.set_theme", "self.get_device_status"])

    async def test_fade_and_bound(self):
        self.state["brightness"] = 96
        with patch("voice_display.asyncio.sleep", new_callable=AsyncMock) as fade:
            self.assertEqual(await self.s.apply(("step", 10)), ("Яркость 100 процентов.", "happy"))
            fade.assert_awaited_once_with(0.55)
            await self.s.apply(("step", 10))
        self.assertEqual(self.actions.count("self.screen.set_brightness"), 1)

    async def test_failure_or_status_mismatch(self):
        self.error = True
        self.assertEqual((await self.s.apply(("theme", "light")))[1], "sad")
        self.assertEqual(self.actions, ["self.screen.set_theme"])
        self.error = False
        self.stale = True
        self.assertEqual((await self.s.apply(("theme", "dark")))[1], "sad")
        self.state["brightness"] = True
        self.assertEqual((await self.s.apply(("step", 10)))[1], "sad")
        self.assertNotIn("self.screen.set_brightness", self.actions)

    async def test_wrong_replies_timeout_and_cancel(self):
        self.hold = True
        with patch("voice_display._TIMEOUT", 0.035):
            task = asyncio.create_task(self.s.apply(("theme", "dark")))
            await asyncio.sleep(0)
            old = self.s.rid
            self.answer(old - 1, "true")
            self.answer(float(old), "true")
            self.assertFalse(self.s.pending.done())
            self.assertEqual((await task)[1], "sad")
        self.assertEqual(len(self.actions), 1)
        task = asyncio.create_task(self.s.apply(("theme", "light")))
        await asyncio.sleep(0)
        self.answer(old, "true")
        self.assertFalse(self.s.pending.done())
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertIsNone(self.s.pending)
        self.hold = False
        self.assertEqual((await self.s.apply(("theme", "light")))[1], "happy")

    async def test_no_tools_no_action(self):
        self.s.tools.clear()
        self.assertEqual((await self.s.apply(("theme", "light")))[1], "sad")
        self.assertEqual(self.actions, [])


class Faces(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.ws = SimpleNamespace(closed=False, send_json=AsyncMock(), send_bytes=AsyncMock())
        self.c = voice.Conversation(
            self.ws,
            AsyncMock(),
            AsyncMock(return_value="Сделай фото."),
            AsyncMock(return_value=bytes(2880)),
        )
        self.addCleanup(self.c.decoder.close)
        self.addCleanup(self.c.recent.clear)

    def faces(self):
        return [
            c.args[0]["emotion"]
            for c in self.ws.send_json.await_args_list
            if c.args[0]["type"] == "llm"
        ]

    async def test_capture_preserves_preview_until_listen(self):
        async def capture(q, camera, recent):
            recent.last_command = "capture", True
            recent.put(b"mock")
            return None, "Снял и сохранил."

        await self.c.command(dict(type="listen", state="start"))
        with patch("direct_voice.prepare", capture):
            await self.c._reply(b"", 0, asyncio.sleep(0, result=(None, object())))
        self.assertEqual(self.faces(), ["happy", "thinking"])
        self.assertTrue(self.c.screen.preview)
        self.ws.send_bytes.assert_awaited()
        await self.c.command(dict(type="listen", state="start"))
        self.assertEqual(self.faces()[-1], "happy")
        self.assertFalse(self.c.screen.preview)

    async def test_progress_does_not_claim_success(self):
        async def ask(q, engine, emit, photo):
            await asyncio.sleep(0.04)
            emit("Проверил материалы.")

        self.c.agent.ask = ask
        with patch("direct_voice.progress_notice", return_value=(0.005, "Сейчас проверю.")):
            await self.c.stream_reply("Поищи", object(), None, 0, None)
        self.assertEqual(self.faces(), ["thinking", "relaxed"])
        self.assertEqual(
            [
                c.args[0]["text"]
                for c in self.ws.send_json.await_args_list
                if c.args[0].get("state") == "sentence_start"
            ],
            ["Сейчас проверю.", "Проверил материалы."],
        )

    async def test_receive_loop_ignores_unrelated_id(self):
        self.c.camera = SimpleNamespace(stage="ready", handle=AsyncMock())
        self.c.screen.tools = {"self.screen.set_theme"}
        self.c.screen.ready.set()
        task = asyncio.create_task(self.c.screen.apply(("theme", "dark")))
        await asyncio.sleep(0)
        reply = dict(
            type="mcp",
            session_id="wrong",
            payload=dict(
                jsonrpc="2.0",
                id=self.c.screen.rid,
                result={"content": [{"type": "text", "text": "true"}]},
            ),
        )
        await self.c.command(reply)
        self.assertFalse(self.c.screen.pending.done())
        reply["session_id"] = self.c.sid
        await self.c.command(reply)
        self.assertIn("Тёмная", (await task)[0])

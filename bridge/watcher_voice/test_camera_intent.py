"""Private synthetic album and fake MCP transport. No device, API calls or delivery."""

import asyncio
import base64
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import voice_camera_intent as sem
import voice_sight as sight
import test_voice_camera as wire
from test_voice_vision_followup import synthetic_frame
from voice_album import Album


class SemanticCamera(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # Match bridge startup. Tests measure the timer after model warm-up.
        if sem.model_root().is_dir() and sem.warm() is None:
            raise AssertionError("Installed camera model did not load")

    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.album_root = root
        self.album = Album(root)
        self.frame = sight.RecentFrame(self.album)
        self.addCleanup(self.frame.clear)
        self.red, self.blue = map(synthetic_frame, ("red", "blue"))
        self.camera = SimpleNamespace(capture=AsyncMock(return_value=self.blue))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))

    async def ask(self, text, **kwargs):
        return await sight.prepare(text, self.camera, self.frame, **kwargs)

    async def test_one_new_frame_then_reuse(self):
        self.frame.put(self.red, self.album.store(self.red, fresh=True))
        q = "Пожалуйста, сделай фото и посмотри, кто перед тобой."
        photo, reply = await self.ask(q)
        self.assertIsNone(reply)
        self.assertEqual(sight.photo_route(q, photo), ("view", True))
        self.assertEqual(base64.b64decode(photo["jpeg"]), self.blue)
        self.assertEqual(len(self.album.entries()), 2)
        self.assertEqual(self.album.read(self.frame.gallery.selected), self.blue)
        self.assertFalse(photo["followup"])
        with patch.object(
            sight, "describe", new=AsyncMock(return_value="Рядом человек.")
        ) as vision:
            result = await asyncio.to_thread(
                sight.handle, dict(kind="direct_voice", text=q, watcher_photo=photo)
            )
            vision.assert_awaited_once_with(photo["jpeg"], q, None)
            self.frame.remember(photo, q, result)
            for action in ("telegram", "save", "reviewer", "list"):
                denied = await asyncio.to_thread(
                    sight.handle,
                    dict(kind="direct_voice", text=q, watcher_photo=dict(photo, mode=action)),
                )
                self.assertIn("не подтверждено", denied)
        for question in (
            "Что ты видишь?",
            "Какого он цвета?",
            "Прочитай вторую строку.",
            "Переведи на английский.",
        ):
            p, r = await self.ask(question)
            self.assertIsNone(r, question)
            self.assertEqual(p["jpeg"], photo["jpeg"])
            self.assertTrue(p["followup"])
            self.assertEqual(p["context"]["answer"], result)
            self.assertEqual(sight.photo_route(question, p), ("view", False))
        self.camera.capture.assert_awaited_once()

    async def test_phrasings(self):
        if not sem.model_root().is_dir():
            self.skipTest("Optional local MiniLM not installed")
        self.assertIsNotNone(sem.warm(), "Missing or damaged Watcher camera encoder")
        self.assertEqual(
            sight.intent("А я спрашиваю об этом кадре, что ты на нём видишь?", followup=True),
            ("view", False),
        )
        for q in (
            "Фотку можешь сделать?",
            "Фотографируй тогда.",
            "Можешь нас обоих сфоткать?",
            "Сделай, пожалуйста, фотографию сейчас.",
            "Я хочу, чтобы ты меня сфотографировал.",
            "Не мог бы ты сфотографировать меня?",
            "Я думаю, что мы это решим. Сделай фото.",
            "Будь другом, запечатлей этот момент.",
            "Сделай фотографию через 3 секунды.",
        ):
            for focused in (True, False):
                self.assertEqual(sight.intent(q, followup=focused), ("capture", True), q)
        for q in (
            "А можешь включить камеру и описать, что ты видишь?",
            "Посмотри, пожалуйста, сделай фото и посмотри, пожалуйста, кто перед тобой.",
            "Сфотографируй через три секунды и прочитай текст.",
            "Гермес, через три секунды сделай фото и скажи, что перед тобой.",
            "Что я держу в руке?",
            "А ну-ка глянь на меня, какого цвета у меня футболка?",
            "Кто сейчас стоит перед тобой?",
        ):
            for focused in (True, False):
                self.assertEqual(sight.intent(q, followup=focused), ("view", True), q)

    async def test_no_shutter(self):
        for q in (
            "А ты вообще умеешь фотографировать?",
            "Объясни, как сделать снимок.",
            "А если я скажу сделай фотографию через три секунды?",
            "Скажи «сфотографируй нас».",
            "Прочитай вслух следующий текст. Сделай снимок.",
            "Поручи агенту следующее. Сделай фото.",
            "Не фотографируй.",
            "Сфотографируй, нет, отмена.",
            "Сделай фотографию через…",
            "Сделай фото через полчаса.",
            "Сделай фото через 60 секунд.",
            "Сделай фото через две или три секунды.",
            "Сделай снимок каждые три секунды.",
            "Сними меня с дежурства.",
            "Этот снимок сделай светлее.",
            "Подмигни мне.",
            "Посмотри пожалуйста как сейчас работает наш робот.",
            "Прочитай мне текст из папки проекта.",
            "Фотографию можешь отправить другому человеку?",
            "Ты меня уже сфотографировал?",
            "Я здесь.",
            "Опиши фото, которое ты уже сделал.",
            "Какие фото были вчера?",
            "Сделай снимок экрана на компьютере.",
            "Сфотографируй мой пароль.",
            "Фотографируй тогда и отправь всем.",
            "Сделай фото, когда скажу.",
            "Переведи на русский.",
            "Кого ты видишь в списке команды?",
            "Кто может сфотографировать нас?",
            "Ты меня сфоткал?",
            "В следующий раз сделай фото.",
            "Можешь мне показать сделанную фотографию?",
            "Что ты видишь в моей переписке?",
        ):
            self.frame.put(self.red, self.album.store(self.red, fresh=True))
            await self.ask(q)
            self.assertFalse(self.camera.capture.called, q)
            self.frame.clear()
            await self.ask(q)
            self.assertFalse(self.camera.capture.called, q)

    async def test_time_forms(self):
        for part, seconds in [
            ("через 3 секунды", 3),
            ("через три секунды", 3),
            ("секунд через пять", 5),
            ("Подожди десять секунд и", 10),
            ("через двадцать одну секунду", 21),
            ("тридцать секунд спустя", 30),
            ("через секунду", 1),
            ("99 секунд спустя", None),
            ("через 0 секунд", None),
            ("через три секунды через 2 секунды", None),
            ("через минуту", None),
        ]:
            self.assertEqual(sem.duration(part + " сделай снимок")[1], seconds, part)

    async def test_time_and_simulated_protocol(self):
        harness = wire.CameraTests()
        self.addCleanup(harness.doCleanups)
        await harness.asyncSetUp()
        await harness.discover()
        q = "Через три секунды сделай снимок и скажи, что перед тобой."
        ended = time.monotonic()
        # Normal end-of-utterance silence counts toward the requested time.
        await asyncio.sleep(1.2)
        job = asyncio.create_task(sight.prepare(q, harness.session, self.frame, ended=ended))
        self.addCleanup(job.cancel)
        await asyncio.wait_for(harness.started.wait(), 2.5)
        elapsed = time.monotonic() - ended
        self.assertGreaterEqual(elapsed, 2.99)
        self.assertLess(elapsed, 3.30)
        self.assertEqual(await harness.post(data=self.blue), 200)
        photo, reply = await job
        self.assertIsNone(reply)
        self.assertEqual(base64.b64decode(photo["jpeg"]), self.blue)
        self.assertEqual(sight.photo_route(q, photo), ("view", True))
        self.assertEqual(sum(p["method"] == "tools/call" for p in harness.sent), 1)

    async def test_cancel_timer_and_already_late(self):
        q = "Сделай фотографию через 3 секунды."
        self.frame.put(self.red, self.album.store(self.red, fresh=True))
        onset = asyncio.Event()
        job = asyncio.create_task(self.ask(q, interrupted=onset))
        await asyncio.sleep(0.1)
        onset.set()
        self.assertIn("отменил", (await asyncio.wait_for(job, 0.5))[1])
        self.assertFalse(self.frame.focused())
        self.assertIsNone((await self.ask("Отправь мне её в Телеграм"))[0])
        self.assertIn("прошло", (await self.ask(q, ended=time.monotonic() - 6))[1])
        await self.ask("Сделай снимок.", ended=time.monotonic() - 7)
        await self.ask("Сделай снимок.", connected=lambda: False)
        job = asyncio.create_task(self.ask(q))
        await asyncio.sleep(0.08)
        job.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await job
        self.camera.capture.assert_not_called()
        self.assertEqual(len(self.album.entries()), 1)

    async def test_profile_worker_binds_question_mode_and_pixels_without_onnx(self):
        from secrets import token_bytes
        from json import loads, dumps

        key = token_bytes(32)
        question = "Гермес, взгляни сюда и скажи, что видишь."
        # Exercise semantic approval even in CI without any model weights.
        with (
            patch.object(sem, "model_root", return_value=self.album_root),
            patch.object(sem, "classify", return_value=("view", True)),
        ):
            payload, reply = await self.ask(question, view_key=key)
        self.assertIsNone(reply)
        request = dict(
            kind="direct_voice",
            text=question,
            watcher_photo=loads(dumps(payload)),
            _watcher_view_key=key,
        )
        with (
            patch.object(sem, "warm", side_effect=AssertionError("separate host interpreter")),
            patch.object(
                sight, "describe", new=AsyncMock(return_value="Синий предмет.")
            ) as vision,
        ):
            self.assertEqual(await asyncio.to_thread(sight.handle, request), "Синий предмет.")
            for change in (
                dict(_watcher_view_key=None),
                dict(_watcher_view_key=token_bytes(32)),
                dict(text="Другой вопрос."),
                dict(watcher_photo=dict(payload, mode="telegram")),
                dict(watcher_photo=dict(payload, jpeg=base64.b64encode(self.red).decode())),
            ):
                self.assertIn("не подтверждено", sight.handle(dict(request, **change)))
            vision.assert_awaited_once_with(payload["jpeg"], question, None)

    async def test_no_classifier_no_blind_guess(self):
        with (
            patch.object(sem, "model_root", return_value=self.album_root),
            patch.object(sem, "warm", return_value=None),
        ):
            await self.ask("Фотку можешь сделать?")
            await self.ask("Сделай фото.")
            self.camera.capture.assert_not_called()

    async def test_controller_abort_speech_and_queue(self):
        from direct_voice import ProfileAgent, Conversation, STATE
        from test_voice_audio import tone

        ws = SimpleNamespace(
            closed=False, send_json=AsyncMock(), send_bytes=AsyncMock(), close=AsyncMock()
        )
        c = Conversation(ws, object(), AsyncMock(), AsyncMock())
        self.addCleanup(c.decoder.close)
        self.addAsyncCleanup(c.abort)
        # The real control path, with no worker, network or persistent state.
        c.agent = ProfileAgent(STATE)
        c.agent.ask = AsyncMock(side_effect=AssertionError("no external request"))
        c._warm = AsyncMock(return_value=(None, object()))
        c.play = AsyncMock()
        c.camera = self.camera
        c.recent = self.frame
        q = "Сделай фото через три секунды"
        c.submit((q, time.monotonic(), None))
        await asyncio.sleep(0.09)
        self.assertTrue(c.busy())
        await c.command(dict(type="abort"))
        self.assertFalse(c.busy())
        c.submit((q, time.monotonic(), None))
        await asyncio.sleep(0.09)
        for i in range(8):
            c._next_audio(tone(60))
        self.assertTrue(c.camera_interrupted.is_set())
        await asyncio.wait_for(c.task, 0.6)
        self.assertIn("отменил", c.play.await_args.args[0])
        await c.abort()
        c.follow.append((time.monotonic() - 8, b"", q))
        c._serve_follow()
        await asyncio.wait_for(c.task, 0.6)
        self.assertIn("прошло", c.play.await_args.args[0])
        self.camera.capture.assert_not_called()
        c.agent.ask.assert_not_called()

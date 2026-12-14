"""Speech -> private album -> revalidated Hermes request -> simulated Telegram."""

import base64
import contextlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import voice_photo_actions as actions
import voice_sight as sight
from voice_album import Album
from test_voice_vision_followup import synthetic_frame
from test_voice_photo_actions import receipt, HOME

WANT = "Пожалуйста, отправь мне это фото в Telegram."


class Delivery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        enter = self.enterContext
        self.root = Path(enter(tempfile.TemporaryDirectory())).resolve()
        self.album = Album(self.root)
        self.frame = sight.RecentFrame(self.album)
        self.addCleanup(self.frame.clear)
        self.red, self.blue = map(synthetic_frame, ("red", "blue"))
        self.camera = Mock(capture=AsyncMock(side_effect=AssertionError("no camera")))
        self.req = dict(
            session_id="test",
            root_session_id="watcher-agent-" + "a" * 32,
            kind="direct_voice",
            voice_live=True,
        )
        (self.root / "dialog.json").write_text(json.dumps(self.req))
        enter(patch("socket.socket.connect", side_effect=AssertionError("no network")))
        enter(patch.object(actions, "_ROBOT", self.root))
        enter(patch.object(actions.queue, "STATE", self.root))
        enter(
            patch.dict(
                os.environ,
                HERMES_HOME=str(actions.PROFILE_HOME),
                WATCHER_ENABLE_TELEGRAM="1",
                TELEGRAM_BOT_TOKEN="123456:" + "x" * 30,
            )
        )
        enter(patch.object(actions.queue, "configuration", return_value={}))
        enter(
            patch.object(actions.queue, "board", side_effect=lambda: contextlib.nullcontext(None))
        )
        enter(patch.object(actions.queue, "confirmed_home", return_value=HOME))
        self.send = enter(patch.object(actions, "_send", return_value=receipt()))

    async def asyncTearDown(self):
        self.camera.capture.assert_not_called()

    async def prepare(self, q, frame, mode="telegram"):
        p, reply = await sight.prepare(q, self.camera, self.frame)
        self.assertIsNone(reply, q)
        self.assertIsNotNone(p, q)
        self.assertEqual(p["mode"], mode, q)
        self.assertEqual(sight.photo_route(q, p)[0], mode, q)
        self.assertEqual(base64.b64decode(p["jpeg"]), frame)
        if mode == "telegram":
            self.assertNotIn("context", p)
            self.assertRegex(p["delivery_id"], r"^[0-9a-f]{32}$")
        return dict(self.req, text=q, watcher_photo=p)

    async def test_explicit_request_after_picture_question_and_expiry(self):
        self.album.store(self.red)
        self.album.store(self.blue)
        await self.prepare("Опиши первую фотографию", self.red, "view")
        await self.prepare("Какого цвета фон?", self.red, "view")
        self.frame.until = 0
        self.assertIsNone(self.frame.get())
        request = await self.prepare(WANT, self.red)
        self.assertIn("подтвердил", sight.handle(request))
        self.assertIn("уже отправлен", sight.handle(request))
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1:], (HOME, actions._clean_copy(self.red)))
        again = await self.prepare(WANT, self.red)
        self.assertIn("подтвердил", sight.handle(again))
        self.assertEqual(self.send.call_count, 2)
        self.assertEqual(len(self.album.entries()), 2)

    async def test_alternative_word_orders_and_selected_image(self):
        self.album.store(self.red)
        self.album.store(self.blue)
        await self.prepare("Что на первом снимке?", self.red, "view")
        for q in (
            "Мне эту фотографию отправь в Телеграм",
            "Гермес, мне эту фотографию в Телеграм отправь",
            "Можешь мне прислать в Telegram это фото?",
            "Я хочу, чтобы ты прислал мне эту фотку в Телеграм.",
            "Отправь мне её в Телеграм, пожалуйста.",
            "Скинь в телеграм мне эту фотографию.",
            "Пришли еще раз эту фотографию в Телеграм",
            "Ты можешь её отправить мне в телеграм?",
            "Вышли мне в личный телеграм эту фотографию.",
            "Гермес, отправь это фото в Телеграм.",
            "Я хотел бы, чтобы ты это фото отправил мне в телеграмм.",
        ):
            await self.prepare(q, self.red)
        for q in (
            "Отправь последнюю фотографию в Телеграм",
            "Пришли мне фото, которое ты только что сделал, в Telegram.",
            "Скинь мне фотографию в Телеграм, которую ты сделал.",
            "Я хочу чтобы ты мне прислал последнее фото в телеграм.",
        ):
            await self.prepare(q, self.blue)

    async def test_reopen_one_but_no_guess_after_failed_capture_forget_or_ambiguity(self):
        self.album.store(self.red)
        await self.prepare(WANT, self.red)
        self.frame.clear()
        self.album.store(self.blue)
        for q in (WANT, "Отправь её в телеграм", "Пришли мне фото в телеграм"):
            p, reply = await sight.prepare(q, self.camera, self.frame)
            self.assertIsNone(p)
            self.assertTrue(reply)
        await self.prepare("Отправь в телеграм последнее фото", self.blue)
        await sight.prepare("Забудь снимок", self.camera, self.frame)
        self.album.entries()[0].path.unlink()
        for q in (WANT, "Отправь её в телеграм", "Пришли мне фото в телеграм"):
            self.assertIsNone((await sight.prepare(q, self.camera, self.frame))[0])
        self.send.assert_not_called()

    async def test_denials_and_reports_are_never_requests(self):
        self.album.store(self.red)
        for q in (
            "Ты мне отправил эту фотографию в Телеграм?",
            "Я не хочу, чтобы ты отправил мне эту фотографию в Телеграм.",
            "Скажи «Пожалуйста, отправь мне это фото в Telegram»",
            "Я сказал, что хочу, чтобы ты отправил мне это фото в Телеграм.",
            "Отправил ли ты фото в Телеграм?",
            "А почему ты не отправил мне фотографию в Телеграм?",
            "Я хочу чтобы ты мне эту фотку отправил в телеграм потом",
            "Отправь в Telegram фото коллеге.",
            "Отправь мне фото в Telegram и перешли коллеге",
            "Пришли мне эту фотку в Телеграм в группу",
            "Я хочу чтобы ты мне эту фотку отправил в Телеграм @test",
            "Я хочу чтобы ты мне отправил обе фотографии в Телеграм.",
            "Да",
            "В Телеграм",
        ):
            await self.prepare("Опиши последнее фото", self.red, "view")
            p, _ = await sight.prepare(q, self.camera, self.frame)
            self.assertTrue(not p or p["mode"] != "telegram", q)
        self.send.assert_not_called()

    async def test_replay_with_bad_id_or_changed_text_and_uncertain_reply(self):
        self.album.store(self.red)
        request = await self.prepare(WANT, self.red)
        bad = dict(request["watcher_photo"], delivery_id="not-a-turn")
        self.assertNotIn("подтвердил", sight.handle(dict(request, watcher_photo=bad)))
        self.assertNotIn("подтвердил", sight.handle(dict(request, text="Что на фото?")))
        self.send.assert_not_called()
        self.send.side_effect = TimeoutError
        for _ in range(2):
            self.assertIn("Подтверждения отправки нет", sight.handle(request))
        self.send.assert_called_once()

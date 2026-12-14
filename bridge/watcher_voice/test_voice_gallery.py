"""Watcher photo conversations. Private temporary albums, fake camera and test transport."""

import asyncio
import base64
import contextlib
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

from voice_album import Album, _TZ
import voice_photo_actions as actions
import voice_sight as vs
from test_voice_vision_followup import synthetic_frame
from test_voice_photo_actions import receipt, HOME


class GalleryFlow(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.album = Album(self.root)
        self.red, self.blue = map(synthetic_frame, ("red", "blue"))
        self.cam = Mock(capture=AsyncMock(return_value=self.red))
        self.frame = vs.RecentFrame(self.album)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.now = datetime.now(_TZ).replace(hour=10, minute=30, second=0, microsecond=0)
        self.day = self.now - timedelta(days=1)

    async def asyncTearDown(self):
        self.frame.clear()

    def store(self, data, stamp):
        with patch("voice_album.datetime", wraps=datetime) as clock:
            clock.now.return_value = stamp
            return self.album.store(data, fresh=True)

    async def ask(self, text, mode=None, jpeg=None):
        payload, reply = await vs.prepare(text, self.cam, self.frame)
        if mode is None:
            self.assertIsNone(payload, text)
            return reply
        self.assertIsNone(reply, text)
        self.assertEqual(payload["mode"], mode, text)
        self.assertEqual(vs.photo_route(text, payload)[0], mode, text)
        if jpeg:
            self.assertEqual(base64.b64decode(payload["jpeg"]), jpeg, text)
        if mode != "view":
            self.assertNotIn("context", payload)
        return payload

    async def test_reported_phrase_and_multi_turn(self):
        q = "Лучше сделай фотку, посмотри, кто перед тобой."
        data = await self.ask(q, "view", self.red)
        self.assertEqual(self.album.read(self.album.entries()[0]), self.red)
        self.frame.remember(data, q, "Видна вывеска.")
        self.frame.until = 0
        self.assertIsNone(self.frame.get())
        for text in (
            "Сначала опиши его.",
            "Прочти текст.",
            "Переведи на английский.",
            "А во сколько начало?",
            "Сделай краткое резюме текста.",
        ):
            p = await self.ask(text, "view", self.red)
            self.assertEqual(p["context"]["answer"], "Видна вывеска.")
        await self.ask("Отправь в Телеграм", "telegram", self.red)
        await self.ask("Что там написано?", "view", self.red)
        await self.ask("Сохрани снимок в папку проекта Watcher", "save", self.red)
        await self.ask("Покажи рецензенту и спроси его мнение", "reviewer", self.red)
        self.cam.capture.assert_awaited_once()

    async def test_reconnect_and_new_capture(self):
        self.assertIn("сохранил", await self.ask("Сфотографирую."))
        self.cam.capture.return_value = self.blue
        await self.ask("Сделай ещё одну фотографию.")
        self.frame.clear()
        self.frame = vs.RecentFrame(Album(self.root))
        await self.ask("Отправь в Телеграм")
        p = await self.ask("Что на фото?", "view", self.blue)
        self.assertNotIn("context", p)
        await self.ask("Прочти текст на последнем снимке", "view", self.blue)
        await self.ask("Опиши предыдущий кадр", "view", self.red)
        await self.ask("А что слева?", "view", self.red)
        await self.ask("Что на следующей фотографии?", "view", self.blue)
        self.assertEqual(self.cam.capture.await_count, 2)

    async def test_capture_failure_and_write_failure_block_old_frame(self):
        await self.ask("Сделай снимок.")
        self.cam.capture.side_effect = TimeoutError
        self.assertIn("Не получил", await self.ask("Сделай фотку."))
        await self.ask("Что на фото?")
        await self.ask("Отправь этот снимок в Телеграм.")
        self.cam.capture.side_effect = None
        with patch.object(self.album, "store", side_effect=OSError):
            self.assertIn("не смог", await self.ask("Сфоткай и отправь мне в Телеграм."))
        await self.ask("Что на фото?")
        self.assertEqual(len(self.album.entries()), 1)
        await self.ask("Опиши последнее фото", "view", self.red)

    async def test_no_reuse_when_deleted_or_damaged(self):
        self.store(self.blue, self.day)
        await self.ask("Сделай фотографию")
        latest = self.album.entries()[0]
        latest.path.write_bytes(self.blue)
        self.assertIn("Не смог открыть", await self.ask("Отправь в Телеграм"))
        await self.ask("Что на фотографии?")
        latest.path.unlink()
        await self.ask("Пришли мне этот снимок в Телеграм")

    async def test_private_memory_is_cleared_and_topics_separate(self):
        await self.ask("Сделай фото.")
        await self.ask("Что на фотографии?", "view", self.red)
        for q in (
            "Какой у меня список проектов?",
            "Что там с погодой?",
            "Опиши его.",
            "Отправь в Telegram.",
        ):
            await self.ask(q)
        await self.ask("Что на фото?", "view", self.red)
        self.assertIn("остался", await self.ask("Забудь снимок"))
        await self.ask("Сначала опиши его.")
        await self.ask("Пришли этот снимок в Телеграм.")
        self.assertEqual(len(self.album.entries()), 1)

    async def test_list_navigation_and_no_ambiguous_send(self):
        self.store(self.red, self.day)
        self.store(self.blue, self.day + timedelta(hours=1))
        self.store(self.red, self.now)
        self.assertIn("2 снимка", await self.ask("Сколько фотографий за вчера?"))
        q = "Какие фотки ты сделал вчера?"
        p = await self.ask(q, "list")
        self.assertEqual(p["total"], 2)
        self.assertNotIn(str(self.root), json.dumps(p))
        with patch.object(vs, "describe", AsyncMock(side_effect=["Красный фон.", "Синий фон."])):
            result = await asyncio.to_thread(
                vs.handle, dict(text=q, kind="direct_voice", watcher_photo=p)
            )
        self.assertIn("Номер 1, в 10:30. Красный фон.", result)
        self.assertIn("Номер 2, в 11:30. Синий фон.", result)
        await self.ask("Отправь мне эту фотографию в Телеграм.")
        self.assertIn("номер", await self.ask("Отправь мне вчерашнее фото в Телеграм."))
        await self.ask("Опиши вторую", "view", self.blue)
        await self.ask("Прочитай текст.", "view", self.blue)
        await self.ask("Пришли мне её в Телеграм", "telegram", self.blue)
        await self.ask("Опиши первую", "view", self.red)
        await self.ask("Что на вчерашнем фото в 11:30?", "view", self.blue)
        self.cam.capture.assert_not_called()

    async def test_maximum_three_summaries_but_access_first(self):
        self.store(self.red, self.day)
        for i in range(1, 6):
            self.store(self.blue, self.day + timedelta(minutes=i))
        p = await self.ask("Какие фотки я делал вчера?", "list")
        self.assertEqual([i["number"] for i in p["items"]], [4, 5, 6])
        await self.ask("Опиши первую", "view", self.red)
        await self.ask("Опиши шестую", "view", self.blue)
        self.assertIn("нет", await self.ask("Опиши седьмую"))
        await self.ask("Отправь в Телеграм")
        self.cam.capture.assert_not_called()

    async def test_duplicate_clock_empty_day_and_prohibited_commands(self):
        self.store(self.red, self.day)
        self.store(self.blue, self.day + timedelta(seconds=1))
        self.assertIn("нет", await self.ask("Какие фотографии ты сделал позавчера?"))
        self.assertIn("номер", await self.ask("Пришли мне вчерашнее фото в 10:30 в Телеграм."))
        for q in (
            "Да",
            "Если попрошу, сделай фото",
            "Пришли мне все фото в Телеграм.",
            "Не отправляй вчерашнее фото в Телеграм",
            "Пришли вчерашнее фото в чат соседу.",
            "Покажи мне пароль на последнем фото",
            "Сфоткай завтра",
            "Не фотографируй.",
        ):
            await self.ask(q)
        self.cam.capture.assert_not_called()

    async def test_live_checks_with_simulated_telegram_and_idempotent_save(self):
        self.store(self.blue, self.day)
        self.store(self.red, self.now)
        req = dict(
            session_id="test",
            root_session_id="watcher-agent-" + "a" * 32,
            kind="direct_voice",
            voice_live=True,
        )
        (self.root / "dialog.json").write_text(json.dumps(req))
        enter = self.enterContext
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
        enter(patch.object(actions.queue, "board", return_value=contextlib.nullcontext(None)))
        enter(patch.object(actions.queue, "confirmed_home", return_value=HOME))
        send = enter(patch.object(actions, "_send", return_value=receipt()))
        q = "Пришли мне вчерашнее фото в телеграм."
        p = await self.ask(q, "telegram", self.blue)
        self.assertNotIn(
            "подтвердил", vs.handle(dict(req, text="Опиши вчерашнее фото", watcher_photo=p))
        )
        send.assert_not_called()
        self.assertIn("подтвердил", vs.handle(dict(req, text=q, watcher_photo=p)))
        send.assert_called_once()
        self.assertEqual(send.call_args.args[-1], actions._clean_copy(self.blue))
        q = "Сохрани фотографию"
        p = await self.ask(q, "save", self.blue)
        self.assertIn("уже есть", vs.handle(dict(req, text=q, watcher_photo=p)))
        self.assertEqual(len(self.album.entries()), 2)
        await self.ask("Прочитай, что там написано", "view", self.blue)
        self.cam.capture.assert_not_called()

    async def test_same_minute_stays_within_matches(self):
        self.store(self.red, self.day - timedelta(minutes=25))
        self.store(self.red, self.day - timedelta(minutes=5))
        self.store(self.red, self.day + timedelta(seconds=2))
        self.store(self.blue, self.day + timedelta(seconds=17))
        self.assertIn("2 снимка", await self.ask("Опиши фото за вчера в 10:30"))
        await self.ask("Пришли мне вторую в Телеграм", "telegram", self.blue)

    async def test_last_capture_vs_selection_and_topic_change(self):
        self.store(self.red, self.day)
        self.store(self.blue, self.now)
        await self.ask("Опиши последнюю фотографию за сегодня", "view", self.blue)
        self.assertIn("Выбрал", await self.ask("Найди фотографию за вчера в галерее"))
        await self.ask("Пришли мне фото в Телеграм", "telegram", self.red)
        await self.ask("Опиши последнюю фотографию", "view", self.blue)
        await self.ask("Опиши прошлую фотку", "view", self.red)
        self.assertIsNone(await self.ask("Вчера вечером ходили в гости"))
        await self.ask("Пришли мне фото в Телеграм")
        await self.ask("Пришли мне последнее фото в Телеграм", "telegram", self.blue)
        self.cam.capture.assert_not_called()

    async def test_review_specific_day_not_current_image(self):
        self.store(self.red, self.day)
        self.store(self.blue, self.now)
        for q in (
            "Сделай краткое резюме по вчерашней фотографии",
            "Сделай вывод по вчерашнему фото",
        ):
            await self.ask(q, "view", self.red)
        await self.ask("Опиши все фотографии за вчера", "list")
        await self.ask("Опиши вчерашние фотографии", "list")
        q = "Опиши первую"
        p = await self.ask(q, "view", self.red)
        with patch.object(vs, "describe", AsyncMock(return_value="Описание кадра.")) as model:
            await asyncio.to_thread(vs.handle, dict(text=q, kind="direct_voice", watcher_photo=p))
            self.assertIn("к выбору фотографии", model.call_args.args[1])
        await self.ask("Что на второй строке на фото?", "view", self.red)
        self.cam.capture.assert_not_called()

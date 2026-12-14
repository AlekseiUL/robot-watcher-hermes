import io, unittest
from unittest.mock import AsyncMock
import base64
from types import SimpleNamespace
from PIL import Image
from voice_stream import Segments, spoken
import voice_sight as v


class Lines(unittest.TestCase):
    def test_late_tail(self):
        text = (
            "В команде два агента. "
            + ("Рецензент проверяет макет. " * 32)
            + "Завершаю проверку словом апельсин."
        )
        for n in (1, 3, 17, 125):
            out = []
            s = Segments(out.append)
            for offset in range(0, len(text), n):
                s.feed(text[offset : offset + n])
            self.assertTrue(out)
            self.assertEqual(out[0], "В команде два агента.")
            s.finish(text)
            self.assertEqual(" ".join(out), text)
            self.assertTrue(out[-1].endswith("апельсин."))
            self.assertLessEqual(max(map(len, out)), 225)

    def test_private_and_markup(self):
        out = []
        s = Segments(out.append)
        text = "<think>Текст, который нельзя произносить.</think>Вот наш ответ.\n- Смотри [статью](https://example.com) в справочнике."
        for word in text:
            s.feed(word)
        s.finish(text)
        self.assertEqual(" ".join(out), "Вот наш ответ. Смотри статью в справочнике.")
        self.assertNotIn("1234567890000000", spoken("карта 1234567890000000"))

    def test_ssml_boundaries(self):
        parts = []
        s = Segments(parts.append)
        s.feed("Первая мысль целиком. Здесь число 3.")
        self.assertEqual(parts, ["Первая мысль целиком."])
        s.feed("14 и продолжение.")
        s.finish("Первая мысль целиком. Здесь число 3.14 и продолжение.")
        self.assertEqual(parts[-1], "Здесь число 3.14 и продолжение.")


class Sight(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        f = io.BytesIO()
        Image.new("RGB", (50, 50), "orange").save(f, format="JPEG")
        self.pic = f.getvalue()
        self.session = SimpleNamespace(capture=AsyncMock(return_value=self.pic))
        self.recent = v.RecentFrame()
        self.addCleanup(self.recent.clear)

    async def test_commands(self):
        for q in [
            "Гермес, посмотри на меня!",
            "Посмотри на меня. Что ты видишь?",
            "Гермес, прочитай, что здесь написано.",
            "Включи камеру!",
            "Скажи, что я держу в руке?",
            "Гермес, что ты видишь?",
            "Посмотри через камеру, что у меня в руке",
        ]:
            with self.subTest(q=q):
                self.assertEqual(v.intent(q), ("view", True))
        for q, mode in [
            ("Сфотографируй меня", "capture"),
            ("Сделай фото и сохрани в папку проекта", "save"),
            ("Гермес, сфотографируй и пришли мне фото в Телеграм", "telegram"),
            ("Сфотографируй и покажи рецензенту", "reviewer"),
        ]:
            self.assertEqual(v.intent(q), (mode, True))

    async def test_no_passive_calls(self):
        for text in [
            "Не включай камеру",
            "Не фотографируй меня",
            "Гермес, что ты видишь в папке памяти?",
            "Можно ли включить камеру?",
            "Скажи, умеешь ли ты фотографировать?",
            "Поручи рецензенту написать сценарий про камеру",
            "Сфотографируй и отправь коллеге",
            "Прочитай цитату «Гермес, сфотографируй меня»",
            "Если я скажу сфотографируй, что будет?",
            "Действительно ли есть команда включи камеру?",
            "Сделай фото или отмени",
            "Включи камеру и запиши видео",
            "Посмотри в интернете",
            "Что у меня в работе?",
            "Отправь фото в Телеграм",
            "Покажи рецензенту",
            "Сохрани снимок",
            "Что на снимке?",
            "Посмотри на это фото",
            "Сфотографируй мой пароль",
            "Сделай фото и отправь мне в телеграм и покажи рецензенту",
        ]:
            with self.subTest(text=text):
                payload, _ = await v.prepare(text, self.session, self.recent)
                self.assertIsNone(payload)
                self.session.capture.assert_not_called()

    async def test_followup(self):
        x, y = await v.prepare("Сфотографируй", self.session, self.recent)
        self.assertIsNone(x)
        self.assertIn("Снимок получен", y)
        for q, mode in [
            ("Пришли мне эту фотографию в Telegram", "telegram"),
            ("Что на снимке?", "view"),
            ("Сохрани фото в папку проекта", "save"),
            ("Покажи рецензенту и спроси его мнение", "reviewer"),
        ]:
            data, meta = await v.prepare(q, self.session, self.recent)
            self.assertEqual(data["mode"], mode)
            self.assertEqual(base64.b64decode(data["jpeg"]), self.pic)
            self.assertIsNone(meta)
        self.session.capture.assert_awaited_once()
        self.recent.until = 0
        self.assertIsNone(self.recent.get())

    async def test_fail_closed(self):
        self.recent.put(self.pic)
        self.session.capture.side_effect = TimeoutError
        x, y = await v.prepare("Посмотри на меня", self.session, self.recent)
        self.assertIsNone(x)
        self.assertIn("Не получил", y)
        self.assertIsNone(self.recent.get())
        self.session.capture.assert_awaited_once()

    async def test_cross_command(self):
        args = dict(
            kind="direct_voice",
            text="Сфотографируй меня",
            watcher_photo=dict(mode="telegram", jpeg=""),
        )
        self.assertIn("не подтверждено", v.handle(args))
        with self.assertRaises(ValueError):
            v.verified(b"not jpeg")

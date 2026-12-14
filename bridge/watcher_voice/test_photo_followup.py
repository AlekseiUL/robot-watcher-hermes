"""Only exercise the pre-dispatch decision. No real camera, bot or files."""

import base64
import unittest
from unittest.mock import AsyncMock, Mock

import voice_sight as v


FRAME = b"frame in this voice connection"
SHORT = (
    "Да. Отправь в Телеграм.",
    "Отправь в Телеграм",
    "Да, отправь мне её в Телеграм.",
    "Пришли мне его в Telegram",
    "Гермес, отправь мне в Телеграм, пожалуйста.",
)
EXPLICIT = "Отправь этот снимок в Телеграм"


class PhotoFollowup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.recent = v.RecentFrame()
        self.session = Mock(capture=AsyncMock(side_effect=AssertionError("unexpected capture")))

    async def asyncTearDown(self):
        self.recent.clear()
        self.session.capture.assert_not_called()

    async def check(self, text, expected=False):
        payload, reply = await v.prepare(text, self.session, self.recent)
        if expected:
            self.assertIsNotNone(payload, text)
            self.assertIsNone(reply)
            self.assertEqual(payload["mode"], "telegram")
            self.assertEqual(base64.b64decode(payload["jpeg"], validate=True), FRAME)
        else:
            self.assertIsNone(payload, text)

    async def test_direct_followup_uses_current_frame(self):
        for text in SHORT + (EXPLICIT, "Скинь мне фотку в Телеграм"):
            with self.subTest(text=text):
                self.recent.put(FRAME)
                await self.check(text, True)

    async def test_natural_word_order(self):
        for text in (
            "Гермес, здорово, сделай, пожалуйста, фото.",
            "Гермес, пожалуйста, фото сделай.",
            "Сделай мою фотографию.",
            "Гермес, здравствуй! Фотографию мне сделай.",
            "Гермес, меня сфотографируй!",
        ):
            self.assertEqual(v.intent(text), ("capture", True), text)
        for text in (
            "Фото сделай ярче.",
            "Фото не делай",
            "Можно я скажу фото сделай?",
            "Покажи как фото сделать",
            "Давай представим что ты отправь в Телеграм",
        ):
            self.assertNotEqual(v.intent(text), ("capture", True), text)
        for text in (
            "В Телеграм отправь.",
            "Фотографию пришли мне в Телеграм.",
            "Мне в Телеграм отправь фото.",
            "Отправь в Телеграм этот снимок.",
        ):
            self.recent.put(FRAME)
            await self.check(text, True)

    async def test_offer_requires_action(self):
        self.recent.put(FRAME)
        payload, reply = await v.prepare("Да", self.session, self.recent)
        self.assertIsNone(payload)
        self.assertIn("Телеграм", reply)
        await self.check("Да, отправь в Телеграм!", True)

    async def test_no_frame_or_stale_frame(self):
        for text in SHORT + (EXPLICIT, "Скинь мне фотку в Телеграм"):
            with self.subTest(text=text):
                self.recent.clear()
                await self.check(text)
                self.recent.put(FRAME)
                self.recent.clear()
                await self.check(text)
                self.recent.put(FRAME)
                self.recent.until = 0
                await self.check(text)

    async def test_intervening_topic_requires_explicit_reference(self):
        for text in SHORT:
            with self.subTest(text=text):
                self.recent.put(FRAME)
                await self.check("Какая завтра погода?")
                await self.check(text)
                await self.check(EXPLICIT, True)
                await self.check("Скинь мне фотку в Телеграм", True)

    async def test_no_implied_consent_or_other_recipient(self):
        for text in (
            "Да",
            "Да, давай",
            "В Телеграм",
            "Нет, отправь в Телеграм",
            "Не отправляй в Телеграм",
            "Да, не отправь мне её в Телеграм",
            "Если попрошу, отправь в Телеграм",
            "Отправь в Телеграм, если я разрешу",
            "Отправь в Телеграм соседу",
            "Отправь ему в Telegram",
            "Пришли мне его в Telegram в общий чат",
            "Отправь в Телеграм @test",
            "Да, отправь мне её в Телеграм и опубликуй",
            "Отправь отчёт в Телеграм",
        ):
            with self.subTest(text=text):
                self.recent.put(FRAME)
                await self.check(text)

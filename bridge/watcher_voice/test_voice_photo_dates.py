"""Saved-photo speech, tested independently of camera, storage, Hermes and Telegram."""

from datetime import date, datetime, time, timezone
import unittest

from voice_photo_dates import AlbumQuery, _ZONE, parse


TODAY = date(2020, 12, 14)
YESTERDAY = date(2020, 12, 13)
SATURDAY = date(2020, 12, 12)


class PhotoDates(unittest.TestCase):
    def check(self, phrases, expected, *, browsing=False):
        for text in phrases:
            with self.subTest(text=text):
                self.assertEqual(parse(text, browsing=browsing, today=TODAY), expected)

    def test_inventory(self):
        self.check(
            [
                "Какие фото есть?",
                "Есть ли у тебя фотографии?",
                "Гермес, перечисли снимки.",
                "Какие фотографии в галерее?",
                "Какие фото ты сделал?",
            ],
            AlbumQuery("list"),
        )
        self.check(
            [
                "Что за фото вчера?",
                "Какие фотки сделал вчера?",
                "Что за вчерашние фото?",
                "Фото за вчера",
                "Какие фотографии ты сделал 13 декабря 2020 года?",
                "Покажи вчерашние фото",
                "Покажи снимки за 13.12.2020",
            ],
            AlbumQuery("list", YESTERDAY),
        )
        self.check(
            [
                "Сколько фото ты сделал вчера?",
                "Сколько вчера было фотографий?",
                "Сколько фоток за 13-е декабря?",
            ],
            AlbumQuery("list", YESTERDAY, count_only=True),
        )
        self.check(
            ["Какие фотографии сделаны 14-го?", "Фото за сегодня", "Какие фотки за 14-е?"],
            AlbumQuery("list", TODAY),
        )

    def test_view_uses_local_day_or_time(self):
        self.check(
            [
                "Прочитай текст на фото от 12.12.2020",
                "Что видно на снимке за 12 декабря?",
                "Что на фото от двенадцатого декабря?",
                "Опиши позавчерашнее фото.",
                "Какого цвета стена на фотографии от 12-го?",
            ],
            AlbumQuery("view", SATURDAY),
        )
        self.check(
            ["Что на вчерашнем фото в 09:25?", "Опиши снимок от 13 декабря в 9 часов 25 минут"],
            AlbumQuery("view", YESTERDAY, at=time(9, 25)),
        )
        self.check(
            ["Снимок 14-го в 13:00", "Выбери фото от 14 декабря в 13 часов"],
            AlbumQuery("select", TODAY, at=time(13)),
        )
        self.check(
            ["Покажи вчерашнюю фотографию", "Выбери фото за вчера"], AlbumQuery("select", YESTERDAY)
        )

    def test_position(self):
        self.check(
            [
                "Что на последнем фото?",
                "Расскажи, кто на последнем снимке",
                "Сколько людей на последней фотографии?",
                "Последний снимок, что на нем?",
            ],
            AlbumQuery("view", position="last"),
        )
        for phrase, position in [
            ("Выбери первую фотографию", "first"),
            ("Следующее фото", "next"),
            ("Открой предыдущую фотографию", "previous"),
            ("Фото номер один", 1),
            ("фото 2", 2),
            ("Фото под номером три", 3),
            ("Фотография №5", 5),
            ("покажи четырнадцатый снимок", 14),
            ("второй кадр", 2),
        ]:
            self.check([phrase], AlbumQuery("select", position=position))
        self.check(
            [
                "Опиши второе фото за вчера",
                "Что видно на второй вчерашней фотографии?",
                "Прочитай текст на фотографии номер 2 за 13.12.2020",
            ],
            AlbumQuery("view", YESTERDAY, 2),
        )

    def test_album_time_zone_rollover(self):
        after_midnight = datetime(2021, 1, 1, 0, 10, tzinfo=_ZONE).astimezone(timezone.utc)
        self.assertEqual(
            parse("Сегодняшние фото", today=after_midnight), AlbumQuery("list", date(2021, 1, 1))
        )
        self.assertEqual(
            parse("Вчерашние фото", today=after_midnight), AlbumQuery("list", date(2020, 12, 31))
        )
        self.assertEqual(
            parse("Фотографии за позавчера", today=date(2024, 3, 2)),
            AlbumQuery("list", date(2024, 2, 29)),
        )

    def test_short_followups_require_browsing(self):
        for phrase, query in [
            ("А вчера?", AlbumQuery("list", YESTERDAY)),
            ("А за 12 декабря?", AlbumQuery("list", SATURDAY)),
            ("А сколько позавчера?", AlbumQuery("list", SATURDAY, count_only=True)),
            ("Опиши вторую", AlbumQuery("view", position=2)),
            ("Что на первой?", AlbumQuery("view", position="first")),
            ("Предыдущая", AlbumQuery("select", position="previous")),
            ("Номер 4", AlbumQuery("select", position=4)),
            ("Отправь мне вторую в Telegram", AlbumQuery("telegram", position=2)),
        ]:
            self.check([phrase], None)
            self.check([phrase], query, browsing=True)

    def test_current_camera_and_unrelated_turns(self):
        unchanged = [
            "Сделай фото",
            "Сфоткай меня",
            "Сними фото и отправь в Телеграм",
            "Сохрани последнюю фотографию",
            "Сохрани фото в папку проекта",
            "Что на этом фото?",
            "Какого цвета предмет на снимке?",
            "Расскажи подробнее",
            "Опиши снимок",
            "Сколько человек на фото?",
            "О чём идёт речь?",
            "Отправь мне эту фотографию в Телеграм",
            "Покажи снимок рецензенту",
            "Фото сделай",
            "Какая погода вчера?",
            "Вчера была встреча?",
            "Кто на фото?",
            "Когда следующий выпуск?",
            "Сегодня отправь письмо",
            "Гермес, привет!",
        ]
        for active in (False, True):
            self.check(unchanged, None, browsing=active)

    def test_browsing_preserves_questions_about_current_picture(self):
        self.check(
            [
                "Прочти вторую строку",
                "Прочитай вторую строку",
                "Какого числа встреча?",
                "Переведи текст",
                "Что на фото, которое ты только что сделал?",
                "Сколько людей на фото?",
            ],
            None,
            browsing=True,
        )
        self.check(
            [
                "Какие фото ты сделал вчера?",
                "Какие фотографии ты делал вчера?",
                "Что было на вчерашних фотографиях?",
            ],
            AlbumQuery("list", YESTERDAY),
            browsing=True,
        )
        self.check(
            ["Сколько фотографий у тебя в архиве?"],
            AlbumQuery("list", count_only=True),
            browsing=True,
        )
        self.check(
            ["Опиши вторую фотографию за вчера"], AlbumQuery("view", YESTERDAY, 2), browsing=True
        )

    def test_invalid_or_ambiguous_never_falls_back_to_camera(self):
        self.check(
            [
                "Что на фото от 31 февраля?",
                "Опиши фотографию от 31.13.2020",
                "Фото 00.12.2020",
                "Фото за 29 февраля 2019",
                "Фото 12.12.26",
                "Что на фото от 2019-12-12?",
                "Фото за 15 декабря",
                "Фотографии за завтра",
                "Фотографии за 32-го",
                "Фото за вчера или позавчера",
                "Фото за 12 и 13 декабря",
                "Фотографии за прошлую неделю",
                "Что на фото за 12 декабря в 25:00?",
                "Что на фото в 11:62?",
                "Фото вчера около 12:00",
                "Опиши первое и второе фото",
                "Фото №0",
                "Номер 7 фото номер 4",
                "Расскажи о двух последних фото",
                "Не описывай вчерашнее фото",
                "Фото вчера в девять",
                "Отправь мне фото за 30 февраля в Телеграм",
                "Отправь мне фото №2 в 10:35 в Телеграм",
            ],
            AlbumQuery("clarify"),
        )

    def test_one_explicit_private_destination(self):
        self.check(
            [
                "Отправь мне вчерашнее фото в телеграм",
                "Вышли вчерашний снимок в мой Telegram",
                "Гермес, пожалуйста, пришли мне в Телеграм фото за вчера",
                "Перешли вчерашнюю фотографию мне в Телеграм.",
                "Вчерашнее фото отправь мне в телеграм",
                "Скинь вчерашнюю фотку в личный телеграм",
                "Отправь фото за вчера в телеграм в личку",
            ],
            AlbumQuery("telegram", YESTERDAY),
        )
        self.check(
            [
                "Отправь мне второе фото за вчера в телеграм",
                "Пришли мне в Telegram фотку номер два за 13 декабря",
            ],
            AlbumQuery("telegram", YESTERDAY, 2),
        )
        self.check(
            ["Пришли мне в Telegram фотографию за вчера в 12:20"],
            AlbumQuery("telegram", YESTERDAY, at=time(12, 20)),
        )

    def test_no_implicit_or_multiple_sends(self):
        self.check(
            [
                "Отправь вчерашнее фото в Телеграм",
                "Отправь мне вчерашнее фото",
                "Пришли мне вчерашние фото в Telegram",
                "Отправь мне все фото за вчера в Телеграм",
                "Не отправь мне последнюю фотографию в Telegram",
                "Не отправляй мне вчерашнее фото в Телеграм",
                "Отправь мне и рецензенту последнее фото в Телеграм",
                "Вышли вчерашний снимок ему в Телеграм",
                "Отправь мне фото за вчера в телеграм и в телеграм",
                "Отправь мне вторую фотку в Телеграм группе",
                "Пришли вчерашнее фото в мой телеграм и маме",
                "Отправь мне и ему в Telegram последнюю фотографию",
                "Пришли мне в телеграм вчерашнее фото в группу",
                "Отправь мне в Telegram первый и третий снимок",
                "Скинь мне вчерашнее фото в Telegram @friend",
                "Отправь мне в телеграм предпоследнее фото",
                "Повтори «отправь мне вчерашнее фото в телеграм»",
                "Если отправить мне последнее фото в Телеграм, что будет?",
                "Ты можешь отправить мне первое фото в Telegram?",
                "Отправь мне фото за вчера в Telegram. Удали его.",
            ],
            AlbumQuery("clarify"),
        )


if __name__ == "__main__":
    unittest.main()

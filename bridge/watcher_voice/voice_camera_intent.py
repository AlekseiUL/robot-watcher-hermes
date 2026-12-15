"""Host-local Watcher camera intent. No network, user text cache, tools or camera I/O."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import logging
import os
import re
import stat
import time

LOG = logging.getLogger("watcher.direct")
# SHA-256 of the public vocabulary at the pinned MiniLM revision.
_VOCAB_SHA256 = "fa685fc160bbdbab64058d4fc91b60e62d207e8dc60b9af5c002c5ab946ded00"
MODEL_FILES = {
    "model_optimized.onnx": "634d0f66c29dc934c8fa72b8a4fe91dd4d420a22f1d82a241058d4316e659a99",
    "tokenizer.json": _VOCAB_SHA256,
}

# Synthetic training data, not commands. Compare embeddings of complete messages.
# Keep hard negatives close to positive examples, including similar camera vocabulary.
_EXAMPLES = {
    "capture": """Сделай снимок
Сделай мне фотографию
Сфотографируй
Фотографируй
Фотографируй меня
Давай фотку
Снимай на камеру один кадр
Сними меня на память
Сфоткай нас вместе
Сфотографируй это
Сфотографируй эту вещь на столе
Щёлкни нас на память
Сделай новое фото прямо сейчас
Можешь сфотографировать нас вдвоём
Сфоткаешь
Сможешь нас снять на фото
Запечатлей этот момент
Хочу чтобы ты меня сфотографировал
Давай запечатлим это на память
Давай ещё один кадр
Сними один кадр
Сделай фотку того что перед тобой
Сделай снимок камерой робота
Фотку сделай
Сними портрет
Можешь сделать нам селфи
Сними то что я тебе показываю
Давай фоточку на память
Сфотографируй нас ещё раз
Можешь щёлкнуть меня
Пора фотографироваться сделай кадр
Сделай фотографию этой страницы
Сфотографируй меня сейчас
Нажми на спуск затвора
Можешь меня щёлкнуть на фото
Щёлкни меня
Сфоткай
Сфотографируй меня
Сними то что перед тобой на фото
Нужен кадр прямо сейчас
Сделай на память один снимок
Мне нужна новая фотография с камеры
Фото сделай
Фоточку можешь сделать
Сфотографируй то что я показываю
Можешь сделать фото
А фотографию можно сделать прямо сейчас
Давай фотографируй уже
Нужна новая фотография можешь снять
Запечатлей то что я показываю
Снимешь меня на свой фотоаппарат
Сфотографируй нас пожалуйста
Сделай один свежий кадр
Фотографию сделаешь""",
    "view": """Посмотри на меня
Посмотри что я показываю
Открой камеру и расскажи что там
Включи камеру
Можешь посмотреть через камеру
Глянь на то что я держу и объясни что это
Оглянись что ты видишь вокруг
Что ты видишь
Что сейчас перед тобой
Опиши что видишь
Кто стоит перед тобой
Кого видишь перед собой
Кто там у тебя перед камерой
Посмотри на меня и опиши как я одет
Как я выгляжу сейчас
Что я сейчас держу в руке
Сколько пальцев я показываю
Какого цвета предмет который я тебе показываю
Скажи что у меня на столе
Расскажи что находится прямо перед объективом
Можешь разглядеть что у меня в руках
Прочитай что здесь написано
Глянь на эту надпись и переведи
Прочитай с листа который перед тобой
Посмотри на эту вещь
Посмотри на этот экран
Взгляни на эту бумагу и прочитай текст вслух
Сфотографируй меня и опиши что получилось
Сделай снимок и расскажи что на нём
Сфоткай и скажи кто там
Сними кадр и посмотри что перед тобой
Сделай фото и объясни что это такое
Сфотографируй и посмотри кто перед камерой
Сделай фотографию и прочитай текст
Сними страницу и скажи что на ней написано
Сфотографируй этот пример и реши его
Сними фото и реши задачу
Сфотографируй страницу и переведи её
Сфоткай и прочти надпись на ней
Сделай кадр и прочти надпись
Сфотографируй и прочитай
Сделай снимок затем скажи сколько предметов на фотографии
Сфотографируй и посчитай сколько предметов в кадре
Сделай фото и прочитай мне что там написано
Посмотри на людей и назови их число
Что я показываю в объектив
Скажи что это у меня в руке
Можешь заглянуть и сказать что перед тобой
Какого цвета предмет в моей руке
Видишь что я тебе показываю
Кто перед тобой
Что написано на листке который я показываю
Сделай фотографию и по ней опиши что увидел
Что у меня сейчас в руках
Глянь сюда что это такое
Видно что я держу перед твоей камерой
Пожалуйста сфотографируй и назови цену со снимка
Сфотографируй эту записку и переведи её на русский
Сфоткай и перескажи
Сфотографируй и опиши кто перед тобой
Сделай снимок и сосчитай людей на нём
Сфоткай бумагу и переведи текст на английский
Сними ценник и скажи цену
Прочти с камеры что написано на коробке
Сними и расскажи какой предмет у меня в руках
Опиши человека перед собой
Взгляни что там у тебя впереди
Сделай снимок и опиши обстановку
Можешь сделать фото и сказать кого ты видишь
Что ты видишь если смотреть через объектив
Посмотри камерой и опиши всё вокруг
Можешь описать что у тебя перед глазами""",
    "existing": """Что на этой фотографии
Прочитай текст на снимке
Какая у меня причёска на фото
Расскажи что на последнем фото
Кто изображён на фотографии
Что получилось на прошлом снимке
Опиши фотографию
Переведи надпись со снимка
Что видно на этом изображении
Можешь описать кадр который уже снял
Прочитай что написано на той фотографии
Сколько людей на этом кадре
Опиши его подробнее
Что он держит в руках
Какого цвета его одежда
Найди вчерашнюю фотографию
Покажи мои снимки
Отправь мне снимок
Сделай фото светлее
Улучши качество снимка
Посмотри на эту фотографию
Хочу посмотреть старые фото
Ты уже фотографировал
Ты сделал снимок
Что ты видел тогда
Где моя фотография
Расскажи про этот кадр что на нём видно
По поводу этой фотографии что ты на ней видишь
Можешь рассказать что там на нём
А на том кадре кого видишь
Что на ней написано
Я спрашиваю про снимок который ты сделал
Что ты можешь сказать об этом снимке
Что видно на нём
Давай разберём фото которое ты только что сделал""",
    "other": """Ты умеешь делать фотографии
Сможешь ли ты сделать снимок
Камера у тебя работает
Нужно научить робота фотографировать
Возможно ли запустить камеру
А ты вообще фотографируешь
Как лучше фотографировать
Объясни как сделать снимок
Почему ты меня не сфотографировал
Можешь рассказывать о фотографиях
Ты можешь видеть меня
Я сам сфотографирую
Я хочу сфотографировать тебя
Я сфотографировал это
Я сейчас сделаю фото
Я попросил тебя фотографировать
Камера выключена
Вчера мы фотографировались
Когда научишься фотографировать
Не включай камеру
Я передумал не снимай
Мне не нужна фотография
Мы обсуждали как можно делать фото
Какую камеру купить
Займись настройкой камеры
Расскажи как устроен объектив
Сделай картинку
Нарисуй мой портрет
Создай изображение с котом
Сделай скриншот экрана
Сними видео
Можешь снять ролик
Сними деньги со счёта
Сними меня с дежурства
Сними задачу с контроля
Сними крышку
Скажи что у нас сейчас в работе
Посмотри как работает робот
Посмотри на этот проект
Что ты видишь в папке
Кого ты видишь в списке
Как ты видишь наше будущее
Кто перед тобой выступал
Перескажи этот текст
Проверь что у меня в календаре
Покажи время
Скажи который час
Расскажи что ты умеешь
Опиши мне что произошло
Как у тебя дела
Это тест связи
Что дальше
Давай
Снимай куртку
Где можно посмотреть список кадров
Хочу научиться фотографировать
Сделай фото с помощью нейросети
Сделай копию фотографии
Придумай подпись к фотографии
Подскажи как сделать интересное фото
Фото получилось
Тебе видно экран
Что перед тобой за задача
Я покажу тебе как фотографировать
Ты уже видишь о чём мы говорим
У тебя есть глаза
Покажи что такое фотография
Скажи что перед тобой стоит задача
Это камера
Сфотографировала мама
Расскажи что видишь в сообщениях
Кто у тебя в команде
Прочитай
Прочитай надпись
Прочти текст
Прочитай мне этот текст
Переведи это на русский язык
Переведи на английский
Я тут
Я здесь
Прочитай снова
Сейчас объясню
Смотри сюда
Вот здесь
Расскажи что ты знаешь
Прочитай второй абзац
Покажи мне это
Посмотри и скажи
Посмотри пожалуйста
Смотри
Обрати внимание
Объясни
Напомни мне сделать фотографию
Заведи таймер
Посмотри в окно
Хочу фото
Посмотри на снимки из телефона
Сделай мне сюрприз
Фотография
Фотокамера
Один
Один раз
Дай мне минуту
Привет
Слушай
Ответь мне
Подмигни мне
Какое у тебя выражение лица
Отключи камеру
Включи звук
Расскажи о себе
Скажи что-нибудь
Какое сегодня число
Хорошо
Я говорю про камеру
Видно что-нибудь
Включена ли камера
А у тебя есть камера
Купи мне фотоаппарат
Опиши это
Готово
Я хочу снимки
Ты снимаешь сейчас
Покажи своё лицо
Мне нужна помощь
Сделай громче
Посмотри мои фотографии
Собираюсь сделать фотографию
Мы фотографируемся
Да
Сейчас""",
}


def normalize(text):
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


class Encoder:
    def __init__(self, root):
        import numpy as np
        from tokenizers import Tokenizer
        import onnxruntime as ort

        self.np = np
        for name, sha in MODEL_FILES.items():
            info = (root / name).lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
            ):
                raise ValueError("unsafe camera model file")
            with (root / name).open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha:
                    raise ValueError("unexpected camera encoder")
        self.tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        self.tokenizer.no_truncation()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = ort.InferenceSession(
            str(root / "model_optimized.onnx"), opts, providers=["CPUExecutionProvider"]
        )
        examples = [
            (i, normalize(q))
            for i, block in enumerate(_EXAMPLES.values())
            for q in block.splitlines()
        ]
        labels, questions = zip(*examples)
        self.labels = np.asarray(labels)
        self.vectors = np.concatenate(
            [self.encode(questions[i : i + 8]) for i in range(0, len(questions), 8)]
        )
        # A second, independent similarity measure limits false positives on
        # short, unrelated utterances. No literal command matching.
        self.features = {}
        rows = []
        for i, q in enumerate(questions):
            row = self.parts(q)
            rows.append(row)
            for p in row:
                self.features.setdefault(p, []).append(i)
        self.length = np.sqrt([len(row) for row in rows])
        gram = self.vectors @ self.vectors.T
        K = np.exp(3 * (gram - 1))
        self.weights = np.linalg.solve(
            K + 0.1 * np.eye(len(questions)), np.eye(len(_EXAMPLES))[self.labels]
        )

    def encode(self, questions):
        np = self.np
        batch = self.tokenizer.encode_batch(list(questions))
        if len(batch[0].ids) > 128:
            raise ValueError("utterance too long")
        ids = np.asarray([t.ids for t in batch], dtype=np.int64)
        mask = np.asarray([t.attention_mask for t in batch], dtype=np.int64)
        hidden = self.session.run(
            ["last_hidden_state"],
            dict(input_ids=ids, attention_mask=mask, token_type_ids=np.zeros_like(ids)),
        )[0]
        pooled = (hidden * mask[:, :, None]).sum(axis=1)
        return pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-8)

    @staticmethod
    def parts(q):
        s = " " + q + " "
        return {s[i : i + n] for n in (3, 4, 5) for i in range(len(s) - n + 1)}

    def lexical(self, q):
        np = self.np
        pieces = self.parts(normalize(q))
        hits = [i for p in pieces for i in self.features.get(p, ())]
        counts = (
            np.bincount(hits, minlength=len(self.length)) if hits else np.zeros(len(self.length))
        )
        distances = counts / (self.length * max(len(pieces), 1) ** 0.5)
        return np.array([distances[self.labels == i].max() for i in range(len(_EXAMPLES))])

    def scores(self, phrase):
        np = self.np
        cos = self.vectors @ self.encode([normalize(phrase)])[0]
        near = np.array([cos[self.labels == i].max() for i in range(len(_EXAMPLES))])
        vote = np.exp(3 * (cos - 1)) @ self.weights
        return vote, near


# Parse a duration, never an action. Missing, repeated and out-of-range
# durations must not be converted to immediate shots.
_NUMBERS = {
    w: i
    for i, w in enumerate(
        (
            "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать "
            "двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать "
            "восемнадцать девятнадцать двадцать"
        ).split()
    )
}
_NUMBERS.update(одну=1, одна=1, две=2, тридцать=30, пару=2)
_NUMBERS.update(
    {"двадцать " + w: 20 + n for w, n in tuple(_NUMBERS.items()) if 1 <= n <= 9 and w != "пару"}
)
_N = r"(?:[1-9]\d?|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
_S = r"(?:секунд(?:а|ы|у|очки|очку|ок)?|сек|с)"
_TIMER = re.compile(
    rf"\b(?:(?:через|спустя|с задержкой (?:в |на )?|с таймером (?:на )?|подожди(?: еще)?|"
    rf"выжди|жди|дай мне|отсчитай|таймер на) *(?P<n>{_N}) +{_S}|"
    rf"через секунду|секунд через (?P<reverse>{_N})|(?P<after>{_N}) +{_S} спустя)\b"
)
_UNRESOLVED = re.compile(
    r"\b(?:через(?! (?:свою |твою )?(?:камеру|объектив)\b)|секунд\w*|сек|минут\w*|полчаса|час(?:а|ов)?|"
    r"таймер\w*|по команде|спустя|задержк\w*|подожд\w*|погоди|попозже|позже|перед тем|после|когда|"
    r"до того|как только|утром|вечером|днем|ночью|на счет|завтра|сначала подожди|периодически|"
    r"кажд\w*|сери\w*|несколько|дважды|пару раз|два раза|раз в|раза|подряд|ежесекундно|"
    r"(?:две|два|три|четыре|пять|шесть|семь|восемь|девять|десять|много) (?:снимк\w*|кадр\w*|фото\w*))\b|\d"
)


def duration(q):
    """Return (remaining utterance, seconds); None is ambiguous timing."""
    q = " ".join(re.sub(r"[,!?;:]+|\bпожалуйста\b", " ", q.lower().replace("ё", "е")).split())
    matches = list(_TIMER.finditer(q))
    if not matches:
        return q, None if _UNRESOLVED.search(q) else 0
    if len(matches) > 1:
        return q, None
    m = matches[0]
    number = m["n"] or m["reverse"] or m["after"] or "одну"
    seconds = int(number) if number.isdigit() else _NUMBERS[number]
    core = " ".join((q[: m.start()] + " " + q[m.end() :]).strip(" .").split())
    if (
        not 1 <= seconds <= 30
        or _UNRESOLVED.search(core)
        or re.search(r"\b(?:или|либо|примерно|около|где то|где-то|с половиной)\b", core)
    ):
        return q, None
    return core, seconds


def model_root():
    from watcher_config import STATE

    return STATE / "camera-model-v1"


@lru_cache(maxsize=1)
def warm():
    started = time.monotonic()
    try:
        root = model_root()
        if not os.path.lexists(root):
            LOG.info("camera intent not installed, using classic rules")
            return None
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise ValueError("unsafe camera model directory")
        encoder = Encoder(root)
        LOG.info("camera intent ready %.3f", time.monotonic() - started)
        return encoder
    except Exception as exc:
        LOG.error("camera intent unavailable %s", type(exc).__name__)
        return None


# The classifier can request a single shutter release or image analysis.
# A negative, quote, report, condition, edit or third party instruction
# cannot authorize it, regardless of semantic similarity.
_GUARD = re.compile(
    r"\b(?:не|нет|никогда|отмен\w*|отбой|передум\w*|на потом|запланир\w*|представ\w*|разреш\w*|отменить|прекрати|хватит|прекращай|отложи|погоди|в следующий раз|тайком|скрытно|незаметно|"
    r"если|или|либо|ли|вдруг|допустим|предполож\w*|возможно|например|вместо|сначала скажи|"
    r"в принципе|вообще|уме\w*|способ\w*|возможност\w*|науч\w*|можно ли|инструкци\w*|почему|зачем|"
    r"команд\w*|пример фразы|цитир\w*|фраз\w*|слов[ао]|текст команды|повтори|подиктуй|произнеси|зачитай фразу|вслух следующее|в шутку|расскажи как|как (?:бы |мне |нам |ты )?(?:снять|делать|сделать|фотографир\w*|включ\w*)|"
    r"говорил\w*|попросил\w*|просил\w*|сказал\w*|скажу|попрошу|вчера\w*|раньше|в будущем|"
    r"хотел спросить|обсуд\w*|обсужд\w*|просят|просит|сказали|произнес\w*|спроси\w*|реплик\w*|диктую|напом\w*|надо будет|нужно будет|будешь|буду|будем|собира\w*|сфотографирую|сфоткаю|получилось ли|планиру\w*|собираюсь|"
    r"(?:я|мы) (?:сам[аи]? |сейчас |тебя |тоже |самостоятельно )*(?:сфот\w*|сним\w*|фотограф\w*|сдела\w*)|"
    r"(?:кто|он|она|они|друг|кто-нибудь) (?:меня |нас )?(?:может|могут|сфот\w*|сдела\w*)|"
    r"сфоткал\w*|сфотан\w*|сделан\w*|снят\w*|сфотографировал\w*|фотографировал\w*|снимал\w*|снял\w*|сделал\w*|включил\w*|"
    r"снимок экрана|скриншот\w*|экрана на|значок|кнопк\w*|фильтр\w*|фотошоп\w*|стил[ея]|"
    r"иллюстраци\w*|монтаж\w*|редактир\w*|генери\w*|сгенериру\w*|нарису\w*|придум\w*|нейросет\w*|"
    r"улучши\w*|перерису\w*|(?:по)?(?:ярче|светлее|темнее|резче|четче|красивее|крупнее)|черно[ -]бел\w*|"
    r"запиш\w*|отправ\w*|присла\w*|пошли|подел\w*|перешл\w*|пересла\w*|скину\w*|переда\w*|сохранить|"
    r"публику\w*|опубли\w*|вылож\w*|телеграм\w*|telegram|чат\w*|"
    r"в папке|на компьютере|в списке|в сообщени\w*|переписк\w*|вопрос\w* о|в планах|над чем|по носу|видео\w*)\b"
    r'|[«»„“”‘’"<>/]|(?:…|\.{3}|[,—]|\b(?:через|если|когда|чтобы|или|и|а|но|потом))\s*$'
)
_REF = re.compile(
    r"\b(?:(?:на|об?|по|про|со?|с) (?:вот )?(?:этом |этой |эту |той |том |том самом |том же |моей |моем )?"
    r"(?:фото|фотографи[ию]|снимке|снимка|кадре|кадра|фотке|картинке|изображении)|"
    r"(?:эту|этот|это|ту|тот|то) (?:фото|кадр|фотку|снимок|фотографию)|только что|из альбома)\b"
)


def classify(core, followup, legacy, reference):
    """Return one local visual action, a clarification or no action."""
    model = warm()
    if model is None:
        return ("refuse", False) if legacy and legacy[1] else None
    try:
        return _decide(model, core, followup, reference)
    except Exception as exc:
        LOG.warning("camera intent skipped %s", type(exc).__name__)
        return ("refuse", False) if legacy and legacy[1] else None


def _decide(model, core, followup, reference):
    v, near = model.scores(core)
    capture, view, existing, other = v
    score = max(capture, view)
    if followup and _REF.search(core) and existing > score and existing > 0.32 and other < 0.32:
        return "view", False
    if reference and _REF.search(core) and (existing > score or existing > 0.28):
        return None
    if existing >= 0.46 and existing > score and other < 0.25 and followup and reference:
        return "view", False
    terms = model.lexical(core)
    familiar = max(terms[:2])
    # A weak semantic result or a stronger non-camera reading is never
    # enough to take a picture. Both views of the utterance have to agree.
    if (
        familiar >= 0.31
        and terms[3] <= familiar + 0.05
        and max(near[:2]) >= 0.69
        and score >= 0.46
        and score - max(other, existing) >= 0.135
    ):
        # Decide what to do with an authorized shot separately from the shutter.
        explain = re.search(
            r"\b(?:описать|опиши|посчитать|посчитай|прочесть|прочитать|прочти|прочитай|"
            r"распознай|переведи|проанализируй|расскажи|скажи|реши|объясни|разбери)\b",
            core,
        )
        return ("view" if view > capture or explain else "capture"), True
    # Compound requests can move closer to the "existing" class due to
    # the second clause. Check the first clause on its own, but only
    # after rejecting prohibited actions and evaluating the whole phrase.
    parts = re.split(r"\s+(?:и|затем|потом)\s+|[.!?]\s+", core, maxsplit=1)
    if (
        len(parts) == 2
        and parts[0]
        and parts[1]
        and view >= 0.28
        and other < 0.5
        and view >= capture
        and terms[1] >= 0.32
    ):
        head = parts[0]
        a, b = model.scores(head)
        f = model.lexical(head)
        if a[0] > 0.60 and a[0] - max(a[2:]) > 0.20 and b[0] > 0.80 and f[0] > 0.41:
            return "view", True
    return None

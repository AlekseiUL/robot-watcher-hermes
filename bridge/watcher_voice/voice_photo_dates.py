"""Parse saved-photo references only. The caller must resolve exactly one item before use."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import re

from voice_album import _TZ as _ZONE
from watcher_config import AGENT_NAME


@dataclass(frozen=True)
class AlbumQuery:
    mode: str
    day: date | None = None
    position: str | int | None = None
    at: time | None = None
    count_only: bool = False


_CLARIFY = AlbumQuery("clarify")
_AGENT = re.escape((AGENT_NAME or "Hermes").casefold().replace("ё", "е"))
_PREFIX = re.compile(
    r"^(?:(?:"
    + _AGENT
    + r"|гермес|hermes|эй|привет|пожалуйста|ну|а|тогда|теперь|хорошо|давай|слушай)[ ,.!]+)*"
)
_PHOTO = re.compile(
    r"\b(?:фото|фотографи(?:я|ю|и|й|ей|ям|ями|ях)|фотк(?:[аиуе]|ах)|фоток|"
    r"сним(?:ок|к[аиуе]|ков|ках)|кадр(?:[аеуы]|ов|ах)?)\b"
)
_ARCHIVE = re.compile(r"\b(?:альбом\w*|галере\w*|архив\w*|сохраненн\w*|сделанн\w*)\b")
_FRESH = re.compile(
    r"\b(?:сфотографируй|сфоткай|сделай(?!(?: кратк\w+)? (?:резюме|вывод|пересказ))|сними|сделать|снять|сохрани|сохранить|"
    r"положи|включи|отключи|забудь|посмотри на меня|через камеру)\b"
)
_BLOCK = re.compile(
    r"\b(?:не|нет|нельзя|никогда|никак\w*|никому|если|отмени|отмена|запрещаю|"
    r"перестань|хватит|стоп|допустим|например|представь|цитирую|повтори|вместо|"
    r"несколько|оба|обе|кажд\w*|между|позже|потом|либо|или|сравни|удал\w*|"
    r'парол\w*|паспорт\w*|cvv|пин[ -]?код|номер карты|код подтверждения|секрет\w*|токен\w*)\b|[«»"<>@;/\\]'
)
_DEST = re.compile(
    r"\b(?:в (?:мой |личный |мой личный )?(?:телеграмм?|telegram)(?: в личку| в личный чат)?|"
    r"в (?:личку|личный чат) в (?:телеграмм?е?|telegram))\b"
)
_SEND = re.compile(r"\b(?:отправь|пришли|скинь|перешли|вышли)\b")
_EXTERNAL = re.compile(
    r"\b(?:отправ\w*|переш\w*|пришл\w*|присла\w*|скин\w*|вышл\w*|высл\w*|"
    r"пересла\w*|передай|поделись|опубликуй|выложи|телеграм\w*|telegram|"
    r"почт\w*|групп\w*|чат\w*|рецензент(?:а|у|ом)?|reviewer|канал\w*)\b"
)
_MONTH = {
    word: i
    for i, word in enumerate(
        "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split(),
        1,
    )
}
_STEMS = (
    "перв втор трет четверт пят шест седьм восьм девят десят одиннадцат двенадцат "
    "тринадцат четырнадцат пятнадцат шестнадцат семнадцат восемнадцат девятнадцат двадцат"
).split()
_ORD = {stem: i for i, stem in enumerate(_STEMS, 1)}
_ORD.update({"двадцать " + stem: i for i, stem in enumerate(_STEMS[:9], 21)})
_ORD.update({"тридцат": 30, "тридцать перв": 31})
_WORDS = {
    n: i
    for i, n in enumerate("один два три четыре пять шесть семь восемь девять десять".split(), 1)
}
_WORDS.update({"одну": 1, "одна": 1, "две": 2})
_DAY = re.compile(
    r"\b(?:(?P<relative>(?:поза)?вчера(?:шн(?:ее|яя|ий|юю|ие|его|ей|ему|ем|ю|их|ими|им))?|"
    r"сегодня(?:шн(?:ее|яя|ий|юю|ие|его|ей|ему|ем|ю|их|ими|им))?)"
    r"|(?P<d>[0-9]{1,2})\.(?P<m>[0-9]{1,2})(?:\.(?P<y>[0-9]{4}))?"
    r"|(?:(?P<day>[0-9]{1,2})(?:-?(?:го|е))?|(?P<word>" + "|".join(_ORD) + r")(?:ого|ьего|ое|ье)) "
    r"(?P<month>" + "|".join(_MONTH) + r")(?: (?P<year>[0-9]{4})(?: года| г)?)?"
    r"|(?P<single>[0-9]{1,2})-?го(?: числа)?"
    r"|(?<=за )(?P<short>[0-9]{1,2})-е(?: число)?)\b"
)
_TIME = re.compile(
    r"\b(?:(?P<h>[0-9]{1,2}):(?P<m>[0-9]{2})|"
    r"в (?P<hour>[0-9]{1,2}) час(?:а|ов)?(?: (?P<minute>[0-9]{1,2}) минут(?:а|ы)?)?)\b"
)
_ORDER = {
    "последн": "last",
    "предыдущ": "previous",
    "прошл": "previous",
    "следующ": "next",
    "перв": "first",
}
_POSITION = re.compile(
    r"\b(?P<ordinal>" + "|".join(_ORD) + r"|последн|предыдущ|прошл|следующ)"
    r"(?:ая|ое|ый|ой|ую|ом|ого|ий|яя|ее|юю|ей|ем|его|ья|ье|ью|ьей|ьем|ьего)\b"
    r"|(?:\b(?:под )?номер(?:ом)?\s*|№\s*)(?P<number>[0-9]+|" + "|".join(_WORDS) + r")\b"
    r"|\b(?P<numeric>[0-9]+)-(?:я|ю|ую|ая|й|ой|ый|е|ое|м|ом)\b"
    r"|(?<=P )(?P<index>[0-9]+)(?=$| (?:за |от |D|в телеграм|в telegram))"
)
_UNCLEAR = re.compile(
    r"\d|[.:?!№]|\b(?:вчера\w*|сегодня\w*|позавчера\w*|завтра\w*|послезавтра|"
    r"час\w*|минут\w*|утр\w*|вечер\w*|ноч\w*|днем|примерно|около|назад|недел\w*|"
    r"месяц\w*|прошл\w*|позапрошл\w*|понедельник\w*|вторник\w*|сред[ауые]|четверг\w*|"
    r"пятниц\w*|суббот\w*|воскресен\w*|номер\w*|предпоследн\w*|последн\w*|"
    r"следующ\w*|предыдущ\w*|перв\w*|втор\w*|трет\w*|" + "|".join(_MONTH) + r")\b|"
    r"\bв (?:один|два|три|четыре|пять|шесть|семь|восемь|девять|десять|полдень|полночь)\b"
)
_COLLECTION = re.compile(
    r"\b(?:какие|каких|сколько|перечисли|список|есть ли|были ли|все|"
    r"сделал[аи]?|снял[аи]?|сохранил[аи]?|осталось|хранится|имеются|имеется)\b"
)
_VIEW = re.compile(
    r"\b(?:опиши|описать|прочитай|прочти|прочитать|зачитай|распознай|рассмотри|"
    r"объясни|поясни|расскажи|переведи|проанализируй|реши|резюме|вывод|пересказ|посмотри|видно|изображен\w*|"
    r"написан\w*|нарисован\w*|цвета|надпис\w*|текст\w*|человек\w*|людей|кто|кого|чем|"
    r"где|почему|как|во что)\b|\b(?:на|с|у) (?:D |N |P )*(?:P|N)\b"
)


def _day(m, today):
    if m["relative"]:
        r = m["relative"]
        return today - timedelta(
            days=2 if r.startswith("поза") else 1 if r.startswith("вчера") else 0
        )
    day = _ORD[m["word"]] if m["word"] else int(m["d"] or m["day"] or m["single"] or m["short"])
    month = _MONTH[m["month"]] if m["month"] else int(m["m"] or today.month)
    value = date(int(m["y"] or m["year"] or today.year), month, day)
    if value > today:
        raise ValueError("future date")
    return value


def _position(m):
    if m["ordinal"]:
        word = m["ordinal"]
        return _ORDER[word] if word in _ORDER else _ORD[word]
    word = m["number"] or m["index"] or m["numeric"]
    if word in _WORDS:
        return _WORDS[word]
    if word.startswith("0") or len(word) > 4:
        raise ValueError("invalid index")
    return int(word)


def _replace(rx, q, label, convert):
    matches = list(rx.finditer(q))
    if not matches:
        return q, None
    if len(matches) != 1:
        raise ValueError("multiple selectors")
    return rx.sub(label, q), convert(matches[0])


def _telegram(q, original, browsing):
    # The capital letters are generated by the parser after case folding.
    # No unmatched words, recipients or qualifications can be silently dropped.
    if len(_SEND.findall(q)) != 1 or len(_DEST.findall(q)) != 1 or q.split().count("мне") > 1:
        return False
    if not re.search(r"\b(?:мне|в мой|в личку|в личный)\b", q):
        return False
    photo = _PHOTO.search(original)
    if photo and photo[0] not in ("фото", "фотографию", "фотку", "снимок", "кадр"):
        return False
    if re.search(r"\b(?:сегодняшние|вчерашние|позавчерашние)\b", original):
        return False
    q = _DEST.sub(" ", q)
    q = " ".join(re.sub(r"\bмне\b", " ", q).split())
    if not (_SEND.match(q) or _SEND.search(q).end() == len(q)):
        return False
    obj = " ".join(_SEND.sub(" ", q).split())
    if "P" not in obj and not (browsing and "N" in obj):
        return False
    if not re.search("[DNT]", obj):
        return False
    return bool(re.fullmatch(r"(?:(?:N|P|(?:за |от )?D|(?:в )?T|из галереи|из альбома) ?)+", obj))


def parse(text: str, *, browsing=False, today=None) -> AlbumQuery | None:
    """No I/O. None leaves fresh camera actions and unrelated turns to their own routes."""
    raw = " ".join(text.casefold().replace("ё", "е").replace("‑", "-").replace("–", "-").split())
    raw = _PREFIX.sub("", raw).strip(" ,.!?")
    q = " ".join(re.sub(r"[,]|\bпожалуйста\b", " ", raw).split())
    photos = list(_PHOTO.finditer(q))
    if not photos and not browsing:
        return None
    if _FRESH.search(q):
        return None
    q = _PHOTO.sub("P", q)
    collection = bool(
        _COLLECTION.search(q)
        or _ARCHIVE.search(q)
        or re.search(r"^(?:у тебя )?есть (?:у тебя )?P\b", q)
    )
    hint = bool(_DAY.search(q) or _POSITION.search(q) or _TIME.search(q) or _UNCLEAR.search(q))
    if not photos and (
        not hint
        or not re.fullmatch(
            r"(?:(?:опиши|покажи|прочитай|выбери|открой|возьми|расскажи|поясни|что на|сколько|какие|"
            r"за|от|в|мне|пожалуйста|пришли|скинь|отправь|вышли|перешли|не) )*"
            r"(?:\d|№|сегодня|вчера|позавчера|номер|последн|следующ|предыдущ|прошл|"
            + "|".join(_ORD)
            + r").*",
            q,
        )
    ):
        return None
    plural = re.search(
        r"\b(?:все (?:эти )?(?:фото|фотографии|снимки|фотки|кадры)|"
        r"(?:вчерашние|сегодняшние|позавчерашние) (?:фото|снимки|фотографии|фотки|кадры)|"
        r"(?:опиши|перечисли|покажи) (?:мне )?(?:фотографии|фотки|снимки|кадры))\b",
        raw,
    )
    if not hint and not plural and (not collection or _VIEW.search(q)):
        return None
    if len(q) > 300 or len(photos) > 1 or _BLOCK.search(q):
        return _CLARIFY
    today = today or datetime.now(_ZONE).date()
    if isinstance(today, datetime):
        today = today.astimezone(_ZONE).date() if today.tzinfo else today.date()
    try:
        q, day = _replace(_DAY, q, "D", lambda m: _day(m, today))
        q, at = _replace(
            _TIME, q, "T", lambda m: time(int(m["h"] or m["hour"]), int(m["m"] or m["minute"] or 0))
        )
        q, position = _replace(_POSITION, q, "N", _position)
    except (ValueError, OverflowError):
        return _CLARIFY
    if not _EXTERNAL.search(q) and _VIEW.search(q):
        q = re.sub(r"\bпо D P\b", "D P", q)
    if (
        not photos
        and re.search(r"^(?:вчера|сегодня|позавчера) ", raw)
        and re.search("[а-я]", q)
        and not _EXTERNAL.search(q)
    ):
        return None
    if _UNCLEAR.search(q) or re.search(r"\b(?:и|по|до|между|все|всех) (?:N|D|T)\b", q):
        return _CLARIFY
    if at is not None and position is not None:
        return _CLARIFY
    if (
        not photos
        and not _EXTERNAL.search(q)
        and not re.fullmatch(
            r"(?:(?:опиши|покажи|прочитай|выбери|открой|возьми|расскажи|поясни|что на|сколько|какие|"
            r"за|от|в|мне|N|D|T) ?)+",
            q,
        )
    ):
        return None
    if _EXTERNAL.search(q):
        if not photos and position is None:
            return None
        if _telegram(q, raw, browsing):
            return AlbumQuery("telegram", day, position, at)
        return _CLARIFY
    if (
        position is not None
        and photos
        and not re.search(r"(?:N (?:D )?P|P (?:за D |от D |D )?N)\b", q)
    ):
        return _CLARIFY
    if (
        not position
        and not at
        and (
            plural
            or re.search(
                r"\b(?:фотографиях|фотках|снимках|кадрах|"
                r"(?:вчерашних|сегодняшних|позавчерашних) фото)\b",
                raw,
            )
        )
    ):
        return AlbumQuery("list", day, count_only=bool(re.search(r"\bсколько (?:у тебя )?P\b", q)))
    if _VIEW.search(q) or (position and re.search(r"\b(?:что|како\w*|сколько)\b", q)):
        return AlbumQuery("view", day, position, at)
    if (
        position is not None
        or at is not None
        or re.search(r"\b(?:выбери|открой|возьми|найди)\b", q)
        or ("покажи" in q and re.search(r"\b(?:фотографию|фотку|снимок|кадр|\w+шнее фото)\b", raw))
    ):
        return AlbumQuery("select", day, position, at)
    if collection or day is not None:
        return AlbumQuery("list", day, count_only=bool(re.search(r"\bсколько\b", q)))
    return _CLARIFY

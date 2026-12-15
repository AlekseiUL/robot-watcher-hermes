"""Endpoint timing for automatic Watcher conversations. No audio or text on disk."""

import re
import json

from voice_long import MAX_TEXT

# The existing EnergyVad emits a candidate after 650 ms of quiet.
CANDIDATE = 0.65
NORMAL = 1.20
OPEN = 2.50
BYTES_PER_MS = 32
PREROLL = 350 * BYTES_PER_MS

_OPEN_END = re.compile(
    r"\b(?:и|но|или|чтобы|потому что|то есть|так как|например|ну|в общем|"
    r"в|по|для|у|на|к|из|о|об|про|через|с|если|когда|который|которую|"
    r"я хотел бы|мне нужно чтобы|ты можешь|можешь ли ты|не мог бы ты|"
    r"скажи пожалуйста|хочу уточнить|хотел спросить|еще хотел|"
    r"я имею в виду|добавь пожалуйста|я думаю что|давай еще)\Z"
)
_OPEN_PHRASE = re.compile(
    r"(?:(?:гермес|слушай|скажи|ну|а|пожалуйста) )*"
    r"(?:гермес|слушай|скажи|подскажи|как (?:ты )?(?:считаешь|думаешь)|"
    r"можешь|(?:ты )?(?:можешь|сможешь|мог бы)(?: ты)? (?:мне )?"
    r"(?:(?:эту|это|этот|вот эту|вот этот|такую|мою|нашу) )?"
    r"(?:задачу|просьбу|вопрос|проект|информацию|фотографию|документ|файл|мне|это)|"
    r"у меня (?:вопрос|просьба)|скажи мне пожалуйста|посмотри пожалуйста|"
    r"я хотел|я хочу|я бы хотел|мне бы хотелось|еще один момент)\Z"
)
_STOP = re.compile(
    r"\b(?:стоп|отмена|отбой|отмени|не надо|не нужно|передумал|"
    r"не делай|не отправляй|не передавай|не снимай|не фотографируй|"
    r"не запускай|не создавай|не поручай|не записывай|ничего не делай)\Z"
)


def normalized(text):
    return " ".join(re.findall(r"\w+", text.casefold().replace("ё", "е")))


def pause_settings(path):
    """Per connection, milliseconds, optional local config with bounded values."""
    try:
        raw = json.loads(path.read_bytes())
        a, b = raw["normal_ms"], raw["unfinished_ms"]
        if type(a) is int and type(b) is int and 800 <= a <= 2000 and a <= b <= 4500:
            return a / 1000, b / 1000
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return NORMAL, OPEN


def wait_seconds(text, settings=(NORMAL, OPEN)):
    words = normalized(text)
    if not words or _STOP.search(words):
        return settings[0]
    if (
        text.rstrip().endswith(("…", "...", ",", "—"))
        or _OPEN_END.search(words)
        or _OPEN_PHRASE.fullmatch(words)
    ):
        return settings[1]
    return settings[0]


def turn_pause(text, settings, long_voice, *, seconds=0):
    pause = wait_seconds(text, settings)
    if not long_voice:
        return pause
    minimum = 3.5 if pause > settings[0] else 2.5
    return max(pause, minimum + (0.5 if seconds >= 30 else 0))


def clarification(text, extended, previous, limit=False, *, long_voice=False):
    if limit:
        return "Достигнут предел в пять минут. Поручение не выполнял. Раздели его на части, пожалуйста."
    if len(text) > (MAX_TEXT if long_voice else 1800):
        return "Не уловил фразу целиком. Скажи покороче, пожалуйста."
    words = normalized(text)
    if re.search(r"\b(?:нет (?:не надо|отмени|стоп)|передумал не надо|все отменяю)\Z", words):
        return "Понял, эту просьбу не выполняю."
    if long_voice:
        tail = re.sub(r"(?: (?:пожалуйста|гермес|спасибо))+$", "", words)
        if _STOP.search(tail) or re.search(
            r"\b(?:ничего не (?:отправляй|делай|выполняй)|отмени (?:все|поручение|просьбу|запрос)|"
            r"забудь (?:эту просьбу|это поручение)|не выполняй(?: это)?)\Z",
            tail,
        ):
            return "Понял, эту просьбу не выполняю."
    if extended:
        if _STOP.search(words) or re.search(r"\bнет (?:не надо|отмени|стоп)\b", words):
            return "Понял, эту просьбу не выполняю."
        if not words or (previous and words == normalized(previous)):
            return "Не расслышал дополнение. Повтори просьбу целиком, пожалуйста."
    return None


class OpenDraft:
    """Continue a native turn only before its first tool or spoken reply."""

    def __init__(self, pcm, question, vad, expires):
        self.expires = expires
        # Replace the long gap while thinking with a short gap for Whisper.
        self.prefix = pcm[: -350 * BYTES_PER_MS] if len(pcm) > PREROLL else pcm
        self.question = question
        self.vad = vad
        self.tail = bytearray()

    def feed(self, pcm):
        self.tail.extend(pcm)
        state = self.vad.feed(pcm)
        if state == "start":
            return True
        del self.tail[:-PREROLL]
        return False

"""Strict, local end-of-conversation intents. No task or power controls."""

import re


_STOP = re.compile(
    r"(?:стоп(?: стоп){0,2}|отбой|остановись|тихо|тишина|молчи|замолчи|помолчи|заткнись|"
    r"выключись|отключись|замолкай|умолкни|замолкаем|"
    r"(?:закрой|заверши|закончи|прекрати|заканчивай|останови|отключи)(?: этот)? "
    r"(?:разговор|диалог|голосовой сеанс|голосовой чат|общение|сеанс связи)|"
    r"давай (?:закончим|завершим) (?:разговор|общение|диалог)|"
    r"(?:прекрати|перестань|хватит) (?:говорить|разговаривать|болтать|отвечать|"
    r"слушать(?: меня)?|меня слушать)|хватит)"
)
_BEFORE = {
    "гермес",
    "hermes",
    "все",
    "ну",
    "эй",
    "ты",
    "робот",
    "блин",
    "да",
    "ладно",
    "спасибо",
    "пожалуйста",
    "уже",
    "немедленно",
    "наконец",
}
_AFTER = {
    "гермес",
    "hermes",
    "уже",
    "немедленно",
    "пожалуйста",
    "наконец",
    "спасибо",
    "сейчас",
    "все",
    "блин",
}


def end_conversation(text) -> bool:
    """Only whole utterances. Never search inside quotes or longer commands."""
    if not isinstance(text, str) or not 0 < len(text) <= 160:
        return False
    phrase = text.casefold().replace("ё", "е")
    phrase = re.sub(r"(?<=стоп)[-–—](?=стоп)", " ", phrase)
    if not re.fullmatch(r"[а-яa-z .,!…]+", phrase):
        return False
    words = re.findall(r"[а-яa-z]+", phrase)
    if " ".join(words) in (
        "это я не тебе",
        "это я не тебя",
        "я не тебе",
        "я не с тобой разговариваю",
        "гермес это я не тебе",
        "гермес я не тебе",
        "я не к тебе обращаюсь",
    ):
        return True
    while words:
        if words[:2] == ["это", "ты"]:
            del words[:2]
        elif words[0] in _BEFORE:
            del words[0]
        else:
            break
    while words and words[-1] in _AFTER:
        words.pop()
    return _STOP.fullmatch(" ".join(words)) is not None

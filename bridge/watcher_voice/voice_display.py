"""Watcher 1.8.5. Built-in expressions and a small, local display vocabulary.

Reuse the authenticated camera's MCP handshake. No polling, no settings on
connect, and no writes unless the speaker gives a complete display command.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from voice_speech import _number, _quantity

LOG = logging.getLogger("watcher.direct")
_STATUS = "self.get_device_status"
_SET = {"brightness": "self.screen.set_brightness", "theme": "self.screen.set_theme"}
_TOOLS = {_STATUS, *_SET.values()}
_WORD = {_number(n): n for n in range(101)}
_THEMES = {"dark": "Тёмная", "light": "Светлая"}
_LEVEL = r"яркость(?: (?:твоего )?(?:экрана|дисплея))?"
_SETTER = r"(?:установи|выстави|поставь|сделай|включи|верни|переключи|смени|поменяй|измени|настрой)"
_TIMEOUT = 1.5


def intent(text):
    """Only standalone commands. Never search for verbs in a quote or a longer request."""
    if len(text) > 158 or any(c in text for c in '«»"“”„'):
        return None
    q = " ".join(text.lower().replace("ё", "е").replace(",", " ").split()).strip(".?!… ")
    q = re.sub(r"^(?:гермес|hermes)[.!?]? ", "", q)
    q = re.sub(r"^(?:пожалуйста |а )| пожалуйста$", "", q)
    q = q.replace(" пожалуйста ", " ")
    if re.fullmatch(
        r"(?:(?:покажи|скажи|назови|какие(?: сейчас)?) )?настройки экрана"
        r"|какая (?:у тебя )?(?:сейчас )?(?:" + _LEVEL + r"|тема(?: экрана)?)(?: сейчас| у тебя)?"
        r"|какой (?:сейчас )?уровень яркости(?: экрана)?"
        r"|(?:скажи|покажи|назови) (?:текущую )?" + _LEVEL,
        q,
    ):
        return "status", None
    theme = re.fullmatch(
        _SETTER + r" (?:на )?(темную|светлую) тему"
        r"(?: экрана| на (?:экране|в[ао]тчере|роботе))?",
        q,
    )
    theme = theme or re.fullmatch(_SETTER + r" тему (?:экрана )?на (темную|светлую)", q)
    if theme:
        return "theme", "dark" if theme[1] == "темную" else "light"
    value_form = r"([0-9]{1,4}|[а-я]+(?: (?!процент)[а-я]+)?)(?: ?%| процент(?:а|ов)?)?"
    level = re.fullmatch(r"(?:" + _SETTER + r" )?" + _LEVEL + r" (?:на |до )?" + value_form, q)
    level = level or re.fullmatch(_SETTER + r" (?:на )?" + value_form + " " + _LEVEL, q)
    if level:
        raw = level[1]
        value = int(raw) if raw.isdecimal() else _WORD.get(raw)
        if value is not None:
            return "brightness", value
    step = re.fullmatch(
        r"сделай (?:свой )?(?:экран|дисплей) (?:чуть |немного )?"
        r"(поярче|ярче|светлее|посветлее|потемнее|темнее|тусклее|потусклее)",
        q,
    )
    if step:
        return "step", 10 if step[1] in ("поярче", "ярче", "светлее", "посветлее") else -10
    step = re.fullmatch(r"(увеличь|прибавь|подними|уменьши|убавь|снизь) " + _LEVEL, q)
    if step:
        return "step", 10 if step[1] in ("увеличь", "прибавь", "подними") else -10
    if re.fullmatch(r"(?:подмигни|моргни)(?: мне)?(?: еще раз)?", q):
        return "wink", None
    return None


def expression(text, *, photo=None):
    if text.startswith(
        (
            "Не удалось",
            "Не получил",
            "Не смог",
            "Кадр получил, но",
            "Ответ оборвался",
            "Связь прервалась",
            "Подтверждения отправки нет",
        )
    ):
        return "sad"
    if photo and photo.get("mode") == "telegram":
        return "cool" if text.startswith("Телеграм подтвердил отправку") else "neutral"
    if text.startswith(("Уточни", "Какой снимок", "Скажи, что сделать")):
        return "confused"
    if text.startswith(("Привет", "Рад тебя", "Пожалуйста!", "Доброе утро")):
        return "winking"
    return "relaxed"


class ScreenError(Exception):
    pass


def _description(key, value):
    if key == "theme":
        return _THEMES[value] + " тема."
    return (
        "Яркость " + str(value) + " " + _quantity(value, ("процент", "процента", "процентов")) + "."
    )


class Screen:
    def __init__(self, send):
        self.send = send
        self.tools = set()
        self.ready = asyncio.Event()
        self.current = None
        self.firmware = None
        self.pending = None
        # Camera uses 3..2**30+2. The board decodes IDs as signed int32.
        self.rid = (1 << 30) + 1024
        self.preview = False

    async def face(self, name, *, listen=False):
        if listen:
            # The firmware itself resets the expression on entering listen.
            self.preview = False
            self.current = None
        if self.preview or self.current == name:
            return
        await self.send("llm", emotion=name)
        self.current = name
        LOG.info("display expression=%s", name)

    def handle(self, stage, payload):
        """Called only for this socket and session. Keep only display capabilities."""
        if (
            not isinstance(payload, dict)
            or payload.get("jsonrpc") != "2.0"
            or "method" in payload
            or type(payload.get("id")) is not int
        ):
            return
        rid = payload["id"]
        result = payload.get("result") if "error" not in payload else None
        if not isinstance(result, dict) or result.get("isError", False) is not False:
            result = {}
        if stage == "initialize" and rid == 1:
            info = result.get("serverInfo")
            version = info.get("version") if isinstance(info, dict) else None
            if isinstance(version, str) and re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{1,3}){2}", version):
                self.firmware = version
                LOG.info("display firmware=%s", version)
        elif stage == "list" and rid == 2 and not self.ready.is_set():
            tools = result.get("tools")
            if isinstance(tools, list):
                self.tools = {
                    t["name"]
                    for t in tools
                    if isinstance(t, dict)
                    and isinstance(t.get("name"), str)
                    and t["name"] in _TOOLS
                }
            self.ready.set()
            LOG.info(
                "display tools theme=%s brightness=%s status=%s",
                _SET["theme"] in self.tools,
                _SET["brightness"] in self.tools,
                _STATUS in self.tools,
            )
        elif self.pending and not self.pending.done() and rid == self.rid:
            content = result.get("content")
            value = None
            if (
                isinstance(content, list)
                and len(content) == 1
                and isinstance(content[0], dict)
                and content[0].get("type") == "text"
            ):
                value = content[0].get("text")
            self.pending.set_result(value if isinstance(value, str) else None)

    async def _call(self, name, arguments):
        if name not in self.tools or self.pending is not None:
            raise ScreenError
        self.rid += 1
        self.pending = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(_TIMEOUT):
                await self.send(
                    "mcp",
                    payload={
                        "jsonrpc": "2.0",
                        "id": self.rid,
                        "method": "tools/call",
                        "params": {"name": name, "arguments": arguments},
                    },
                )
                response = await self.pending
            if response is None:
                raise ScreenError
            return response
        finally:
            self.pending.cancel()
            self.pending = None

    async def status(self):
        data = json.loads(await self._call(_STATUS, {}))
        screen = data.get("screen") if isinstance(data, dict) else None
        if not isinstance(screen, dict):
            raise ScreenError
        valid = {}
        if screen.get("theme") in ("dark", "light"):
            valid["theme"] = screen["theme"]
        level = screen.get("brightness")
        if type(level) is int and 0 <= level <= 100:
            valid["brightness"] = level
        if not valid:
            raise ScreenError
        return valid

    async def apply(self, request):
        """One setting at most. A timeout never triggers a retry or an agent action."""
        key, value = request
        if key == "wink":
            return "Вот так!", "winking"
        if key == "brightness" and not 1 <= value <= 100:
            return "Назови яркость от одного до ста процентов.", "confused"
        try:
            if not self.ready.is_set():
                await asyncio.wait_for(self.ready.wait(), 0.7)
            if key == "status":
                values = await self.status()
                return " ".join(_description(k, v) for k, v in values.items()), "relaxed"
            if key == "step":
                previous = (await self.status()).get("brightness")
                if previous is None:
                    raise ScreenError
                key, value = "brightness", max(1, min(previous + value, 100))
                if previous == value:
                    return _description(key, value), "relaxed"
            if await self._call(_SET[key], {key: value}) != "true":
                raise ScreenError
            if _STATUS not in self.tools:
                return "Экран принял команду. " + _description(key, value), "relaxed"
            # Firmware fades by 1 point every 5 ms. Only settings wait for readback.
            if key == "brightness":
                await asyncio.sleep(0.55)
            actual = (await self.status()).get(key)
            if actual != value:
                raise ScreenError
            LOG.info("display verified setting=%s", key)
            return _description(key, actual), "happy"
        except (ScreenError, TimeoutError, ValueError, RecursionError):
            LOG.info("display unconfirmed setting=%s", key)
            return "Не получил подтверждения от экрана.", "sad"

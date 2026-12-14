"""Connection-local selection. Only validated JPEGs and their capture times survive disconnect."""

from __future__ import annotations

import asyncio
import base64
import re


LIMIT = 3
UNAVAILABLE = "Не смог открыть снимок в альбоме. Другую фотографию вместо него не брал."
CHOOSE = "Уточни дату или номер снимка. Например, «опиши вторую фотографию за вчера»."
_MONTHS = (
    "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
)


def label(taken, *, date=True):
    when = f"{taken.day} {_MONTHS[taken.month - 1]} " if date else ""
    return when + taken.strftime("в %H:%M")


def count(n):
    unit = "снимков"
    if not 11 <= n % 100 <= 14:
        if n % 10 == 1:
            unit = "снимок"
        if 2 <= n % 10 <= 4:
            unit = "снимка"
    return f"{n} {unit}"


class Gallery:
    def __init__(self, album):
        self.album = album
        self.reset()

    def reset(self, blocked=False):
        self.selected = None
        self.scope = None
        self.blocked = blocked
        self.browsing = False

    def select(self, item):
        self.selected = item
        self.blocked = False

    def topic_change(self):
        self.selected = None
        self.browsing = False
        self.scope = None

    async def latest(self):
        if self.blocked:
            return None
        items = await asyncio.to_thread(self.album.entries)
        return items[0] if items else None

    async def resolve(self, query, browsing):
        """Return (single entry, list payload, local reply). Never guess from multiple matches."""
        selected = self.selected
        self.selected = None
        self.blocked = True
        self.browsing = True
        if query.mode == "clarify":
            self.scope = ()
            return None, None, CHOOSE
        pos = query.position
        # Keep a stable, chronological numbering for follow-ups on the spoken list.
        if query.day or query.mode == "list" or self.scope is None or not browsing:
            rows = await asyncio.to_thread(self.album.entries)
            self.scope = tuple(
                e for e in reversed(rows) if query.day is None or e.taken.date() == query.day
            )
        rows = self.scope
        if not rows:
            return (
                None,
                None,
                "За этот день в альбоме снимков нет."
                if query.day
                else "В этой подборке снимков нет.",
            )
        if query.mode == "list":
            if query.count_only:
                return None, None, "Нашёл " + count(len(rows)) + "."
            items = []
            for number in range(max(1, len(rows) - LIMIT + 1), len(rows) + 1):
                entry = rows[number - 1]
                try:
                    data = await asyncio.to_thread(self.album.read, entry)
                    encoded = base64.b64encode(data).decode("ascii")
                except (OSError, ValueError):
                    encoded = None
                items.append(
                    dict(number=number, when=label(entry.taken, date=not query.day), jpeg=encoded)
                )
            if len(rows) == 1 and items[0]["jpeg"]:
                self.select(rows[0])
            return (
                None,
                dict(mode="list", archive=True, browsing=browsing, total=len(rows), items=items),
                None,
            )
        if query.at is not None:
            rows = tuple(
                e for e in rows if e.taken.time().replace(second=0, microsecond=0) == query.at
            )
            if len(rows) != 1:
                self.scope = rows
            if not rows:
                return None, None, "В это время снимка в альбоме нет."
        if pos in ("next", "previous"):
            if selected is not None and selected not in rows:
                return None, None, CHOOSE
            index = rows.index(selected) if selected is not None else len(rows) - 1
            index += 1 if pos == "next" else -1
        elif pos == "last":
            index = len(rows) - 1
        elif pos == "first":
            index = 0
        elif type(pos) is int:
            index = pos - 1
        elif len(rows) == 1:
            index = 0
        else:
            return (
                None,
                None,
                "Нашёл " + count(len(rows)) + ". Назови номер снимка по порядку съёмки.",
            )
        if not 0 <= index < len(rows):
            return None, None, "Такого номера в этой подборке нет. Всего " + count(len(rows)) + "."
        return rows[index], None, None


async def summarize(payload, describe, validate):
    """Isolated one-image calls keep each visual answer bound to its own number."""
    items = payload["items"]
    total = payload["total"]
    if type(total) is not int or total < 1 or len(items) != min(total, LIMIT):
        raise ValueError("invalid album preview")

    async def caption(item, n):
        when = item["when"]
        if n != item["number"] or not re.fullmatch(r"(?:\d{1,2} [а-я]+ )?в \d\d:\d\d", when):
            raise ValueError("invalid preview index")
        prefix = f"Номер {n}, {when}. "
        try:
            data = item["jpeg"]
            validate(data)
            text = await describe(
                data,
                "Кратко опиши главное в кадре одной фразой до восьми слов. "
                "Без имён, личных данных, цитат, чисел и чтения текста.",
            )
            if len(text) > 125:
                text = text[:120].rsplit(" ", 1)[0] + "…"
            return prefix + text.rstrip(". ") + "."
        except Exception:
            return prefix + "Не удалось разобрать кадр."

    previews = await asyncio.gather(
        *(caption(item, n) for n, item in enumerate(items, total - len(items) + 1))
    )
    intro = "Нашёл " + count(total) + ". "
    if total > LIMIT:
        intro += "Опишу последние три. "
    return intro + " ".join(previews)

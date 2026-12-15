"""Per-turn rolling transcription of 16 kHz PCM. Never dispatch a partial turn."""

import asyncio
import contextlib
from dataclasses import dataclass
import logging
import re

LOG = logging.getLogger("watcher.direct")
RATE = 16_000 * 2
START = 10 * RATE
HARD = 15 * RATE
OVERLAP = 2 * RATE
MAX_SECONDS = 300
MAX_TEXT = 12_000


def subtitle(text, limit=92):
    """A small window for the display only. Keep the full text for the agent."""
    if len(text) <= limit:
        return text
    tail = text[-(limit - 1) :]
    return "…" + (tail.partition(" ")[2] or tail)


def _partial(fragment, word, *, suffix=False):
    if fragment in {"не", "ни", "нет", "нельзя", "стоп", "без"} or len(fragment) >= len(word):
        return False
    return word.endswith(fragment) if suffix else word.startswith(fragment)


def merge(left, right):
    """Join two overlapping decodes or request a second pass over their audio."""
    a = list(re.finditer(r"\w+", left))[-15:]
    b = list(re.finditer(r"\w+", right))[:15]
    x = [m[0].casefold().replace("ё", "е") for m in a]
    y = [m[0].casefold().replace("ё", "е") for m in b]
    for size in range(min(len(a), len(b)), 1, -1):
        # Permit one incomplete word at a hard cut. Never discard an
        # unrelated word to manufacture a match, particularly a negation.
        for back, skip in ((0, 0), (1, 0), (0, 1)):
            start = len(a) - size - back
            if start < 0 or size + skip > len(b):
                continue
            words = x[start : start + size]
            if words != y[skip : skip + size] or len(set(words)) < 2:
                continue
            if back and (size == len(b) or not _partial(x[-1], y[size])):
                continue
            if skip and (not start or not _partial(y[0], x[start - 1], suffix=True)):
                continue
            return left[: a[start].start()] + right[b[skip].start() :]
    return None


@dataclass(frozen=True)
class Block:
    start: int
    end: int
    transcript: str  # Full prefix through this interval.


class LongSpeech:
    """Process stable intervals once. Tentative endings can be replaced on resume."""

    def __init__(self, recognize, discarded, preview=None):
        self.recognize = recognize
        self.discarded = discarded
        self.preview = preview
        self.jobs = set()
        self.lock = asyncio.Lock()
        self.closed = False
        self.error = None
        self.cut = self.gap = self.last_voice = 0
        self.hard = False
        self.pieces = []

    def close(self):
        self.closed = True
        for job in tuple(self.jobs):
            if not job.done():
                job.cancel()
                self.discarded.add(job)
                job.add_done_callback(self.discarded.discard)

    def feed(self, pcm, quiet_ms):
        """The caller appends PCM to a single bytearray for the entire utterance."""
        end = len(pcm)
        self.last_voice = max(self.last_voice, end - quiet_ms * (RATE // 1000))
        if self.closed or self.error or end - self.cut < START:
            return
        if quiet_ms >= 100:
            self.gap = end
        if end - self.cut < HARD and quiet_ms < 200:
            return
        stop = self.gap or end
        start = self.cut - (OVERLAP if self.hard else 0)
        job = asyncio.create_task(self._commit(pcm, start, stop, self.hard))
        self.cut, self.hard, self.gap = stop, not self.gap, 0
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    async def _decode(self, pcm, start, end):
        text, error = await self.recognize(bytes(memoryview(pcm)[start:end]), 0)
        if self.closed:
            raise asyncio.CancelledError
        if error or not text or not text.strip():
            raise ValueError("Incomplete speech interval")
        return text.strip()

    async def _extend(self, parts, pcm, start, end, overlap):
        text = await self._decode(pcm, start, end)
        joined = merge(parts[-1].transcript, text) if overlap else None
        if overlap and joined is None:
            # Re-read only the adjacent pair. Preserve everything before it.
            previous = parts.pop()
            start = previous.start
            if end - start > 33 * RATE:
                raise ValueError("Unresolved speech overlap")
            text = await self._decode(pcm, start, end)
            if parts and parts[-1].end > start:
                joined = merge(parts[-1].transcript, text)
                if joined is None:
                    raise ValueError("Unresolved speech overlap")
            LOG.info("speech overlap rechecked")
        if joined is None:
            joined = parts[-1].transcript + " " + text if parts else text
        parts.append(Block(start, end, joined))

    async def _commit(self, pcm, start, stop, overlap):
        async with self.lock:
            if self.closed or self.error:
                return
            try:
                await self._extend(self.pieces, pcm, start, stop, overlap)
            except Exception as exc:
                self.error = type(exc).__name__
                LOG.warning("speech interval failed error=%s", self.error)
                return
            LOG.info("speech interval through=%.2f overlap=%d", stop / RATE, overlap)
            if self.preview and not self.closed:
                with contextlib.suppress(Exception):
                    await self.preview(subtitle(self.pieces[-1].transcript))

    async def finish(self, pcm):
        # Cancelling a candidate must not cancel the stable intervals. A
        # provisional tail belongs to this candidate only, never to feed().
        await asyncio.gather(*(asyncio.shield(job) for job in tuple(self.jobs)))
        if self.closed:
            raise asyncio.CancelledError
        if self.error:
            return "", self.error
        parts = self.pieces.copy()
        if not parts or self.last_voice > self.cut:
            start = self.cut - (OVERLAP if self.hard else 0)
            try:
                await self._extend(parts, pcm, start, len(pcm), self.hard)
            except Exception as exc:
                LOG.warning("speech tail failed error=%s", type(exc).__name__)
                return "", type(exc).__name__
        text = parts[-1].transcript
        LOG.info("speech candidate seconds=%.2f characters=%d", len(pcm) / RATE, len(text))
        return text, None

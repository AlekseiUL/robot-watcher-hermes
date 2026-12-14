"""Speech for ProfileAgent's Watcher. Whisper, Silero and the fallback run on Mac mini."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from warm_silero import WarmSilero, selected_voice
import io
import re
import tempfile
import shutil
import wave
from pathlib import Path

_ASR = "http://127.0.0.1:8090/inference"
_FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
_SAY = "/usr/bin/say"
_ASR_TIMEOUT = 16.0
_SILERO_TIMEOUT = 13.0
_LOCAL_TIMEOUT = 12.0


_TAGS = re.compile(
    r"<\|[^<>\n]{1,80}\|>|\[[^\[\]\n]{1,100}\]|"
    r"\((?:music|no speech|silence|applause|noise|laughter|breathing|"
    r"музыка|тишина|пауза|аплодисменты|шум|смех|вздох|кашель|без звука)\)",
    re.IGNORECASE,
)


def _clean_transcript(text: str) -> str:
    text = " ".join(_TAGS.sub(" ", text).split())
    if not any(char.isalnum() for char in text):
        return ""
    if re.fullmatch(
        r"(?:blank_audio|no[_ ]speech|silence|"
        r"редактор субтитров\b.*|субтитры (?:делал|сделал|создал)\b.*)"
        r"[.!…]*",
        text,
        re.IGNORECASE,
    ):
        return ""
    return text


def _wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)
    return buf.getvalue()


async def transcribe(pcm: bytes) -> str:
    """Transcribe 16 kHz mono s16le. Empty means silence, never a network error."""
    if not pcm:
        return ""
    if len(pcm) % 2:
        raise ValueError("Truncated PCM sample")
    import aiohttp

    if "WATCHER_ASR_PID" in os.environ or "WATCHER_ASR_EXE" in os.environ:
        from watcher_login import verify_listener

        await asyncio.to_thread(
            verify_listener, int(os.environ["WATCHER_ASR_PID"]), os.environ["WATCHER_ASR_EXE"]
        )

    form = aiohttp.FormData()
    form.add_field("file", _wav(pcm), filename="speech.wav", content_type="audio/wav")
    form.add_field("language", "ru")
    form.add_field("response_format", "json")
    timeout = aiohttp.ClientTimeout(total=_ASR_TIMEOUT, sock_connect=2)
    async with asyncio.timeout(_ASR_TIMEOUT):
        async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
            async with session.post(_ASR, data=form, allow_redirects=False) as response:
                if response.status != 200:
                    raise RuntimeError(f"Whisper HTTP {response.status}")
                result = await response.json(content_type=None)
    if not isinstance(result, dict) or not isinstance(result.get("text"), str):
        raise RuntimeError("Invalid Whisper response")
    return _clean_transcript(result["text"])


async def _command(argv: list[str], data: bytes) -> bytes:
    """Run a fixed program with stdin, reaping it even during cancellation."""
    spawn = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            umask=0o077,
        )
    )
    try:
        proc = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        # Cancellation may arrive between fork and subprocess transport setup.
        proc = await spawn
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.communicate()
        raise
    io_task = asyncio.create_task(proc.communicate(data))
    try:
        out, _ = await asyncio.shield(io_task)
    except BaseException:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
        with contextlib.suppress(Exception):
            await io_task
        await proc.wait()
        raise
    if proc.returncode:
        raise RuntimeError("Speech conversion failed")
    return out


async def _convert(data: bytes, fmt: str) -> bytes:
    if not data:
        raise RuntimeError("Empty speech response")
    pcm = await _command(
        [
            _FFMPEG,
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            fmt,
            "-i",
            "pipe:0",
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            "24000",
            "-f",
            "s16le",
            "pipe:1",
        ],
        data,
    )
    if len(pcm) < 480 or len(pcm) % 2:
        raise RuntimeError("Invalid speech audio")
    return pcm


async def _silero_wav(text: str) -> bytes:
    async with WarmSilero(selected_voice()) as retry:
        return await retry.render(text)


async def _silero(text: str) -> bytes:
    return await _convert(await _silero_wav(text), "wav")


async def _milena_aiff(text: str) -> bytes:
    # macOS say needs a seekable file. Only its private staging file touches
    # disk, and it is removed before conversion, including on cancellation.
    with tempfile.TemporaryDirectory(prefix="voice-") as tmp:
        path = Path(tmp) / "voice.aiff"
        # Plain stdin avoids command-line injection and process list exposure.
        # Disable embedded Speech Synthesis Manager commands, e.g. [[slnc]].
        plain = text.replace("[", " ").replace("]", " ")
        await _command([_SAY, "-v", "Milena", "-o", str(path), "-f", "-"], plain.encode("utf-8"))
        return path.read_bytes()


async def _milena(text: str) -> bytes:
    return await _convert(await _milena_aiff(text), "aiff")


async def synthesize(text: str) -> bytes:
    """Speak a response at normal rate. Return mono s16le PCM at 24 kHz."""
    text = " ".join(text.replace("\0", " ").split())
    if not text:
        return b""
    if len(text) > 2000:
        raise ValueError("Speech text exceeds 2000 characters")
    try:
        async with asyncio.timeout(_SILERO_TIMEOUT):
            return await _silero(text)
    except Exception:
        # Do not log provider errors or expose text in chained exceptions.
        pass
    async with asyncio.timeout(_LOCAL_TIMEOUT):
        return await _milena(text)


# Filter the original 48 kHz Silero signal before a single downsample to 24 kHz.
_PLAYBACK_FILTER = (
    "highpass=f=185:p=2,"
    "equalizer=f=2400:t=q:w=1.25:g=-0.5,"
    "equalizer=f=6400:t=q:w=1.05:g=-3.8,"
    "acompressor=threshold=0.10:ratio=3:attack=4:release=95:makeup=5.013:knee=2.5:detection=rms,"
    "alimiter=limit=0.68:attack=4:release=85:level=0:latency=1,aresample=24000"
)


def playback_filter(voice):
    # Match Aidar's integrated loudness, leaving the same peak limiter in place.
    if voice == "eugene":
        return _PLAYBACK_FILTER.replace("makeup=5.013", "makeup=8.5")
    return _PLAYBACK_FILTER


async def _speaker_audio(data: bytes, fmt: str, voice=None) -> bytes:
    if not data:
        raise ValueError("Empty speaker input")
    filters = playback_filter(voice)
    if fmt != "wav":
        # AIFF from macOS or raw 24 kHz PCM from a legacy caller.
        filters = "aresample=48000," + filters
    params = ["-ar", "24000", "-ac", "1"] if fmt == "s16le" else []
    result = await _command(
        [
            _FFMPEG,
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-f",
            fmt,
            *params,
            "-i",
            "pipe:0",
            "-map",
            "0:a:0",
            "-af",
            filters,
            "-ar",
            "24000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ],
        data,
    )
    if not result or len(result) % 2:
        raise ValueError("Invalid speaker output")
    return result


async def for_speaker(pcm: bytes) -> bytes:
    """Compatibility input: mono s16le at 24 kHz, without playback processing."""
    if not pcm or len(pcm) % 2:
        raise ValueError("Invalid speaker PCM")
    result = await _speaker_audio(pcm, "s16le")
    if abs(len(result) - len(pcm)) > 240:
        raise ValueError("Incorrect speaker output length")
    return result


async def render_warm(worker, text: str) -> bytes:
    """Compatibility API for unprocessed mono s16le PCM at 24 kHz."""
    return await _convert(await worker.render(text), "wav")


_SPOKEN_NAMES = {
    "mac mini": "Мак мини",
    "macmini": "Мак мини",
    "macbook": "Макбук",
    "hermes": "Гермес",
    "watcher": "Вотчер",
    "sensecap": "Сенскап",
    "youtube": "Ютуб",
    "telegram": "Телеграм",
    "github": "Гитхаб",
    "whisper": "Виспер",
    "silero": "Силеро",
    "openai": "Оупен эй ай",
    "chatgpt": "Чат джи пи ти",
}
_NAME = re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, _SPOKEN_NAMES)) + r")(?!\w)", re.I)

_SMALL = "ноль один два три четыре пять шесть семь восемь девять десять одиннадцать двенадцать тринадцать четырнадцать пятнадцать шестнадцать семнадцать восемнадцать девятнадцать".split()
_TENS = "ноль десять двадцать тридцать сорок пятьдесят шестьдесят семьдесят восемьдесят девяносто".split()
_HUNDREDS = "ноль сто двести триста четыреста пятьсот шестьсот семьсот восемьсот девятьсот".split()


def _number(n, feminine=False):
    if n < 20:
        if feminine and n in (1, 2):
            return "одна" if n == 1 else "две"
        return _SMALL[n]
    base, rest = divmod(n, 10 if n < 100 else 100)
    return (_TENS if n < 100 else _HUNDREDS)[base] + (" " + _number(rest, feminine) if rest else "")


def _quantity(n, forms):
    return forms[2 if 11 <= n % 100 <= 14 else 0 if n % 10 == 1 else 1 if 2 <= n % 10 <= 4 else 2]


def _clock(match):
    h, m = map(int, match.groups())
    out = _number(h) + " " + _quantity(h, ("час", "часа", "часов"))
    if m:
        out += " " + _number(m, True) + " " + _quantity(m, ("минута", "минуты", "минут"))
    return out


def pronounce(text):
    text = _NAME.sub(lambda match: _SPOKEN_NAMES[match[0].lower()], text)
    text = re.sub(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)(?![\d:])", _clock, text)
    text = re.sub(
        r"(?<![\w.,])(\d{1,3})(?=\s+(?:минут|секунд|тысяч))",
        lambda m: _number(int(m[1]), True),
        text,
    )
    return re.sub(
        r"(?<![\w.,:])(?:0|[1-9]\d{0,2})(?!\w|[.,:]\d)", lambda m: _number(int(m[0])), text
    )


async def speaker_chunk(worker, text: str) -> bytes:
    """Return filtered mono s16le at 24 kHz. Do not apply for_speaker again."""
    text = " ".join(text.replace("\0", " ").split())
    if not text:
        return b""
    if len(text) > 2000:
        raise ValueError("Speech text exceeds 2000 characters")
    text = pronounce(text)
    wav = None
    if worker is not None:
        try:
            async with asyncio.timeout(16):
                wav = await worker.render(text)
        except Exception:
            logging.getLogger("watcher.direct").warning("retrying local speech synthesis")
    if not wav:
        try:
            async with asyncio.timeout(_SILERO_TIMEOUT):
                wav = await _silero_wav(text)
        except Exception:
            async with asyncio.timeout(_LOCAL_TIMEOUT):
                logging.getLogger("watcher.direct").warning("using local fallback Milena")
                aiff = await _milena_aiff(text)
                return await _speaker_audio(aiff, "aiff")
    try:
        async with asyncio.timeout(4):
            if getattr(worker, "voice", None) == "eugene" or (
                worker is None and selected_voice() == "eugene"
            ):
                return await _speaker_audio(wav, "wav", "eugene")
            return await _speaker_audio(wav, "wav")
    except Exception:
        # Preserve a spoken answer on hosts lacking one of the optional filters.
        async with asyncio.timeout(4):
            return await _convert(wav, "wav")

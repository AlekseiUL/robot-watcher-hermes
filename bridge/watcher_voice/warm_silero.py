"""Local Watcher Silero worker. Eugene is reusable for a single active connection."""

from __future__ import annotations

import asyncio
import contextlib
import io
import hashlib
import logging
import os
from pathlib import Path
import signal
import sys
import wave

# Isolated workers import only the modules beside this file and their own venv.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from watcher_config import STATE as _STATE

_COMMAND = (
    os.environ.get("WATCHER_TTS_PYTHON") or sys.executable,
    "-I",
    "-B",
    str(Path(__file__).resolve()),
    "--worker",
)
_RENDER_TIMEOUT = 13.0
_MAX_CHARS = 2000
_MAX_WAV = 48_000 * 2 * 240 + 4096


_SETTING = _STATE / "silero-voice"
_MODEL56 = _STATE / "models/v5_6_ru.pt"
_SHA56 = "04cc9b1d08ce38bcaa9d02c488d80d3e6806d17f7eaa7c95982f36a3cbf50b2e"
_PRESETS = {"aidar": "v5_6_ru", "eugene": "v5_6_ru"}
_LOG = logging.getLogger("watcher.direct")


def selected_voice():
    try:
        value = _SETTING.read_text().strip()
    except FileNotFoundError:
        return "eugene"
    if value not in _PRESETS:
        raise ValueError("unknown Watcher voice")
    return value


def _local56():
    # Watcher owns this package. Never refresh the shared cache or load from a URL.
    if (
        _MODEL56.resolve(strict=True) != _MODEL56
        or not _MODEL56.is_file()
        or _MODEL56.stat().st_uid != os.getuid()
        or _MODEL56.stat().st_mode & 0o022
    ):
        raise ValueError("untrusted package")
    with _MODEL56.open("rb") as src:
        digest = hashlib.sha256()
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
        if digest.hexdigest() != _SHA56:
            raise ValueError("invalid Silero 5.6 package")
    import torch

    torch.set_num_threads(max(1, min(4, os.cpu_count() or 1)))
    imp = torch.package.PackageImporter(str(_MODEL56))
    model = imp.load_pickle("tts_models", "model")
    if "eugene" not in model.speakers:
        raise RuntimeError("voice missing")
    return torch, model


def _check_wav(audio: bytes) -> None:
    if not audio or len(audio) > _MAX_WAV:
        raise ValueError("Invalid speech length")
    with wave.open(io.BytesIO(audio), "rb") as wav:
        if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 48000):
            raise ValueError("Unexpected Silero WAV format")
        frames = wav.getnframes()
        if frames <= 0 or len(wav.readframes(frames)) != 2 * frames:
            raise ValueError("Truncated Silero WAV")


class WarmSilero:
    """Start loading on entry. Each render returns a complete mono PCM16 WAV."""

    def __init__(self, voice=None):
        self.voice = selected_voice() if voice is None else voice
        if self.voice not in _PRESETS:
            raise ValueError("unknown Watcher voice")
        self._logged = False
        self._spawn = None
        self._serial = asyncio.Lock()
        self._cleanup = None

    async def __aenter__(self):
        if self._spawn is not None:
            raise RuntimeError("Silero turn already started")
        # Defer executable/import errors until render. Never block ASR or ProfileAgent.
        self._spawn = asyncio.create_task(
            asyncio.create_subprocess_exec(
                *(_COMMAND + (self.voice,) if _COMMAND[-1] == "--worker" else _COMMAND),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
                umask=0o077,
            )
        )
        return self

    def usable(self):
        task = self._spawn
        if task is None or self._cleanup is not None or task.cancelled():
            return False
        return not task.done() or (task.exception() is None and task.result().returncode is None)

    async def render(self, text: str) -> bytes:
        """Serialize requests and discard a worker if frame ownership is lost."""
        async with self._serial:
            if self._spawn is None or self._cleanup is not None:
                raise RuntimeError("Silero turn unavailable")
            try:
                if not isinstance(text, str) or len(text) > _MAX_CHARS:
                    raise ValueError("Invalid speech text length")
                payload = " ".join(text.replace("\0", " ").split()).encode("utf-8")
                if not payload:
                    raise ValueError("Empty speech text")
                async with asyncio.timeout(_RENDER_TIMEOUT):
                    proc = await asyncio.shield(self._spawn)
                    if proc.returncode is not None:
                        raise RuntimeError("Silero worker exited")
                    proc.stdin.write(len(payload).to_bytes(4, "big") + payload)
                    await proc.stdin.drain()
                    size = int.from_bytes(await proc.stdout.readexactly(4), "big")
                    if not 44 <= size <= _MAX_WAV:
                        raise ValueError("Invalid speech frame size")
                    wav = await proc.stdout.readexactly(size)
                    _check_wav(wav)
                    if not self._logged:
                        _LOG.info(
                            "speech rendered speaker=%s model=%s", self.voice, _PRESETS[self.voice]
                        )
                        self._logged = True
                    return wav
            except (asyncio.IncompleteReadError, BrokenPipeError, ConnectionResetError):
                await self._close()
                raise RuntimeError("Incomplete Silero message") from None
            except BaseException:
                await self._close()
                raise

    async def _reap(self):
        # Don't cancel a spawn in progress; it may have forked but not returned yet.
        try:
            proc = await self._spawn
        except Exception:
            return
        if proc.stdin is not None:
            proc.stdin.close()
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
        # Drain any pending output so shutdown can't stall on a paused pipe.
        if proc.stdout is not None:
            with contextlib.suppress(ConnectionResetError):
                while await proc.stdout.read(65536):
                    pass
        await proc.wait()

    async def _close(self):
        if self._cleanup is None:
            self._cleanup = asyncio.create_task(self._reap())
        try:
            await asyncio.shield(self._cleanup)
        except asyncio.CancelledError:
            await self._cleanup
            raise

    async def __aexit__(self, exc_type, exc, tb):
        await self._close()


def _worker(voice="aidar"):
    # Keep the binary channel separate from both Python and native stdout.
    with os.fdopen(os.dup(1), "wb") as reply:
        os.dup2(2, 1)
        signal.signal(signal.SIGALRM, signal.SIG_DFL)
        signal.alarm(18)
        import soundfile as sf
        from watcher_tts import synthesize_long_text

        torch, model = _local56()
        if voice not in _PRESETS or voice not in model.speakers:
            raise ValueError("unknown Watcher voice")
        # The caller sends length-prefixed UTF-8 and receives framed WAVs.
        # Idle time is bounded even if the parent disappears without closing.
        while True:
            signal.alarm(120)
            header = sys.stdin.buffer.read(4)
            if not header:
                return 0
            count = int.from_bytes(header, "big")
            if len(header) != 4 or not 1 <= count <= 4 * _MAX_CHARS:
                return 1
            data = sys.stdin.buffer.read(count)
            if len(data) != count:
                return 1
            text = data.decode("utf-8")
            if not text.strip() or len(text) > _MAX_CHARS:
                return 1
            signal.alarm(15)
            with torch.inference_mode():
                audio = synthesize_long_text(torch, model, text, voice, 48000, 850)
            buf = io.BytesIO()
            sf.write(buf, audio, 48000, format="WAV", subtype="PCM_16")
            wav = buf.getbuffer()
            if not 44 <= wav.nbytes <= _MAX_WAV:
                return 1
            reply.write(wav.nbytes.to_bytes(4, "big"))
            reply.write(wav)
            reply.flush()
            del wav, buf, audio, text, data


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] != "--worker" or sys.argv[2] not in _PRESETS:
        raise SystemExit(2)
    try:
        raise SystemExit(_worker(sys.argv[2]))
    except Exception:
        raise SystemExit(1) from None

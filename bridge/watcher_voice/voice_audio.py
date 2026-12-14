"""Raw Opus packets for a Watcher voice session. All PCM here is mono s16le."""

from __future__ import annotations

import ctypes as C
import ctypes.util
from functools import lru_cache
import math
from pathlib import Path
import sys
import threading
import weakref

_INPUT_RATE = 16_000
_MAX_DECODE_SAMPLES = _INPUT_RATE * 120 // 1000
_OPUS_APPLICATION_VOIP = 2048
_OUTPUT_BUFFER = 4000


@lru_cache(maxsize=1)
def _opus():
    if sys.byteorder != "little":
        raise RuntimeError("This audio adapter requires little-endian PCM")
    homebrew = "/opt/homebrew/lib/libopus.0.dylib"
    name = homebrew if Path(homebrew).is_file() else ctypes.util.find_library("opus")
    if not name:
        raise RuntimeError("libopus is not installed")
    lib = C.CDLL(name)
    handle, i32, integer = C.c_void_p, C.c_int32, C.c_int
    samples, error = C.POINTER(C.c_int16), C.POINTER(integer)
    signatures = {
        "opus_decoder_create": (handle, i32, integer, error),
        "opus_decoder_destroy": (None, handle),
        "opus_decode": (integer, handle, C.c_char_p, i32, samples, integer, integer),
        "opus_encoder_create": (handle, i32, integer, integer, error),
        "opus_encoder_destroy": (None, handle),
        "opus_encode": (i32, handle, samples, integer, C.c_void_p, i32),
        "opus_strerror": (C.c_char_p, integer),
    }
    for function, (restype, *argtypes) in signatures.items():
        fn = getattr(lib, function)
        fn.argtypes, fn.restype = argtypes, restype
    return lib


def _check(code: int) -> int:
    if code < 0:
        reason = _opus().opus_strerror(code).decode("ascii", errors="replace")
        raise ValueError(f"libopus: {reason} ({code})")
    return code


class Decoder:
    """One state per incoming stream. Close when the websocket disconnects."""

    def __init__(self):
        self._lib = _opus()
        self._lock = threading.Lock()
        self._pcm = (C.c_int16 * _MAX_DECODE_SAMPLES)()
        error = C.c_int()
        self._state = self._lib.opus_decoder_create(_INPUT_RATE, 1, C.byref(error))
        _check(error.value)
        if not self._state:
            raise MemoryError("opus_decoder_create failed")
        self._destroy = weakref.finalize(self, self._lib.opus_decoder_destroy, self._state)

    def decode(self, packet: bytes) -> bytes:
        # Empty input requests packet loss concealment in libopus. An empty
        # websocket frame must never fabricate a 120 ms audio fragment.
        if not isinstance(packet, bytes):
            raise TypeError("An Opus packet must be bytes")
        if not 0 < len(packet) <= 65535:
            raise ValueError("Invalid Watcher packet length")
        with self._lock:
            if not self._destroy.alive:
                raise RuntimeError("Decoder closed")
            n = _check(
                self._lib.opus_decode(
                    self._state, packet, len(packet), self._pcm, _MAX_DECODE_SAMPLES, 0
                )
            )
            return C.string_at(self._pcm, n * 2)

    def close(self) -> None:
        with self._lock:
            self._destroy()


class OpusStream:
    """One mono encoder per reply; keep unfilled frames across sentence boundaries."""

    def __init__(self, rate: int = 24000, frame_ms: int = 60):
        if rate not in (8000, 12000, 16000, 24000, 48000):
            raise ValueError("Unsupported Opus sample rate")
        if frame_ms not in (5, 10, 20, 40, 60):
            raise ValueError("Unsupported Opus frame duration")
        self._lib = _opus()
        self._lock = threading.Lock()
        self._samples = int(rate * frame_ms // 1000)
        self._frame = C.c_int16 * self._samples
        self._out = C.create_string_buffer(_OUTPUT_BUFFER)
        self._pending = b""
        self._finished = False
        error = C.c_int()
        self._state = self._lib.opus_encoder_create(
            int(rate), 1, _OPUS_APPLICATION_VOIP, C.byref(error)
        )
        _check(error.value)
        if not self._state:
            raise MemoryError("opus_encoder_create failed")
        self._destroy = weakref.finalize(self, self._lib.opus_encoder_destroy, self._state)

    def feed(self, pcm: bytes, final: bool = False) -> list[bytes]:
        if not isinstance(pcm, (bytes, bytearray)):
            raise TypeError("PCM must be bytes")
        with self._lock:
            if not self._destroy.alive or self._finished:
                raise RuntimeError("Encoder closed or already finalized")
            raw = self._pending + pcm
            width = self._samples * 2
            if final:
                if len(raw) % 2:
                    raise ValueError("Truncated s16le sample")
                raw += bytes(-len(raw) % width)
                self._finished = True
            end = len(raw) - len(raw) % width
            packets = []
            for offset in range(0, end, width):
                frame = self._frame.from_buffer_copy(raw, offset)
                size = _check(
                    self._lib.opus_encode(
                        self._state, frame, self._samples, self._out, len(self._out)
                    )
                )
                packets.append(self._out[:size])
            self._pending = raw[end:]
            return packets

    def close(self) -> None:
        with self._lock:
            self._pending = b""
            self._destroy()


def encode_frames(pcm: bytes, rate: int = 24000, frame_ms: int = 60) -> list[bytes]:
    """Encode one utterance, padding only the final partial frame."""
    encoder = OpusStream(rate, frame_ms)
    try:
        return encoder.feed(pcm, final=True)
    finally:
        encoder.close()


class EnergyVad:
    """Speech activity on decoded 16 kHz PCM, one Watcher packet per call.

    Keep a short pre-roll outside this class to retain the first syllable.
    'voice' includes short gaps while the utterance remains active.
    """

    _WINDOW = 160  # 10 ms, regardless of Opus frame duration
    _START_BLOCKS = 8  # 80 ms of sustained energy
    _END_BLOCKS = 65  # 650 ms of quiet

    def __init__(self):
        self.active = False
        self._noise = 55.0
        self._on = self._off = 0
        self._tail = b""

    @property
    def rising(self):
        """A possible first syllable shorter than the onset hysteresis."""
        return not self.active and self._on > 0

    @property
    def quiet_ms(self) -> int:
        """Contiguous quiet at the end of the last packet, including the end event."""
        return self._off * 10

    def feed(self, pcm: bytes) -> str:
        if len(pcm) % 2:
            raise ValueError("Truncated s16le sample")
        samples = memoryview(self._tail + pcm).cast("h")
        stop = len(samples) - len(samples) % self._WINDOW
        self._tail = bytes(samples[stop:])
        previous = self.active
        for off in range(0, stop, self._WINDOW):
            block = samples[off : off + self._WINDOW]
            mean = sum(block) / self._WINDOW
            power = sum(x * x for x in block) / self._WINDOW - mean * mean
            rms = math.sqrt(max(0.0, power))
            threshold = (
                max(105.0, self._noise * 1.8) if self.active else max(170.0, self._noise * 2.8)
            )
            candidate = rms >= threshold
            if candidate:
                # Broadband hiss has many more crossings than voiced speech.
                crossings = sum((x >= mean) != (y >= mean) for x, y in zip(block, block[1:]))
                candidate = crossings < 0.38 * self._WINDOW
            self._off = 0 if candidate else self._off + 1
            if self.active:
                if self._off >= self._END_BLOCKS:
                    self.active = False
                    self._on = 0
                continue
            if candidate:
                self._on += 1
                if self._on >= self._START_BLOCKS:
                    self.active = True
            else:
                self._on = max(0, self._on - 2)
                # Learn only from non-speech. Cap the impact of isolated clicks.
                target = min(rms, self._noise * 2.0 + 40.0, 900.0)
                self._noise += (target - self._noise) * (0.045 if target < self._noise else 0.02)
        if self.active:
            return "voice" if previous else "start"
        return "end" if previous else "silence"

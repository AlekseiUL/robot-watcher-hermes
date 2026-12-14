"""Exercise both fragmented and contiguous PCM, real FFmpeg, and synthetic WAV."""

import array
import asyncio
import io
import math
from pathlib import Path
import unittest
from unittest.mock import AsyncMock, patch
import wave

import voice_speech as speech
from voice_audio import Decoder, OpusStream, encode_frames


def tone(n, rate=24000):
    return array.array(
        "h", (int(3400 * math.sin(math.tau * 325 * i / rate)) for i in range(n))
    ).tobytes()


def make_wav(n=48000):
    b = io.BytesIO()
    with wave.open(b, "wb") as f:
        f.setparams((1, 2, 48000, 0, "NONE", ""))
        f.writeframes(tone(n, 48000))
    return b.getvalue()


class PacketStream(unittest.TestCase):
    def test_no_padding_between_fragments(self):
        raw = tone(24_000)
        full = encode_frames(raw)
        for step in (1, 1839, 2880, 20480):
            with self.subTest(step=step):
                stream = OpusStream()
                try:
                    packets = []
                    for i in range(0, len(raw), step):
                        packets.extend(stream.feed(raw[i : i + step]))
                    self.assertEqual(len(packets), len(raw) // 2880)
                    packets.extend(stream.feed(b"", final=True))
                    self.assertEqual(packets, full)
                finally:
                    stream.close()

    def test_last_chunk_no_spurious_packet(self):
        stream = OpusStream()
        self.addCleanup(stream.close)
        self.assertEqual(stream.feed(tone(840)), [])
        data = stream.feed(tone(600), final=True)
        self.assertEqual(len(data), 1)
        with self.assertRaises(RuntimeError):
            stream.feed(b"")
        self.assertEqual(data, encode_frames(tone(840) + tone(600)))

    def test_shutdown_and_truncated_sample(self):
        stream = OpusStream()
        self.assertEqual(stream.feed(b"x"), [])
        with self.assertRaises(ValueError):
            stream.feed(b"", final=True)
        stream.close()
        stream.close()
        with self.assertRaises(RuntimeError):
            stream.feed(b"zz")

    def test_empty(self):
        stream = OpusStream()
        try:
            self.assertEqual(stream.feed(b"", final=True), [])
        finally:
            stream.close()


class SpeakerChunk(unittest.IsolatedAsyncioTestCase):
    async def test_single_filter_and_rate(self):
        worker = AsyncMock()
        worker.render.return_value = make_wav()
        with patch.object(speech, "_command", return_value=b"\x02\x00" * 24000) as cmd:
            audio = await speech.speaker_chunk(worker, " Привет  Гермес! ")
        self.assertEqual(len(audio), 48000)
        worker.render.assert_awaited_once_with("Привет Гермес!")
        cmd.assert_awaited_once()
        args, wav = cmd.await_args.args
        self.assertEqual(wav, worker.render.return_value)
        self.assertEqual(args[args.index("-f") + 1], "wav")
        filt = args[args.index("-af") + 1]
        self.assertEqual(filt.count("aresample="), 1)
        self.assertTrue(filt.startswith("highpass=f=185:p=2,"))
        self.assertIn("f=6400:t=q:w=1.05:g=-3.8", filt)
        self.assertTrue(filt.endswith("aresample=24000"))

    @unittest.skipUnless(Path(speech._FFMPEG).exists(), "Homebrew FFmpeg required")
    async def test_wav_to_packets(self):
        worker = AsyncMock()
        worker.render.return_value = make_wav()
        with patch.object(speech, "_convert", side_effect=AssertionError) as fallback:
            a = await speech.speaker_chunk(worker, "Тест")
            fallback.assert_not_awaited()
        self.assertLessEqual(abs(len(a) - 48000), 16)
        self.assertTrue(any(a))
        self.assertLess(max(map(abs, array.array("h", a))), 27000)
        d = Decoder()
        self.addCleanup(d.close)
        self.assertTrue(all(len(d.decode(b)) == 1920 for b in encode_frames(a)))

    async def test_fallback_and_cancellation(self):
        worker = AsyncMock()
        worker.render.side_effect = ConnectionError
        with (
            patch.object(speech, "_silero_wav", return_value=b"wav") as cli,
            patch.object(speech, "_speaker_audio", return_value=b"ok") as fx,
            patch.object(speech, "_milena_aiff", return_value=b"aiff"),
        ):
            self.assertEqual(await speech.speaker_chunk(worker, "Первый"), b"ok")
            fx.assert_awaited_once_with(b"wav", "wav")
            cli.side_effect = RuntimeError
            self.assertEqual(await speech.speaker_chunk(None, "Второй"), b"ok")
            fx.assert_awaited_with(b"aiff", "aiff")
            worker.render.side_effect = asyncio.CancelledError
            with self.assertRaises(asyncio.CancelledError):
                await speech.speaker_chunk(worker, "Третий")
            self.assertEqual(cli.await_count, 2)
            self.assertEqual(await speech.speaker_chunk(worker, "  "), b"")
            with self.assertRaises(ValueError):
                await speech.speaker_chunk(worker, "я" * 2001)


if __name__ == "__main__":
    unittest.main()

"""Offline tests. Provider surrogates never open a network connection."""

from __future__ import annotations

import asyncio
import io
import sys
import unittest
import wave
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import voice_speech as speech


def whisper(result, status=200):
    client = MagicMock()
    session = client.ClientSession.return_value.__aenter__.return_value
    session.post = MagicMock()
    response = session.post.return_value.__aenter__.return_value
    response.status = status
    response.json = AsyncMock(return_value=result)
    return client, session


class SpeechTest(unittest.IsolatedAsyncioTestCase):
    async def test_transcribe(self):
        client, session = whisper({"text": " [шум] \n Привет, Гермес! <|endoftext|>"})
        pcm = b"\x07\0" * 320
        with patch.dict(sys.modules, aiohttp=client):
            self.assertEqual(await speech.transcribe(pcm), "Привет, Гермес!")
        call = session.post.call_args
        self.assertEqual(call.args[0], "http://127.0.0.1:8090/inference")
        self.assertFalse(call.kwargs["allow_redirects"])
        fields = dict(c.args for c in client.FormData.return_value.add_field.call_args_list)
        self.assertEqual(fields["language"], "ru")
        with wave.open(io.BytesIO(fields["file"]), "rb") as wav:
            self.assertEqual(
                (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()), (16000, 1, 2)
            )
            self.assertEqual(wav.readframes(320), pcm)

    async def test_noise(self):
        for junk in (
            " ",
            "[BLANK_AUDIO]",
            "(музыка)",
            "♪ …",
            "[шум] (тишина)",
            "Редактор субтитров студии",
            "<|nospeech|>",
        ):
            self.assertEqual(speech._clean_transcript(junk), "")
        self.assertEqual(speech._clean_transcript("Спасибо."), "Спасибо.")
        self.assertEqual(await speech.transcribe(b""), "")
        with self.assertRaises(ValueError):
            await speech.transcribe(b"x")

    async def test_network_failure_not_silence(self):
        for result, code in (({}, 200), ({"text": ""}, 503), ({"text": None}, 200)):
            client, _ = whisper(result, code)
            with patch.dict(sys.modules, aiohttp=client), self.assertRaises(RuntimeError):
                await speech.transcribe(bytes(320))
        client, session = whisper({})
        session.post.side_effect = ConnectionError
        with patch.dict(sys.modules, aiohttp=client), self.assertRaises(ConnectionError):
            await speech.transcribe(bytes(320))

    async def test_primary_voice(self):
        with (
            patch.object(speech, "selected_voice", return_value="eugene"),
            patch.object(speech, "WarmSilero") as ctor,
            patch.object(speech, "_convert", return_value=b"ok") as convert,
            patch.object(speech, "_milena") as local,
        ):
            worker = ctor.return_value.__aenter__.return_value
            worker.render.return_value = b"wavdata"
            self.assertEqual(await speech.synthesize("Привет"), b"ok")
            ctor.assert_called_once_with("eugene")
            worker.render.assert_awaited_once_with("Привет")
            convert.assert_awaited_once_with(b"wavdata", "wav")
            local.assert_not_awaited()

    async def test_slow_silero_uses_fallback(self):
        async def slow(_):
            await asyncio.sleep(30)

        with (
            patch.object(speech, "_SILERO_TIMEOUT", 0.01),
            patch.object(speech, "_silero", slow),
            patch.object(speech, "_milena", return_value=b"backup"),
        ):
            self.assertEqual(await speech.synthesize("Тест"), b"backup")

    async def test_cancelled_silero_never_speaks(self):
        with (
            patch.object(speech, "_silero", side_effect=asyncio.CancelledError),
            patch.object(speech, "_milena") as local,
        ):
            with self.assertRaises(asyncio.CancelledError):
                await speech.synthesize("Тест")
            local.assert_not_awaited()

    async def test_local_input_is_plain_and_staging_cleaned(self):
        paths = []

        async def command(argv, data):
            path = Path(argv[argv.index("-o") + 1])
            paths.append(path)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
            self.assertNotIn("Привет", " ".join(argv))
            self.assertNotIn(b"[[", data)
            self.assertIn("Привет".encode(), data)
            path.write_bytes(b"aiff")
            raise asyncio.CancelledError()

        with patch.object(speech, "_command", command), self.assertRaises(asyncio.CancelledError):
            await speech._milena("-v Привет [[slnc 1000000]]")
        self.assertFalse(paths[0].parent.exists())

    async def test_external_process_reaped_on_timeout(self):
        real_spawn = asyncio.create_subprocess_exec
        children = []

        async def spawn(*args, **kwargs):
            proc = await real_spawn(*args, **kwargs)
            children.append(proc)
            return proc

        with (
            patch.object(asyncio, "create_subprocess_exec", spawn),
            self.assertRaises(TimeoutError),
        ):
            async with asyncio.timeout(0.1):
                await speech._command(
                    [sys.executable, "-B", "-c", "import time;time.sleep(30)"], b""
                )
        self.assertIsNotNone(children[0].returncode)

    @unittest.skipUnless(
        Path(speech._SAY).is_file() and Path(speech._FFMPEG).is_file(),
        "requires macOS say and Homebrew ffmpeg",
    )
    async def test_real_offline_fallback(self):
        with patch.object(speech, "_silero", side_effect=ConnectionError):
            pcm = await speech.synthesize("Привет, это проверка.")
        self.assertEqual(len(pcm) % 2, 0)
        self.assertGreater(len(pcm), 12000)
        self.assertTrue(any(pcm))


if __name__ == "__main__":
    unittest.main()

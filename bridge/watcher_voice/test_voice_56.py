from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
import warm_silero as ws
import direct_voice as direct
import voice_speech as speech


class Voice56(unittest.IsolatedAsyncioTestCase):
    def test_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            flag = Path(temp) / "setting"
            with patch.object(ws, "_SETTING", flag):
                self.assertEqual(ws.selected_voice(), "eugene")
                flag.write_text("eugene\n")
                self.assertEqual(ws.WarmSilero().voice, "eugene")
                flag.write_text("outside\n")
                with self.assertRaises(ValueError):
                    ws.selected_voice()
                flag.write_text("aidar\n")
                self.assertEqual(ws.WarmSilero().voice, "aidar")

    def test_digits_and_clock(self):
        self.assertEqual(speech.pronounce("В 17 часов."), "В семнадцать часов.")
        self.assertEqual(speech.pronounce("В 11:01."), "В одиннадцать часов одна минута.")
        self.assertEqual(speech.pronounce("В 22:22."), "В двадцать два часа двадцать две минуты.")
        self.assertEqual(speech.pronounce("На 2 минуты."), "На две минуты.")
        self.assertEqual(speech.pronounce("Версия 5.6."), "Версия 5.6.")

    def test_locked_package_and_filters(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp).resolve() / "wrong.pt"
            p.write_bytes(b"unexpected model")
            p.chmod(0o600)
            with (
                patch.object(ws, "_MODEL56", p),
                self.assertRaisesRegex(ValueError, "invalid Silero"),
            ):
                ws._local56()
        self.assertEqual(speech.playback_filter("aidar"), speech._PLAYBACK_FILTER)
        self.assertIn("alimiter=limit=0.68", speech.playback_filter("eugene"))

    async def test_eugene_retry(self):
        fake = AsyncMock()
        fake.voice = "eugene"
        fake.render.side_effect = RuntimeError
        with (
            patch.object(speech, "selected_voice", return_value="eugene"),
            patch.object(speech, "WarmSilero") as ctor,
            patch.object(speech, "_speaker_audio", return_value=b"ok") as fx,
            patch.object(speech, "_command", side_effect=AssertionError()),
            patch.object(speech, "_milena_aiff", side_effect=AssertionError()),
        ):
            retry = ctor.return_value.__aenter__.return_value
            retry.render.return_value = b"eugene"
            self.assertEqual(await speech.speaker_chunk(fake, "В 17 часов."), b"ok")
            ctor.assert_called_once_with("eugene")
            retry.render.assert_awaited_once_with("В семнадцать часов.")
            fx.assert_awaited_once_with(b"eugene", "wav", "eugene")

    async def test_only_in_connection(self):
        dialog = direct.Conversation(None, None, None, speech.synthesize)
        self.addCleanup(dialog.decoder.close)
        with (
            patch.object(direct, "selected_voice", return_value="eugene") as choice,
            patch.object(direct, "WarmSilero") as ctor,
        ):
            worker = ctor.return_value.__aenter__.return_value
            worker.usable = unittest.mock.Mock(return_value=True)
            worker.voice = "eugene"
            await dialog._prime_speech()
            await dialog._prime_speech()
            ctor.assert_called_once_with("eugene")
            self.assertIs(worker, dialog.speaker)
            choice.return_value = "aidar"
            await dialog._prime_speech()
            worker.__aexit__.assert_awaited_once()
            self.assertIsNone(dialog.speaker)

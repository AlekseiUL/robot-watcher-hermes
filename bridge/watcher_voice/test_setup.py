import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import sys
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pairing
import watcher
from watcher_tts import split_text


class SetupTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "app"
        self.record = self.root / "pairing.json"
        self.enterContext(
            patch.multiple(
                pairing, STATE=self.root, RECORD=self.record, WORKSPACE=self.root / "workspace"
            )
        )
        self.mac = ":".join(["02", "00", "00", "00", "00", "ab"])
        self.host = "10.0.0.2"

    def test_pairing_is_private_and_stable(self):
        pairing.create(self.host, 18865, self.mac.upper())
        cfg = pairing.read_config()
        self.assertEqual(cfg["device"], hashlib.sha256(self.mac.encode()).hexdigest())
        self.assertNotIn(self.mac, self.record.read_text().lower())
        self.assertTrue(pairing.url().endswith("/xiaozhi/ota/" + cfg["pair"] + "/"))
        self.assertEqual(self.record.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            pairing.create(self.host, 18865, self.mac)
        self.assertEqual(pairing.read_config(), cfg)
        self.record.chmod(0o644)
        with self.assertRaises(ValueError):
            pairing.read_config()

    def test_record_validation(self):
        for host in ("127.0.0.1", "0.0.0.0", "192.0.2.2", "10.0.0.255", "fe80::1"):
            with self.assertRaises(ValueError):
                pairing.create(host, 18865, self.mac)
        for port in (0, 80, 65536):
            with self.assertRaises(ValueError):
                pairing.create(self.host, port, self.mac)
        with self.assertRaises(ValueError):
            pairing.create(self.host, 18865, "bad")
        self.assertFalse(self.record.exists())

    def test_bad_pairing_cannot_inject_url(self):
        pairing.create(self.host, 18865, self.mac)
        cfg = pairing.read_config()
        cfg["pair"] += "/?next=bad"
        self.record.write_text(json.dumps(cfg))
        with self.assertRaises(ValueError):
            pairing.url()

    def test_voice_checksum_and_no_overwrite(self):
        source = self.root.parent / "file"
        source.write_bytes(b"local placeholder")
        model = self.root / "models/voice.pt"
        with patch.multiple(watcher, STATE=self.root, _MODEL56=model):
            with self.assertRaises(ValueError):
                watcher.install_voice(source)
            self.assertFalse(model.exists())
            with patch.object(watcher, "_SHA56", hashlib.sha256(source.read_bytes()).hexdigest()):
                watcher.install_voice(source)
                self.assertEqual(model.read_bytes(), source.read_bytes())
                with self.assertRaises(FileExistsError):
                    watcher.install_voice(source)

    def test_long_speech(self):
        text = "Короткий ответ. Ещё один вопрос? " + "а" * 130
        parts = list(split_text(text, 22))
        self.assertTrue(all(0 < len(p) <= 22 for p in parts))
        self.assertEqual("".join("".join(parts).split()), "".join(text.split()))


class SpeechSafety(TestCase):
    def test_does_not_speak_secret_values(self):
        from voice_stream import spoken

        for label in ("**api_key**=", "Authorization: Bearer ", "пароль: ", "bot_token = "):
            self.assertNotIn("examplevalue", spoken(label + "examplevalue"))
        self.assertNotIn("0000", spoken("+1 555 555 0000"))
        self.assertIn("12:30", spoken("Встреча в 12:30."))

    def test_stream_safe_across_chunks(self):
        from voice_stream import Segments

        text = "Читаю ответ. API_KEY=examplevalue. Конец."
        output = []
        segments = Segments(output.append)
        for ch in text:
            segments.feed(ch)
        segments.finish(text)
        self.assertNotIn("examplevalue", "".join(output))

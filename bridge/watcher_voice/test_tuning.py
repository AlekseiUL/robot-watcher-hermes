import array
import json
import math
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import AsyncMock
from direct_voice import ProfileAgent
from voice_speech import for_speaker
from voice_audio import Decoder, encode_frames

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hermes_adapter import voice_options


class TestTuning(unittest.IsolatedAsyncioTestCase):
    async def test_preloaded_dialog(self):
        class Child:
            returncode = 0

            async def communicate(self, raw):
                d = json.loads(raw)
                assert d["kind"] == "direct_voice"
                return json.dumps(dict(d, zero_tools=True, answer="Я Гермес.")).encode(), b""

        with tempfile.TemporaryDirectory() as d:
            agent = ProfileAgent(Path(d))
            self.assertEqual(await agent.ask("Кто ты?", Child()), "Я Гермес.")
            child = Child()
            child.returncode = 1
            with self.assertRaises(RuntimeError):
                await agent.ask("Ещё один вопрос", child)
            child.returncode = 0
            child.communicate = AsyncMock(
                return_value=(b'{"answer":"invalid","zero_tools":false}', b"")
            )
            with self.assertRaises(RuntimeError):
                await agent.ask("Не принимай", child)

    def test_context_routing(self):
        self.assertEqual(voice_options("Привет, Гермес!"), (True, True))
        self.assertEqual(voice_options("Сравни два документа"), (False, False))
        self.assertFalse(voice_options("Кто в команде отвечает за YouTube?")[0])
        self.assertFalse(voice_options("Привет! А что мы вчера решили по проекту?")[0])

    async def test_loudness_limits(self):
        def sine(level):
            return array.array(
                "h", (int(level * math.sin(2 * math.pi * 400 * i / 24000)) for i in range(24000))
            ).tobytes()

        x = sine(1440) + sine(31000)
        y = await for_speaker(x)
        self.assertLessEqual(abs(len(y) - len(x)), 240)
        pts = array.array("h", y)
        self.assertLess(max(map(abs, pts)), 27000)
        self.assertGreater(max(map(abs, pts[4000:19000])), 2800)
        with self.assertRaises(ValueError):
            await for_speaker(b"")
        dec = Decoder()
        try:
            data = array.array("h", b"".join(dec.decode(b) for b in encode_frames(y)))
        finally:
            dec.close()
        self.assertLess(max(map(abs, data)), 32767)

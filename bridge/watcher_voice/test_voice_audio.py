"""Synthetic offline checks. Does not open a microphone or any other device."""

from array import array
import math
import random
import unittest

from voice_audio import Decoder, EnergyVad, encode_frames


def tone(ms, rate=16000, amplitude=3800):
    return array(
        "h",
        (round(amplitude * math.sin(math.tau * 230 * n / rate)) for n in range(ms * rate // 1000)),
    ).tobytes()


def quiet(ms):
    return bytes(ms * 32)


def noise(ms, amplitude, seed=15):
    rng = random.Random(seed)
    return array("h", (rng.randint(-amplitude, amplitude) for _ in range(ms * 16))).tobytes()


class CodecTest(unittest.TestCase):
    def setUp(self):
        self.decoder = Decoder()
        self.addCleanup(self.decoder.close)

    def test_24k_to_16k(self):
        encoded = encode_frames(tone(300, rate=24000))
        self.assertEqual(len(encoded), 5)
        decoded = [self.decoder.decode(p) for p in encoded]
        self.assertEqual([len(d) for d in decoded], [60 * 32] * 5)
        samples = array("h", b"".join(decoded[1:]))
        rms = math.sqrt(sum(x * x for x in samples) / len(samples))
        self.assertGreater(rms, 1000)
        self.assertLess(rms, 5000)
        crosses = sum(x < 0 <= y for x, y in zip(samples, samples[1:]))
        self.assertAlmostEqual(crosses / 0.24, 230, delta=8)

    def test_short_and_padded(self):
        for ms in (5, 10, 20, 40, 60):
            with self.subTest(ms=ms):
                packets = encode_frames(tone(ms + 1), 16000, ms)
                self.assertEqual(len(packets), 2)
                self.assertEqual(packets, encode_frames(tone(ms + 1) + quiet(ms - 1), 16000, ms))
                for packet in packets:
                    self.assertEqual(len(self.decoder.decode(packet)), ms * 32)

    def test_input_errors(self):
        self.assertEqual(encode_frames(b""), [])
        with self.assertRaises(ValueError):
            encode_frames(b"\0")
        with self.assertRaises(ValueError):
            encode_frames(quiet(60), 44100)
        with self.assertRaises(ValueError):
            encode_frames(quiet(60), 16000, 12)
        for bad in (b"", b"\x03", b"\x00" * 65536):
            with self.assertRaises(ValueError):
                self.decoder.decode(bad)
        self.decoder.close()
        self.decoder.close()
        with self.assertRaises(RuntimeError):
            self.decoder.decode(b"\xf8\xff\xfe")

    def test_opus_then_vad(self):
        vad = EnergyVad()
        packets = encode_frames(quiet(300) + tone(540) + quiet(1080), 16000)
        events = [vad.feed(self.decoder.decode(p)) for p in packets]
        self.assertEqual(events.count("start"), 1)
        self.assertEqual(events.count("end"), 1)
        self.assertFalse(vad.active)


class ActivityTest(unittest.TestCase):
    def test_pause_and_hysteresis(self):
        vad = EnergyVad()
        self.assertEqual(vad.feed(tone(60)), "silence")
        self.assertEqual(vad.feed(tone(60)), "start")
        self.assertTrue(vad.active)
        self.assertEqual(vad.feed(quiet(480)), "voice")
        self.assertEqual(vad.feed(tone(120)), "voice")
        self.assertEqual(vad.feed(quiet(640)), "voice")
        self.assertEqual(vad.feed(quiet(10)), "end")
        self.assertFalse(vad.active)
        self.assertEqual(vad.feed(quiet(60)), "silence")
        self.assertEqual(vad.feed(tone(120)), "start")

    def test_noise_dc_offset_and_click(self):
        vad = EnergyVad()
        for packet in (
            quiet(60),
            b"\x80\x0f" * 960,
            tone(60),
            quiet(60),
            noise(600, 128),
            noise(600, 780),
        ):
            self.assertEqual(vad.feed(packet), "silence")
        self.assertEqual(vad.feed(tone(120)), "start")

    def test_sudden_loud_hiss_does_not_keep_turn_open(self):
        vad = EnergyVad()
        self.assertEqual(vad.feed(tone(120)), "start")
        self.assertEqual(vad.feed(noise(900, 950)), "end")

    def test_variable_packet_length(self):
        vad = EnergyVad()
        for _ in range(31):
            self.assertEqual(vad.feed(tone(5)[:80]), "silence")
        self.assertEqual(vad.feed(tone(5)[:80]), "start")
        with self.assertRaises(ValueError):
            vad.feed(b"\x00")

    def test_adapts_to_noise(self):
        vad = EnergyVad()
        for level in range(30, 370, 5):
            self.assertEqual(vad.feed(noise(30, level, seed=level)), "silence")
        self.assertEqual(vad.feed(tone(100, amplitude=370)), "silence")
        self.assertEqual(vad.feed(tone(100, amplitude=1400)), "start")


if __name__ == "__main__":
    unittest.main()

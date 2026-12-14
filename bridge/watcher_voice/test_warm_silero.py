"""Synthetic one-turn processes, no model, device or network required."""

import asyncio
import io
import sys
import unittest
import wave
from unittest.mock import patch

import warm_silero as ws


def child(code):
    return patch.object(ws, "_COMMAND", (sys.executable, "-I", "-B", "-c", code))


_AUDIO = r"""
import sys, wave, io
while True:
    header = sys.stdin.buffer.read(4)
    if not header: break
    text = sys.stdin.buffer.read(int.from_bytes(header,'big')).decode('utf-8')
    assert text in ('Привет, Гермес!', 'Второй вызов')
    b = io.BytesIO()
    with wave.open(b, 'wb') as f:
        f.setparams((1, 2, 48000, 0, "NONE", ""))
        f.writeframes(b'\x01\x00' * (4800 if text.startswith("Привет") else 2500))
    n = len(b.getvalue())
    sys.stdout.buffer.write(n.to_bytes(4,"big"))
    sys.stdout.buffer.write(b.getvalue())
    sys.stdout.buffer.flush()
"""
_HANG = "import time; time.sleep(30)"


class Turns(unittest.IsolatedAsyncioTestCase):
    async def test_started_before_answer_multiple_sentences(self):
        with child(_AUDIO):
            async with ws.WarmSilero() as speaker:
                proc = await asyncio.wait_for(asyncio.shield(speaker._spawn), 2)
                self.assertIsNone(proc.returncode)
                wav = await speaker.render("  Привет,\nГермес! ")
                with wave.open(io.BytesIO(wav), "rb") as source:
                    self.assertEqual(source.getparams()[:4], (1, 2, 48000, 4800))
                second = await speaker.render("Второй вызов")
                with wave.open(io.BytesIO(second), "rb") as source:
                    self.assertEqual(source.getnframes(), 2500)
                self.assertIs(proc, speaker._spawn.result())
                self.assertIsNone(proc.returncode)
            self.assertIsNotNone(proc.returncode)
            with self.assertRaises(RuntimeError):
                await speaker.render("После закрытия")

    async def test_worker_protocol_and_voice(self):
        script = """
import os, sys, types, wave, importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('worker', sys.argv[1])
worker=importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)
import contextlib
fake_torch=types.SimpleNamespace(inference_mode=contextlib.nullcontext)
fake_model=types.SimpleNamespace(speakers=['aidar','eugene'])
def load():
    os.write(1,b'untrusted native diagnostic')
    return fake_torch, fake_model
worker._local56=load
def synth(*args):
    print('python diagnostic')
    assert args == (fake_torch, fake_model, 'Гермес', 'aidar', 48000, 850)
    return bytes(960)
def write(buf, audio, rate, format, subtype):
    assert (format, subtype, rate) == ('WAV','PCM_16',48000)
    with wave.open(buf, 'wb') as f:
        f.setparams((1,2,rate,0,'NONE',''))
        f.writeframes(audio)
sys.modules['soundfile']=types.SimpleNamespace(write=write)
sys.modules['watcher_tts']=types.SimpleNamespace(synthesize_long_text=synth)
raise SystemExit(worker._worker())
"""
        args = (sys.executable, "-I", "-B", "-c", script, ws.__file__)
        with patch.object(ws, "_COMMAND", args):
            async with ws.WarmSilero() as speaker:
                wav = await speaker.render("Гермес")
                self.assertTrue(wav.startswith(b"RIFF"))
                self.assertNotIn(b"diagnostic", wav)
                self.assertEqual(await speaker.render("Гермес"), wav)

    async def test_missing_executable_is_deferred(self):
        with patch.object(ws, "_COMMAND", ("/dev/null/no-python",)):
            async with ws.WarmSilero() as speaker:
                await asyncio.sleep(0.01)
                with self.assertRaises(OSError):
                    await speaker.render("ответ")
            async with ws.WarmSilero():
                await asyncio.sleep(0.01)

    async def test_skip_does_not_leave_process(self):
        with child(_HANG):
            async with ws.WarmSilero() as speaker:
                pass
            self.assertIsNotNone(speaker._spawn.result().returncode)

    async def test_cancel_during_launch(self):
        real_spawn = asyncio.create_subprocess_exec
        launched = asyncio.Event()
        processes = []

        async def delayed(*a, **kw):
            p = await real_spawn(*a, **kw)
            processes.append(p)
            launched.set()
            await asyncio.sleep(0.04)
            return p

        async def turn():
            async with ws.WarmSilero():
                await asyncio.sleep(30)

        with child(_HANG), patch.object(asyncio, "create_subprocess_exec", delayed):
            task = asyncio.create_task(turn())
            await asyncio.wait_for(launched.wait(), 3)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 3)
            self.assertIsNotNone(processes[0].returncode)

    async def test_cancel_during_render(self):
        with child(_HANG):
            async with ws.WarmSilero() as speaker:
                proc = await speaker._spawn
                t = asyncio.create_task(speaker.render("Тест"))
                await asyncio.sleep(0.04)
                t.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(t, 3)
                self.assertIsNotNone(proc.returncode)

    async def test_timeout(self):
        with child(_HANG), patch.object(ws, "_RENDER_TIMEOUT", 0.05):
            async with ws.WarmSilero() as speaker:
                with self.assertRaises(TimeoutError):
                    await speaker.render("Тест")
                self.assertIsNotNone(speaker._spawn.result().returncode)

    async def test_validation_reaps_worker(self):
        for text in ("\n\0 ", "я" * 2001):
            with child(_HANG):
                async with ws.WarmSilero() as speaker:
                    with self.assertRaises(ValueError):
                        await speaker.render(text)
                    self.assertIsNotNone(speaker._spawn.result().returncode)

    async def test_invalid_output(self):
        for code in (
            "raise SystemExit(3)",
            "pass",
            "print('not a WAV file')",
            _AUDIO.replace("48000", "24000"),
            _AUDIO.replace("b.getvalue()", "b.getvalue()[:-30]"),
        ):
            with child(code):
                async with ws.WarmSilero() as speaker:
                    with self.assertRaises((RuntimeError, ValueError, wave.Error, EOFError)):
                        await speaker.render("Привет, Гермес!")


if __name__ == "__main__":
    unittest.main()

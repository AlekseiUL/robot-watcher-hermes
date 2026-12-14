"""Synthetic audio and a local provider stand-in, with no model or network access."""

import argparse
import io
import json
import math
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from unittest.mock import AsyncMock, MagicMock, patch

import voice_preflight as check
import voice_speech as speech
import watcher_config


def tone():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as stream:
        stream.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        stream.writeframes(
            b"".join(struct.pack("<h", int(9000 * math.sin(i / 13))) for i in range(24000))
        )
    return buf.getvalue()


class Preflight(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(watcher_config, PROFILE_HOME=self.tmp, RUNTIME=self.tmp))
        self.enterContext(
            patch.dict(os.environ, {"WATCHER_TEST_API_KEY": "fixture", "UNRELATED": "fixture"})
        )
        os.environ.pop("WATCHER_HERMES_PYTHON", None)
        self.worker = MagicMock(voice="eugene")
        self.worker.render = AsyncMock(return_value=tone())
        self.enterContext(
            patch.object(speech, "WarmSilero")
        ).return_value.__aenter__.return_value = self.worker
        self.asr = self.enterContext(
            patch.object(speech, "transcribe", return_value="Сколько будет 2+2?")
        )
        self.player = self.enterContext(patch.object(check, "_play"))
        self.parser = argparse.ArgumentParser()
        check.add_arguments(self.parser)

    def invoke(self, *flags):
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.run(self.parser.parse_args(flags))
        self.assertNotIn("fixture", out.getvalue())
        self.assertEqual(os.environ.get("WATCHER_TEST_API_KEY"), "fixture")
        return code, out.getvalue()

    @unittest.skipUnless(shutil.which("ffmpeg"), "requires local FFmpeg")
    def test_pre_pairing_real_ffmpeg_opus(self):
        with patch.object(check, "_route") as route, patch.object(check, "_ask_hermes") as ask:
            status, report = self.invoke()
        self.assertEqual(status, 0, report)
        self.assertIn("SKIP  Hermes", report)
        self.assertIn("SKIP  Playback", report)
        self.assertEqual(
            [c.args[0] for c in self.worker.render.await_args_list],
            [check.QUESTION, check.ANSWER],
        )
        self.assertTrue(any(self.asr.await_args.args[0]))
        route.assert_not_called()
        ask.assert_not_called()
        self.player.assert_not_called()
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_disallow_partial_model_options_and_local_only_override(self):
        with patch("sys.stderr", io.StringIO()):
            for arg in ("--w", "--with", "--with-h"):
                with self.assertRaises(SystemExit):
                    self.parser.parse_args([arg])
            with patch.dict(os.environ, WATCHER_LOCAL_ONLY="1"):
                self.assertEqual(self.invoke("--with-hermes")[0], 1)
        self.worker.render.assert_not_called()

    def test_uncertain_transcript_never_dispatches(self):
        self.asr.return_value = check.QUESTION + " fixture"
        with (
            patch.object(speech, "_convert", return_value=b"input"),
            patch.object(check, "_roundtrip", return_value=b"wav"),
            patch.object(check, "_ask_hermes") as ask,
        ):
            status, report = self.invoke("--with-hermes", "--play")
        self.assertEqual(status, 1)
        self.assertIn("FAIL  Whisper", report)
        self.worker.render.assert_awaited_once_with(check.QUESTION)
        ask.assert_not_called()
        self.player.assert_not_called()

    def test_strict_audio_and_transcript_checks(self):
        for value in (check.QUESTION, "сколько будет 2 + 2?", "Сколько будет 2 плюс 2."):
            check._verify_transcript(value)
        for value in ("", "Сколько будет два плюс три?", "2+2", "Сколько будет 2 + 2? Что ещё?"):
            with self.assertRaises(ValueError):
                check._verify_transcript(value)
        for data in (b"", b"odd", bytes(12000)):
            with self.assertRaises(ValueError):
                check._roundtrip(data)

    def test_only_explicit_routes(self):
        path = self.tmp / "config.yaml"
        for provider, base in [
            ("auto", ""),
            ("openai-codex", ""),
            ("custom", "http://example.invalid/v1"),
            ("custom", "http://127.0.0.1:1234/v1?q=fixture"),
            ("openai", "https://example.invalid/v1"),
        ]:
            path.write_text(
                json.dumps(dict(model=dict(provider=provider, default="test", base_url=base)))
            )
            with self.assertRaises(ValueError):
                check._route("fixture")
        path.write_text("model: {provider: openai, default: diagnostic}")
        with self.assertRaises(ValueError):
            check._route(None)
        self.assertEqual(check._route("fixture")[-1], "fixture")

    def test_isolated_hermes_client_validates_reply_before_playback(self):
        # This module is imported only by the disposable model process.
        agent = self.tmp / "agent"
        agent.mkdir()
        (agent / "__init__.py").write_text("")
        (self.tmp / "config.yaml").write_text(
            "model: {provider: custom, default: diagnostic, base_url: 'http://127.0.0.1:9000/v1'}"
        )
        template = """
import os
from pathlib import Path
from types import SimpleNamespace as S
assert "UNRELATED" not in os.environ and "WATCHER_TEST_API_KEY" not in os.environ
assert str(Path.home() / ".hermes") == os.environ["HERMES_HOME"]
assert not (Path.home() / "config.yaml").exists()
def create(model, messages, timeout):
    assert messages == [{"role": "user", "content": "Сколько будет два плюс два? Ответь одним словом по-русски."}]
    return S(choices=[S(message=S(content=RESPONSE))])
def resolve_provider_client(provider, model, explicit_base_url, explicit_api_key):
    assert provider == "custom" and model == "diagnostic"
    assert explicit_base_url == "http://127.0.0.1:9000/v1" and explicit_api_key == "no-key-required"
    return S(chat=S(completions=S(create=create))), model
"""
        for reply, status in (("Четыре.", 0), ("fixture", 1)):
            self.player.reset_mock()
            (agent / "auxiliary_client.py").write_text(template.replace("RESPONSE", repr(reply)))
            with (
                patch.object(speech, "_convert", return_value=b"raw"),
                patch.object(speech, "_speaker_audio", return_value=b"answer"),
                patch.object(check, "_roundtrip", return_value=b"wav"),
            ):
                result, report = self.invoke("--with-hermes", "--play")
            self.assertEqual(result, status, report)
            if status == 0:
                self.player.assert_awaited_once()
                self.assertFalse(self.player.await_args.args[0].exists())
            else:
                self.assertIn("FAIL  Hermes model", report)
                self.player.assert_not_called()

    def test_empty_successful_subprocess_is_not_a_model_reply(self):
        agent = self.tmp / "agent"
        agent.mkdir()
        (agent / "auxiliary_client.py").touch()
        with patch.object(check.subprocess, "run") as runner:
            runner.return_value.stdout = b""
            with self.assertRaises(ValueError):
                check._ask_hermes(
                    self.tmp,
                    ("custom", "test", "http://127.0.0.1:9000/v1", "no-key-required"),
                    "python",
                )

    def test_local_failure_has_no_voice_fallback_or_exception_text(self):
        self.worker.render.side_effect = OSError("fixture")
        with patch.object(speech, "_milena") as fallback:
            status, report = self.invoke()
        self.assertEqual(status, 1)
        self.assertIn("FAIL  Silero", report)
        fallback.assert_not_called()

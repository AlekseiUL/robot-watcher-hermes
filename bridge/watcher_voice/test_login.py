"""Never access launchd, a real listener, paired state or installed profiles."""

import argparse
import asyncio
import io
import os
from pathlib import Path
import plistlib
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import voice_speech
import watcher_login as job


def result(code=0, text=""):
    return subprocess.CompletedProcess([], code, text, "")


class Login(TestCase):
    def test_local_only_stops_parsed_actions(self):
        parser = argparse.ArgumentParser()
        job.add_arguments(parser)
        with (
            patch.dict(os.environ, WATCHER_LOCAL_ONLY="1"),
            patch.object(job, "_supervise") as supervise,
            patch.object(job, "_manage") as manage,
            patch("sys.stderr", io.StringIO()),
        ):
            for action in ("enable", "run"):
                self.assertEqual(job.run(parser.parse_args(["--", action])), 1)
        supervise.assert_not_called()
        manage.assert_not_called()

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.job = self.root / "Library" / "LaunchAgents" / (job.LABEL + ".plist")
        self.server = self.root / "whisper server"
        self.server.touch(mode=0o700)
        self.model = self.root / "demo model"
        self.model.touch(mode=0o600)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.root),
                    "WATCHER_WHISPER_SERVER": str(self.server),
                    "WATCHER_WHISPER_MODEL": str(self.model),
                    "TELEGRAM_BOT_TOKEN": "forbidden-example",
                    "WATCHER_CUSTOM_SECRET": "forbidden-example",
                    "PATH": "forbidden-example",
                    "WATCHER_PROFILE_TOOLS": "0",
                },
                clear=True,
            )
        )
        self.enterContext(patch.object(sys, "platform", "darwin"))
        self.enterContext(
            patch.object(job.os, "geteuid", return_value=self.root.stat().st_uid or 123)
        )
        self.enterContext(
            patch.object(
                job.pairing,
                "read_config",
                return_value={
                    "host": "192.0.2.22",
                    "port": 18080,
                    "pair": "forbidden-example",
                },
            )
        )
        self.available = self.enterContext(patch.object(job, "_available"))
        self.ctl = self.enterContext(patch.object(job, "_ctl"))
        self.run_proc = self.enterContext(patch.object(subprocess, "run"))
        self.popen = self.enterContext(patch.object(subprocess, "Popen"))
        self.enterContext(patch.object(job, "_executable", return_value=self.server))
        self.enterContext(patch.object(job.shutil, "which", return_value="/fixture/lsof"))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.running = result(0, f"\tpath = {self.job}\n")
        self.listening = f"p123\nu{job.os.getuid()}\nf7\nn127.0.0.1:8090\n"

    def command(self, *words):
        parser = argparse.ArgumentParser()
        job.add_arguments(parser)
        return job.run(parser.parse_args(words))

    def test_default_is_dry_run(self):
        self.assertEqual(self.command(), 0)
        self.ctl.assert_not_called()
        self.available.assert_not_called()
        self.popen.assert_not_called()
        self.assertFalse(self.job.parent.exists())

    def test_enable_once_and_remove(self):
        self.ctl.side_effect = [
            result(113),
            result(),
            self.running,
            self.running,
            self.running,
            result(),
        ]
        self.assertEqual(self.command("enable"), 0)
        self.assertEqual(self.job.stat().st_mode & 0o777, 0o600)
        data = self.job.read_bytes()
        for secret in (b"forbidden-example", b"192.0.2.22", b"TELEGRAM_BOT_TOKEN"):
            self.assertNotIn(secret, data)
        cfg = plistlib.loads(data)
        self.assertEqual(
            cfg["ProgramArguments"], [sys.executable, "-I", "-B", str(job.SCRIPT), "login", "run"]
        )
        self.assertEqual(cfg["EnvironmentVariables"]["WATCHER_WHISPER_MODEL"], str(self.model))
        self.assertEqual(self.command("enable"), 0)
        self.assertEqual(self.job.read_bytes(), data)
        self.assertEqual(self.command("disable"), 0)
        self.assertFalse(self.job.exists())
        self.assertEqual(
            [call.args[0] for call in self.ctl.call_args_list],
            ["print", "bootstrap", "print", "print", "print", "bootout"],
        )

    def test_bootstrap_failure_rolls_back(self):
        self.ctl.side_effect = [result(113), result(1), result(113)]
        self.assertEqual(self.command("enable"), 1)
        self.assertFalse(self.job.exists())

    def test_never_touch_unrelated_job(self):
        self.job.parent.mkdir(parents=True)
        data = plistlib.dumps({"Label": "unrelated"})
        self.job.write_bytes(data)
        self.job.chmod(0o600)
        for action in ("enable", "disable"):
            self.assertEqual(self.command(action), 1)
            self.assertEqual(self.job.read_bytes(), data)
        self.ctl.assert_not_called()

    def test_refuse_foreign_loaded_job(self):
        self.ctl.return_value = result(0, "path = /other/job.plist")
        for action in ("enable", "disable"):
            self.assertEqual(self.command(action), 1)
        self.assertFalse(self.job.exists())
        self.assertEqual([call.args[0] for call in self.ctl.call_args_list], ["print", "print"])

    def test_refuse_symlink(self):
        self.job.parent.mkdir(parents=True)
        self.job.symlink_to(self.model)
        self.assertEqual(self.command("disable"), 1)
        self.assertTrue(self.job.is_symlink())
        self.assertTrue(self.model.exists())
        self.ctl.assert_not_called()

    def test_occupied_port_no_bootstrap(self):
        self.ctl.return_value = result(113)
        self.available.side_effect = job.SetupError("Port busy")
        self.assertEqual(self.command("enable"), 1)
        self.assertFalse(self.job.exists())
        self.ctl.assert_called_once()

    def test_misbound_or_wrong_listener_is_rejected(self):
        for line in (
            self.listening.replace("127.0.0.1", "*"),
            self.listening.replace(f"u{job.os.getuid()}", "u9999999"),
            self.listening * 2,
            self.listening.replace("p123", "p456"),
        ):
            self.run_proc.return_value = result(0, line)
            with self.assertRaises(job.SetupError):
                job.verify_listener(123, str(self.server))
        self.run_proc.return_value = result(0, self.listening)
        with self.assertRaises(job.SetupError):
            job.verify_listener(123, str(self.model))

    def test_asr_change_blocks_post(self):
        self.run_proc.return_value = result(0, self.listening)
        os.environ.update(WATCHER_ASR_PID="777", WATCHER_ASR_EXE=str(self.server))
        with patch("aiohttp.ClientSession") as session, self.assertRaises(job.SetupError):
            asyncio.run(voice_speech.transcribe(bytes(320)))
        session.assert_not_called()

    def test_external_whisper_untouched(self):
        os.environ.pop("WATCHER_WHISPER_MODEL")
        self.run_proc.return_value = result(0, self.listening)
        with job.local_asr() as child:
            self.assertIsNone(child)
            self.assertEqual(os.getenv("WATCHER_ASR_PID"), "123")
        self.popen.assert_not_called()
        self.assertNotIn("WATCHER_ASR_PID", os.environ)

    def test_managed_whisper_shutdown_and_argument_safety(self):
        self.run_proc.return_value = result(0, self.listening)
        proc = self.popen.return_value
        proc.pid = 123
        proc.poll.return_value = None
        with self.assertRaises(RuntimeError), job.local_asr():
            self.assertEqual(os.getenv("WATCHER_ASR_PID"), "123")
            raise RuntimeError("stop")
        self.assertEqual(
            self.popen.call_args.args[0],
            [
                str(self.server),
                "--host",
                "127.0.0.1",
                "--port",
                "8090",
                "-m",
                str(self.model),
                "-l",
                "ru",
            ],
        )
        self.assertNotIn("forbidden-example", self.popen.call_args.kwargs["env"].values())
        proc.terminate.assert_called_once()
        self.assertNotIn("WATCHER_ASR_EXE", os.environ)

    def test_supervisor_reaps_children(self):
        self.run_proc.return_value = result(0, self.listening)
        recognizer = Mock(pid=123)
        recognizer.poll.return_value = None
        bridge = Mock(returncode=0)
        bridge.poll.return_value = 0
        self.popen.side_effect = [recognizer, bridge]
        with patch.object(job.signal, "signal"):
            self.assertEqual(self.command("run"), 0)
        self.assertEqual(
            self.popen.call_args.args[0], [sys.executable, "-I", "-B", str(job.SCRIPT), "serve"]
        )
        recognizer.terminate.assert_called_once()

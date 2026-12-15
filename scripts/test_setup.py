"""Host onboarding checks. Never create profiles, use the network or invoke launchctl."""

import contextlib
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import setup_host as host


class TestSetup(unittest.TestCase):
    def setUp(self):
        enter = self.enterContext
        self.tmp = Path(enter(tempfile.TemporaryDirectory())).resolve()
        self.state = self.tmp / "private state"
        enter(
            patch.dict(os.environ, HOME=str(self.tmp), WATCHER_STATE=str(self.state), clear=True)
        )
        enter(patch.object(host, "LANG", "en"))
        enter(patch.object(host.sys.stdin, "isatty", return_value=False))
        enter(contextlib.redirect_stdout(io.StringIO()))
        self.run_cmd = enter(
            patch.object(host.subprocess, "run", side_effect=AssertionError("unexpected process"))
        )
        self.exec = enter(patch.object(host.os, "execve", side_effect=SystemExit))
        self.cfg = {"zone": "UTC", "version": 1, "server": str(Path(sys.executable).resolve())}
        self.file = self.state / host.SETTINGS

    def test_preview_and_noninteractive_do_not_install(self):
        with patch.object(host.os, "umask"):
            host.main(["--plan"])
            with self.assertRaises(host.Problem):
                host.main([])
        self.assertFalse(self.state.exists())

    def test_reject_git_even_if_new_folder(self):
        (self.tmp / ".git").mkdir()
        with self.assertRaises(host.Problem):
            host.location()

    def test_reject_public_or_linked_state(self):
        self.state.symlink_to(self.tmp)
        with self.assertRaises(host.Problem):
            host.location()
        self.state.unlink()
        self.state.mkdir()
        self.state.chmod(0o755)
        with self.assertRaises(host.Problem):
            host.protect(self.state)

    def test_abort_and_no_accidental_download(self):
        with self.assertRaises(host.Problem):
            host.main(["--install", "--offline"])
        self.assertFalse(self.file.exists())
        with (
            patch.object(host.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", side_effect=["en", "UTC", "", "cancel"]),
            patch.object(host, "check_native"),
            self.assertRaises(host.Problem),
        ):
            host.main([])
        self.assertFalse(self.file.exists())

    def test_wrong_model_and_offline_missing(self):
        src = self.tmp / "sample"
        src.write_bytes(b"bad")
        spec = ("fixture", hashlib.sha256(b"good").hexdigest(), "https://example.invalid")
        for source in (None, src):
            with self.assertRaises(host.Problem):
                host.model(self.tmp, spec, source, offline=True)
        self.assertFalse((self.tmp / "fixture").exists())
        src.write_bytes(b"good")
        target = host.model(self.tmp, spec, src, offline=True)
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        target.write_bytes(b"bad")
        with self.assertRaises(host.Problem):
            host.model(self.tmp, spec, src, offline=True)
        self.assertEqual(target.read_bytes(), b"bad")

    def test_save_repeat_restore_excludes_secrets(self):
        host.protect(self.state, create=True)
        os.environ["WATCHER_TEST_API_KEY"] = "placeholder"
        host.commit(self.state, self.cfg)
        initial = self.file.read_bytes()
        self.assertNotIn(b"placeholder", initial)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(OSError):
            host.main(["--install"])
        host.protect(self.state / "models", create=True)
        env = host.protect(self.state / "host-env", create=True)
        (env / "bin").mkdir()
        (env / "bin/python").symlink_to(sys.executable)
        host.seed_workspace(self.state)
        with patch.object(host, "model"):
            host.main(["--install"])
        self.assertEqual(self.file.read_bytes(), initial)
        host.main(["--install", "--configure", "--timezone", "Europe/London"])
        self.assertEqual(host.saved(self.file)["zone"], "Europe/London")
        host.main(["--restore"])
        self.assertEqual(host.saved(self.file), self.cfg)
        with self.assertRaises(ValueError):
            host.commit(self.state, dict(self.cfg, secret="unexpected"))
        self.assertEqual(host.saved(self.file), self.cfg)

    def test_new_install_camera_default_and_offline_compatibility(self):
        offline = [
            "--offline",
            "--wheelhouse",
            str(self.tmp),
            "--silero",
            "speech",
            "--whisper-model",
            "recognition",
        ]
        for index, (flags, expected) in enumerate(
            (
                ([], True),
                (offline, False),
                ([*offline, "--camera-model-dir", str(self.tmp)], True),
            )
        ):
            with (
                self.subTest(flags=flags),
                patch.dict(os.environ, WATCHER_STATE=str(self.tmp / f"host-{index}")),
                patch.object(host, "check_native"),
                patch.object(host, "model"),
                patch.object(host, "command"),
                patch.object(host, "environment"),
                patch.object(host, "camera_intent") as install,
            ):
                host.main(
                    ["--install", "--local-only", "--whisper-server", sys.executable, *flags]
                )
                self.assertEqual(install.called, expected)
                host.main(["--install", "--configure", "--timezone", "UTC"])
                self.assertEqual(install.call_count, int(expected))

    def test_explicit_camera_install_keeps_settings_and_uses_private_venv(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.profile("alpha"))
        original = self.file.read_bytes()
        env = host.protect(self.state / "host-env", create=True)
        (env / "bin").mkdir()
        (env / "bin/python").symlink_to(sys.executable)
        (env / "pyvenv.cfg").touch()
        source = self.tmp / "camera inputs"
        source.mkdir()
        files = {name: hashlib.sha256(name.encode()).hexdigest() for name in host.MODEL_FILES}
        for name in files:
            (source / name).write_bytes(name.encode())
        args = [
            "--camera-intent",
            "--offline",
            "--camera-model-dir",
            str(source),
            "--wheelhouse",
            str(self.tmp),
        ]
        with self.assertRaises(host.Problem):
            host.main(args)
        (env / ".watcher-owned").touch()
        target = self.state / "camera-model-v1"
        with patch.object(host, "MODEL_FILES", files), patch.object(host, "command") as cmd:
            host.main(args)
            self.assertEqual(cmd.call_count, 2)
            pip, probe = (call.args[0] for call in cmd.call_args_list)
            self.assertEqual(pip[0], env / "bin/python")
            self.assertEqual(probe[0], pip[0])
            self.assertIn("--no-index", pip)
            self.assertIn(host.BRIDGE / "requirements-camera.txt", pip)
            self.assertEqual(cmd.call_args.kwargs["env"]["WATCHER_STATE"], str(self.state))
            self.assertEqual(target.stat().st_mode & 0o777, 0o700)
            for name, sha in files.items():
                self.assertEqual(host.digest(target / name), sha)
                self.assertEqual((target / name).stat().st_mode & 0o777, 0o600)
            cmd.reset_mock()
            (target / "tokenizer.json").write_bytes(b"bad")
            with self.assertRaises(host.Problem):
                host.main(args)
            cmd.assert_not_called()
        self.assertEqual(self.file.read_bytes(), original)
        self.assertFalse((self.state / host.PREVIOUS).exists())

    def test_camera_update_requires_existing_host_and_complete_offline_inputs(self):
        with self.assertRaises(host.Problem):
            host.main(["--camera-intent"])
        self.assertFalse(self.state.exists())
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        for flags in (
            ["--install"],
            ["--profile", "beta"],
            ["--offline"],
            ["--offline", "--wheelhouse", str(self.tmp)],
            ["--offline", "--camera-model-dir", str(self.tmp)],
        ):
            with self.subTest(flags=flags), self.assertRaises(host.Problem):
                host.main(["--camera-intent", *flags])
        self.assertEqual(host.saved(self.file), self.cfg)
        self.assertFalse((self.state / "camera-model-v1").exists())

    def test_stale_previous_profile_can_be_restored(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        agent = self.tmp / "fake"
        agent.mkdir()
        (agent / "config.yaml").write_text("model: fixture")
        (agent / "run_agent.py").touch()
        host.commit(
            self.state,
            dict(
                self.cfg,
                profile="default",
                hermes_root=str(agent),
                runtime=str(agent),
                hermes_python=sys.executable,
            ),
        )
        (agent / "config.yaml").unlink()
        host.main(["--restore"])
        self.assertEqual(host.saved(self.file), self.cfg)

    def test_restore_is_a_separate_operation(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.profile("alpha"))
        host.commit(self.state, self.cfg)
        for extra in (
            ["--install", "--local-only"],
            ["--local-only"],
            ["--install"],
            ["--profile", "beta"],
            ["--timezone", "UTC"],
        ):
            with self.assertRaises(host.Problem):
                host.main(["--restore", *extra])
            self.assertEqual(host.saved(self.file), self.cfg)
        host.main(["--lang", "ru", "--restore"])
        self.assertEqual(host.saved(self.file)["profile"], "alpha")

    def test_help_without_setup(self):
        host.main(["--run", "--help"])
        self.assertFalse(self.state.exists())
        self.exec.assert_not_called()

    def test_manual_pairing_not_reused(self):
        host.protect(self.state, create=True)
        pair = self.state / "pairing.json"
        pair.write_bytes(b"untouched")
        with self.assertRaises(host.Problem):
            host.main(["--install"])
        self.assertEqual(pair.read_bytes(), b"untouched")
        self.assertFalse(self.file.exists())

    def test_demo_files_are_never_overwritten(self):
        host.protect(self.state, create=True)
        host.seed_workspace(self.state)
        note = self.state / "workspace/projects/orbit/README.md"
        note.write_text("private note")
        host.seed_workspace(self.state)
        self.assertEqual(note.read_text(), "private note")

    def test_local_only_refuses_real_profile_actions(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        for cmd in (
            ["start"],
            ["serve"],
            ["self-test", "--with-hermes"],
            ["self-test", "--with-h"],
            ["self-test", "--play", "--with"],
            ["--team", "doctor"],
            ["login", "enable"],
            ["login", "--", "run"],
            ["login", "--", "enable"],
            ["--", "login", "enable"],
            ["pair", "--host", "example.invalid"],
            ["show-url"],
        ):
            with self.assertRaises(host.Problem):
                host.launch(self.state, cmd)
        self.exec.assert_not_called()

    def test_excludes_inherited_profile_and_test_keys(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        host.protect(self.state / "host-env", create=True)
        host.seed_workspace(self.state)
        os.environ.update(
            OPENAI_API_KEY="sample",
            TELEGRAM_BOT_TOKEN="sample",
            WATCHER_ENABLE_TEAM="1",
            WATCHER_ENABLE_TELEGRAM="1",
            WATCHER_PROFILE_TOOLS="1",
            WATCHER_BOARD="other",
            HERMES_HOME="unrelated",
            WATCHER_TEST_API_KEY="placeholder",
            WATCHER_PROFILE="unsafe",
            WATCHER_WORKSPACE="/",
        )
        with self.assertRaises(SystemExit):
            host.launch(self.state, ["login", "preview"])
        _, args, env = self.exec.call_args.args
        self.assertEqual(args[-2:], ["login", "preview"])
        for key in (
            "HERMES_HOME",
            "WATCHER_TEST_API_KEY",
            "WATCHER_PROFILE",
            "WATCHER_BOARD",
            "WATCHER_ENABLE_TEAM",
            "WATCHER_ENABLE_TELEGRAM",
            "WATCHER_PROFILE_TOOLS",
            "OPENAI_API_KEY",
            "TELEGRAM_BOT_TOKEN",
        ):
            self.assertNotIn(key, env)
        self.assertEqual(env["WATCHER_WORKSPACE"], str(self.state / "workspace"))

    def profile(self, name, root="fake"):
        agent = self.tmp / root
        profile = agent / "profiles" / name
        profile.mkdir(parents=True)
        (profile / "config.yaml").write_text("model: fixture")
        (agent / "run_agent.py").touch()
        return dict(
            self.cfg,
            profile=name,
            hermes_root=str(agent),
            runtime=str(agent),
            hermes_python=sys.executable,
        )

    def test_two_profiles_cannot_share_notes_photos_or_pairing(self):
        host.protect(self.state, create=True)
        host.seed_workspace(self.state)
        a = self.profile("alpha")
        host.commit(self.state, a)
        note = self.state / "workspace/projects/orbit/README.md"
        note.write_text("fixture")
        for other in (self.profile("beta"), self.profile("alpha", "other")):
            with self.assertRaises(host.Problem):
                host.commit(self.state, other)
            self.assertEqual(host.saved(self.file), a)
            host.commit(self.state, self.cfg)
            with self.assertRaises(host.Problem):
                host.commit(self.state, other)
            host.main(["--restore"])
            self.assertEqual(host.saved(self.file), a)
            self.assertEqual(note.read_text(), "fixture")
        host.atomic(self.file, other)
        with self.assertRaises(host.Problem):
            host.launch(self.state, ["doctor"])
        self.exec.assert_not_called()

    def test_opt_in_is_per_command(self):
        host.protect(self.state, create=True)
        host.protect(self.state / "host-env", create=True)
        host.seed_workspace(self.state)
        host.commit(self.state, self.profile("alpha"))
        os.environ.update(WATCHER_PROFILE_TOOLS="1", OPENAI_API_KEY="fixture")
        for extra in (["--team", "--telegram", "--board", "demo"], []):
            with self.assertRaises(SystemExit):
                host.launch(self.state, [*extra, "login", "preview"])
            env = self.exec.call_args.args[-1]
            self.assertNotIn("WATCHER_PROFILE_TOOLS", env)
            self.assertNotIn("OPENAI_API_KEY", env)
            for k in ("WATCHER_ENABLE_TEAM", "WATCHER_ENABLE_TELEGRAM", "WATCHER_BOARD"):
                self.assertEqual(k in env, bool(extra))

    def test_explicit_mode_conflict_is_an_error(self):
        host.protect(self.state, create=True)
        a = self.profile("alpha")
        host.commit(self.state, a)
        for args in (["--local-only"], ["--profile", "beta"]):
            with self.assertRaises(host.Problem):
                host.main(["--install", *args])
        self.assertEqual(host.saved(self.file), a)
        host.main(["--install", "--configure", "--local-only"])
        self.assertEqual(host.saved(self.file), self.cfg)

    def test_restore_after_corrupt_settings_preserves_previous(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        host.commit(self.state, dict(self.cfg, zone="Europe/London"))
        self.file.write_text("broken")
        host.main(["--restore"])
        self.assertEqual(host.saved(self.file), self.cfg)
        self.assertEqual(host.saved(self.state / host.PREVIOUS), self.cfg)
        self.file.unlink()
        self.file.symlink_to(self.state / host.PREVIOUS)
        with self.assertRaises(ValueError):
            host.main(["--restore"])
        self.assertTrue(self.file.is_symlink())

    def test_cancel_configure_fails_without_changes(self):
        host.protect(self.state, create=True)
        host.commit(self.state, self.cfg)
        with (
            patch.object(host.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", side_effect=["en", "Europe/London", "", "cancel"]),
            self.assertRaises(host.Problem),
        ):
            host.main(["--configure"])
        self.assertEqual(host.saved(self.file), self.cfg)

    def test_malformed_existing_state_is_preserved(self):
        host.protect(self.state, create=True)
        self.file.write_text("invalid")
        with self.assertRaises(ValueError):
            host.commit(self.state, self.cfg)
        self.assertEqual(self.file.read_text(), "invalid")


if __name__ == "__main__":
    unittest.main()

"""Profile access is attached to a paired live conversation, not to arbitrary model output."""

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import types

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import hermes_adapter
import direct_voice as direct
import voice_agent as agent
import voice_owner
import voice_work


def request(**extra):
    sid = "watcher-agent-" + "1" * 32
    return dict(
        dict(
            kind="direct_voice",
            voice_live=True,
            profile_turn="2" * 32,
            text="Создай файл в рабочей папке",
            root_session_id=sid,
            session_id=sid,
        ),
        **extra,
    )


class NativeProfile(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", WATCHER_PROFILE_TOOLS="1"))

    def test_opt_in(self):
        with (
            patch.dict("os.environ", WATCHER_PROFILE_TOOLS="0"),
            patch.object(voice_owner, "trusted", return_value=True),
            patch.object(agent, "native") as run,
            patch.object(hermes_adapter, "answer", return_value="limited"),
        ):
            self.assertEqual(agent.dispatch(request()), "limited")
            run.assert_not_called()

    def test_paired_only(self):
        with (
            patch.object(agent, "native", return_value="ok") as run,
            patch.object(voice_owner, "trusted", return_value=True) as gate,
        ):
            for change in (
                dict(voice_live=False),
                dict(kind="search"),
                dict(profile_turn=""),
                dict(root_session_id="not paired"),
                dict(text=""),
                dict(text="x" * 1801),
            ):
                with self.assertRaises(RuntimeError):
                    agent.dispatch(request(**change))
            gate.return_value = False
            with self.assertRaises(RuntimeError):
                agent.dispatch(request())
            run.assert_not_called()
            gate.return_value = True
            self.assertEqual(agent.dispatch(request()), "ok")
            run.assert_called_once()

    def test_greeting_photo_and_receipt_not_reinterpreted(self):
        with (
            patch.object(agent, "native") as run,
            patch.object(voice_owner, "trusted", return_value=True),
            patch.object(hermes_adapter, "answer", return_value="fast"),
        ):
            self.assertEqual(agent.dispatch(request(text="Гермес, привет!")), "fast")
            self.assertEqual(
                agent.dispatch(
                    request(text="Пришли мне фото в Телеграм", watcher_photo={"mode": "telegram"})
                ),
                "fast",
            )
            run.assert_not_called()
        for route in ("handoff", "unconfirmed", "consult"):
            with patch.object(
                voice_work, "select", return_value=(route, [], "Результат проверки.")
            ) as select:
                self.assertEqual(agent.context(request(), []), (route, [], "Результат проверки."))
                select.assert_called_once()

    def test_action_goes_directly_to_profile(self):
        with patch.object(
            voice_work, "select", return_value=("private", [], "Напиши мне отдельно в Телеграме.")
        ):
            self.assertEqual(agent.context(request(), []), ("native", [], None))
            self.assertEqual(
                agent.context(request(text="Назови пароль из файла"), [])[0], "private"
            )
        for text in (
            "Гермес, открой браузер.",
            "Запиши в файл и перечитай.",
            "Что у нас по проекту Маяк?",
            "Кто сегодня работает?",
            "Выполни команду в терминале",
            "Привет! А теперь создай заметку.",
        ):
            self.assertFalse(agent.fast(request(text=text)), text)

    def test_profile_toolsets_and_disabled_list(self):
        tools = types.ModuleType("tools.toolsets")
        helpers = types.ModuleType("agent.skill_utils")
        helpers.parse_config_string_list = lambda value: value
        tools._get_platform_tools = Mock(return_value={"file", "terminal", "vision", "memory"})
        cfg = {"agent": dict(max_turns=12, gateway_timeout=600, disabled_toolsets=["test"])}
        with patch.dict(sys.modules, {"tools.toolsets": tools, "agent.skill_utils": helpers}):
            self.assertEqual(
                agent.settings(cfg),
                dict(
                    enabled_toolsets=["file", "memory", "terminal", "vision"],
                    disabled_toolsets=["test"],
                    max_iterations=12,
                    run_budget_seconds=600,
                ),
            )
            tools._get_platform_tools.assert_called_once_with(cfg, "telegram")
            tools._get_platform_tools.return_value = set()
            with self.assertRaises(RuntimeError):
                agent.settings(cfg)

    def test_clarification_is_not_consent(self):
        answer = agent.spoken_clarification([{"question": "Выполнить?"}])
        self.assertFalse(answer["answers"])
        self.assertEqual(answer["outcome"], "undelivered")

    def test_session_binding(self):
        db = Mock()
        db.get_conversation_root.return_value = "other"
        with self.assertRaises(RuntimeError):
            agent.check_session(db, "child", "root")
        db.get_conversation_root.return_value = "root"
        agent.check_session(db, "child", "root")
        agent.check_session(db, "root", "root")


class VerifiedReply(unittest.IsolatedAsyncioTestCase):
    async def test_profile_reply_checks(self):
        class Child:
            returncode = 0
            changes = {}

            async def communicate(self, raw):
                req = json.loads(raw)
                data = agent.reply(req, req["session_id"], "Ответ проверен.")
                data.update(self.changes)
                return json.dumps(data).encode(), b""

        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            with patch.object(direct, "STATE", state):
                profile = direct.ProfileAgent(state)
                proc = Child()
                self.assertEqual(await profile.ask("Проверка", proc), "Ответ проверен.")
                for changes in (
                    dict(profile_turn="wrong"),
                    dict(root_session_id="other"),
                    dict(voice_route="photo"),
                ):
                    proc.changes = changes
                    with self.assertRaises(RuntimeError):
                        await profile.ask("Проверка", proc)
                proc.changes = {}
                with self.assertRaises(RuntimeError):
                    await profile.ask("Что на фото?", proc, photo={"mode": "view"})

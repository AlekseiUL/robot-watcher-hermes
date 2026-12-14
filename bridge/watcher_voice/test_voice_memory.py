"""Synthetic workspace fixtures. No access to a live Hermes profile or board."""

import contextlib
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from voice_knowledge import Knowledge, tool_policy
import voice_owner as owner
from voice_owner_projects import owner_project_lookup
import voice_projects as projects
import voice_queue as queue
import voice_team as team
import voice_work as work


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        enter = self.enterContext
        self.tmp = Path(enter(TemporaryDirectory())).resolve()
        self.base = self.tmp / "workspace"
        self.base.mkdir()
        enter(patch.object(projects, "WORKSPACE", self.base))
        enter(patch.object(owner, "WORKSPACE", self.base))
        enter(patch.object(work, "ROSTER", self.base / "team.json"))
        enter(patch.dict("os.environ", WATCHER_ENABLE_TEAM="0", WATCHER_ENABLE_TELEGRAM="0"))
        self.note("memory/studio.md", "У стенда есть экран.")
        self.note("owner/profile.md", "Для стенда я выбрал синюю подложку.")
        self.note("owner/mission.md", "# Миссия\nОбъяснять принципы дизайна.")
        self.note("projects/orbit/README.md", "# Орбита\nЭкспонаты готовы.")
        self.note("projects/orbit/decisions.md", "# Решения\nИспользовать фанеру.")
        self.note("owner/projects/draft/README.md", "# Эскиз\nПриватный эскиз.")

    def note(self, name, body):
        path = self.base / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(body, encoding="utf-8")
        return path

    def select(self, query, history=(), **kwargs):
        return work.select({"text": query}, history, owner.index, Mock(), **kwargs)

    def test_shared_and_owner_are_distinct(self):
        shared = owner.index("стенд", shared_only=True)
        self.assertEqual(shared, owner.index("стенд"))
        self.assertIn("экран", shared[0]["text"])
        self.assertNotIn("синюю", str(shared))
        self.assertIn("синюю", owner.index("стенд", owner_only=True)[0]["text"])
        self.assertNotIn("синюю", str(self.select("Что ты знаешь обо мне?")))
        self.assertIn("синюю", str(self.select("Что ты знаешь обо мне?", owner=True)))
        self.assertEqual(
            self.select("Какая моя миссия?", owner=True),
            ("owner", [], "Объяснять принципы дизайна."),
        )
        self.assertEqual(owner.recall("стенд"), [])

    def test_approved_originals_only(self):
        outside = self.tmp / "outside.md"
        outside.write_text("Экран снаружи")
        (self.base / "memory/link.md").symlink_to(outside)
        self.note("memory/.hidden.md", "Экран скрыт")
        self.note("memory/long.md", "Экран" * 65536)
        self.note("memory/filtered.md", "Пароль для экрана")
        self.note("memory/bad.md", "").write_bytes(b"\xff")
        (self.base / "projects/link").symlink_to(self.base / "owner/projects/draft")
        self.assertEqual([doc["source"] for doc in owner.index("экран")], ["studio.md"])
        self.assertEqual(projects.read_note(outside), "")
        self.assertEqual(projects.read_note(self.base / "memory/../owner/profile.md"), "")
        self.assertEqual(projects.project_lookup("link")["status"], "unavailable")
        self.assertEqual(projects.project_lookup("../outside.md")["status"], "unavailable")
        self.assertEqual(self.select("какой у меня пароль?", owner=True)[0], "private")

    def test_project_catalog_and_follow_up_use_fresh_originals(self):
        self.assertEqual(projects.project_id("О проекте Орбита"), "orbit")
        self.assertEqual(projects.project_id("orbit"), "orbit")
        self.assertIsNone(projects.project_id("orbit-next"))
        self.assertEqual(projects.project_catalog()["projects"][0]["title"], "Орбита")
        self.assertEqual(len(projects.project_catalog()["projects"]), 1)
        self.assertEqual(len(owner_project_lookup("мои проекты")["projects"]), 2)
        self.assertEqual(projects.project_lookup("Эскиз")["status"], "unavailable")
        self.assertEqual(owner_project_lookup("Эскиз")["status"], "verified")
        self.assertIn("фанеру", str(self.select("Какие решения по проекту Орбита?")))
        self.note("projects/orbit/README.md", "# Орбита\nПрототип обновлён.")
        history = [dict(role="user", content="проект Орбита")]
        route, sources, _ = self.select("Что мы решили?", history)
        self.assertEqual(route, "project")
        self.assertIn("обновлён", sources[0]["text"])
        self.assertFalse(tool_policy(route, sources, "Что мы решили?"))
        self.assertTrue(tool_policy(route, sources, "Сравни решения"))
        self.note("projects/test/README.md", "# Орбита\nТёзка.")
        self.assertEqual(projects.project_lookup("Орбита")["status"], "clarify")

    def test_russian_cases_and_boundaries(self):
        for text in ("Расскажи об Орбите", "Для Орбиты", "Про Орбиту", "С Орбитой"):
            self.assertEqual(projects.project_id(text), "orbit")
            self.assertEqual(self.select(text)[0], "project")
        for text in ("Об Орбитальном", "Орбитами", "Об орбите-2", "Предорбите", "из Эскиза"):
            self.assertIsNone(projects.project_id(text))
        self.assertEqual(owner_project_lookup("из Эскиза")["status"], "verified")

    def test_ambiguous_projects_never_dispatch(self):
        self.note("projects/twin/README.md", "# Орбите")
        self.assertEqual(projects.project_lookup("Об Орбите")["status"], "clarify")
        with patch.object(work, "handoff") as handoff:
            result = self.select("Поручи исследователю подготовить план об Орбите")
            self.assertEqual(result[0], "clarify")
            handoff.assert_not_called()

    def test_explicit_aliases_are_bounded_local_phrases(self):
        alias = self.note("projects/orbit/aliases.json", '["Путь звезды", ".*", "../draft"]')
        self.assertEqual(projects.project_id("Расскажи про Путь звезды"), "orbit")
        self.assertIsNone(projects.project_id("Любая строка"))
        alias.write_text("broken")
        self.assertIsNone(projects.project_id("Путь звезды"))
        alias.unlink()
        alias.symlink_to(self.note("elsewhere.json", '["Путь звезды"]'))
        self.assertIsNone(projects.project_id("Путь звезды"))

    def test_bounded_read_tools(self):
        public = Knowledge(owner.index)
        args = {"query": "стенд"}
        self.assertEqual(public.read("watcher_owner", args)["status"], "invalid")
        self.assertEqual(public.read("watcher_project", dict(args, path="."))["status"], "invalid")
        self.assertEqual(public.read("watcher_memory", {"query": "пароль"})["status"], "invalid")
        for _ in range(4):
            self.assertIn("экран", str(public.read("watcher_memory", args)))
        self.assertEqual(public.read("watcher_memory", args)["status"], "limit")
        private = Knowledge(owner.index, owner=True)
        self.assertIn("синюю", str(private.read("watcher_owner", args)))
        self.assertIn("Приватный", str(private.read("watcher_owner_project", {"query": "draft"})))
        private.enabled = False
        self.assertEqual(private.read("watcher_memory", args)["status"], "invalid")

    def test_profile_and_session_must_both_match(self):
        root = "watcher-agent-" + "b" * 32
        req = dict(kind="direct_voice", voice_live=True, root_session_id=root, session_id=root)
        (self.tmp / "dialog.json").write_text(json.dumps(req))
        constants = SimpleNamespace(
            get_hermes_home=lambda: self.base, profile_name_for_home=lambda _: owner.PROFILE
        )
        with (
            patch.dict(sys.modules, {"hermes_constants": constants}),
            patch.object(queue, "STATE", self.tmp),
            patch.object(owner, "PROFILE_HOME", self.base),
        ):
            self.assertTrue(owner.trusted(req))
            self.assertFalse(owner.trusted(dict(req, session_id="other")))
            self.assertFalse(owner.trusted(dict(req, voice_live=False)))
            self.assertFalse(owner.trusted(dict(req, kind="test")))
            constants.get_hermes_home = lambda: self.tmp
            self.assertFalse(owner.trusted(req))
            constants.get_hermes_home = lambda: self.base
            constants.profile_name_for_home = lambda _: "other"
            self.assertFalse(owner.trusted(req))

    def test_history_only_from_verified_direct_chat(self):
        def hit(sid):
            return SimpleNamespace(session_id=sid, snippet=sid, role="user", timestamp=100)

        sessions = {
            "example": SimpleNamespace(source="telegram", chat_type="dm", chat_id="1", user_id="1"),
            "stranger": SimpleNamespace(
                source="telegram", chat_type="dm", chat_id="1", user_id="2"
            ),
            "other": SimpleNamespace(source="telegram", chat_type="dm", chat_id="2", user_id="2"),
            "group": SimpleNamespace(
                source="telegram", chat_type="group", chat_id="1", user_id="1"
            ),
            "elsewhere": SimpleNamespace(source="test", chat_type="dm", chat_id="1", user_id="1"),
        }
        search = Mock(return_value=list(map(hit, sessions)))
        reader = SimpleNamespace(search=SimpleNamespace(search_messages=search), sessions=sessions)
        fake = SimpleNamespace(open_persistence_reader=lambda _: contextlib.nullcontext(reader))
        with (
            patch.dict(sys.modules, {"persistence_assembly": fake}),
            patch.dict("os.environ", WATCHER_ENABLE_TELEGRAM="1"),
            patch.object(queue, "configuration", return_value={}),
            patch.object(queue, "dm", return_value="1"),
        ):
            docs = owner.recall("про стенд")
            self.assertEqual([doc["text"] for doc in docs], ["example"])
            self.assertEqual(search.call_args.kwargs["role_filter"], ["user", "assistant"])
            self.assertEqual(search.call_args.kwargs["source_filter"], ["telegram"])


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.example = dict(
            label="Исследователь",
            role="Исследования",
            aliases=["исследователя", "исследователю"],
            dispatch=True,
        )
        self.members = team.load_team(
            json.dumps(
                {
                    "researcher": self.example,
                    "observer": dict(label="Наблюдатель", role="Отчёты"),
                }
            )
        )

    def test_unambiguous_identity_and_explicit_opt_in(self):
        for raw in [
            "{}{}",
            "[]",
            '{"bad id": {}}',
            '{"a": {}, "a": {}}',
            json.dumps({"a": self.example, "b": self.example}),
            json.dumps({"a": dict(self.example, dispatch="true")}),
        ]:
            with self.assertRaises(ValueError):
                team.load_team(raw)
        conf = {"dispatch_profiles": ["observer", "researcher"]}
        with patch.dict("os.environ", WATCHER_ENABLE_TEAM="0", WATCHER_ENABLE_TELEGRAM="0"):
            self.assertFalse(queue.recipients(self.members, conf))
            self.assertEqual(queue.configuration(), {})
            with self.assertRaises(ValueError):
                queue.dm(conf)
            with self.assertRaises(ValueError):
                queue.board()
        with patch.dict("os.environ", WATCHER_ENABLE_TEAM="1"):
            self.assertEqual(queue.recipients(self.members, conf), {"researcher"})
            self.assertFalse(queue.recipients(self.members, {"dispatch_profiles": ["observer"]}))
            self.assertFalse(queue.recipients(self.members, {"dispatch_profiles": "researcher"}))

    def test_members_and_literal_assignment(self):
        self.assertEqual(
            team.find_members("ИССЛЕДОВАТЕЛЯ и наблюдатель", self.members),
            ["researcher", "observer"],
        )
        self.assertFalse(team.find_members("исследователям", self.members))
        self.assertEqual(
            work.assignment("исследователю подготовить план выставки", self.members),
            (["researcher"], "подготовить план выставки"),
        )
        self.assertEqual(
            work.assignment("researcher подготовить план выставки", self.members),
            (["researcher"], "подготовить план выставки"),
        )
        self.assertIsNone(work.assignment("исследователю удалить план выставки", self.members))
        self.assertIsNone(work.assignment("ему подготовить план выставки", self.members))

    def test_board_titles_filtered_and_limited(self):
        rows = [
            dict(id=f"t_{i:06x}", assignee="researcher", title="План", status="running")
            for i in range(12)
        ]
        rows[0]["metadata"] = {"private": True}
        rows[1]["title"] = "Запрос пароля"
        rows[2]["assignee"] = "observer"
        rows[3]["status"] = "done"
        self.assertFalse(team.board_view(rows, [], "")["tasks"])
        data = team.board_view(rows, [], "", allowed=["researcher"])
        self.assertEqual(data["counts"], {"running": 8})
        self.assertEqual({row["title"] for row in data["tasks"]}, {"План"})
        self.assertEqual(
            team.board_view(rows, [], "готово", allowed=["researcher"])["counts"], {"done": 1}
        )

    def test_gateway_must_match_one_owner(self):
        status = SimpleNamespace(runtime_status_is_stale=Mock(return_value=False))
        with (
            patch.dict(sys.modules, {"gateway.status": status}),
            TemporaryDirectory() as tmp,
            patch.object(queue, "HERMES_ROOT", Path(tmp)),
            patch.dict(
                "os.environ",
                WATCHER_ENABLE_TELEGRAM="1",
                TELEGRAM_HOME_CHANNEL="12",
                TELEGRAM_ALLOWED_USERS="12",
                TELEGRAM_HOME_CHANNEL_THREAD_ID="",
            ),
        ):
            conf = {"dispatch_in_gateway": True, "notify_in_gateway": True}
            gateway = dict(
                gateway_state="running",
                served_profiles=[queue.PROFILE],
                platforms={queue.PROFILE + ":telegram": dict(state="connected")},
            )
            (Path(tmp) / "gateway_state.json").write_text(json.dumps(gateway))
            self.assertEqual(queue.dm(conf), "12")
            with patch.dict("os.environ", TELEGRAM_ALLOWED_USERS="12,13"):
                with self.assertRaises(ValueError):
                    queue.dm(conf)
            with patch.dict("os.environ", TELEGRAM_HOME_CHANNEL_THREAD_ID="1"):
                with self.assertRaises(ValueError):
                    queue.dm(conf)
            with self.assertRaises(ValueError):
                queue.dm(dict(conf, notify_in_gateway=False))
            status.runtime_status_is_stale.return_value = True
            with self.assertRaises(ValueError):
                queue.dm(conf)


if __name__ == "__main__":
    unittest.main()

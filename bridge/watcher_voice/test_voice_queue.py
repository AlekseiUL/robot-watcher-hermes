"""Offline tests against Hermes' real schema; no gateway, disk board, or notifier."""

import os
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


from watcher_config import PROFILE, RUNTIME as _RUNTIME

_HOME = "1" * 6
_ASSIGNEE = "researcher"
_GOAL = "Подготовь план выставки."


@unittest.skipUnless(
    all(
        (_RUNTIME / "hermes_cli" / (name + ".py")).is_file()
        for name in ("kanban_db", "kanban_db_connect", "kanban_db_notify")
    ),
    "Set WATCHER_RUNTIME to Hermes with scoped Kanban notifications",
)
class QueueTests(unittest.TestCase):
    def setUp(self):
        # Keep the real installation on sys.path, but redirect all state to a
        # disposable home before importing either Hermes or the voice adapter.
        root = self.enterContext(TemporaryDirectory())
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=root,
                HERMES_HOME=root,
                WATCHER_ENABLE_TEAM="1",
                WATCHER_ENABLE_TELEGRAM="1",
                HERMES_KANBAN_HOME=root,
                HERMES_KANBAN_DB=":memory:",
            )
        )
        self.enterContext(patch.object(sys, "path", [str(_RUNTIME), *sys.path]))
        self.enterContext(patch.dict(sys.modules, {"hermes_bootstrap": None}))
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.enterContext(
            patch.object(
                sqlite3, "connect", side_effect=AssertionError("Unexpected second database")
            )
        )
        self.enterContext(
            patch("subprocess.Popen", side_effect=AssertionError("Unexpected subprocess"))
        )
        self.enterContext(
            patch("socket.socket.connect", side_effect=AssertionError("Unexpected network"))
        )
        from hermes_cli import kanban_db, kanban_db_notify

        self.db.executescript(kanban_db.SCHEMA_SQL)
        from hermes_cli.kanban_db_connect import _migrate_add_optional_columns

        _migrate_add_optional_columns(self.db)
        self.kb = kanban_db
        self.notify = kanban_db_notify
        from voice_queue import enqueue

        self.enqueue = enqueue

    def submit(self):
        return self.enqueue(self.db, _ASSIGNEE, _GOAL, _HOME)

    def test_duplicate_keeps_one_task_and_one_private_subscription(self):
        first = self.submit()
        second = self.submit()
        self.assertIs(first["duplicate"], False)
        self.assertIs(second["duplicate"], True)
        self.assertTrue(first["task_id"])
        self.assertIs(first["subscribed"], True)
        self.assertIs(second["subscribed"], True)
        self.assertEqual(first["task_id"], second["task_id"])
        self.assertIn(first["status"], ("ready", "running"))
        rows = self.db.execute("SELECT id,assignee,created_by,status FROM tasks").fetchall()
        self.assertEqual(
            [tuple(r) for r in rows], [(first["task_id"], _ASSIGNEE, PROFILE, first["status"])]
        )
        subs = self.notify.list_notify_subs(self.db, first["task_id"])
        self.assertEqual(len(subs), 1)
        sub = subs[0]
        self.assertEqual(
            (
                sub["platform"],
                sub["chat_type"],
                sub["chat_id"],
                sub["user_id"],
                sub["notifier_profile"],
                sub["thread_id"] or "",
            ),
            ("telegram", "dm", _HOME, _HOME, PROFILE, ""),
        )
        self.assertEqual(sub["delivery_mode"], "notify+wake")

    def check_refused(self, fault):
        # Alter the stored subscription, not the return value. Even if a native
        # API says "success", the readback must gate dispatch.
        self.db.executescript(
            "CREATE TRIGGER break_route AFTER INSERT ON kanban_notify_subs BEGIN "
            + fault
            + "; END;"
        )
        receipt = self.submit()
        self.assertEqual(receipt["status"], "blocked")
        self.assertIs(receipt["subscribed"], False)
        self.db.execute("DROP TRIGGER break_route")
        duplicate = self.submit()
        self.assertIs(duplicate["duplicate"], True)
        self.assertEqual(duplicate["task_id"], receipt["task_id"])
        self.assertEqual(duplicate["status"], "blocked")
        states = self.db.execute("SELECT status FROM tasks").fetchall()
        self.assertEqual([r["status"] for r in states], ["blocked"])
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM task_events WHERE kind='promoted_manual'"
            ).fetchone()[0],
            0,
        )
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_runs").fetchone()[0], 0)

    def test_lost_create_reply_does_not_repeat_or_release_card(self):
        def create_then_timeout(args):
            self.kb.create_task(self.db, created_by=PROFILE, **args)
            raise TimeoutError("Lost response after commit")

        receipt = self.enqueue(self.db, _ASSIGNEE, _GOAL, _HOME, create=create_then_timeout)
        self.assertEqual(receipt["status"], "blocked")
        self.assertIs(receipt["subscribed"], False)
        self.assertEqual(self.submit()["task_id"], receipt["task_id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM tasks").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM task_runs").fetchone()[0], 0)

    def test_missing_subscription_cannot_start(self):
        self.check_refused("DELETE FROM kanban_notify_subs WHERE task_id=NEW.task_id")

    def test_wrong_notifier_cannot_start(self):
        self.check_refused(
            "UPDATE kanban_notify_subs SET notifier_profile='other-profile' WHERE task_id=NEW.task_id"
        )


if __name__ == "__main__":
    unittest.main()

"""Offline-only tests of Watcher actions. Synthetic pixels, mocked board and bot."""

import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import voice_photo_actions as photo

SAVE = "Гермес, сфотографируй и сохрани в папку проекта"
TELEGRAM = "Пришли мне эту фотографию в Telegram"
REVIEWER = "Покажи рецензенту и спроси его мнение"
JPEG = b"fake photo with metadata"
SANITIZED = b"fake cleaned frame"
HOME = "1234567"


def receipt():
    return dict(
        ok=True,
        result=dict(
            chat=dict(id=int(HOME), type="private"),
            message_id=1,
            photo=[dict(file_id="fake")],
            **{"from": dict(is_bot=True, id=123456)},
        ),
    )


class MetadataTests(unittest.TestCase):
    def test_external_copy_omits_source_metadata(self):
        from PIL import Image

        image = Image.new("RGB", (18, 12), "green")
        metadata = Image.Exif()
        metadata[270] = "EXAMPLE_METADATA"
        original = io.BytesIO()
        image.save(original, format="JPEG", exif=metadata)
        source = original.getvalue()
        self.assertIn(b"EXAMPLE_METADATA", source)

        exported = photo._clean_copy(source)
        self.assertNotIn(b"EXAMPLE_METADATA", exported)
        with Image.open(io.BytesIO(exported), formats=["JPEG"]) as result:
            result.load()
            self.assertEqual(result.size, image.size)
            self.assertFalse(result.getexif())


class PhotoTests(unittest.TestCase):
    def setUp(self):
        enter = self.enterContext
        tmp = Path(enter(tempfile.TemporaryDirectory())).resolve()
        self.robot, self.team = tmp / "Robot", tmp / "Team"
        self.robot.mkdir()
        self.inbox = self.team / "agents/reviewer/requests"
        self.inbox.mkdir(mode=0o700, parents=True)
        roster = self.team / "team.json"
        roster.write_text(
            json.dumps(
                {
                    "reviewer": dict(
                        label="Рецензент", role="Проверка", aliases=["рецензенту"], dispatch=True
                    )
                }
            )
        )
        self.request = dict(
            session_id="demo",
            root_session_id="watcher-agent-" + "d" * 32,
            voice_live=True,
            kind="direct_voice",
        )
        (tmp / "dialog.json").write_text(json.dumps(self.request))
        enter(patch("socket.socket.connect", side_effect=AssertionError("offline only")))
        enter(
            patch.dict(
                os.environ,
                HERMES_HOME=str(photo.PROFILE_HOME),
                WATCHER_ENABLE_TEAM="1",
                WATCHER_ENABLE_TELEGRAM="1",
                TELEGRAM_BOT_TOKEN="123456:" + "x" * 30,
            )
        )
        enter(patch.multiple(photo, _ROBOT=self.robot, _TEAM=self.team, ROSTER=roster))
        enter(patch.multiple(photo.queue, STATE=tmp, BOARD="example"))
        self.image = enter(patch.object(photo, "verified", return_value=JPEG))
        self.sanitize = enter(patch.object(photo, "_clean_copy", return_value=SANITIZED))
        self.send = enter(patch.object(photo, "_send", return_value=receipt()))
        self.conf = dict(dispatch_profiles=["reviewer"])
        enter(patch.object(photo.queue, "configuration", return_value=self.conf))
        self.conn = MagicMock()
        self.conn.execute.return_value.fetchone.return_value = None
        enter(patch.object(photo.queue, "board", return_value=contextlib.nullcontext(self.conn)))
        self.home = enter(patch.object(photo.queue, "confirmed_home", return_value=HOME))
        mock = ModuleType("hermes_cli")
        mock.kanban_db, mock.kanban_db_notify = self.db, self.notify = MagicMock(), MagicMock()
        enter(patch.dict(sys.modules, hermes_cli=mock))
        self.tid = "t_abcdef0"
        self.row = SimpleNamespace(status="blocked", assignee="reviewer")
        self.db.get_task.return_value = self.row
        self.notify.list_notify_subs.return_value = []

        def create(args):
            self.row.idempotency_key = args["idempotency_key"]
            return self.tid

        self.create = enter(patch.object(photo.queue, "_create", side_effect=create))
        self.notify.add_notify_sub.side_effect = lambda *a, **kw: setattr(
            self.notify.list_notify_subs, "return_value", [kw]
        )
        self.db.promote_task.side_effect = lambda *a, **kw: setattr(self.row, "status", "ready")

    def run_action(self, action, question, **override):
        req = dict(self.request, text=question)
        req.update(override)
        return photo.process(action, JPEG, question, req)

    def assert_no_effect(self):
        self.create.assert_not_called()
        self.send.assert_not_called()
        self.assertFalse(list(self.robot.rglob("*.jpg")))
        self.assertFalse(list(self.inbox.rglob("*.jpg")))

    def test_save(self):
        self.assertIn("Сохранил", self.run_action("save", SAVE))
        self.assertIn("уже есть", self.run_action("save", "Сохрани фото в папку проекта Watcher"))
        (path,) = self.robot.rglob("*.jpg")
        self.assertEqual(path.read_bytes(), JPEG)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(path.parent.stat().st_mode & 0o777, 0o700)
        self.send.assert_not_called()
        self.create.assert_not_called()

    def test_other_destinations(self):
        for q in [
            "Сохрани фото в папку проекта Example",
            "Сохрани фото в папку проекта Watcher два",
            "Сохрани фото в проект Пример",
            "Сохрани фото в папку проекта ../demo",
            "Сфотографируй для проекта Пример и сохрани фото",
        ]:
            self.run_action("save", q)
        self.assert_no_effect()

    def test_symlink(self):
        (self.robot / "photos").symlink_to(self.inbox)
        self.run_action("save", SAVE)
        self.assert_no_effect()

    def test_explicit_only(self):
        for q in [
            "Пришли мне эту фотографию в Telegram и рецензенту",
            "Не отправь фото в Телеграм",
            "Отправь фото в Telegram коллеге",
            "Покажи рецензенту",
            "Прочти текст на снимке",
        ]:
            self.run_action("telegram", q)
        self.run_action("reviewer", REVIEWER, text="Промпт")
        self.run_action("save", TELEGRAM)
        self.assert_no_effect()

    def test_live_only(self):
        for act, q in [("save", SAVE), ("telegram", TELEGRAM), ("reviewer", REVIEWER)]:
            for override in [
                dict(voice_live=False),
                dict(session_id="changed"),
                dict(root_session_id="other"),
                dict(kind="test"),
            ]:
                self.run_action(act, q, **override)
            with patch.dict(os.environ, HERMES_HOME="fake"):
                self.run_action(act, q)
            with patch.object(photo.queue, "live", side_effect=[True, False]):
                self.run_action(act, q)
        self.assert_no_effect()

    def test_malformed_image(self):
        self.image.side_effect = ValueError("bad")
        self.run_action("save", SAVE)
        self.run_action("telegram", TELEGRAM)
        self.run_action("reviewer", REVIEWER)
        self.assert_no_effect()

    def test_no_route(self):
        for home in ["-10098765", "0", "@public", ""]:
            self.home.return_value = home
            self.run_action("telegram", TELEGRAM)
            self.run_action("reviewer", REVIEWER)
        self.home.side_effect = ValueError
        self.run_action("telegram", TELEGRAM)
        self.run_action("reviewer", REVIEWER)
        self.assert_no_effect()

    def test_external_actions_are_opt_in(self):
        with patch.dict(os.environ, WATCHER_ENABLE_TELEGRAM="0"):
            self.run_action("telegram", TELEGRAM)
            self.run_action("reviewer", REVIEWER)
        with patch.dict(os.environ, WATCHER_ENABLE_TEAM="0"):
            self.run_action("reviewer", REVIEWER)
        self.home.assert_not_called()
        self.assert_no_effect()

    def test_telegram_replay(self):
        self.assertIn("подтвердил", self.run_action("telegram", TELEGRAM))
        self.assertIn(
            "уже отправлен", self.run_action("telegram", "Сделай фото и отправь мне в Телеграм")
        )
        self.send.assert_called_once_with(os.environ["TELEGRAM_BOT_TOKEN"], HOME, SANITIZED)
        self.create.assert_not_called()

    def test_telegram_invalid_receipt(self):
        for change in [
            {"chat": dict(type="group", id=int(HOME))},
            {"chat": dict(type="private", id=9)},
            {"photo": []},
            {"from": dict(is_bot=True, id=9)},
            {"message_id": 0},
        ]:
            obj = receipt()
            obj["result"].update(change)
            with self.assertRaises(ValueError):
                photo._receipt(obj, HOME, "123456")

    def test_telegram_lost_receipt(self):
        self.send.side_effect = TimeoutError
        for _ in range(2):
            self.assertIn("Подтверждения отправки нет", self.run_action("telegram", TELEGRAM))
        self.send.assert_called_once()

    def test_reviewer(self):
        self.assertIn("Поручение", self.run_action("reviewer", REVIEWER))
        (args,) = self.create.call_args.args
        self.assertEqual((args["assignee"], args["initial_status"]), ("reviewer", "blocked"))
        for excluded in [str(self.inbox), REVIEWER, JPEG.decode(), SANITIZED.decode()]:
            self.assertNotIn(excluded, str(args))
        path = self.inbox / "Watcher" / (self.tid + ".jpg")
        self.assertEqual(path.read_bytes(), SANITIZED)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.notify.add_notify_sub.assert_called_once_with(
            self.conn, task_id=self.tid, **photo.queue.route(HOME)
        )
        self.db.promote_task.assert_called_once()
        self.conn.execute.return_value.fetchone.return_value = (self.tid,)
        self.assertIn("уже есть", self.run_action("reviewer", REVIEWER))
        self.create.assert_called_once()
        self.send.assert_not_called()

    def test_reviewer_closed(self):
        self.conf["dispatch_profiles"] = []
        self.run_action("reviewer", REVIEWER)
        self.assert_no_effect()

    def test_reviewer_rejects_symlinked_roster(self):
        original = photo.ROSTER.rename(self.team / "original.json")
        photo.ROSTER.symlink_to(original)
        self.assertIn("недоступен", self.run_action("reviewer", REVIEWER))
        self.sanitize.assert_not_called()
        self.assert_no_effect()

    def test_reviewer_rejects_oversized_roster_before_read(self):
        with photo.ROSTER.open("a") as roster:
            roster.write(" " * 65536)
        # Keep the active dialog readable, but guard the roster's file read.
        read_text = Path.read_text

        def guarded_read(path, *args, **kwargs):
            self.assertNotEqual(path, photo.ROSTER)
            return read_text(path, *args, **kwargs)

        with patch.object(Path, "read_text", guarded_read):
            self.assertIn("недоступен", self.run_action("reviewer", REVIEWER))
        self.sanitize.assert_not_called()
        self.assert_no_effect()

    def test_reviewer_wrong_assignee(self):
        self.row.assignee = "other"
        self.assertIn("Не смог", self.run_action("reviewer", REVIEWER))
        self.assertFalse(list(self.inbox.rglob("*.jpg")))
        self.db.promote_task.assert_not_called()

    def test_reviewer_unsubscribed(self):
        self.notify.add_notify_sub.side_effect = None
        self.assertIn("не подтверждены", self.run_action("reviewer", REVIEWER))
        self.db.promote_task.assert_not_called()


if __name__ == "__main__":
    unittest.main()

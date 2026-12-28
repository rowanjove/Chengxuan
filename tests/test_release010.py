"""0.1.0 回归。所有命令只使用临时目录。"""

from contextlib import closing, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from swing import __main__ as command, routine, store


class Release010(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "旧版 #1"
        self.live = self.root / "local/live.sqlite"
        self.source = self.root / "good.sqlite"
        self.enterContext(patch.object(command, "ROOT", self.root))

    def cli(self, *args):
        with patch("sys.argv", ["swing", *args]), redirect_stdout(StringIO()):
            return command.main()

    def prepare_restore(self):
        for path, value in ((self.source, "new"), (self.live, "original")):
            with closing(store.connect(path)) as db, db:
                db.execute("insert into attempts(task) values(?)", (value,))
        return self.live.read_bytes()

    def test_retry_once_preserves_exactly_one_original(self):
        original = self.prepare_restore()
        replace = os.replace

        def retry(src, dst):
            if call.call_count == 1:
                raise PermissionError("busy")
            replace(src, dst)

        with patch("swing.store.os.replace", side_effect=retry) as call:
            store.restore(self.source, self.live)
        self.assertEqual(call.call_count, 2)
        (before,) = self.live.parent.glob("live.before-*")
        self.assertEqual(before.read_bytes(), original)
        with store.snapshot_reader(self.live) as db:
            self.assertEqual(
                db.execute("select task from attempts").fetchone()[0], "new"
            )

    def test_busy_leaves_live_and_existing_backups(self):
        original = self.prepare_restore()
        prior = self.live.with_suffix(".before-earlier")
        prior.write_bytes(b"earlier")
        with (
            patch("swing.store.os.replace", side_effect=PermissionError) as replace,
            patch("swing.store.time.sleep"),
            self.assertRaisesRegex(ValueError, "占用.*权限"),
        ):
            store.restore(self.source, self.live)
        self.assertEqual(replace.call_count, 5)
        self.assertEqual(self.live.read_bytes(), original)
        self.assertEqual(prior.read_bytes(), b"earlier")
        self.assertEqual(set(self.live.parent.iterdir()), {prior, self.live})

    @unittest.skipUnless(os.name == "nt", "Windows 文件共享语义")
    def test_windows_open_reader_blocks_replace(self):
        original = self.prepare_restore()
        with store.snapshot_reader(self.live) as reader:
            reader.execute("begin")
            reader.execute("select * from attempts").fetchall()
            with self.assertRaisesRegex(ValueError, "关闭澄选"):
                self.cli("restore", str(self.source))
        self.assertEqual(self.live.read_bytes(), original)
        self.assertEqual(self.cli("restore", str(self.source)), 0)
        self.assertEqual(len(list(self.live.parent.glob("live.before-*"))), 1)

    def test_concurrent_change_aborts_retry(self):
        original = self.prepare_restore()
        with (
            patch("swing.store.os.replace", side_effect=PermissionError) as replace,
            patch(
                "swing.store.time.sleep",
                side_effect=lambda _: self.live.write_bytes(b"changed"),
            ),
            self.assertRaisesRegex(ValueError, "变化"),
        ):
            store.restore(self.source, self.live)
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(self.live.read_bytes(), b"changed")
        (before,) = self.live.parent.glob("live.before-*")
        self.assertEqual(before.read_bytes(), original)

    def test_journal_appears_during_retry(self):
        original = self.prepare_restore()
        log = self.live.with_name("live.sqlite-journal")
        with (
            patch("swing.store.os.replace", side_effect=PermissionError) as replace,
            patch("swing.store.time.sleep", side_effect=lambda _: log.touch()),
            self.assertRaisesRegex(ValueError, "日志"),
        ):
            store.restore(self.source, self.live)
        self.assertEqual(replace.call_count, 1)
        self.assertEqual(self.live.read_bytes(), original)
        self.assertTrue(log.exists())

    def test_snapshot_never_creates_or_migrates(self):
        for cmd in ("replay", "report"):
            with self.assertRaisesRegex(ValueError, "未找到数据库"):
                self.cli(cmd, "--snapshot", "missing")
            self.assertFalse(self.live.parent.exists())
        with closing(store.connect(self.live)) as db:
            db.executescript("drop table daily_blocks; pragma user_version=1;")
        original = self.live.read_bytes()
        with store.snapshot_reader(self.live) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("delete from runs")
        with self.assertRaisesRegex(ValueError, "找不到该快照"):
            self.cli("report", "--snapshot", "missing")
        self.assertEqual(self.live.read_bytes(), original)

    def test_date_writes_are_locked_snapshots_still_render(self):
        with patch.object(command, "config", return_value=store.config(self.root)):
            self.assertEqual(self.cli("replay", "--date", "2026-06-26"), 0)
        with store.snapshot_reader(self.live) as db:
            (sid,) = db.execute("select id from runs").fetchall()[0]
        before = self.live.read_bytes()
        (page,) = (self.root / "output/live/replay").glob("*.html")
        html = page.read_bytes()
        demo = self.live.with_name("demo.sqlite")
        demo.write_bytes(before)
        with (
            routine.writer(self.root),
            patch.object(command, "config", side_effect=AssertionError),
        ):
            for cmd in ("report", "replay"):
                with self.assertRaisesRegex(ValueError, "稍后重试"):
                    self.cli(cmd, "--date", "2026-06-26")
                page.unlink()
                self.assertEqual(self.cli(cmd, "--snapshot", sid), 0)
                self.assertEqual(page.read_bytes(), html)
                self.assertEqual(self.cli(cmd, "--demo", "--snapshot", sid), 0)
        self.assertEqual(self.live.read_bytes(), before)
        self.assertEqual(demo.read_bytes(), before)

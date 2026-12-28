from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import os
import sqlite3
import time

from swing import journal, routine, spotlight
from swing.data import is_live
from swing.home import Home, home_page, keep_serving
from swing.selection import FILE
from swing.store import atomic, backup, connect, encode, mark, put, restore


class Regression(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.live = self.root / "local/live.sqlite"
        self.day = "2026-12-25"
        self.stamp = self.day + "T19:30:00"
        self.row = dict(
            uid="sh600307",
            name="酒钢宏兴",
            date=self.day,
            state="已确认",
            track="B 趋势",
            price=11.71,
            stop=10.87667,
            liq=1e8,
            trendline=11.4,
            adjusted=True,
            atr=0.28,
            bar_ok=True,
            trade_ok=True,
            reason="交易状态 正常",
        )

    def make(self, *rows):
        return spotlight.make(
            self.root,
            dict(
                session=self.day,
                next="2026-12-28",
                purpose="daily",
                run="r",
                cut=self.stamp,
                scan=list(rows),
            ),
            dict(at="", rows={}),
            self.stamp,
            1,
            False,
        )

    def test_pending_is_observation_only(self):
        ready = dict(self.row, uid="sh600809", name="山西汾酒", liq=9e7)
        for change in (dict(bar_ok=False), dict(trade_ok=False), dict(bar_ok=None)):
            result = self.make(dict(self.row, **change), ready)
            pending = result["groups"]["trend"][0]
            self.assertIsNone(pending["bounds"])
            self.assertFalse(journal.eligible(pending))
            self.assertEqual([p["uid"] for p in result["picks"]], [ready["uid"]])
        self.assertTrue(self.make(dict(ready, uid="sh510300", trade_ok=False))["picks"])
        self.assertFalse(self.make(dict(ready, uid="sh510300", bar_ok=False))["picks"])

    def test_sector_and_fund_manager(self):
        peer = dict(self.row, uid="sh600809", name="山西汾酒", verified_sector="白酒")
        for name in ("酒钢宏兴", "锦江酒店"):
            self.assertEqual(
                len(self.make(dict(self.row, name=name), peer)["picks"]), 2
            )
        self.assertEqual(
            len(self.make(dict(self.row, verified_sector="白酒"), peer)["picks"]), 1
        )
        self.assertEqual(
            spotlight.theme(dict(uid="of000001", name="平安沪深300联接A")), "沪深300"
        )
        self.assertEqual(
            spotlight.theme(dict(uid="sh510001", name="酒店ETF")), "sh510001"
        )

    def test_legacy_overview_and_journal_are_immutable(self):
        old = self.make(self.row)
        old.pop("version")
        old.pop("qualification")
        old["picks"][0].pop("eligible")
        path = self.root / spotlight.LATEST
        atomic(path, encode(old))
        before = path.read_bytes()
        view = spotlight.overview(self.root)
        self.assertFalse(view["picks"])
        self.assertIsNone(view["groups"]["trend"][0]["bounds"])
        self.assertEqual(path.read_bytes(), before)
        for age in journal.HORIZONS:
            r = journal.mark_listed(None, old["picks"][0], "a", "b", age)
            self.assertTrue(r["excluded"])
        days = [str(date(2026, 1, 1) + timedelta(days=i)) for i in range(22)]
        original = self.root / journal.FOLDER / (days[0] + ".json")
        atomic(original, encode(dict(session=days[0], picks=old["picks"], checks=[])))
        frozen = original.read_bytes()
        with closing(connect(self.live)) as db:
            with db:
                put(
                    db,
                    "calendar",
                    "CN",
                    days[0],
                    dict(days=days),
                    "test",
                    days[0] + "T12:00:00",
                )
            for i in journal.HORIZONS:
                stamp = days[i] + "T18:00:00"
                report = dict(purpose="daily", cut=stamp, wm=mark(db), hash="h")
                data = dict(
                    session=days[i],
                    created=stamp,
                    forward=True,
                    next=days[i + 1],
                    run="r",
                    picks=[],
                    notes=[],
                )
                self.assertTrue(journal.record(self.root, db, data, report, {}))
                review = journal.summary(self.root)
                self.assertEqual(review["legacy"], 1)
                self.assertEqual(review["latest"][0]["age"], i)
                self.assertTrue(review["latest"][0]["excluded"])
                self.assertFalse(review["stats"])
        self.assertEqual(original.read_bytes(), frozen)

    def test_live_identity(self):
        with closing(connect(self.live)) as db:
            self.assertTrue(is_live(db, self.root))
            self.assertFalse(is_live(db, self.root / "other"))
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertFalse(is_live(db, self.root))
        if os.name == "nt":
            with closing(connect(self.root / "LOCAL/LIVE.SQLITE")) as db:
                self.assertTrue(is_live(db, self.root))

    def test_reject_orphan_and_corrupt_restore(self):
        original = self.root / "clean.sqlite"
        with closing(connect(self.live)) as db:
            self.assertEqual(db.execute("pragma foreign_keys").fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError), db:
                db.execute("insert into daily_blocks values(999,x'01')")
            backup(db, original)
        bad = self.root / "orphan.sqlite"
        with closing(connect(bad)) as db:
            db.execute("pragma foreign_keys=off")
            with db:
                db.execute("insert into daily_blocks values(999,x'01')")
        previous = self.live.read_bytes()
        with self.assertRaisesRegex(ValueError, "外键"):
            restore(bad, self.live)
        self.assertEqual(self.live.read_bytes(), previous)
        self.assertFalse(list(self.live.parent.glob("*.restore-*")))
        with closing(connect(self.live)) as db, db:
            put(db, "meta", "X", self.day, {}, "test")
        restore(original, self.live)
        with closing(connect(self.live)) as db:
            self.assertEqual(mark(db), 0)
        with closing(connect(next(self.live.parent.glob("*.before-*")))) as db:
            self.assertEqual(mark(db), 1)

    def test_healthy_backup_recovers_broken_live_and_preserves_bytes(self):
        good = self.root / "good.sqlite"
        with closing(connect(good)) as db, db:
            put(db, "meta", "X", self.day, {}, "test")
        with closing(connect(self.live)) as db, db:
            db.execute("pragma foreign_keys=off")
            db.execute("insert into daily_blocks values(999,x'01')")
        for damaged in (self.live.read_bytes(), b"damaged header"):
            self.live.write_bytes(damaged)
            previous = set(self.live.parent.glob("live.before-*"))
            restore(good, self.live)
            (saved,) = set(self.live.parent.glob("live.before-*")) - previous
            self.assertEqual(saved.read_bytes(), damaged)
            with closing(connect(self.live)) as db:
                self.assertEqual(mark(db), 1)
                self.assertFalse(db.execute("pragma foreign_key_check").fetchall())

    def test_restore_rejects_wrong_schema_or_active_journal(self):
        source = self.root / "backup.sqlite"
        with closing(connect(self.live)) as db:
            backup(db, source)
        old = self.live.read_bytes()
        log = self.live.with_name("live.sqlite-wal")
        log.write_bytes(b"pending")
        with self.assertRaisesRegex(ValueError, "日志"):
            restore(source, self.live)
        log.unlink()
        with closing(connect(source)) as db, db:
            db.execute("alter table runs rename column result to wrong")
        with self.assertRaisesRegex(ValueError, "表结构"):
            restore(source, self.live)
        self.assertEqual(old, self.live.read_bytes())

    def test_writer_contention_precedes_database_open(self):
        from swing import __main__ as command

        with (
            routine.exclusive(self.root) as ok,
            patch.object(command, "ROOT", self.root),
        ):
            self.assertTrue(ok)
            self.assertEqual(routine.execute(self.root)["state"], "busy")
            for cmd in (
                "history",
                "restore",
                "daily",
                "update",
                "import",
                "report",
                "sync-cache",
                "fund-history",
            ):
                with (
                    patch("sys.argv", ["swing", cmd]),
                    self.assertRaisesRegex(ValueError, "稍后重试"),
                ):
                    command.main()
            self.assertFalse(self.live.exists())

    def test_daily_child_must_own_database_writer_lock(self):
        from swing import __main__ as command

        with routine.exclusive(self.root) as acquired:
            self.assertTrue(acquired)
            with routine.writer(self.root, child=True):
                with (
                    patch.object(command, "ROOT", self.root),
                    patch.dict(os.environ, SWING_DAILY_LOCK=str(self.root)),
                    patch("sys.argv", ["swing", "daily"]),
                    self.assertRaisesRegex(ValueError, "稍后重试"),
                ):
                    command.main()
        with routine.writer(self.root):
            with (
                self.assertRaisesRegex(ValueError, "稍后重试"),
                routine.writer(self.root, child=True),
            ):
                self.fail("日更子进程不能绕过导入锁")

    def test_parent_idle_and_csp(self):
        app = Home(self.root)
        app.last = time.monotonic() - 301
        self.assertFalse(keep_serving(app, None))
        self.assertTrue(keep_serving(app, lambda: True))
        self.assertFalse(keep_serving(app, lambda: False))
        app.update.status = {"state": "running"}
        self.assertTrue(keep_serving(app, None))
        page = home_page(app.token, "test-nonce")
        self.assertIn('nonce="test-nonce"', page)
        self.assertIn(app.token, page)
        self.assertNotIn("__SCRIPT__", page)

    def test_background_catalog_publication(self):
        app = Home(self.root)

        def publish(i):
            code = f"sh601{i:03}"
            app.identify(code)
            app.request("/pool", {})
            app.search(dict(q=code))

        def refresh(codes, *args):
            for code in codes:
                app.cache.ok.add(code)
                app.cache.values[code] = dict(name="测试" + code, board="沪主板")

        with (
            patch.object(app.cache, "refresh", side_effect=refresh),
            ThreadPoolExecutor(6) as pool,
        ):
            list(pool.map(publish, range(20)))
        self.assertTrue(all(f"sh601{i:03}" in app.catalog for i in range(20)))
        cache = dict(at=self.stamp, stock={}, rows={"of000001": dict(name="测试基金")})
        atomic(self.root / FILE, json.dumps(cache))
        app.request("/pool", {})
        self.assertIn("of000001", app.catalog)
        atomic(self.root / FILE, "invalid")
        self.assertFalse(app.funds.load())
        self.assertEqual(app.funds.snapshot()[0], cache)

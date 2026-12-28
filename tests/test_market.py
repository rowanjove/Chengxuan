import unittest
import tempfile
from pathlib import Path
from swing.data import BOARDS, meta, valid_bar
from swing.store import connect, put, read, mark, config, ROOT, backup, restore
from swing.account import ingest, account
from swing.rules import size, units, rule, fees, D, limits
from swing.report import render
from swing.demo import seed, CUT
from swing.daily import build
from swing.research import condition
from swing.signals import exit_step
from types import SimpleNamespace
from swing.portfolio import missing_status, bar
import csv
import json


class Market(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "盘后 研究"
        self.p = self.root / "数据库.sqlite"
        self.db = connect(self.p)
        self.addCleanup(self.db.close)
        self.cfg = config(self.root)

    def test_trade_evidence_upload(self):
        uid, day = "bj920001", "2026-07-06"
        order = dict(uid=uid, day=day, side="buy", status="未知")
        p = self.root / "核验.csv"
        p.write_text(
            missing_status([order, order, dict(order, status="正常", uid="S")]),
            encoding="utf8",
        )
        with self.assertRaisesRegex(ValueError, "逐日核验"):
            ingest(self.db, p)
        with p.open(encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
        self.assertEqual(len(rows), 2)
        rows[1][-2] = "核验样本"
        rows[1][-1] = json.dumps(
            dict(
                verified=True,
                status="正常",
                halt=False,
                close=10,
                ref=10,
                up=13,
                down=7,
            )
        )
        with p.open("w", encoding="utf8", newline="") as f:
            csv.writer(f).writerows(rows)
        self.assertEqual(ingest(self.db, p), 1)
        put(self.db, "trade", uid, day, dict(close=11), "后续抓取")
        evidence = read(self.db, "trade", "9999-12-31", uid)[0]
        t = {k: [10, 10] for k in ("open", "close", "high", "low", "volume", "scale")}
        t["trade"] = {day: evidence}
        b = bar(t, 1, day)
        self.assertEqual((b["up"], b["down"], b["halt"]), (13, 7, False))

    def test_board_versions(self):
        for b, pct, n in zip(
            BOARDS, [0.1, 0.1, 0.2, 0.2, 0.3], [100, 100, 100, 0, 199]
        ):
            m = meta("s", "测试", b, "科技", "2011-01-01")
            r = rule(m, "2026-07-06")
            self.assertEqual((units(199, r), r["pct"], r["tplus"]), (n, pct, 1))
            self.assertEqual(rule(m, "2026-07-06", age=1)["pct"], None)
            self.assertEqual(limits({"ref": 10}, r)[0], D(10) + D(10) * D(pct))
        m = meta("X", "X", "深主板", "X", "2015-01-01")
        self.assertEqual(rule(m, "2026-07-05", "ST")["pct"], 0.05)
        self.assertEqual(rule(m, "2026-07-06", "ST")["pct"], 0.1)
        self.assertEqual(fees(m, "sell", 10, 100, "2023-08-27", self.cfg), D("6.01"))
        self.assertEqual(fees(m, "sell", 10, 100, "2023-08-28", self.cfg), D("5.51"))
        with self.assertRaises(ValueError):
            limits(dict(ref=10, up=12, down=8), rule(m, "2026-06-01"))
        self.assertEqual(limits(dict(ref=10.05), rule(m, "2026-06-01"))[0], D("11.06"))

    def test_identity_history(self):
        db = self.db
        day = "2026-04-01"
        ts = day + "T09:00:00"
        put(db, "meta", "X", day, dict(code="A"), "名册", ts)
        put(
            db,
            "meta",
            "X",
            "2026-05-20",
            dict(code="B", end="2026-06-01"),
            "更名",
            "2026-05-20T08:00:00",
        )
        put(
            db,
            "event",
            "X",
            "2026-03-31",
            dict(profit=12),
            "公司",
            ts,
            "2026-04-20T16:00:00",
        )
        self.assertEqual(read(db, "meta", ts)[0]["code"], "A")
        self.assertEqual(read(db, "event", ts), [])
        cut = "2026-04-20T21:00:00"
        self.assertEqual(read(db, "event", cut)[0]["profit"], 12)
        wm = mark(db)
        put(
            db,
            "event",
            "X",
            "2026-03-31",
            dict(profit=1),
            "更正",
            "2026-04-20T20:00:00",
        )
        self.assertEqual(read(db, "event", cut, wm=wm)[0]["profit"], 12)
        self.assertEqual(read(db, "event", cut)[0]["profit"], 1)

    def test_import(self):
        p = ROOT / "templates/账户示例-虚构勿导入.csv"
        self.assertEqual(ingest(self.db, p), 6)
        self.assertEqual(ingest(self.db, p), 0)
        a = account(self.db, "2027-01-01T00:00:00")
        self.assertEqual(
            (a["cash"], a["lots"]["sh510300"][0]["qty"], len(a["plans"])),
            (D(53008), 100, 1),
        )
        path = self.root / "冲突.csv"
        path.write_text(p.read_text("utf8").replace("50000", "20000"), encoding="utf8")
        with self.assertRaises(ValueError):
            ingest(self.db, path)
        self.assertEqual(account(self.db, "2027-01-01T00:00:00")["cash"], 53008)

    def test_file_safety(self):
        cfg = seed(self.db)
        good = render(self.db, cfg, CUT, self.root, True)
        old = good.read_bytes()
        r = self.db.execute("select id from runs").fetchone()[0]
        bad = render(self.db, cfg, CUT, self.root, True, errors=["断网"])
        self.assertNotEqual(bad, good)
        self.assertEqual(good.read_bytes(), old)
        self.assertIn("断网", bad.read_text("utf8"))
        with self.assertRaisesRegex(ValueError, "字段漂移"):
            valid_bar(dict(close=1, vol=0))
        frozen = render(self.db, cfg, CUT, self.root, True, frozen=r)
        self.assertEqual(frozen.read_bytes(), old)
        b = self.root / "存档.sqlite"
        backup(self.db, b)
        with self.assertRaisesRegex(ValueError, "演示数据"):
            restore(b, self.root / "live.sqlite")
        fresh = self.root / "恢复.sqlite"
        restore(b, fresh)
        db = connect(fresh)
        self.assertEqual(mark(db), mark(self.db))
        db.close()

    def test_empty_full_unknown(self):
        cfg = seed(self.db)
        r = build(self.db, cfg, CUT)
        self.assertTrue(any("保护线" in x for x in r["holds"][0]["todo"]))
        self.assertEqual(r["eligible"], 1)
        no = build(self.db, dict(cfg, permissions=[]), CUT)
        self.assertEqual(no["eligible"], 0)
        self.assertIn(
            "权限未确认", next(x for x in no["rows"] if x["uid"] == "E01")["gates"]
        )
        no = build(self.db, dict(cfg, max_positions=1), CUT)
        self.assertEqual(no["eligible"], 0)
        self.assertIn(
            "仓位已满", next(x for x in no["rows"] if x["uid"] == "E01")["gates"]
        )
        self.db.execute("delete from facts where kind='ledger'")
        no = build(self.db, cfg, CUT)
        self.assertEqual((no["holds"], no["cash"], no["eligible"]), ([], None, 0))

    def test_conditions_and_stop(self):
        self.assertEqual(condition(dict(open=10, low=8, high=12), 9, 11), (9, 11))
        self.assertEqual(condition(dict(open=8, low=8, high=12), 9, 11), (8, 8))
        why, stop, peak = exit_step(
            SimpleNamespace(h=10, c=9, atr=1, ma120=7), "B", 9.5, 10, 4, self.cfg
        )
        self.assertEqual(stop, 9.5)
        self.assertTrue(why)

    def test_discovery_is_not_listing(self):
        cfg = seed(self.db)
        m = meta("E01", "测试ETF", "ETF", "指数", "2026-06-27")
        m["pending"] = True
        put(
            self.db,
            "meta",
            "E01",
            "2026-06-27",
            m,
            "新浪ETF待分类",
            "2026-06-27T10:00:00",
        )
        r = build(self.db, dict(cfg, watch=[]), "2026-06-27T21:00:00")
        x = next(x for x in r["rows"] if x["uid"] == "E01")
        self.assertEqual(x["state"], "已确认")
        self.assertIn("上市日期未知", x["gates"])
        self.assertEqual(x["qty"], 0)

    def test_risk(self):
        m = meta("X", "测试", "沪主板", "消费", "2020-01-01")
        q, cost, loss = size(
            m,
            rule(m, "2026-07-06"),
            10,
            9.5,
            100000,
            100000,
            25000,
            1e8,
            "2026-07-06",
            self.cfg,
        )
        self.assertEqual((q, cost, loss), (900, 14.46, 477.06))

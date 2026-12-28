import sqlite3
import struct
import tempfile
from pathlib import Path
import unittest
import zipfile
import numpy as np
import pandas as pd
from swing.store import connect, put, now, read, mark, config, backup, restore
from swing.data import meta
from swing.history import import_zip, block, volume, decode, scales
from swing.scan import latest_features
from swing.signals import features, classify, frame
from swing.portfolio import run
from swing.rules import rule, price_at_open, D
from swing.broker import Broker
from swing.account import account


class History(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.path = self.root / "原始 日线.zip"
        self.db = connect(self.root / "live.sqlite")
        self.addCleanup(self.db.close)
        self.cfg = dict(config(self.root), slippage=0, half_spread=0)
        self.m = meta("sh600001", "甲", "沪主板", "制造", "2000-01-01")
        with self.db:
            put(
                self.db,
                "meta",
                "sh600001",
                "2000-01-01",
                self.m,
                "历史",
                "2020-01-01T10:00:00",
            )

    def load(self, raw, zip_second=0):
        with zipfile.ZipFile(self.path, "w") as z:
            # 固定 ZIP 头，跨过两秒边界时相同夹具仍是同一份压缩包。
            info = zipfile.ZipInfo(
                "sh/lday/sh600001.day", (2024, 1, 6, 12, 0, zip_second)
            )
            z.writestr(info, raw)
        return import_zip(self.db, self.path, self.root, self.root / "out")

    def test_block(self):
        def bar(day, p=1234):
            return struct.pack(
                "<IIIIIfII", day, p, p, p, p, 8160682496.0, 62113761, 0xC3640014
            )

        raw = bar(20240102) + bar(20240103, 0) + bar(20240104)
        before = mark(self.db)
        r = self.load(raw)
        self.assertEqual(r["stats"]["沪主板"]["剔除行"], 1)
        self.assertFalse(read(self.db, "history", now(), wm=before))
        self.assertFalse(read(self.db, "history", "2024-02-01T21:00:00"))
        old = mark(self.db)
        info = read(self.db, "history", now())[0]
        a = block(self.db, info, "2024-01-02")
        self.assertEqual(
            (a["close"].tolist(), a["volume"].tolist()), ([12.34], [6211376120.0])
        )
        self.load(raw)
        self.assertEqual(old, mark(self.db))
        self.load(raw, zip_second=2)
        self.assertEqual(len(read(self.db, "archive", now())), 2)
        self.assertEqual(
            self.db.execute("select count(*) from daily_blocks").fetchone()[0], 1
        )
        self.load(raw + bar(20240105, 1350))
        self.assertEqual(len(frame(self.db, "sh600001", now(), old)), 2)
        self.assertEqual(frame(self.db, "sh600001", now()).close.iloc[-1], 13.50)
        self.assertEqual(self.load(raw)["stats"]["沪主板"]["拒绝"], 1)
        self.assertEqual(self.load(raw + b"bad")["stats"]["沪主板"]["拒绝"], 1)
        b = self.root / "备份.db"
        backup(self.db, b)
        restore(b, self.root / "新库.db")
        db = connect(self.root / "新库.db")
        self.addCleanup(db.close)
        self.assertEqual(len(frame(db, "sh600001", now())), 3)
        with self.assertRaises(ValueError):
            decode(bar(20240102) * 2)
        with self.assertRaises(ValueError):
            volume(decode(raw[:28] + struct.pack("<I", 0xC3640064)))

    def test_migration(self):
        p = self.root / "v1.sqlite"
        db = sqlite3.connect(p)
        db.executescript(
            "create table facts(id integer primary key);insert into facts values(8);pragma user_version=1;"
        )
        db.close()
        db = connect(p)
        self.addCleanup(db.close)
        self.assertEqual(
            (mark(db), db.execute("pragma user_version").fetchone()[0]), (8, 2)
        )

    def test_scan_consistency(self):
        rng = np.random.default_rng(4)
        a = {
            "close": rng.uniform(9.0, 11.0, 300),
            "high": np.full(300, 12.0),
            "low": np.full(300, 8.0),
            "amount": np.full(300, 4e7),
            "volume": rng.uniform(1e5, 1e6, 300),
        }
        dates = pd.bdate_range("2022-01-01", periods=300)
        a["date"] = np.array(dates.strftime("%Y%m%d"), int)
        pts = [
            ("1900-01-01", 2.0, 0.2),
            ("2022-04-01", 2.0, 0.0),
            ("2022-12-01", 1.0, 0.0),
        ]
        scale = scales(a, pts)
        f = features(
            pd.DataFrame(a).assign(day=dates.strftime("%Y-%m-%d")).to_dict("records"),
            [dict(day=d, s=s, u=u) for d, s, u in pts],
        )
        np.testing.assert_allclose(f.scale, scale)
        x = latest_features(a, scale, 5)
        for name in [
            "vol",
            "draw",
            "ma120",
            "slope",
            "atr",
            "q120",
            "q250",
            "lo",
            "hi",
            "liq",
        ]:
            self.assertAlmostEqual(getattr(x, name), f.iloc[-1][name])
        self.assertEqual(
            classify(x, self.cfg, True), classify(f.iloc[-1], self.cfg, True)
        )

    def test_cash_and_eligibility(self):
        db = self.db

        def add(day, uid, op, **vals):
            put(
                db,
                "ledger",
                uid,
                day,
                dict(op=op, **vals),
                "人工",
                day + "T17:00:00",
                tag=str(mark(db)),
            )

        add("2024-01-02", "CNY", "deposit", amount=1)
        add("2024-01-02", "of000001", "holding", qty=40, price=2, sellable="2024-01-05")
        add(
            "2024-01-05",
            "of000001",
            "sell",
            qty=35,
            price=2,
            fee=1,
            available="2024-01-12",
        )
        a = account(db, "2024-01-10T21:00:00")
        self.assertEqual(
            (a["cash"], a["pending"], a["lots"]["of000001"][0]["qty"]), (1, 69, 5)
        )
        self.assertEqual(account(db, "2024-01-12T21:00:00")["cash"], 70)
        add("2024-01-11", "CNY", "withdraw", amount=20)
        with self.assertRaisesRegex(ValueError, "可取现金不足"):
            account(db, "2024-01-13T21:00:00")

    def test_real_constraints(self):
        m = self.m
        b = dict(open=10, high=11, low=9, ref=10, volume=500)
        p = Broker(10000, {"S": m}, dict(self.cfg, enforce_permissions=True))
        for day in ["2026-07-03", "2026-07-06"]:
            r = p.order("S", day, "buy", 100, b)
            self.assertEqual(
                (r["cash"], r["day"], r["qty"], r["reason"]),
                ("10000", day, 0, "板块权限未确认"),
            )
        p.cfg["permissions"] = ["沪主板"]
        r = p.order("S", "2026-07-06", "buy", 100, b)
        self.assertEqual((r["cash"], r["left"], r["fee"]), ("8994.99", 100, "5.01"))
        for d in ["2026-07-07", "2026-07-08"]:
            order = p.order("S", d, "sell", 100, dict(b, high=9, open=9), status="ST")
            self.assertEqual(
                (order["cash"], order["fee"], order["left"], order["reason"]),
                ("8994.99", "0", 100, "一字跌停"),
            )
        rule_d = rule(m, "2026-07-06")
        self.assertEqual(
            price_at_open(
                dict(b, up=float("nan"), down=float("nan")), rule_d, "buy", self.cfg
            ),
            (D("10"), ""),
        )
        self.assertEqual(
            price_at_open(dict(b, open=11), rule_d, "buy", self.cfg)[1], "开盘触及涨停"
        )
        with self.assertRaises(ValueError):
            price_at_open(dict(b, up=11), rule_d, "buy", self.cfg)

    def test_expire_and_frozen(self):
        days = list(pd.bdate_range("2023-01-01", periods=260).strftime("%Y-%m-%d"))
        m = dict(self.m, end=days[252])
        ids = np.arange(len(days))
        ids[253:] = -1
        t = {"index": ids, "trade": {}, "actions": {}}
        for key, value in dict(
            close=10,
            open=10,
            high=10,
            low=10,
            volume=5000000,
            scale=1,
            atr=0.25,
            hi=15,
            ma120=9,
            liq=1e8,
        ).items():
            t[key] = np.full(len(days), value, float)
        prepared = (
            days,
            {"X": m},
            {"X": t},
            {250: [("X", "A 震荡", 80, 9, 0.02, True)]},
            {},
            {},
            {},
            {},
        )
        r = run(prepared, self.cfg, "双轨")
        first = r["orders"][0]
        self.assertEqual(
            (first["day"], first["qty"], first["fee"], first["cash"]),
            (days[251], 9900, "25.74", "1900974.26"),
        )
        self.assertEqual(r["curve"][-1]["invested"], 99000)
        self.assertEqual(r["flags"]["持仓无成交日"], 7)
        ids[251] = -1
        r = run(prepared, self.cfg, "双轨")
        self.assertEqual(len(r["orders"]), 1)
        self.assertEqual(
            (r["orders"][0]["reason"], r["curve"][-1]["cash"]),
            ("无交易行或停牌", 2000000),
        )

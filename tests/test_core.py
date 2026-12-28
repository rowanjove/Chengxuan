import unittest
import tempfile
from pathlib import Path
from swing.store import date, put, read, connect, mark, config, timedelta
from swing.data import meta
from swing.signals import frame, classify, features
from swing.rules import D
from swing.broker import Broker

M = meta("X", "甲", "沪主板", "消费", "2010-01-01")
C = dict(config(), slippage=0, half_spread=0)
B = dict(open=10, low=10, high=10, close=10, volume=10000, ref=10)


class Core(unittest.TestCase):
    def test_actions(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "测试 文件.db")
            for i in range(260):
                d = str(date(2024, 1, 1) + timedelta(days=i))
                px = 10 + (i % 8) / 10
                put(
                    db,
                    "bar",
                    "X",
                    d,
                    dict(close=px, open=px, high=px, low=px, volume=100, amount=1000),
                    "固定",
                    d + "T15:00:00",
                )
            cut = d + "T21:00:00"
            wm = mark(db)
            old = classify(frame(db, "X", cut).iloc[-1], C)
            day = "2024-10-01"
            put(
                db,
                "bar",
                "X",
                day,
                dict(
                    close=px - 1,
                    open=px - 1,
                    high=px - 1,
                    low=px - 1,
                    volume=1,
                    amount=1,
                ),
                "固定",
                day + "T16:00:00",
            )
            put(
                db, "action", "X", day, dict(cash=1, ratio=1), "公告", day + "T16:00:00"
            )
            put(db, "event", "X", d, dict(title="更正"), "公告", day + "T16:00:00")
            self.assertEqual(old, classify(frame(db, "X", cut, wm).iloc[-1], C))
            self.assertFalse(read(db, "event", cut))
            self.assertAlmostEqual(frame(db, "X", day + "T21:00:00").c.iloc[-1], px)
            db.close()

    def test_t1(self):
        p = Broker(10000, {"X": M}, C)
        for day in ["2025-09-01", "2025-09-02"]:
            r = p.order("X", day, "buy", 100, B)
            self.assertEqual((r["fee"], r["qty"], r["day"]), ("5.01", 100, day))
        self.assertEqual(p.cash, D("7989.98"))
        p.action("X", day, 0.1)
        p.action("X", day, 0.1)
        self.assertEqual(p.cash, D("8009.98"))
        r = p.order("X", day, "sell", 200, B)
        self.assertEqual(
            (r["qty"], r["left"], r["fee"], r["cash"]), (100, 100, "7.51", "9002.47")
        )
        self.assertIn("T+1", p.order("X", day, "sell", 100, B)["reason"])
        for day in ["2025-09-03", "2025-09-04"]:
            r = p.order("X", day, "sell", 100, dict(B, open=9, high=9, low=9))
            self.assertEqual(
                (r["day"], r["reason"], r["left"], r["cash"], r["fee"]),
                (day, "一字跌停", 100, "9002.47", "0"),
            )
        r = p.order("X", "2025-09-05", "sell", 100, B)
        self.assertEqual(
            (r["day"], r["cash"], r["left"], r["qty"], r["fee"]),
            ("2025-09-05", "9994.96", 0, 100, "7.51"),
        )

    def test_expiry(self):
        p = Broker(2000, {"X": M}, C)
        for d, reason in [
            ("01", "信号当日不可成交"),
            ("02", "一字涨停"),
            ("03", "信号过期"),
        ]:
            r = p.order(
                "X",
                "2025-09-" + d,
                "buy",
                100,
                dict(B, open=11, high=11, low=11),
                "2025-09-01",
                "2025-09-02",
            )
            self.assertEqual(
                (r["reason"], r["qty"], r["fee"], r["left"], r["cash"]),
                (reason, 0, "0", 0, "2000"),
            )

    def test_warmup(self):
        f = features(
            [
                dict(
                    day=str(1000 + i),
                    close=10.0 + i * 0.01,
                    high=14.0,
                    low=9.0,
                    amount=10,
                    volume=20,
                )
                for i in range(251)
            ]
        )
        self.assertEqual(f.atr.first_valid_index(), "1020")
        self.assertEqual(f.adx.first_valid_index(), "1027")
        self.assertAlmostEqual(f.atr.iloc[-1], 5)
        self.assertEqual(classify(f.iloc[-2], C)["track"], "数据不足")
        self.assertEqual(classify(f.iloc[-1], C)["track"], "B 趋势")

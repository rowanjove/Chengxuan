from unittest import TestCase
from types import SimpleNamespace
from swing.funds import OTC, redeem_rate, premium
from swing.store import config, connect
from swing.rules import D
from swing.demo import seed, CUT, terms
from swing.daily import build
import pandas as pd
import tempfile
from pathlib import Path


class Funds(TestCase):
    def setUp(self):
        self.days = list(
            pd.bdate_range(start="2026-06-01", periods=40).strftime("%Y-%m-%d")
        )
        self.t = terms(self.days, 1200)
        self.book = SimpleNamespace(cash=D(2000))
        self.otc = OTC(self.book)

    def test_premium(self):
        ref = dict(
            asof="2026-06-01T15:00:00",
            basis="IOPV",
            currency="CNY",
            verified=True,
            value=10,
        )
        for price, text in [(10.15, "溢价警示"), (10.2, "高溢价禁止新增"), (10, "")]:
            self.assertEqual(premium(price, ref, self.days[0], config())[1], text)
        for a in [
            dict(holiday=True),
            dict(asof="2026-05-31T15:00:00"),
            dict(currency="USD"),
            dict(verified=False),
        ]:
            self.assertIsNone(premium(9, dict(ref, **a), self.days[0], config())[0])

    def test_both_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "a.db")
            cfg = seed(db)
            cfg["permissions"].remove("ETF")
            r = build(db, cfg, CUT)
            both = [x for x in r["rows"] if x["asset"] == "远洋指数"]
            self.assertEqual([x["state"] for x in both], ["已确认", "已确认"])
            self.assertEqual(r["eligible"], 0)
            self.assertIn("高溢价禁止新增", both[0]["gates"])
            self.assertIn("合并额度不足", both[1]["gates"])
            db.close()

    def test_holiday_and_late_nav(self):
        d = self.days
        t = self.t
        t["closed"] = [d[1]]
        a = self.otc.apply("F", t, d[0], "15:00", 1000)
        self.assertEqual(
            (a["apply"], a["confirm"], a["available"], self.book.cash),
            (d[2], d[4], d[5], 1000),
        )
        self.otc.settle(d[5], {})
        self.assertFalse(self.otc.lots)
        self.otc.settle(d[6], {("F", d[2]): 2})
        lot = self.otc.lots[0]
        self.assertEqual((lot["qty"], a["fee"], self.book.cash), (500, 0, 1000))
        sell = self.otc.apply("F", t, d[6], "14:59", 500, lot)
        self.otc.settle(d[9], {("F", d[7]): 2})
        self.assertEqual(
            (sell["fee"], sell["available"], self.book.cash, lot["qty"]),
            (D("5"), d[11], 1000, 0),
        )
        with self.assertRaisesRegex(ValueError, "可用现金不足"):
            self.otc.apply("F", t, d[10], "14:00", 1100)
        self.otc.settle(d[11], {})
        self.otc.settle(d[11], {})
        self.assertEqual(self.book.cash, 1995)

    def test_lots_and_quota(self):
        o = self.otc
        d = self.days
        t = self.t
        o.apply("F", t, d[0], "14:00", 1000)
        with self.assertRaisesRegex(ValueError, "合并额度"):
            o.apply("G", t, d[0], "14:00", 201)
        o.apply("F", dict(t, quota=500), d[5], "14:00", 500)
        o.settle(d[8], {("F", d[0]): 2, ("F", d[5]): 1})
        self.assertEqual(
            [(lot["qty"], lot["available"]) for lot in o.lots],
            [(500, d[3]), (500, d[8])],
        )
        sells = [o.apply("F", t, d[8], "14:00", 400, lot) for lot in o.lots]
        o.settle(d[13], {("F", d[9]): 2})
        self.assertEqual([lot["qty"] for lot in o.lots], [100, 100])
        self.assertEqual([s["fee"] for s in sells], [4, 12])
        self.assertEqual(self.book.cash, 2084)
        for end, rate in [
            ("2026-06-07", 0.015),
            ("2026-06-08", 0.005),
            ("2026-06-30", 0.005),
            ("2026-07-01", 0),
        ]:
            self.assertEqual(redeem_rate(t, d[0], end), D(rate))

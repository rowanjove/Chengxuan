import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from swing.store import put, now, mark, read, connect, config
from swing.catalog import catalog
from swing.navpool import save, summaries, nav_features
from swing.account import account
from swing.demo import terms
from swing.funds import OTC, schedule, check_terms
from swing.rules import D
from swing.reconcile import intervals
from swing.research import run_one
from swing.signals import features
from swing.broker import Broker
from swing.portfolio import equal_index
from swing.__main__ import study_folder
import pandas as pd


class Conditions(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = connect(Path(folder.name) / "行情.sqlite")
        self.addCleanup(self.db.close)
        self.cfg = dict(config(Path(folder.name)), slippage=0, half_spread=0)
        self.days = list(pd.bdate_range("2024-01-01", periods=260).strftime("%Y-%m-%d"))

    def test_unavailable_component_remains_locked(self):
        days = self.days[:254]
        a = dict(
            index=[-1] * 251 + [0, -1, -1], trade={}, open=[10], close=[11], scale=[1]
        )
        b = dict(
            index=[-1] * 251 + [0, 1, 2],
            trade={},
            open=[10] * 3,
            close=[10, 10, 12],
            scale=[1] * 3,
        )
        result = equal_index(
            days, {"A": a, "B": b}, {250: [("A",), ("B",)], 251: [("B",)]}, 10000
        )
        self.assertEqual(result["resets"][1]["locked"], ["A"])
        self.assertEqual(
            [r["equity"] for r in result["curve"]], [10000, 10500, 10500, 11500]
        )
        self.assertEqual(result["curve"][-1]["positions"], 2)

    def test_locked_study_versions(self):
        with tempfile.TemporaryDirectory() as root:
            cut = "2026-12-26T21:00:00"
            a = study_folder(Path(root), cut)
            (a / "result").write_text("first")
            b = study_folder(Path(root), cut)
            self.assertNotEqual(a, b)
            self.assertEqual((a / "result").read_text(), "first")

    def test_dividend_held_until_paid(self):
        p = Broker(10000, {"S": dict(kind="stock", board="沪主板")}, self.cfg)
        bar = dict(open=10, low=10, high=10, ref=10, volume=100000)
        d0, d1, d2, d3 = self.days[:4]
        p.order("S", d0, "buy", 100, bar)
        for _ in range(2):
            p.action("S", d1, 0.1, pay=d3)
        p.settle(d2)
        self.assertEqual((p.cash, p.pending_cash, p.qty("S")), (D("8994.99"), 10, 100))
        sold = p.order("S", d2, "sell", 100, bar)
        self.assertEqual(
            (
                sold["day"],
                sold["qty"],
                sold["fee"],
                sold["cash"],
                sold["left"],
                sold["reason"],
            ),
            (d2, 100, "7.51", "9987.48", 0, ""),
        )
        p.settle(d3)
        p.settle(d3)
        self.assertEqual(
            (p.cash, p.pending_cash, p.events[-1]["day"]), (D("9997.48"), 0, d3)
        )

    def test_official_price_and_cash(self):
        d0, d1 = self.days[:2]
        guess = dict(cash=2.178, ratio=1)
        put(self.db, "action", "S", d1, guess, "旧记录")
        before = mark(self.db)
        official = dict(
            cash=6.957, price_cash=6.9065252, ratio=1, pay=d1, verified=True
        )
        put(self.db, "action", "S", d1, official, "实施公告")
        put(self.db, "action", "S", d1, guess, "后续抓取")
        self.assertEqual(read(self.db, "action", now(), "S", before)[0]["cash"], 2.178)
        self.assertEqual(read(self.db, "action_observed", now(), "S")[0]["cash"], 2.178)
        bars = [dict(day=d0, close=447.60), dict(day=d1, close=440.69)]
        f = features(bars, actions=read(self.db, "action", now(), "S"))
        self.assertAlmostEqual(f.loc[d1, "ref"], 440.6934748)
        self.assertAlmostEqual(f.loc[d1, "cash"], 6.957)

    def test_nav_matches_full_path(self):
        rows = [
            dict(day=d, close=(1 + i * 0.001) * (0.9 if i >= 120 else 1), growth=0.1)
            for i, d in enumerate(self.days)
        ]
        rows[0].pop("growth")
        r = nav_features(rows, 10)
        ref = features(rows).iloc[-1]
        for key in (
            "scale",
            "atr",
            "vol",
            "ma20",
            "ma60",
            "ma120",
            "q120",
            "q250",
            "slope",
            "lo",
            "hi",
            "draw",
            "strength",
        ):
            self.assertAlmostEqual(getattr(r, key), ref[key], places=10)

    def test_catalog_nav_correction(self):
        code = "000001"
        u = "of" + code
        names = [
            {"基金代码": code, "基金简称": "测试联接C", "基金类型": "指数型-股票"},
            {"基金代码": "000002", "基金简称": "测试联接A", "基金类型": "指数型-股票"},
        ]
        data = [
            {
                "基金代码": code,
                "2024-12-27-单位净值": "1.12",
                "2024-12-26-单位净值": "1.10",
                "日增长率": "1.81",
            }
        ]
        self.assertEqual(catalog(self.db, names, data)["场外"], 1)
        self.assertEqual(read(self.db, "fundsnap", now())[-1]["previous"], "2024-12-26")
        save(
            self.db,
            u,
            [
                (d, dict(close=1 + i * 0.001, growth=0.1))
                for i, d in enumerate(self.days)
            ],
        )
        wm = mark(self.db)
        save(self.db, u, [(self.days[-1], dict(close=2, growth=0))])
        self.assertIn("260 根", summaries(self.db, self.cfg, now(), wm, {})[u])
        self.assertIn(
            "预热不足", summaries(self.db, self.cfg, now(), mark(self.db), {})[u]
        )

    def test_otc_rate_snapshot_and_settlement(self):
        t = terms(self.days, 2000)
        t["settlement_days"] = [d for d in self.days if d != self.days[3]]
        self.assertEqual(schedule(self.days[0], "12:00", t)["available"], self.days[4])
        otc = OTC(SimpleNamespace(cash=D(1000)))
        o = otc.apply("F", t, self.days[0], "12:00", 500)
        t["buy_rate"] = 0.1
        otc.settle(self.days[4], {("F", self.days[0]): 2})
        self.assertEqual((o["fee"], otc.lots[0]["qty"], otc.book.cash), (0, 250, 500))
        t["tiers"] = [[0, 0.01], [0, 0.02]]
        self.assertIn("费率", check_terms(t, 500))

    def test_clearing_tplus(self):
        for op, d, q in [
            ("deposit", 0, 3000),
            ("buy", 1, 100),
            ("sell", 2, 100),
            ("withdraw", 2, 2700),
        ]:
            args = (
                dict(op=op, amount=q)
                if op in ("deposit", "withdraw")
                else dict(
                    op=op,
                    qty=q,
                    price=10,
                    sellable=self.days[2],
                    available=self.days[4],
                )
            )
            put(
                self.db,
                "ledger",
                "S",
                self.days[d],
                args,
                "手工",
                self.days[d] + "T12:00:00",
                tag=op,
            )
        with self.assertRaisesRegex(ValueError, "可取"):
            account(self.db, now())

    def test_forward_only_frozen(self):
        m = dict(uid="S", kind="stock", board="沪主板", listed=self.days[0])
        f = features(
            [
                dict(
                    day=d,
                    open=10.0,
                    high=10.5,
                    low=9.0,
                    close=10.0,
                    volume=1e6,
                    amount=1e8,
                )
                for d in self.days
            ]
        )
        snap = dict(
            qty=100,
            track="A 震荡",
            stop=9,
            liquidity=1e8,
            rule={},
            expires=self.days[251],
            run="locked",
        )
        _, events = run_one(
            m, f, self.cfg, checks={self.days[250]: snap}, sessions=self.days
        )
        self.assertEqual(
            (
                events[0]["snapshot"],
                events[0]["qty"],
                events[0]["day"],
                events[0]["cash"],
            ),
            ("locked", 100, self.days[251], "1998994.99"),
        )
        _, events = run_one(m, f, self.cfg, checks={}, sessions=self.days)
        self.assertFalse(events)

    def test_reconcile_dates(self):
        a = [
            dict(
                uid="sh600000",
                side="buy",
                signal=self.days[0],
                day=self.days[1],
                qty=100,
                left=100,
            ),
            dict(
                uid="sh600000",
                side="sell",
                signal=self.days[2],
                day=self.days[3],
                qty=0,
                left=100,
            ),
            dict(
                uid="sh600000",
                side="sell",
                signal=self.days[2],
                day=self.days[4],
                qty=100,
                left=0,
            ),
        ]
        self.assertEqual(list(intervals(a)), [("sh600000", self.days[0], self.days[4])])

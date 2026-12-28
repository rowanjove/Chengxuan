from unittest import TestCase
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
import pandas as pd
from swing.store import config, connect, read, mark, put
from swing.data import meta, event_categories
from swing.demo import seed, CUT
from swing.signals import frame, diagnostics, aligned_benchmark
from swing.research import run_one, metrics
from swing.broker import Broker


class Research(TestCase):
    def test_baseline_and_late(self):
        with TemporaryDirectory() as tmp:
            db = connect(Path(tmp) / "研究.sqlite")
            try:
                cfg = seed(db)
                m = read(db, "meta", CUT, "E01")[0]
                wm = mark(db)
                f = frame(db, "E01", CUT, wm)
                nav, orders = run_one(m, f, cfg, "持有")
                self.assertEqual(orders[0]["day"], f.index[251])
                self.assertEqual(orders[0]["qty"] % 100, 0)
                self.assertGreater(float(orders[0]["fee"]), 0)
                self.assertAlmostEqual(nav.equity.iloc[0], cfg["capital"])
                self.assertGreater(orders[0]["qty"], 0)
                self.assertLessEqual(float(orders[0]["cash"]), cfg["capital"])
                put(
                    db,
                    "bar",
                    "E01",
                    f.index[-1],
                    dict(open=9, close=9, low=9, high=9, volume=2, amount=18),
                    "更正",
                    "2026-06-26T20:00:00",
                )
                locked = frame(db, "E01", CUT, wm)
                pd.testing.assert_frame_equal(f, locked)
                self.assertNotEqual(
                    frame(db, "E01", CUT).close.iloc[-1], locked.close.iloc[-1]
                )
                for variant in ["双轨", "均线", "仅A", "仅B", "延迟一日", "双倍成本"]:
                    curve, ev = run_one(m, f, cfg, variant)
                    self.assertTrue((curve.equity > 0).all())
                    self.assertEqual(curve.index[0], f.index[250])
                    self.assertTrue(all(e["day"] > f.index[250] for e in ev))
            finally:
                db.close()

    def test_performance(self):
        curve = pd.DataFrame(
            {
                "equity": [100.0, 100.0, 90.0, 100.0, 110.0],
                "invested": [0.0, 0.0, 70.0, 70.0, 0.0],
            },
            index=list(pd.date_range("2025-01-01", periods=5).strftime("%Y-%m-%d")),
        )
        x = metrics(curve, [], 100)
        self.assertEqual(
            (x["net"], x["drawdown"], x["fills"], x["rejection"]), (0.1, -0.1, 0, None)
        )
        self.assertAlmostEqual(
            x["sharpe"],
            curve.equity.pct_change().fillna(0).mean()
            / curve.equity.pct_change().fillna(0).std()
            * np.sqrt(242),
            places=3,
        )
        self.assertEqual(diagnostics([1] * 120), {})

    def test_split_and_lots(self):
        m = meta("E", "ETF", "ETF", "指数", "2010-02-01")
        p = Broker(5000, {"E": m}, dict(config(), slippage=0, half_spread=0))
        bar = dict(open=10, low=10, high=10, ref=10, volume=10000)
        p.order("E", "2025-09-01", "buy", 100, bar)
        p.action("E", "2025-09-02", 0.1, 2)
        self.assertEqual((p.cash, p.qty("E")), (4009, 200))
        r = p.order(
            "E", "2025-09-02", "sell", 200, dict(bar, open=5, low=5, high=5, ref=5)
        )
        self.assertEqual(
            (r["day"], r["qty"], r["left"], r["fee"], float(r["cash"])),
            ("2025-09-02", 200, 0, "1.00", 5008),
        )

    def test_announcement_and_fx(self):
        self.assertEqual(
            event_categories("业绩预告修正与减持计划"), ["业绩预告", "更正", "减持"]
        )
        a = dict(
            day="2026-06-01",
            seen="2026-06-01T18:00:00",
            index_time="2026-06-01T04:00:00",
            fx_time="2026-06-01T15:00:00",
            value=10,
            cny_per_unit=7,
            source="测试",
            version="全收益",
            currency="USD",
            hedge="未对冲",
            verified=True,
        )
        self.assertEqual(aligned_benchmark([a])[0]["close"], 70)
        for bad in [
            dict(holiday=True),
            dict(index_time="2026-06-02T04:00:00"),
            dict(fx_time="2026-05-31T15:00:00"),
        ]:
            self.assertEqual(aligned_benchmark([dict(a, **bad)]), [])

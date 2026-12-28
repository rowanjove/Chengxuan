import unittest
from pathlib import Path
from unittest.mock import Mock
import numpy as np
import pandas as pd

from swing.rangebox import analyse
from swing.spotlight import make
from swing.data import fetch_history
from swing.box_panel import universe
from swing.watch_panel import cohort
from swing.box_study import signals


def example():
    return np.r_[
        12 + 2 * np.sin(np.arange(500) * 2 * np.pi / 100),
        np.full(17, 10.6),
        10.5,
        10.2,
        10.4,
    ]


class RangeTest(unittest.TestCase):
    def test_fixed_history(self):
        c = example()
        b = analyse(c, chart=True)
        self.assertTrue(b["ready"])
        self.assertEqual(b["bounds"], [b["low"], 10.4])
        self.assertGreater(b["crosses"], 3)
        self.assertEqual(len(b["path"]), 520)
        c[-20:] = 12
        w = analyse(c)
        self.assertFalse(w["ready"])
        self.assertIsNone(w["bounds"])
        self.assertEqual(
            [b[k] for k in ("low", "buy", "sell", "high", "stop")],
            [w[k] for k in ("low", "buy", "sell", "high", "stop")],
        )
        self.assertEqual(w, analyse(c * 2, 2))
        self.assertEqual(w, analyse(np.r_[np.nan, c]))
        self.assertEqual(analyse(c / 10, 1, False)["low"], round(b["low"] / 10, 3))

    def test_reject(self):
        for x in (
            example()[1:],
            np.ones(520),
            np.linspace(10, 14, 520),
            np.r_[example()[:-1], 11.5],
            np.r_[example()[:-2], 8, 10.4],
            np.r_[example()[:-1], np.nan],
            np.r_[example()[:-1], 15],
        ):
            self.assertIsNone(analyse(x))
        self.assertIsNone(analyse(example(), 0))
        c = example()
        c[25] = 19
        self.assertEqual(analyse(c)["sell"], analyse(example())["sell"])

    def test_distinct_universe(self):
        listing = [
            dict(uid=f"sh60{i:04d}", type="1", ipoDate="2010-01-01", outDate="")
            for i in range(350)
        ]
        self.assertEqual(len(universe(listing)), 100)
        self.assertFalse(set(cohort(listing)) & set(universe(listing)))

    def test_live_and_replay_agree(self):
        c = example()
        a = dict(
            close=np.r_[c, 1000],
            scale=np.ones(521),
            index=np.arange(521),
            box_turn=np.ones(521, dtype=bool),
            liq=np.ones(521) * 1e8,
            vol=np.ones(521) * 0.02,
        )
        hits = signals({"sh600001": a}, 519)
        self.assertEqual(hits[519][0][-1], analyse(c))
        self.assertNotIn(520, hits)
        a["box_turn"][519] = False
        self.assertFalse(signals({"sh600001": a}, 519))

    def test_groups_and_safety(self):
        day = "2026-12-25"
        stamp = day + "T19:30:00"
        r = dict(
            uid="sh600001",
            name="沪市样例",
            price=10.4,
            box=analyse(example(), chart=True),
            adjusted=True,
            bar_ok=True,
            trade_ok=True,
            reason="交易状态 正常 / 未触发",
            date=day,
            state="观察",
            liq=1e8,
            atr=0.21,
        )

        def result(**changes):
            return make(
                Path("."),
                dict(
                    session=day,
                    cut=stamp,
                    next="2026-12-28",
                    run="t",
                    scan=[dict(r, **changes)],
                ),
                dict(at=stamp, rows={}),
                stamp,
                100000,
                False,
            )

        self.assertEqual(result()["picks"][0]["label"], "长期箱体")
        for changes in (
            dict(uid="sh688001"),
            dict(name="*ST 甲"),
            dict(reason="风险线索"),
            dict(reason="交易状态 停牌"),
            dict(date="2026-12-24"),
            dict(adjusted=False),
        ):
            self.assertFalse(result(**changes)["groups"]["box"])
        for reason in ("交易状态 正常 / 快照", "未触发"):
            x = result(
                reason=reason, bar_ok="快照" not in reason, trade_ok="正常" in reason
            )
            self.assertFalse(x["picks"])
            self.assertIsNone(x["groups"]["box"][0]["bounds"])

    def test_unlisted_history_only(self):
        ak = Mock()
        m = dict(kind="etf", code="sh512490")
        ak.fund_etf_hist_sina.return_value = pd.DataFrame()
        with self.assertRaises(ValueError):
            fetch_history(ak, m, "2026-12-01", "2026-12-28")
        self.assertEqual(
            fetch_history(ak, m, "2026-12-01", "2026-12-28", allow_empty_etf=True), []
        )
        ak.fund_etf_hist_sina.return_value = pd.DataFrame([{"x": 1}])
        with self.assertRaises(ValueError):
            fetch_history(ak, m, "2026-12-01", "2026-12-28", allow_empty_etf=True)

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
from swing.entry import band, outside
from swing.home import Home
from swing.routine import exclusive, execute, is_due, status
from swing.spotlight import LATEST, listed, make, overview
from swing.store import atomic, encode

DAY = "2026-12-25"
NEXT = "2026-12-28"
STAMP = DAY + "T19:30:00"
BASE = dict(
    uid="sh600001",
    name="甲银行",
    date=DAY,
    state="已确认",
    track="B 趋势",
    price=11.71,
    stop=10.87667,
    liq=1e8,
    trendline=11.4,
    adjusted=True,
    atr=0.28,
    reason="交易状态 正常",
    bar_ok=True,
    trade_ok=True,
    verified_sector="银行",
)


class Ideas(unittest.TestCase):
    def test_research_filter_isolation(self):
        from swing.sh_study import funds, allow, CHECKS

        marker = RuntimeError("stop after config")
        for variant in CHECKS:
            for active in (False, True):
                with patch("swing.sh_study.run_one", side_effect=marker) as run:
                    with self.assertRaisesRegex(RuntimeError, "stop after config"):
                        funds(
                            {"test": ({}, None, {}, {})},
                            dict(capital=1000, study_band=active),
                            [],
                            variant,
                            ("test",),
                        )
                    self.assertIs(
                        run.call_args.kwargs["entry_filter"], None if active else allow
                    )

    def test_large_hold_uses_multiple_legal_orders(self):
        import pandas as pd
        from swing.data import meta
        from swing.signals import features
        from swing.store import config
        from swing.research import run_one

        m = dict(
            meta("sh510050", "测试", "ETF", "上证50", "2005-01-01"), uid="sh510050"
        )
        f = features(
            [
                dict(
                    day=d.date().isoformat(),
                    open=1,
                    close=1,
                    high=1.02,
                    low=0.98,
                    volume=1e8,
                    amount=1e8,
                )
                for d in pd.bdate_range("2012-01-04", periods=253)
            ]
        )
        curve, events = run_one(m, f, dict(config(self.root), capital=2000000), "持有")
        self.assertEqual([e["qty"] for e in events], [1000000, 940000])
        self.assertEqual(curve.invested.iloc[1], 1940000)

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.result = dict(
            session=DAY, next=NEXT, purpose="daily", run="01", cut=STAMP, scan=[BASE]
        )
        self.cache = dict(rows={}, at=STAMP)

    def build(self, stamp=STAMP):
        return make(self.root, self.result, self.cache, stamp, 1e7, False)

    def test_ticks(self):
        self.assertEqual(band(11.71, 10.87667, True), (11.30, 11.71))
        self.assertEqual(band(1.401, 1.3381, False), (1.370, 1.401))
        self.assertIsNone(band(2, 2, True))
        self.assertFalse(outside({}, 1))
        for x in [11.30, 11.71]:
            self.assertFalse(outside({"band": (11.3, 11.71)}, x))
        for x in [11.29, 11.72]:
            self.assertTrue(outside({"band": (11.3, 11.71)}, x))
        self.assertEqual(listed(BASE, DAY, 1e7)["stop"], "10.87")

    def test_reject_unsafe(self):
        for change in [
            dict(name="*ST 测试"),
            dict(uid="sh688123"),
            dict(uid="sz000001"),
            dict(uid="sh588000"),
            dict(state="观察"),
            dict(date=NEXT),
            dict(liq=99),
            dict(adjusted=False),
            dict(track="A 震荡", pivot=9),
            dict(reason="交易状态 停牌"),
            dict(gates=["当日公告待核"]),
            dict(reason="风险线索"),
            dict(reason="除权待核"),
        ]:
            with self.subTest(change=change):
                self.assertIsNone(listed(dict(BASE, **change), DAY, 1e7))

    def test_two_per_class_distinct(self):
        self.result["scan"] += [
            dict(BASE, uid="sh600002", name="乙银行", liq=2e8),
            dict(BASE, uid="sh600003", name="丙保险", verified_sector="保险"),
            dict(BASE, uid="sh600004", name="丁证券", verified_sector="证券"),
        ]
        self.result["rows"] = [
            dict(BASE, uid="sh51000" + str(i), name="指数" + str(i)) for i in range(3)
        ]
        data = self.build()
        self.assertEqual(
            [p["uid"] for p in data["picks"]],
            ["sh600002", "sh600003", "sh510000", "sh510001"],
        )
        self.assertTrue(data["forward"])
        self.assertFalse(self.build(DAY + "T21:00:01")["forward"])
        self.result["purpose"] = "late_view"
        self.assertFalse(self.build()["forward"])

    @patch("swing.spotlight.nav_history")
    def test_nav_requires_fresh_unrestricted_and_history(self, history):
        self.result["scan"] = []
        row = dict(
            name="沪深300联接C",
            date=DAY,
            buy="开放申购",
            sell="开放赎回",
            month=-1.0,
            quarter=2.0,
            price=1.2,
            share="C",
        )
        self.cache["rows"]["of123456"] = row
        history.return_value = dict(
            rows=[[f"2026-12-{d:02}", 1, 1 + d / 100] for d in range(1, 20)]
            + [[DAY, 1, 1.2]]
            + [[NEXT, 1, 0.1]]
        )
        pick = self.build()["picks"][0]
        self.assertEqual(pick["stop"], "1.0100")
        self.assertIn("无法锁价", pick["rule"])
        for change in [
            dict(buy="限大额"),
            dict(sell="暂停赎回"),
            dict(month=1),
            dict(date="2026-12-21"),
            dict(date=NEXT),
        ]:
            self.cache["rows"]["of123456"] = dict(row, **change)
            self.assertEqual(self.build()["picks"], [])
        self.cache["rows"]["of123456"] = row
        self.cache["at"] = "2026-12-24T19:00:00"
        self.assertEqual(self.build()["picks"], [])
        self.cache["at"] = STAMP
        history.return_value["rows"].pop(0)
        self.assertEqual(self.build()["picks"], [])

    def test_deadline_and_paused_quotes(self):
        atomic(self.root / LATEST, encode(self.build()))
        for tm, expired in [("09:29:59", False), ("09:30:00", True)]:
            with patch("swing.spotlight.now", return_value=NEXT + "T" + tm):
                self.assertEqual(overview(self.root)["expired"], expired)
        home = Home(self.root)
        with patch.object(home.cache, "refresh") as quotes:
            data = home.request("/data", dict(paused=True))
            quotes.assert_not_called()
        self.assertEqual([p["uid"] for p in data["ideas"]], [BASE["uid"]])
        self.assertEqual(data["cards"], [])

    def test_once_on_trading_days(self):
        self.assertTrue(is_due(STAMP, [DAY, NEXT], None))
        self.assertFalse(is_due(STAMP, [DAY, NEXT], DAY))
        self.assertFalse(is_due(DAY + "T19:29:59", [], None))
        self.assertFalse(is_due("2026-12-26T20:00:00", [], None))
        self.assertFalse(is_due(STAMP, ["2026-12-24", NEXT], None))
        with exclusive(self.root) as ok:
            self.assertTrue(ok)
            with exclusive(self.root) as busy:
                self.assertFalse(busy)

    @patch("swing.routine.subprocess.run")
    @patch("swing.routine.time.sleep")
    @patch("swing.routine.now", return_value=STAMP)
    def test_retry_once_and_skip_completed(self, clock, wait, run):
        atomic(self.root / LATEST, encode(self.build()))
        run.side_effect = [Mock(returncode=i) for i in [1, 0, 0, 0, 0]]
        self.assertEqual(execute(self.root, scheduled=True)["state"], "done")
        wait.assert_called_once_with(60)
        self.assertEqual(execute(self.root, scheduled=True)["state"], "skip")
        self.assertEqual(run.call_count, 5)

    @patch("swing.routine.subprocess.run")
    def test_pipeline(self, run):
        atomic(self.root / LATEST, encode(self.build()))
        run.return_value.returncode = 0
        self.assertEqual(execute(self.root)["completed"], DAY)
        self.assertEqual(
            [c.args[0][2:] for c in run.call_args_list],
            [
                ["swing", "daily", "--full", "--sh"],
                ["swing.selection"],
                ["swing.spotlight"],
                ["swing", "evidence", "--sh"],
            ],
        )
        run.reset_mock()
        run.side_effect = [Mock(returncode=i) for i in [0, 1, 0, 0]]
        self.assertEqual(execute(self.root)["state"], "partial")
        self.assertEqual(run.call_args_list[2].args[0][-1], "--no-funds")
        run.side_effect = None
        run.return_value.returncode = 1
        execute(self.root)
        self.assertEqual(status(self.root)["state"], "error")
        self.assertEqual(
            json.loads((self.root / LATEST).read_text("utf8"))["session"], DAY
        )

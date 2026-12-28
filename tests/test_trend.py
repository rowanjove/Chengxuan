from datetime import date, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import pandas as pd
from swing import journal
from swing.broker import Broker
from swing.store import config, connect, mark, put
from swing.rules import fees, D
from swing.signals import classify
from swing.nav_study import window
from swing.nav_sample import parse
from swing.spotlight import make, similarity
from swing.trend_panel import universe
from swing.sh_study import funds


class Trend(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = config(self.root)

    def test_shallow_is_research_only(self):
        x = SimpleNamespace(
            c=10,
            scale=1,
            ma20=10.1,
            ma60=9.8,
            ma120=9.7,
            slope=0.002,
            atr=0.2,
            draw=0.02,
            q120=0.6,
            q250=0.6,
            right=True,
            hi=11,
            lo=8,
            vol=0.02,
            broken=False,
        )
        for stock in [True, False]:
            old = classify(x, self.cfg, stock)
            new = classify(x, self.cfg, stock, shallow=True)
            self.assertEqual(old["state"], "观察")
            self.assertEqual(new["state"], "已确认")
            self.assertEqual((old["score"], old["stop"]), (new["score"], new["stop"]))
        x.right = False
        self.assertEqual(classify(x, self.cfg, True, shallow=True)["state"], "观察")
        x.right = True
        x.q120 = x.q250 = 0.1
        x.slope = 0.001
        self.assertEqual(classify(x, self.cfg, True, shallow=True)["track"], "A 震荡")
        x.draw = 0.07
        self.assertEqual(
            classify(x, self.cfg, True, shallow=True), classify(x, self.cfg, True)
        )

    def test_prior_study_filters_disabled_on_cost_and_lag(self):
        for v in ("双轨", "双倍成本", "延迟一日"):
            with patch("swing.sh_study.run_one", side_effect=RuntimeError) as call:
                with self.assertRaises(RuntimeError):
                    funds(
                        {"u": ({}, None, {}, {})},
                        self.cfg,
                        [],
                        v,
                        ("u",),
                        study09=True,
                        shallow=True,
                    )
                self.assertIsNone(call.call_args.kwargs["entry_filter"])
                self.assertTrue(call.call_args.kwargs["shallow"])

    def test_pool_has_no_future_listing_or_delisting_filter(self):
        rows = [
            dict(uid="sh600001", type="1", ipoDate="2005-01-01", outDate="2009-04-01")
        ]
        for props in [
            dict(uid="sh600002", ipoDate="2009-01-02"),
            dict(uid="sh600003", outDate="2008-11-30"),
            dict(uid="sh688001"),
        ]:
            rows.append(dict(rows[0], **props))
        self.assertEqual(universe(rows), {"sh600001": "沪主板"})

    def test_early_dividend_not_taxed_twice(self):
        uid = "sh600001"
        m = dict(kind="stock", board="沪主板", uid=uid)
        cfg = dict(self.cfg, early_sh=True, slippage=0, half_spread=0)
        self.assertEqual(fees(m, "buy", 10, 100, "2009-01-05", cfg), D("6"))
        b = Broker(10000, {uid: m}, cfg)
        bar = dict(open=10, close=10, low=10, high=10, ref=10, volume=10000)
        b.order(uid, "2009-01-05", "buy", 100, bar)
        b.action(uid, "2009-01-06", 0.2, 1, "2009-01-09")
        self.assertEqual(b.pending_cash, D(18))
        sale = b.order(uid, "2009-01-07", "sell", 100, bar)
        self.assertEqual(D(sale["estimated_dividend_tax"]), 0)

    def test_correlated_candidates_and_missing_alignment(self):
        a = {i: i % 5 / 100 for i in range(60)}
        self.assertIsNone(similarity(a, dict(list(a.items())[:39])))
        self.assertIsNone(similarity(a, dict.fromkeys(a, 0)))
        base = dict(
            uid="sh600001",
            name="甲",
            bar_ok=True,
            trade_ok=True,
            date="2026-12-25",
            state="已确认",
            track="B 趋势",
            liq=1e8,
            atr=0.3,
            price=10,
            trendline=9.9,
            stop=9,
        )
        r = dict(
            run="test",
            cut="",
            session=base["date"],
            next="2026-12-28",
            scan=[
                base,
                dict(base, uid="sh600002", name="乙"),
                dict(base, uid="sh600003", name="丙"),
            ],
        )
        x = make(
            self.root,
            r,
            dict(rows={}, at=""),
            "2026-12-25T19:30:00",
            0,
            False,
            history=lambda u: a
            if not u.endswith("3")
            else {i: -v for i, v in a.items()},
        )
        self.assertEqual([v["name"] for v in x["picks"]], ["甲", "丙"])
        self.assertEqual(x["repeated"], 1)

    def test_nav_source_code_and_order(self):
        x = dict(x=1700000000000, y=1.1, equityReturn=0.2, unitMoney="")

        def raw(rows):
            return (
                'var fS_code="270042";var fS_name="A";var Data_netWorthTrend='
                + json.dumps(rows)
                + ";"
            ).encode()

        self.assertEqual(len(parse(raw([x]), "270042")["rows"]), 1)
        for rows, code in [
            ([x], "006479"),
            ([x, x], "270042"),
            ([dict(x, y=-1)], "270042"),
        ]:
            with self.assertRaises(ValueError):
                parse(raw(rows), code)

    def test_nav_lag_non_overlap_and_future(self):
        rows = []
        price = 1
        for i in range(350):
            d = str(date(2021, 8, 1) + timedelta(days=i))
            r = 0.6 if i % 60 < 36 else -0.4
            price *= 1 + r / 100
            rows.append([d, price, r, ""])
        args = ("2022-01-01", "2022-06-30", 2, 0.005)
        report = window(rows, *args)
        self.assertGreater(report["count"], 0)
        for t in report["trades"]:
            self.assertEqual(
                (
                    date.fromisoformat(t["entry"])
                    - date.fromisoformat(t["confirmation"])
                ).days,
                2,
            )
            self.assertLessEqual(t["exit"], args[1])
        for a, b in zip(report["trades"], report["trades"][1:]):
            self.assertLess(a["exit"], b["signal"])
        self.assertEqual(window([r for r in rows if r[0] <= args[1]], *args), report)
        self.assertAlmostEqual(
            report["mean"] - window(rows, *args[:3], 0.01)["mean"], 0.005
        )
        rows[170][3] = "分红"
        self.assertGreater(window(rows, *args)["bad_days"], 0)

    def test_open_cannot_be_a_fill(self):
        f = pd.DataFrame(
            [
                dict(close=10, c=10, scale=1, volume=1, open=10),
                dict(close=11, c=11, scale=1, volume=1, open=9.8),
            ],
            index=["d", "e"],
        )
        p = dict(price=10, bounds=(9, 10), eligible=True)

        def status():
            return journal.mark_listed(f, p, "d", "e", 1)["status"]

        self.assertEqual(status(), "开盘在区间内")
        self.assertAlmostEqual(journal.mark_listed(f, p, "d", "e", 5)["change"], 0.1)
        f.loc["e", "open"] = 10.3
        self.assertIn("跳过", status())
        f.loc["e", "scale"] = 2
        self.assertIn("权益", status())
        f.loc["e", "volume"] = 0
        self.assertIn("待核", status())

    def test_first_daily_is_immutable_including_empty(self):
        db = connect(self.root / "journal.sqlite")
        self.addCleanup(db.close)
        days = ["2026-12-24", "2026-12-25", "2026-12-28"]
        with db:
            put(
                db,
                "calendar",
                "CN",
                days[0],
                dict(days=days),
                "test",
                days[0] + "T15:00:00",
            )

        def save(i, picks, time="19:30:00"):
            stamp = days[i] + "T" + time
            data = dict(
                session=days[i],
                created=stamp,
                forward=True,
                next=days[i + 1],
                run="run",
                picks=picks,
                notes=[],
            )
            report = dict(purpose="daily", cut=stamp, wm=mark(db), hash="test")
            return journal.record(self.root, db, data, report, dict(at=stamp, rows={}))

        self.assertFalse(save(0, [], "10:12:00"))
        self.assertFalse(save(0, [], "21:00:01"))
        self.assertTrue(
            save(0, [dict(uid="of270042", name="A", price="1", date=days[0])])
        )
        self.assertFalse(save(0, []))
        self.assertTrue(save(1, []))
        self.assertFalse(save(1, [{}]))
        s = journal.summary(self.root)
        self.assertEqual((s["days"], s["empty"], s["stats"]["净值未更新"]), (2, 1, 1))

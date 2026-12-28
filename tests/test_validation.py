import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import date
from swing.panel import (
    compact,
    cohort,
    trading_days,
    recent_cohort,
    status_blocks,
    TradeSeries,
)
from swing.market_status import universe, merge, START, END, SOURCE
from swing.panel_actions import parse
from swing.validation import intervals, assess, compare_prefix
from swing.disclosures import notices, alert_days, names, segments, covered
from swing.beijing import historical
from swing.attribution import closed
from swing.held_actions import applicable, needed
from swing.evidence import render, safe_url
from swing.rules import rule, D
from swing.store import connect, read, now, mark, put


class HistoricalEvidence(unittest.TestCase):
    def test_daily_view_does_not_rewrite_original_status(self):
        from swing.scan import Market
        from swing.delisting import apply_window

        d = "2024-06-04"
        u = "sh600647"
        with self.db:
            put(
                self.db,
                "status_history",
                u,
                START,
                dict(end=END, values=[[d, 10, 10, 0, 0]]),
                SOURCE,
            )
            put(
                self.db,
                "delist_window",
                u,
                "2024-06-03",
                dict(end="2024-07-03", url="原文"),
                "整理期",
            )
        cache = Market(self.db, now(), mark(self.db))
        raw = trading_days(
            read(self.db, "status_history", now(), u), cache.trade[u], START, END
        )
        self.assertEqual(raw[d]["status"], "正常")
        apply_window(raw, cache.exit_windows[u])
        self.assertEqual(raw[d]["status"], "退市整理")
        self.assertEqual(cache.trade[u][-1]["status"], "正常")

    def test_actual_dividend_not_reduced_to_price_basis(self):
        from swing.held_actions import price_basis, with_basis

        bases = price_basis()
        self.assertEqual(len(bases), 23)
        bonus = bases["sh688095", "2023-06-21"]
        self.assertEqual((bonus["cash"], bonus["ratio"]), (0.5, 1.4))
        self.assertEqual((bonus["price_cash"], bonus["price_ratio"]), (0.4775, 1.382))
        d = "2024-06-19"
        history = {
            "2024-06-18": dict(close=37.1, halt=False),
            d: dict(ref=36.46, halt=False, status="正常"),
        }
        a = dict(cash=0.65, ratio=1, pay=d)
        self.assertEqual(applicable(d, a, history), "与除权参考价不符")
        m = with_basis("sh601567", d, a, bases)
        self.assertEqual(m["cash"], 0.65)
        self.assertEqual(m["price_cash"], 0.6447)
        self.assertEqual(applicable(d, m, history), "匹配")
        self.assertNotIn(
            "price_cash", with_basis("sh601567", d, dict(a, cash=0.6), bases)
        )

    def test_delisting_not_interchangeable_with_st(self):
        from swing.delisting import apply_window

        days = {
            d: dict(status="正常", halt=False)
            for d in ("2024-05-31", "2024-06-03", "2024-06-04", "2024-07-11")
        }
        days["2024-06-05"] = dict(status="冲突", halt=True)
        apply_window(days, dict(day="2024-06-03", end="2024-07-03", url="原文"))
        self.assertEqual(days["2024-05-31"]["status"], "正常")
        self.assertEqual(days["2024-06-03"]["status"], "退市整理")
        self.assertTrue(days["2024-06-03"]["halt"])
        self.assertEqual(days["2024-06-04"]["status"], "退市整理")
        self.assertFalse(days["2024-06-04"]["halt"])
        self.assertEqual(days["2024-06-05"]["status"], "冲突")
        self.assertNotIn("2024-06-06", days)
        self.assertEqual(days["2024-07-11"]["status"], "正常")

    def test_held_action_requires_reference_and_payment(self):
        d = "2024-07-03"
        event = dict(uid="sh603090", day=d, side="核对")
        report = {
            "results": {
                "双轨": {
                    "orders": [
                        event,
                        event,
                        dict(event, uid="bj920058"),
                        dict(event, uid="sh510300"),
                    ]
                }
            }
        }
        self.assertEqual(needed(report), {("sh603090", d)})
        history = {
            "2024-07-02": dict(close=12.2, halt=False),
            d: dict(ref=10, halt=False, status="正常"),
        }
        action = dict(cash=0.2, ratio=1.2, pay="2024-07-04", stock_day="2024-07-05")
        self.assertEqual(applicable(d, action, history), "匹配")
        self.assertEqual(applicable(d, dict(action, pay=""), history), "缺派息日")
        self.assertEqual(
            applicable(d, dict(action, stock_day=""), history), "送转上市日期待核"
        )
        self.assertEqual(
            applicable(d, dict(action, cash=0.3), history), "与除权参考价不符"
        )
        self.assertEqual(
            applicable(d, action, history, dict(action, verified=True)), "已有核验"
        )
        self.assertEqual(
            applicable(d, action, history, dict(action, cash=0.3)), "权益记录不一致"
        )

    def test_market_state_archive_and_watermark(self):
        common = dict(type="1", ipoDate="2018-01-01", outDate="")
        rows = [
            dict(common, uid="sh603268", outDate="2024-06-07"),
            dict(common, uid="sh689009"),
            dict(common, uid="bj920478"),
            dict(common, uid="sz300100", outDate="2021-12-31"),
        ]
        ids = universe(rows)
        self.assertEqual(ids, {"sh603268"})
        stage = connect(self.dir / "分批缓存.sqlite")
        self.addCleanup(stage.close)
        values = [["2022-01-04", 10, 10.51, 0, 0], ["2022-01-05", 10.51, 10.51, 1, 1]]
        with stage:
            put(
                stage,
                "status_history",
                "sh603268",
                START,
                dict(end=END, values=values),
                SOURCE,
            )
        wm = mark(self.db)
        self.assertEqual(merge(self.db, stage, ids), 1)
        self.assertEqual(merge(self.db, stage, ids), 0)
        self.assertEqual(list(status_blocks(self.db, now(), wm)), [])
        wm = mark(self.db)
        with self.db:
            put(
                self.db,
                "status_history",
                "sh603268",
                START,
                dict(end=END, values=values[:1]),
                SOURCE,
            )
        self.assertEqual(
            list(status_blocks(self.db, now(), wm, True))[0]["values"], values[-1:]
        )
        self.assertEqual(
            list(status_blocks(self.db, now(), mark(self.db)))[0]["values"], values[:1]
        )

    def test_compact_series_preserves_halts_limits_and_gaps(self):
        standard = dict(ref=10.94, close=11.02, status="正常", halt=False)
        rows = {
            "d1": standard,
            "d2": dict(standard, status="ST", halt=True),
            "d3": dict(standard, up=12.03, down=9.85),
            "d4": dict(standard, halt=True, status="冲突"),
        }
        packed = TradeSeries({d: i for i, d in enumerate([*rows, "d5"])}, rows)
        for key in [*rows, "d5", "d6"]:
            self.assertEqual(packed.get(key), rows.get(key))
        self.assertEqual(packed.get("d5", {}), {})

    def test_page_limit_and_contiguous_windows(self):
        whole = dict(
            start="2021-01-01", day="2021-12-31", keyword="减持计划", rows=6000
        )

        def has(batches):
            return covered(batches, "减持计划", "2021-01-01", "2021-12-31")

        self.assertFalse(has([whole]))
        left = dict(whole, day="2021-06-30", rows=2000)
        right = dict(whole, start="2021-07-02", rows=1500)
        self.assertFalse(has([left, right, whole]))
        self.assertTrue(has([dict(right, start="2021-07-01"), left, whole]))

    def test_conflicting_status_stops_execution(self):
        day = "2022-01-05"
        block = dict(
            day="2022-01-01",
            end="2022-12-31",
            source="样本",
            values=[[day, 10, 10.5, 1, 0], ["2022-01-06", 10.5, 10, 0, 0]],
        )
        line = dict(day=day, status="正常", halt=False, close=10.5, ref=10)
        merged = trading_days([block], [line], "2022-01-01", day)
        self.assertEqual(list(merged), [day])
        self.assertTrue(merged[day]["halt"])
        self.assertEqual(merged[day]["status"], "冲突")
        manual = trading_days([block], [dict(line, verified=True)], day, day)
        self.assertEqual(manual[day]["status"], "正常")
        self.assertFalse(manual[day]["halt"])

    def test_recent_sample_keeps_later_delistings(self):
        common = dict(type="1", ipoDate="2015-10-10", outDate="")
        rows = [
            dict(common, uid="sz000001", outDate="2021-12-31"),
            dict(common, uid="sh600001", outDate="2022-05-04"),
            dict(common, uid="sh688001", ipoDate="2020-06-12"),
        ]
        self.assertEqual(
            recent_cohort(rows), {"sh600001": "沪主板", "sh688001": "科创板"}
        )

    def test_prefix_checks_values_and_events(self):
        prefix = dict(
            curve=[dict(day="2020-12-31", equity=100)],
            orders=[dict(day="2020-12-31", qty=10)],
        )
        full = dict(prefix, curve=prefix["curve"] + [dict(day="2021-01-04", equity=98)])
        self.assertEqual(compare_prefix(full, prefix, "2020-12-31")["events"], 1)
        with self.assertRaisesRegex(ValueError, "orders"):
            compare_prefix(dict(full, orders=[]), prefix, "2020-12-31")
        with self.assertRaisesRegex(ValueError, "curve"):
            compare_prefix(dict(full, curve=[]), prefix, "2020-12-31")

    def setUp(self):
        t = TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.db = connect(self.dir / "库.sqlite")
        self.addCleanup(self.db.close)

    def test_frozen_cohort_is_order_independent(self):
        rs = [
            dict(uid=f"sz000{i:03d}", type="1", ipoDate="2010-01-01", outDate="")
            for i in range(100)
        ]
        sample = cohort(rs)
        self.assertEqual(len(sample), 50)
        for r in rs:
            r["outDate"] = "2019-06-01"
        self.assertEqual(cohort(reversed(rs)), sample)
        self.assertFalse(
            cohort(
                [dict(rs[0], ipoDate="2016-01-05"), dict(rs[1], outDate="2015-12-31")]
            )
        )

    def test_status_requires_identity_and_price_basis(self):
        r = dict(
            code="sz.300001",
            date="2020-08-20",
            preclose="10",
            close="10.5",
            tradestatus="1",
            isST="1",
            adjustflag="3",
        )

        def check(records):
            return compact(records, "sz300001", "2020-01-01", "2020-12-31")

        self.assertEqual(check([r]), [["2020-08-20", 10, 10.5, 1, 0]])
        self.assertEqual(check([dict(r, tradestatus="0", close="")])[0][-1], 1)
        for data in (
            [r, r],
            [dict(r, code="sz.300002")],
            [dict(r, isST="")],
            [dict(r, adjustflag="1")],
            [dict(r, close="nan")],
        ):
            with self.assertRaises(ValueError):
                check(data)

    def test_old_id_and_board_change(self):
        self.assertEqual(historical("920010", "2025-10-08"), "831010")
        self.assertEqual(historical("920010", "2025-10-09"), "920010")
        m = dict(board="创业板", kind="stock", uid="sz300001")
        self.assertEqual(rule(m, "2020-08-21")["pct"], 0.10)
        self.assertEqual(rule(m, "2020-08-21", "ST")["pct"], 0.05)
        self.assertEqual(rule(m, "2020-08-24", "ST")["pct"], 0.20)
        self.assertIsNone(rule(m, "2020-08-24", age=3)["pct"])
        self.assertEqual(
            rule(dict(m, uid="sz300216"), "2020-08-24", "退市整理")["pct"], 0.10
        )

    def test_day_precision_revisions(self):
        link = "http://www.cninfo.com.cn/new/disclosure/detail?announcementId=101"
        row = {
            "代码": "300001",
            "公告时间": "2020-12-31",
            "公告标题": "收到<em>立案告知书</em>",
            "公告链接": link,
        }

        def add(r):
            return notices(
                self.db, [r], {"300001": "sz300001"}, "2020-01-01", "2021-02-28", "测试"
            )

        self.assertEqual(add(row), 1)
        self.assertEqual(add(row), 0)
        frozen = mark(self.db)
        self.assertEqual(add(dict(row, 公告标题="更正公告")), 1)
        old = read(self.db, "event", now(), wm=frozen)
        self.assertEqual(old[0]["title"], "收到立案告知书")
        self.assertFalse(read(self.db, "event", "2021-01-01T21:00:00"))
        alerts = alert_days(old, {"sz300001"})["sz300001"]
        self.assertEqual(
            (min(alerts), max(alerts), len(alerts)), ("2021-01-01", "2021-01-30", 30)
        )
        self.assertFalse(alert_days(read(self.db, "event", now()), {"sz300001"}))
        with self.assertRaises(ValueError):
            add(dict(row, 公告时间="2019-12-29"))

    def test_risk_names_and_evidence(self):
        r = {
            "证券代码": "000123",
            "变更前简称": "测试",
            "变更后简称": "*ST测试",
            "变更日期": "2019-01-02",
        }
        self.assertEqual(names(self.db, [r, r]), 1)
        self.assertTrue(read(self.db, "event", now())[0]["risk_name"])
        page = render(self.db, self.dir / "风险.html")
        self.assertIn("历史风险证据", page.read_text("utf8"))
        self.assertFalse(safe_url("javascript:alert(1)"))
        self.assertFalse(safe_url("https://www.cninfo.com.cn.evil.test/"))
        a, b = segments(date(2020, 1, 1), date(2020, 12, 31))
        self.assertEqual((b[0] - a[1]).days, 1)

    def test_action_and_trade_attribution(self):
        evt = dict(
            code="sz.300001",
            dividOperateDate="2020-05-06",
            dividCashPsBeforeTax="0.2",
            dividStocksPs="0",
            dividReserveToStockPs="0.5",
            dividPayDate="2020-05-06",
            dividStockMarketDate="2020-05-07",
            dividPlanDate="2020-04-28",
            dividCashStock="10转5派2",
        )
        d, a = parse(evt, "sz300001", 2020)
        self.assertEqual((d, a["ratio"], a["cash"]), ("2020-05-06", 1.5, 0.2))
        with self.assertRaises(ValueError):
            parse(dict(evt, dividPayDate="2020-03-01"), "sz300001", 2020)
        buy = dict(
            uid="S",
            side="buy",
            qty=100,
            price="10",
            fee="5",
            day="2020-05-05",
            signal="2020-04-30",
            track="A",
        )
        sell = dict(
            buy,
            side="sell",
            qty=150,
            price="7",
            fee="6",
            day="2020-05-07",
            trigger="止损",
            hold=2,
            left=0,
        )
        rec = closed(
            [
                buy,
                dict(uid="S", side="权益", dividend="20"),
                dict(uid="S", side="派息到账"),
                sell,
            ]
        )
        self.assertEqual((rec[0]["pnl"], rec[0]["fee"]), (D(59), D(11)))

    def test_paired_resampling_and_gates(self):
        series = [dict(day=i, equity=100 + i) for i in range(220)]
        self.assertEqual(intervals(series, series), [0, 0])
        with self.assertRaises(ValueError):
            intervals(series, series[1:])
        a = dict(net=0.12, drawdown=-0.08, days=220, holding=[10] * 30)
        b = dict(a, net=0.1, drawdown=-0.1)
        self.assertTrue(all(assess(a, [b]).values()))
        self.assertFalse(assess(dict(a, holding=[]), [b])["样本"])
        self.assertFalse(assess(a, [b, dict(b, net=0.15)])["防守"])

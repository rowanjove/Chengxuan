from pathlib import Path
import unittest
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
from datetime import date

import pandas as pd
from swing.store import connect, read, now, put
from swing.data import universe
from swing.catalog import catalog
from swing.sh_panel import cohort
from swing.sh_study import allow, selected, settings, frozen_config, halted_cash, CHECKS
from swing.sh_report import html
from swing.sh_rights import parse
from swing.validation import state_summary


class Study(unittest.TestCase):
    def test_frozen(self):
        self.assertEqual(frozen_config()["capital"], 2000000)
        with TemporaryDirectory() as tmp, patch("swing.validation.ROOT", Path(tmp)):
            with self.assertRaisesRegex(ValueError, "预登记"):
                settings()
            path = Path(tmp) / "docs/冻结方案-0.5.md"
            path.parent.mkdir()
            path.write_text("changed", encoding="utf8")
            with self.assertRaisesRegex(ValueError, "变动|变化"):
                settings()
        self.assertTrue(allow("A 震荡", 10, 10))
        self.assertFalse(allow("A 震荡", 9.99, 10))
        self.assertFalse(allow("A 震荡", float("nan"), 10))
        self.assertTrue(allow("B 趋势", 10, 11))

    def test_filter_keeps_baseline(self):
        t = dict(index=[0, 1], ma60=[1, 4], ma120=[2, 2])
        signals = {0: [("sh600000", "A 震荡"), ("sh600000", "B 趋势")]}
        data = (["d"], {}, {"sh600000": t}, signals)
        for k in CHECKS:
            self.assertEqual(selected(data, k)[3][0], [("sh600000", "B 趋势")])
        self.assertEqual(len(selected(data, "双轨")[3][0]), 2)

    def test_cohort_preserves_delisting(self):
        r = dict(type="1", ipoDate="2011-01-01", outDate="2017-01-01")
        a = [dict(r, uid=u) for u in ["sh600001", "sz000001", "bj920001", "sh510300"]]
        a.extend(
            [
                dict(r, uid="sh600003", outDate="2015-12-31"),
                dict(r, uid="sh600004", ipoDate="2017-01-01"),
            ]
        )
        self.assertEqual(cohort(a), {"sh600001": "沪主板"})

    def test_halt_adjustment(self):
        days = ["2026-06-25", "2026-06-26", "2026-06-29"]
        t = dict(
            index=[0, -1, 1],
            close=[46.82, 55.88],
            scale=[1, 46.82 / 46.57],
            trade={
                days[0]: dict(close=46.82),
                days[1]: dict(halt=True, ref=46.57, close=46.57),
            },
            actions={},
        )
        act = dict(ratio=1, cash=0.25, pay=days[1])
        halted_cash(t, days, days[1], dict(act, cash=0.50))
        self.assertFalse(t["actions"])
        halted_cash(t, days, days[1], act)
        self.assertEqual(t["actions"][days[1]]["halt_ref"], 46.57)
        self.assertEqual(t["settled_scales"], {days[2]})
        self.assertNotIn(days[2], t["actions"])

    def test_payout(self):
        r = {
            "除权日": date(2025, 1, 3),
            "转增比例": 4,
            "送股比例": float("nan"),
            "派息比例": 1.5,
            "派息日": date(2025, 1, 3),
            "股份到账日": None,
            "实施方案公告日期": date(2024, 12, 30),
            "实施方案分红说明": "测试",
        }
        d, a = parse(r)
        self.assertEqual((d, a["cash"], a["ratio"]), ("2025-01-03", 0.15, 1.4))
        with self.assertRaises(ValueError):
            parse(dict(r, 派息日=date(2025, 1, 2)))

    def test_html_escape(self):
        s = html("# 标题\n\n|<script>|\n|---|\n|未通过|")
        self.assertNotIn("<script>", s)
        self.assertIn("&lt;script&gt;", s)

    def test_scoped_universe_and_versioned_checks(self):
        with TemporaryDirectory() as td:
            db = connect(Path(td) / "live.sqlite")
            try:
                sh = Mock(
                    return_value=pd.DataFrame(
                        [
                            {
                                "证券代码": "600036",
                                "证券简称": "招商银行",
                                "上市日期": "2002-04-09",
                            }
                        ]
                    )
                )
                ak = SimpleNamespace(
                    stock_info_sh_name_code=sh,
                    stock_info_sz_name_code=Mock(),
                    stock_info_bj_name_code=Mock(),
                    fund_etf_category_sina=lambda **kw: pd.DataFrame(
                        [
                            {"代码": "sh510050", "名称": "上证50"},
                            {"代码": "sz159999", "名称": "深市"},
                            {"代码": "sh588000", "名称": "科创50"},
                            {"代码": "sh511150", "名称": "科创债"},
                            {"代码": "sh510999", "名称": "双创ETF"},
                        ]
                    ),
                )
                universe(db, ak, lambda label, fn: fn(), "2025-01-02", sh_only=True)
                sh.assert_called_once_with()
                ak.stock_info_bj_name_code.assert_not_called()
                ak.stock_info_sz_name_code.assert_not_called()
                self.assertEqual(
                    {r["uid"] for r in read(db, "meta", now())},
                    {"sh600036", "sh510050"},
                )
                names = [
                    dict(基金代码=x, 基金简称="示例C", 基金类型="指数型-股票")
                    for x in ["510050", "159999", "000001"]
                ]
                catalog(db, names, [], sh_only=True)
                self.assertEqual(
                    [r["uid"] for r in read(db, "category", now())], ["sh510050"]
                )
                with db:
                    for year in ("2016", "2019"):
                        put(
                            db,
                            "panel_div_check",
                            "sh600036",
                            year + "-01-01",
                            {},
                            "fixture",
                        )
                self.assertEqual(
                    state_summary(db, now(), 999, {"sh600036"})["查询年度数"], 1
                )
            finally:
                db.close()

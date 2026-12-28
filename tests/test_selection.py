from pathlib import Path
import json
import unittest
from tempfile import TemporaryDirectory
from unittest.mock import patch
from swing.home import Home, watch
from swing.selection import FILE, fund_rows, add_nav_only, periods, nav_history
from swing.store import atomic, config, encode, now


class Selection(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.names = [
            dict(基金代码=code, 基金类型="指数型-海外股票", 基金简称=name)
            for code, name in [
                ("006479", "广发纳指100ETF联接人民币(QDII)C"),
                ("270042", "广发纳指100ETF联接人民币(QDII)A"),
                ("001001", "指数联接C(美元)"),
                ("001002", "科创指数A"),
                ("001003", "纳斯达克100指数C(人民币)"),
            ]
        ]
        ranks = [
            dict(
                r,
                日期="2024-07-01",
                单位净值=1.2,
                日增长率=0.2,
                近1月=-1.4,
                近3月=2,
                近1年=11,
            )
            for r in self.names
        ]
        self.rows = fund_rows(
            self.names,
            ranks,
            [dict(基金代码="006479", 申购状态="限大额", 日累计限定金额=100)],
            now(),
        )
        atomic(self.root / FILE, encode(dict(rows=self.rows, at=now(), stock={})))

    def test_filters_and_search(self):
        self.assertEqual(set(self.rows), {"of270042", "of006479", "of001003"})
        app = Home(self.root)
        self.assertEqual(app.request("/search", dict(q="广发纳斯达克100"))["total"], 2)
        self.assertEqual(
            app.request("/search", dict(q="006479"))["items"][0]["quota"], 100
        )
        self.assertEqual(app.request("/search", dict(q="科创"))["total"], 0)
        self.assertTrue(app.request("/pool", {})["items"])
        with self.assertRaises(ValueError):
            app.request("/watch", dict(action="add", uid="of001002"))

    def test_missing_rank(self):
        self.rows.pop("of001003")
        add_nav_only(
            self.rows,
            self.names,
            [
                {
                    **self.names[-1],
                    "2024-07-02-单位净值": "",
                    "2024-07-01-单位净值": "1.3",
                    "日增长率": "2",
                }
            ],
            [],
            now(),
        )
        row = self.rows["of001003"]
        self.assertIsNone(row["month"])
        self.assertIsNone(row["pct"])
        self.assertEqual(row["date"], "2024-07-01")
        self.assertEqual(row["price"], 1.3)

    @patch("swing.quotes.fetch", return_value={})
    def test_fund_persistence_no_quotes(self, send):
        app = Home(self.root)
        for u in ["sh600519", "of006479"]:
            app.request("/watch", dict(action="add", uid=u, paused=True))
        cards = Home(self.root).request("/data", {})["cards"]
        self.assertEqual(cards[0]["nav"]["price"], 1.2)
        self.assertIsNone(cards[0]["quote"])
        self.assertNotIn("of006479", send.call_args.args[0])
        self.assertEqual(watch(config(self.root), self.root), ["sh600519"])
        self.assertEqual([r["uid"] for r in cards], ["of006479", "sh600519"])

    @patch("swing.selection.requests.get")
    def test_nav_history_json_only(self, get):
        get.return_value.content = (
            b'var Data_netWorthTrend = [{"x":1704067200000,"y":1.1}];'
        )
        row = self.rows["of006479"]
        values = nav_history(self.root, "of006479", row, True)["rows"]
        self.assertEqual([x[2] for x in values], [1.1, 1.2])
        self.assertEqual(nav_history(self.root, "of006479", row, False)["rows"], values)
        get.assert_called_once()
        self.assertTrue(
            json.loads((self.root / "local/charts/of006479.json").read_text())
        )

    def test_month_end_fallback(self):
        self.assertEqual(
            periods([20231229, 20240229, 20240331], [8, 10, 11]),
            dict(month=10, quarter=37.5),
        )
        self.assertEqual(periods(["2024-01-02", "2024-03-31"], [10, 12]), {})

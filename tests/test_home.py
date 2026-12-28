import json
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.request import ProxyHandler, Request, build_opener
from urllib.error import HTTPError

from swing.home import Home, make_server, personal, WATCH_FILE
from swing.quotes import QuoteCache, freshness, phase, parse, fetch
from swing.store import config, atomic

STAMP = "2026-12-25T09:35:10"
U = "sh600519"


def tencent():
    f = [""] * 62
    f[1:6] = ["贵州茅台", "600519", "11", "10", "10.5"]
    f[30] = "20261225093505"
    f[33:36] = ["11", "10", "11/100/1050"]
    f[61] = "GP-A"
    return 'v_sh600519="' + "~".join(f) + '";'


def sina():
    f = [""] * 33
    f[:6] = ["贵州茅台", "10.5", "10", "11", "11", "10"]
    f[9] = "1050"
    f[30:32] = ["2026-12-25", "09:35:06"]
    return 'var hq_str_sh600519="' + ",".join(f) + '";'


class QuotesTest(unittest.TestCase):
    def test_parse(self):
        for source, raw in [("腾讯", tencent()), ("新浪", sina())]:
            q = parse(raw, [U], source, STAMP)[U]
            self.assertEqual((q["price"], q["pct"], q["amount"]), (11, 10, 1050))
            self.assertEqual(parse(raw, [], source, STAMP), {})
            self.assertEqual(parse(raw.replace("1050", "NaN"), [U], source, STAMP), {})
            self.assertEqual(parse(raw, [U], source, "2026-12-25T09:00:00"), {})
            self.assertEqual(parse(raw[:20], [U], source, STAMP), {})

    @patch("swing.quotes.requests.get")
    def test_fallback_and_no_rollback(self, get):
        from types import SimpleNamespace

        def resp(raw):
            return SimpleNamespace(status_code=200, content=raw.encode("gb18030"))

        get.side_effect = [resp(""), resp(sina()), resp(tencent()), resp("")]
        good = fetch([U, "sz000001", "bj920001"], STAMP)
        self.assertEqual(good[U]["source"], "新浪")
        self.assertEqual(fetch([U], STAMP, good), {})
        for call in get.call_args_list:
            self.assertTrue(call.args[0].endswith("=" + U))

    def test_hours(self):
        cal = ["2026-12-23", "2026-12-25", "2026-12-28"]
        for clock in ["09:15", "09:29", "11:30", "13:00", "14:59"]:
            self.assertTrue(phase("2026-12-25T" + clock, cal)[1])
        for clock in ["09:14", "11:31", "12:59", "15:01"]:
            self.assertFalse(phase("2026-12-25T" + clock, cal)[1])
        self.assertFalse(phase("2026-12-24T10:00", cal)[1])
        self.assertFalse(phase("2026-12-27T10:00", [])[1])
        self.assertIn("待核", phase(STAMP, [])[0])

    @patch("swing.quotes.fetch")
    def test_polling(self, send):
        cache = QuoteCache()
        row = parse(tencent(), [U], "腾讯", STAMP)
        send.side_effect = [row, row, {}, row, row]
        with patch(
            "swing.quotes.time.monotonic", side_effect=[0, 5, 10, 20, 30, 31, 61, 331]
        ):
            for active, manual, hit in [
                (True, False, True),
                (True, False, False),
                (True, False, True),
                (True, False, False),
                (True, False, False),
                (True, True, True),
                (False, False, False),
                (False, False, True),
            ]:
                self.assertEqual(cache.refresh([U], STAMP, active, manual), hit)
                if send.call_count == 3:
                    self.assertNotIn(U, cache.ok)
                    self.assertEqual(cache.values, row)
        self.assertEqual(send.call_count, 5)
        q = row[U]
        self.assertEqual(freshness(q, STAMP, True, True, None), "盘中")
        self.assertEqual(freshness(q, STAMP, True, False, None), "缓存")
        self.assertEqual(freshness(q, "2026-12-25T10:00:00", True, True, None), "延迟")
        self.assertEqual(freshness(q, "2026-12-25T15:10:00", False, True, None), "延迟")
        self.assertEqual(
            freshness(q, "2026-12-28T15:10:00", False, True, "2026-12-28"), "旧行情"
        )


class HomeTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = Home(self.root)

    @patch("swing.quotes.fetch")
    def test_manage_and_restart(self, send):
        def edit(action, uid=None):
            return self.home.request(
                "/watch", dict(action=action, uid=uid, paused=True)
            )

        initial = self.home.request("/data", dict(paused=True))
        self.assertEqual(len(initial["examples"]), 8)
        self.assertEqual(len(initial["cards"]), 0)
        self.assertFalse((self.root / WATCH_FILE).exists())
        edit("add", U)
        edit("add", U)
        edit("add", "sh510300")
        edit("pin", "sh510300")
        self.home = Home(self.root)
        data = self.home.request("/data", dict(paused=True))
        self.assertEqual([c["uid"] for c in data["cards"]], ["sh510300", U])
        self.assertFalse(data["examples"])
        with self.assertRaises(ValueError):
            edit("clear-sample")
        for u in [
            "sh688981",
            "sh689009",
            "sh588000",
            "sh589000",
            "bj920001",
            "sz000001",
            "sh000001",
            "sh6005０１",
            "../sh600519",
        ]:
            with self.assertRaises(ValueError):
                edit("add", u)
        edit("remove", U)
        cfg = personal(config(self.root), self.root)
        self.assertIn("sz000001", cfg["watch"])
        self.assertNotIn(U, cfg["watch"])
        self.assertIn("sh510300", cfg["watch"])
        send.assert_not_called()

    @patch("swing.quotes.fetch", return_value={})
    def test_offline(self, send):
        atomic(self.home.store, json.dumps(parse(tencent(), [U], "腾讯", STAMP)))
        app = Home(self.root)
        data = app.request("/data", {})
        self.assertEqual(data["examples"][0]["tag"], "缓存")
        self.assertEqual(data["examples"][1]["tag"], "暂无报价")
        self.assertFalse((self.root / WATCH_FILE).exists())
        with self.assertRaises(ValueError):
            app.request("/watch", dict(action="add", uid="sh500001"))
        self.assertFalse((self.root / WATCH_FILE).exists())

    def test_hidden_legacy(self):
        file = self.root / WATCH_FILE
        atomic(file, json.dumps(["sh688981", "sh588000", "sh511150", U]))
        data = self.home.request("/data", dict(paused=True))
        self.assertEqual([c["uid"] for c in data["cards"]], [U])
        for term in ("688981", "科创", "双创", "588000", "511150"):
            self.assertFalse(self.home.request("/search", dict(q=term))["items"])
        self.home.request("/watch", dict(action="remove", uid=U, paused=True))
        self.assertEqual(
            json.loads(file.read_text()), ["sh688981", "sh588000", "sh511150"]
        )
        with self.assertRaises(ValueError):
            self.home.request("/chart", dict(uid="sh688981"))

    def test_chart_data(self):
        from swing.desk import validate_rows

        row = ["2026-12-25", 10, 11, 12, 9, 123]
        self.assertEqual(validate_rows([row], STAMP)[0][-1], 12300)
        for bad in [
            [row, row],
            [["2026-12-26", 10, 11, 12, 9, 123]],
            [[row[0], 10, 11, 10, 8, 123]],
            [[row[0], 10, 11, 12, 8, "NaN"]],
        ]:
            with self.assertRaises(ValueError):
                validate_rows(bad, STAMP)

    @patch("swing.routine.execute")
    def test_update(self, run):
        from swing.desk import Update
        from swing.store import ROOT

        task = Update(ROOT)
        run.return_value = dict(state="done", message="完成", at=STAMP)
        task.run()
        self.assertEqual(task.status["state"], "done")
        run.assert_called_once_with(ROOT)
        run.side_effect = OSError
        task.run()
        self.assertEqual(task.status["state"], "error")
        self.assertEqual(run.call_count, 2)

    def test_late_view_is_separate_from_daily(self):
        from contextlib import closing
        from swing.demo import seed
        from swing.report import render
        from swing.store import connect

        with closing(connect(self.root / "late.sqlite")) as db:
            cfg = dict(seed(db), late_view=True)
            page = render(db, cfg, "2026-06-26T22:15:00", self.root, demo=True)
            self.assertEqual(page.name, "日报.html")
            self.assertIn("晚间补充数据", page.read_text("utf8"))
            result = json.loads(
                db.execute(
                    "SELECT result FROM runs ORDER BY rowid DESC LIMIT 1"
                ).fetchone()[0]
            )
            self.assertEqual(result["purpose"], "late_view")
            self.assertTrue(result["rows"])
            self.assertEqual(result["eligible"], 0)
            self.assertTrue(all(not r["qty"] for r in result["rows"]))

    def test_local_post_only(self):
        with make_server(self.home) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            url = "http://" + server.address
            client = build_opener(ProxyHandler({}))
            try:
                for origin, token, status in [
                    (url, "bad", 403),
                    ("https://other.example", self.home.token, 403),
                    (url, self.home.token, 200),
                ]:
                    req = Request(
                        url + "/data",
                        b'{"paused":true}',
                        headers={"X-Home": token, "Origin": origin},
                    )
                    try:
                        with client.open(req, timeout=4) as res:
                            self.assertEqual(res.status, status)
                            self.assertEqual(len(json.load(res)["examples"]), 8)
                    except HTTPError as exc:
                        with exc:
                            self.assertEqual(exc.code, status)
                            self.assertEqual(json.load(exc), {})
            finally:
                server.shutdown()
                thread.join(3)

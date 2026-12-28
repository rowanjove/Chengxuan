import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from swing.desk import adjusted_rows
from swing.store import connect, now, put


class Chart101Test(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = connect(Path(self.temp.name) / "live.sqlite")
        self.addCleanup(self.db.close)
        self.rows = [
            ["2026-01-01", 10, 10, 10, 10, 100],
            ["2026-01-02", 5, 5, 5, 5, 100],
            ["2026-01-03", 5.5, 5.5, 5.5, 5.5, 100],
        ]

    def add_adjustment(self, points):
        put(
            self.db,
            "adjustment",
            "sh600519",
            "1900-01-01",
            {"points": points},
            "新浪 qfq-factor",
            now(),
        )

    def test_qfq_uses_box_scale_and_latest_price_anchor(self):
        self.add_adjustment([["2026-01-02", 0.5, 0]])
        rows, meta = adjusted_rows(self.db, "sh600519", now(), self.rows)
        self.assertTrue(meta["available"])
        self.assertAlmostEqual(rows[-1][2], self.rows[-1][2])
        self.assertAlmostEqual(rows[0][2], 5)
        self.assertEqual(rows[0][5], self.rows[0][5])

    def test_missing_basis_keeps_raw(self):
        rows, meta = adjusted_rows(self.db, "sh600519", now(), self.rows)
        self.assertFalse(meta["available"])
        self.assertEqual(rows, [])
        self.assertIn("不复权", meta["reason"])

    def test_conflicting_factor_points_are_not_labeled_adjusted(self):
        self.add_adjustment([["2026-01-02", 2, 0], ["2026-01-02", 3, 0]])
        rows, meta = adjusted_rows(self.db, "sh600519", now(), self.rows)
        self.assertFalse(meta["available"])
        self.assertEqual(rows, [])
        self.assertIn("冲突", meta["reason"])

    def test_unmatched_paydate_keeps_raw(self):
        self.add_adjustment([["2026-01-02", 0.5, 0]])
        put(
            self.db,
            "action",
            "sh600519",
            "2026-01-02",
            {"ratio": 1, "cash": 1},
            "公告",
            now(),
        )
        put(
            self.db,
            "paydate",
            "sh600519",
            "2026-01-02",
            {"matched": False},
            "核对",
            now(),
        )
        rows, meta = adjusted_rows(self.db, "sh600519", now(), self.rows)
        self.assertFalse(meta["available"])
        self.assertEqual(rows, [])
        self.assertIn("付款日", meta["reason"])

    def test_untrusted_source_keeps_raw(self):
        put(
            self.db,
            "adjustment",
            "sh600519",
            "1900-01-01",
            {"points": [["2026-01-02", 2, 0]]},
            "未核来源",
            now(),
        )
        rows, meta = adjusted_rows(self.db, "sh600519", now(), self.rows)
        self.assertFalse(meta["available"])
        self.assertEqual(rows, [])
        self.assertIn("来源", meta["reason"])


if __name__ == "__main__":
    unittest.main()

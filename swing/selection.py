"""只读选品数据。场外基金净值与行情、撮合、前向验证相互隔离。"""

import calendar
import json
import math
import re
import subprocess
import sys
import threading
import time
from bisect import bisect_right
from datetime import date, datetime
from contextlib import suppress

import requests
from .store import ROOT, TZ, now, atomic, encode

SEED = {
    "of270042": "广发纳指100ETF联接人民币(QDII)A",
    "of006479": "广发纳指100ETF联接人民币(QDII)C",
}
FILE = "local/fund-desk.json"


def normalized(s):
    return (
        re.sub(r"[\s（）()·-]", "", s.lower())
        .replace("纳斯达克", "纳指")
        .replace("nasdaq", "纳指")
        .replace("标普指数", "标普")
        .replace("纳指etf", "纳指100etf")
    )


def number(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (ValueError, TypeError):
        return None


def periods(days, close):
    """自然月对应日或此前最近一周内的收盘价。没有可用起点则留空。"""
    if len(days) < 2:
        return {}

    def iso(i):
        s = str(days[i]).replace("-", "")
        return date(int(s[:4]), int(s[4:6]), int(s[6:8]))

    end = iso(-1)
    result = {}
    for m, field in ((1, "month"), (3, "quarter")):
        y, k = divmod(end.year * 12 + end.month - 1 - m, 12)
        target = date(y, k + 1, min(end.day, calendar.monthrange(y, k + 1)[1]))
        key = (
            target.isoformat()
            if "-" in str(days[0])
            else int(target.strftime("%Y%m%d"))
        )
        i = bisect_right(days, key) - 1
        if i >= 0 and (target - iso(i)).days <= 7 and close[i] > 0:
            result[field] = round(100 * (float(close[-1]) / float(close[i]) - 1), 2)
    return result


def fund_rows(names, ranks, limits, stamp):
    types = {r["基金代码"]: r["基金类型"] for r in names}
    terms = {r["基金代码"]: r for r in limits}
    rows = {}
    for r in ranks:
        code, name = r["基金代码"], r["基金简称"]
        if not re.fullmatch("[0-9]{6}", code) or types.get(code) not in (
            "指数型-股票",
            "指数型-海外股票",
        ):
            continue
        share = re.search(r"([AC])(?:类|份额)?(?:[(（]?人民币[)）]?)?$", name)
        if not share or re.search(
            "科创|双创|美元|港币|欧元|日元|英镑|杠杆|反向|做空", name
        ):
            continue
        day = str(r["日期"])[:10]
        price = number(r["单位净值"])
        if (
            not price
            or price <= 0
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day)
            or day > stamp[:10]
        ):
            continue
        if rows.get("of" + code, {}).get("date", "") > day:
            continue
        t = terms.get(code, {})
        rows["of" + code] = dict(
            name=name,
            board="场外",
            date=day,
            price=price,
            pct=number(r["日增长率"]),
            month=number(r["近1月"]),
            quarter=number(r["近3月"]),
            year=number(r["近1年"]),
            buy=str(t.get("申购状态") or "待核"),
            sell=str(t.get("赎回状态") or "待核"),
            quota=number(t.get("日累计限定金额")),
            minimum=number(t.get("购买起点")),
            share=share[1],
            fee=number(t.get("手续费")),
            overseas=types[code] == "指数型-海外股票",
        )
    return rows


def add_nav_only(rows, names, nav, limits, stamp):
    """排行榜可能不展示暂停申购的份额。只补真实净值，不沿用其他份额的区间收益。"""
    pending = []
    for r in nav:
        u = "of" + str(r["基金代码"])
        fields = sorted(
            (
                k
                for k in r
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}-单位净值", k)
                and k[:10] <= stamp[:10]
            ),
            reverse=True,
        )
        for k in fields:
            if not number(r[k]):
                continue
            if rows.get(u, {}).get("date", "") < k[:10]:
                pending.append(
                    {
                        **r,
                        "日期": k[:10],
                        "单位净值": r[k],
                        "日增长率": r.get("日增长率") if k == fields[0] else None,
                        "近1月": None,
                        "近3月": None,
                        "近1年": None,
                    }
                )
            break
    rows.update(fund_rows(names, pending, limits, stamp))


def download():
    import akshare as ak
    from .quotes import symbol

    ranks = ak.fund_open_fund_rank_em(symbol="指数型").to_dict("records")
    with suppress(Exception):
        ranks.extend(ak.fund_open_fund_rank_em(symbol="QDII").to_dict("records"))
    names = ak.fund_name_em().to_dict("records")
    limits = []
    with suppress(Exception):
        limits = ak.fund_purchase_em().to_dict("records")
    stamp = now()
    rows = fund_rows(names, ranks, limits, stamp)
    with suppress(Exception):
        add_nav_only(
            rows, names, ak.fund_open_nav_em().to_dict("records"), limits, stamp
        )
    if len(rows) < 500:
        raise ValueError("基金名册不完整")
    stock = {}
    if not (ROOT / FILE).exists() or not (ROOT / "output/live/日报.html").exists():
        with suppress(Exception):
            for r in ak.stock_info_sh_name_code().to_dict("records"):
                u = "sh" + str(r["证券代码"])
                if symbol(u) and u.startswith("sh60"):
                    stock[u] = dict(name=r["证券简称"], board="沪主板")
        with suppress(Exception):
            for r in ak.fund_etf_category_sina(symbol="ETF基金").to_dict("records"):
                u = r["代码"]
                if symbol(u, r["名称"]) and u.startswith("sh5"):
                    stock[u] = dict(name=r["名称"], board="ETF")
    path = ROOT / FILE
    if path.exists():
        with suppress(ValueError, OSError, KeyError):
            old = json.loads(path.read_text("utf8"))
            stock = stock if len(stock) > 2000 else {**old["stock"], **stock}
            for u, r in rows.items():
                before = old["rows"].get(u)
                if before and before["date"] > r["date"]:
                    rows[u] = before
    atomic(path, encode(dict(at=stamp, rows=rows, stock=stock)))


class Funds:
    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.data = dict(at="", rows={}, stock={})
        self.status = "idle"
        self.load()

    def snapshot(self):
        with self.lock:
            return self.data, self.status

    def load(self):
        with self.lock:
            return self._load()

    def _load(self):
        with suppress(ValueError, OSError, KeyError, TypeError):
            data = json.loads((self.root / FILE).read_text("utf8"))
            if (
                isinstance(data["rows"], dict)
                and data["at"]
                and isinstance(data["stock"], dict)
            ):
                self.data = data
                return True
        return False

    def catalog(self, data=None):
        if data is None:
            data, _ = self.snapshot()
        return {
            **{u: dict(name=n, board="场外") for u, n in SEED.items()},
            **data["rows"],
        }

    def start(self, force=False):
        with self.lock:
            if self.status == "running" or self.root.resolve() != ROOT.resolve():
                return
            if not force and (
                self.status == "error" or self.data["at"][:10] == now()[:10]
            ):
                return
            self.status = "running"
            threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        try:
            subprocess.run(
                [sys.executable, "-m", "swing.selection"],
                cwd=self.root,
                check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=120,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
            with self.lock:
                self.status = "done" if self._load() else "error"
        except (OSError, subprocess.SubprocessError):
            with self.lock:
                self.status = "error"


def nav_history(root, u, r, online):
    if not re.fullmatch("of[0-9]{6}", u):
        raise ValueError("基金代码无效")
    path = root / "local/charts" / (u + ".json")
    today = now()[:10]
    values = {}
    with suppress(OSError, ValueError, TypeError, KeyError):
        values = {
            d: v
            for d, v in json.loads(path.read_text("utf8"))
            if d <= today and number(v) and v > 0
        }
    if online and (
        not values
        or max(values) < r.get("date", "")
        or time.time() - path.stat().st_mtime > 21600
    ):
        with suppress(
            requests.RequestException,
            ValueError,
            KeyError,
            TypeError,
            OverflowError,
            OSError,
        ):
            resp = requests.get(
                "https://fund.eastmoney.com/pingzhongdata/" + u[2:] + ".js",
                timeout=(3, 8),
                allow_redirects=False,
            )
            resp.raise_for_status()
            match = re.search(
                r"\bData_netWorthTrend\s*=\s*(\[[^;]*\])\s*;",
                resp.content.decode("utf8"),
            )
            if not match:
                raise ValueError
            points = {}
            for x in json.loads(match[1])[-260:]:
                d = datetime.fromtimestamp(x["x"] / 1000, TZ).date().isoformat()
                v = number(x["y"])
                if d <= today and v and v > 0:
                    points[d] = v
            if points and (not values or max(points) >= max(values)):
                values = points
                atomic(path, encode(sorted(values.items())))
    if r.get("price") and r.get("date") and r["date"] <= today:
        values[r["date"]] = r["price"]
    rows = [[d, v, v, v, v, 0] for d, v in sorted(values.items())[-250:]]
    return dict(rows=rows, events=[], origin="天天基金")


if __name__ == "__main__":
    download()

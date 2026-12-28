"""只给自选主页提供沪市行情。实时报价不写入策略库。"""

from datetime import datetime, timedelta
import math
import re
import time
import requests

INDEX = {"sh000001": "上证指数", "sh000016": "上证50"}
TYPES = {"GP-A": "沪主板", "GP-A-KCB": "科创板", "ETF": "ETF", "ZS": "指数"}


# 沪市主板和非科创 ETF。部分科创债的代码与普通债券 ETF 混排。
STAR_DEBT = {
    "sh511120",
    "sh511150",
    "sh551000",
    "sh551030",
    "sh551060",
    "sh551300",
    "sh551500",
    "sh551510",
    "sh551520",
    "sh551550",
    "sh551560",
    "sh551580",
    "sh551800",
    "sh551900",
}


def symbol(uid, name=""):
    if (
        not isinstance(uid, str)
        or uid.startswith(("sh588", "sh589"))
        or uid in STAR_DEBT
    ):
        return False
    if uid.startswith("sh5") and any(k in (name or "") for k in ("科创", "双创")):
        return False
    return isinstance(uid, str) and bool(
        re.fullmatch(r"sh(?:60[0-9]{4}|5[0-9]{5})", uid)
    )


def phase(stamp, calendar):
    today, clock = stamp[:10], stamp[11:16]
    covered = bool(calendar) and calendar[0] <= today <= calendar[-1]
    if datetime.fromisoformat(stamp).weekday() > 4 or (
        covered and today not in calendar
    ):
        return "休市", False
    if clock < "09:15":
        label, active = "盘前", False
    elif clock < "09:25":
        label, active = "开盘集合竞价", True
    elif clock < "09:30":
        label, active = "等待开盘", True
    elif clock < "11:31":
        label, active = "上午交易", True
    elif clock < "13:00":
        label, active = "午间休市", False
    elif clock < "14:57":
        label, active = "下午交易", True
    elif clock < "15:01":
        label, active = "收盘时段", True
    else:
        label, active = "收盘后", False
    return (label if covered else "日历待核 · " + label), active


def parse(raw, requested, source, stamp):
    result = {}
    for line in raw.splitlines():
        m = re.fullmatch(r'(?:v_|var hq_str_)(sh[0-9]{6})="([^"]*)";?', line.strip())
        if not m or m[1] not in requested:
            continue
        u = m[1]
        try:
            if source == "腾讯":
                f = m[2].split("~")
                if f[2] != u[2:] or not re.fullmatch(r"\d{14}", f[30]):
                    continue
                name, board = f[1].strip(), TYPES.get(f[61], "")
                ts = datetime.strptime(f[30], "%Y%m%d%H%M%S")
                data = (f[3], f[4], f[5], f[33], f[34], f[35].split("/")[2])
            else:
                f = m[2].split(",")
                name, board = f[0].strip(), ""
                ts = datetime.strptime(f[30] + " " + f[31], "%Y-%m-%d %H:%M:%S")
                data = (f[3], f[2], f[1], f[4], f[5], f[9])
            price, prev, op, hi, lo, amount = map(float, data)
            if (
                not name
                or not all(
                    math.isfinite(x) and x >= 0
                    for x in (price, prev, op, hi, lo, amount)
                )
                or prev <= 0
            ):
                continue
            if price and not (lo <= price <= hi and lo <= op <= hi and lo > 0):
                continue
            if (
                ts > datetime.fromisoformat(stamp) + timedelta(seconds=15)
                or ts.year < 2000
            ):
                continue
            if u not in INDEX and (not symbol(u, name) or board == "科创板"):
                continue
            if source == "腾讯" and ((u in INDEX) != (board == "指数")):
                continue
            result[u] = dict(
                name=name,
                board=board,
                price=price or None,
                prev=prev,
                open=op or None,
                high=hi or None,
                low=lo or None,
                amount=amount,
                pct=round((price / prev - 1) * 100, 4) if price else None,
                time=ts.isoformat(),
                source=source,
            )
        except (ValueError, IndexError, OverflowError):
            continue
    return result


def fetch(codes, stamp, old=None):
    """只发送本次请求的公开代码，数据不完整时按代码切换来源。"""
    pending = list(dict.fromkeys(u for u in codes if symbol(u) or u in INDEX))
    old = old or {}
    rows = {}
    active = phase(stamp, [])[1]
    for source, url, referer in [
        ("腾讯", "https://qt.gtimg.cn/q=", "https://gu.qq.com/"),
        ("新浪", "https://hq.sinajs.cn/list=", "https://finance.sina.com.cn/"),
    ]:
        if not pending:
            break
        try:
            r = requests.get(
                url + ",".join(pending),
                headers={"Referer": referer},
                timeout=(2, 4),
                allow_redirects=False,
            )
            if r.status_code != 200 or len(r.content) > 600000:
                continue
            for u, q in parse(
                r.content.decode("gb18030", errors="replace"), pending, source, stamp
            ).items():
                if q["time"] >= rows.get(u, old.get(u, {})).get("time", ""):
                    rows[u] = q
            pending = [
                u
                for u in pending
                if u not in rows or (active and stale(rows[u], stamp))
            ]
        except requests.RequestException:
            continue
    return rows


def stale(q, stamp):
    return (
        datetime.fromisoformat(stamp) - datetime.fromisoformat(q["time"])
    ).total_seconds() > 90


class QuoteCache:
    def __init__(self, values=None):
        self.values = values or {}
        self.tried = {}
        self.ok = set()
        self.failed_until = 0

    def refresh(self, codes, stamp, active, force=False):
        clock = time.monotonic()
        seconds = 4 if force else (9 if active else 300)
        due = [u for u in codes if clock - self.tried.get(u, float("-inf")) >= seconds]
        if due and (force or clock >= self.failed_until):
            self.tried.update(dict.fromkeys(due, clock))
            fresh = fetch(due, stamp, self.values)
            self.ok.difference_update(due)
            self.ok.update(fresh)
            self.values.update(fresh)
            if not fresh:
                self.failed_until = clock + 30
            return bool(fresh)
        return False


def freshness(q, stamp, active, ok, session):
    if not q:
        return "暂无报价"
    if not ok:
        return "缓存"
    if active and stale(q, stamp):
        return "延迟"
    if session and q["time"][:10] < session:
        return "旧行情"
    if q["time"][:10] == stamp[:10]:
        cutoff = (
            "14:57"
            if stamp[11:16] >= "15:05"
            else "11:29"
            if stamp[11:16] >= "11:31"
            else ""
        )
        if q["time"][11:16] < cutoff:
            return "延迟"
    if not q.get("price"):
        return "暂无成交"
    return "盘中" if active else "最近报价"

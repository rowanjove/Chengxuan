"""自选界面只读行情、示例和盘后后台任务。走势缓存不参与研究或信号。"""

from contextlib import closing
from datetime import date
import json
import math
import re
import threading
import time

import requests

from .quotes import symbol
from .store import ROOT, atomic, encode, connect, read, now
from .evidence import safe_url

EXAMPLES = {
    "sh600519": "贵州茅台",
    "sh600036": "招商银行",
    "sh601318": "中国平安",
    "sh600900": "长江电力",
    "sh510300": "沪深300ETF",
    "sh510050": "上证50ETF",
    "sh510500": "中证500ETF",
    "sh510880": "红利ETF",
}


def suggestions(term):
    if not re.fullmatch(r"[\u4e00-\u9fff0-9a-zA-Z]{1,16}", term):
        raise ValueError("请输入简称、首字母或六位代码")
    try:
        r = requests.get(
            "https://smartbox.gtimg.cn/s3/",
            params={"q": term, "t": "all"},
            timeout=(2, 4),
            allow_redirects=False,
        )
        r.raise_for_status()
        line = r.content.decode("gb18030").strip().removesuffix(";")
        if len(line) > 50000 or not line.startswith('v_hint="'):
            raise ValueError
        out = {}
        for row in json.loads(line.split("=", 1)[1]).split("^"):
            f = row.split("~")
            if len(f) < 5:
                continue
            u = f[0] + f[1]
            if not symbol(u, f[2]) or not f[2].strip():
                continue
            if (u.startswith("sh60") and f[4] == "GP-A") or (
                u.startswith("sh5") and f[4] == "ETF"
            ):
                out[u] = dict(
                    name=f[2].strip(), board="ETF" if u.startswith("sh5") else "沪主板"
                )
        return out
    except (requests.RequestException, ValueError):
        raise ValueError("暂时无法联网查找，请输入六位代码或稍后重试") from None


def local_rows(db, u, cut, wm=None, limit=250):
    from .history import merged, iso

    info = read(db, "history", cut, u, wm)
    bars = read(db, "bar", cut, u, wm)
    keys = ("open", "close", "high", "low", "volume")
    if not info:
        rows = [
            [r["day"], *[r[k] for k in keys]]
            for r in bars
            if all(r.get(k, 0) > 0 for k in keys)
        ]
    else:
        data = merged(db, info[-1], bars, cut)
        rows = [
            [iso(int(d)), *[float(data[k][i]) for k in keys]]
            for i, d in enumerate(data["date"])
            if data["volume"][i] > 0
        ]
    return rows[-limit:] if limit else rows


def _point_rows(points):
    """校验并规范因子点，避免重复日的冲突被 scales 静默吞掉。"""
    import numpy as np

    clean = []
    for row in points:
        try:
            day, scale, offset = row[0][:10], float(row[1]), float(row[2])
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except (AttributeError, IndexError, TypeError, ValueError):
            raise ValueError("本地复权因子格式异常") from None
        if scale <= 0 or not math.isfinite(scale + offset):
            raise ValueError("本地复权因子无效")
        clean.append((day, scale, offset))
    clean.sort(key=lambda x: x[0])
    for old, new in zip(clean, clean[1:]):
        if old[0] == new[0] and not np.allclose(
            old[1:], new[1:], rtol=1e-8, atol=1e-10
        ):
            raise ValueError("本地复权因子存在冲突")
    return clean


def _action_conflict(actions):
    """同一除权日若现金/比例不一致，不能替用户选择口径。"""
    import numpy as np

    seen = {}
    for row in actions:
        day = row.get("day", "")[:10]
        try:
            value = tuple(
                float(row.get(k, 0) or 0) for k in ("ratio", "cash", "price_cash")
            )
        except (AttributeError, TypeError, ValueError):
            return True
        if day in seen and not np.allclose(value, seen[day], rtol=1e-8, atol=1e-10):
            return True
        seen[day] = value
    return False


def _trusted_source(source):
    return source in ("新浪 qfq-factor", "BaoStock 后复权")


def _paydate_conflict(paydates, actions):
    unmatched = {r.get("day", "")[:10] for r in paydates if not r.get("matched")}
    return any(
        row.get("day", "")[:10] in unmatched and not row.get("verified")
        for row in actions
    )


def adjusted_rows(db, u, cut, rows):
    """按箱体相同的本地 points/scales 口径计算前复权图表数据。

    返回 ``(rows, metadata)``。metadata.available 为 False 时，调用方必须
    保持原价显示；原因是面向用户的文案，避免把缺数据标成已复权。
    """

    def unavailable(reason):
        return [], dict(available=False, source="", reason=reason)

    if not rows:
        return unavailable("没有本地日线，暂不能核验前复权依据，已保持不复权。")
    import numpy as np
    from .history import points, scales, num

    try:
        adjustments = read(db, "adjustment", cut, u)
        factors = read(db, "factor", cut, u)
        actions = read(db, "action", cut, u)
        paydates = read(db, "paydate", cut, u)
        adjustment = adjustments[-1] if adjustments else None
        if len(adjustments) > 1:
            candidates = [_point_rows(row.get("points", ())) for row in adjustments]
            if any(candidate != candidates[0] for candidate in candidates[1:]):
                raise ValueError("本地复权依据存在冲突")
        pts = _point_rows(points(adjustment, factors))
    except (KeyError, TypeError, ValueError, OverflowError):
        return unavailable("本地复权依据缺失或冲突，已保持不复权。")
    if not pts:
        return unavailable("本机没有可核验的前复权因子，已保持不复权。")
    source = "本地复权因子"
    if adjustment:
        source = adjustment.get("source") or source
    if factors and (
        not adjustment
        or adjustment.get("source", "").startswith("BaoStock")
        or any(r.get("source") != "新浪 qfq-factor" for r in factors)
        or max(r.get("seen", "") for r in factors) >= adjustment.get("seen", "")
    ):
        if not all(_trusted_source(f.get("source")) for f in factors):
            return unavailable("复权依据来源未核验，已保持不复权。")
        source = factors[-1].get("source") or source
    if not _trusted_source(source):
        return unavailable("复权依据来源未核验，已保持不复权。")
    if _action_conflict(actions):
        return unavailable("本地除权除息记录存在冲突，已保持不复权。")
    if _paydate_conflict(paydates, actions):
        return unavailable("除权付款日尚未匹配，已保持不复权。")
    try:
        data = {
            "date": np.array([num(r[0]) for r in rows], dtype=np.int64),
            "open": np.array([float(r[1]) for r in rows], dtype=float),
            "close": np.array([float(r[2]) for r in rows], dtype=float),
            "high": np.array([float(r[3]) for r in rows], dtype=float),
            "low": np.array([float(r[4]) for r in rows], dtype=float),
        }
        scale = scales(data, pts, actions)
        if not scale[-1] or not math.isfinite(float(scale[-1])):
            raise ValueError("本地复权锚点无效")
        # 与 rangebox.analyse 一致：以前复权展示锚定最新原价，避免切换后
        # 当前报价与顶部价格卡片产生误导性的差异。
        scale = scale / scale[-1]
    except (KeyError, TypeError, ValueError, OverflowError):
        return unavailable("本地复权序列无法通过校验，已保持不复权。")
    if len(scale) != len(rows) or not np.isfinite(scale).all() or np.any(scale <= 0):
        return unavailable("本地复权序列无法通过校验，已保持不复权。")
    adjusted = [
        [
            row[0],
            float(row[1]) * float(scale[i]),
            float(row[2]) * float(scale[i]),
            float(row[3]) * float(scale[i]),
            float(row[4]) * float(scale[i]),
            row[5],
        ]
        for i, row in enumerate(rows)
    ]
    return adjusted, dict(
        available=True,
        source=source,
        reason="前复权依据已通过本地校验，计算口径与箱体一致。",
    )


def validate_rows(rows, cut):
    if not isinstance(rows, list) or len(rows) > 300:
        raise ValueError
    clean = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError
        d = row[0]
        if (
            date.fromisoformat(d).isoformat() != d
            or d > cut[:10]
            or (clean and d <= clean[-1][0])
        ):
            raise ValueError
        o, c, h, low, v = map(float, row[1:6])
        if (
            not all(math.isfinite(x) for x in (o, c, h, low, v))
            or v < 0
            or not 0 < low <= min(o, c) <= max(o, c) <= h
        ):
            raise ValueError
        if v:
            clean.append([d, o, c, h, low, v * 100])
    return clean


def history(root, u, session, online):
    if not symbol(u):
        raise ValueError("请选择沪市主板股票或 ETF")
    cut = now()
    with closing(connect(root / "local/live.sqlite")) as db:
        db.execute("begin")
        local = local_rows(db, u, cut, limit=None)
        local_adjusted, local_basis = adjusted_rows(db, u, cut, local)
        rows = local[-250:]
        events = [
            dict(day=e["day"], title=e["title"], url=safe_url(e.get("url", "")))
            for e in read(db, "event", cut, u)[-6:][::-1]
        ]
    origin = "本地日线"
    path = root / "local" / "charts" / (u + ".json")
    if not rows or len(rows) < 60 or (session and rows[-1][0] < session):
        cached = []
        try:
            cached = validate_rows(json.loads(path.read_text("utf8")), cut)
        except (OSError, ValueError, TypeError, OverflowError):
            pass
        if online and (
            not cached
            or time.time() - path.stat().st_mtime > 600
            or (session and cached[-1][0] < session)
        ):
            try:
                r = requests.get(
                    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                    params={"param": u + ",day,,,250,"},
                    timeout=(2, 5),
                    allow_redirects=False,
                )
                r.raise_for_status()
                raw = r.json()["data"][u]["day"]
                fresh = validate_rows(raw, cut)
                if fresh and (not cached or fresh[-1][0] >= cached[-1][0]):
                    cached = fresh
                    atomic(path, encode(raw))
            except (
                OSError,
                ValueError,
                TypeError,
                KeyError,
                OverflowError,
                requests.RequestException,
            ):
                pass
        if cached and (
            not rows
            or cached[-1][0] >= rows[-1][0]
            and (len(cached) > len(rows) or cached[-1][0] > rows[-1][0])
        ):
            rows = cached
            origin = "腾讯日线"
    adjustment = dict(
        available=False,
        source="",
        reason="腾讯补缺日线未与本地复权依据核验，已保持不复权。",
    )
    adjusted = []
    if origin == "本地日线":
        adjusted, adjustment = local_adjusted[-250:], local_basis
    return dict(
        rows=rows,
        adjusted_rows=adjusted,
        adjustment=adjustment,
        origin=origin,
        events=events,
    )


class Update:
    """仅允许固定的盘后命令。单次运行，用户关闭页面后允许已有更新完成。"""

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.status = dict(state="idle", message="", at="")

    def start(self):
        with self.lock:
            if self.status["state"] == "running":
                return self.status
            self.status = dict(
                state="running",
                message="正在更新行情、公告和收盘数据，通常需要几分钟。",
                at=now(),
            )
            threading.Thread(target=self.run, daemon=False).start()
            return self.status

    def run(self):
        from .routine import execute

        try:
            if self.root.resolve() != ROOT.resolve():
                raise ValueError
            result = execute(self.root)
        except (ValueError, OSError):
            result = dict(
                state="error", message="本次更新未完成，请检查数据目录", at=now()
            )
        with self.lock:
            self.status = result

    def current(self):
        from .routine import status

        saved = status(self.root)
        with self.lock:
            return saved if saved["at"] > self.status["at"] else self.status

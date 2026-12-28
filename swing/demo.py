import math
import pandas as pd
from .data import meta
from .store import put, config, ROOT

CUT = "2026-06-26T21:00:00"


def terms(days, quota=10000):
    return dict(
        days=days,
        closed=[],
        start=days[0],
        end=days[-1],
        cutoff="15:00",
        channel="模拟直销",
        scope="同证件同渠道",
        tiers=[[0, 0.015], [7, 0.005], [30, 0]],
        buy=[0, 2, 3],
        sell=[1, 3, 5],
        offset=0,
        count_to="confirm",
        minimum=10,
        quota=quota,
        status="开放",
        redeem=True,
        buy_rate=0,
        verified=True,
        **{"class": "C"},
    )


def seed(db):
    cfg = config(ROOT / ".lab/empty")
    cfg["fees_confirmed"] = True
    cfg["total_risk"] = 0.05  # 仅虚构演示，预留未退出风险仓全部市值后仍展示一次分配
    days = list(pd.bdate_range(end=CUT[:10], periods=520).strftime("%Y-%m-%d"))
    cal = days + list(
        pd.bdate_range(start="2026-06-29", periods=40).strftime("%Y-%m-%d")
    )

    def add(k, u, d, data, tag=""):
        put(db, k, u, d, data, "合成样本", d + "T16:30:00", tag=tag)

    names = [
        ("S01", "岚山材料", "沪主板", "材料"),
        ("S02", "芦湾科技", "科创板", "电子"),
        ("E01", "山海宽基 ETF", "ETF", "山海指数"),
        ("Q01", "远洋跨境 ETF", "跨境ETF", "远洋指数"),
        ("F01", "远洋联接 C", "场外", "远洋指数"),
        ("E02", "林野行业 ETF", "ETF", "林业"),
    ]
    day = days[-1]
    cfg.update(permissions=sorted({r[2] for r in names}), watch=[r[0] for r in names])
    with db:
        add("calendar", "CN", days[0], dict(days=cal))
        for uid, name, board, sector in names:
            m = meta(uid, name, board, sector, days[0])
            m.update(verified=True, broad="E01", industry="E02")
            if uid in ["Q01", "F01"]:
                m.update(benchmark="F01", fx="模拟人民币")
            add("meta", uid, days[0], m)
            for i, d in enumerate(days):
                j = i - len(days) + 1
                c = 10 + math.sin((j - 4) * math.pi / 12)
                if uid == "S01":
                    c = 11 + 0.004 * i + 0.25 * math.sin(i / 8) if j < -2 else 10 - j
                if uid == "S02":
                    c = 10 + 0.01 * i + math.sin(i / 15)
                if uid == "E02":
                    c = 10 + 0.01 * i + 0.15 * math.sin(i / 12)
                if j >= -2 and uid in ["E01", "Q01", "F01"]:
                    c = [9.45, 9.18, 9.26][j + 2]
                if uid == "Q01":
                    c *= 1.032
                c = round(c, 3)
                bar = dict(close=c)
                if uid != "F01":
                    bar.update(
                        open=c,
                        high=c + 0.08,
                        low=c - 0.08,
                        volume=30000000,
                        amount=c * 30000000,
                    )
                if uid == "S01" and j == 0:
                    bar.update(high=c, low=c)
                add("bar", uid, d, bar)
            for d in days[-2:]:
                add("checked", uid, d, dict(factor=True))
                add(
                    "rule",
                    uid,
                    d,
                    dict(verified=True, open=True, end=cal[-1], values={}),
                )
                add(
                    "review",
                    uid,
                    d,
                    dict(
                        complete=True,
                        status="ST" if uid == "S01" and d == day else "正常",
                    ),
                )
        add(
            "event",
            "S01",
            day,
            dict(title="风险警示实施 · 虚构情景", state="待复核", url=""),
            tag="ST",
        )
        add(
            "reference",
            "Q01",
            day,
            dict(
                value=9.26,
                asof=day + "T15:00:00",
                basis="IOPV",
                currency="CNY",
                verified=True,
            ),
        )
        add("terms", "F01", day, terms(cal, 100))
        add("limit", "F01", day, dict(quota=100, status="限大额"))
        add("ledger", "CNY", days[-12], dict(op="deposit", amount=86000), "DEMO1")
        add(
            "ledger",
            "S01",
            days[-9],
            dict(
                op="buy",
                qty=300,
                price=13,
                fee=5.04,
                sellable=days[-8],
                track="B",
                stop=12,
            ),
            "DEMO2",
        )
        add(
            "ledger",
            "CNY",
            day,
            dict(op="transit", amount=1500, available=cal[-1]),
            "DEMO3",
        )
    return cfg

"""日线批量研究。只保留当日特征，降低全市场扫描的内存占用。"""

from collections import defaultdict
from types import SimpleNamespace
import numpy as np
import talib as ta
from .history import merged, points, scales, iso, num, FIELDS
from .signals import classify
from .selection import periods
from . import rangebox
from .store import read


def latest_features(a, scale, cooldown):
    c = a["close"] * scale
    h = a["high"] * scale
    low = a["low"] * scale
    atr = ta.ATR(h, low, c, timeperiod=20)[-1]
    r = closing_features(c, h, scale[-1], atr, cooldown)
    r.liq = np.median(a["amount"][-20:])
    r.volume_ok = a["volume"][-1] >= 0.8 * np.median(a["volume"][-21:-1])
    return r


def closing_features(c, h, scale, atr, cooldown):
    ma = ta.SMA(c, timeperiod=120)
    n = max(3, cooldown)
    windows = np.lib.stride_tricks.sliding_window_view(c[:-1], 120)[-n:]
    lo = np.quantile(windows, 0.05, axis=1)
    hi = np.quantile(windows[-1], 0.95)
    return SimpleNamespace(
        c=c[-1],
        scale=scale,
        atr=atr,
        vol=atr / c[-1],
        ma20=ta.SMA(c, 20)[-1],
        ma60=ta.SMA(c, 60)[-1],
        ma120=ma[-1],
        slope=ta.LINEARREG_SLOPE(ma, 20)[-1] / ma[-1],
        lo=lo[-1],
        hi=hi,
        q120=np.mean(c[-121:-1] <= c[-1]),
        q250=np.mean(c[-251:-1] <= c[-1]),
        draw=1 - c[-1] / max(h[-41:-1]),
        broken=c[-1] < lo[-1] * 0.97,
        recovered=np.all(c[-3:] >= lo[-3:]),
        cool=np.any(c[-len(lo) :] < lo * 0.97),
        right=c[-1] > c[-2] and c[-2] <= c[-3],
        strength=c[-1] / c[-21] - 1,
    )


class Market:
    def __init__(self, db, cut, wm):
        self.db, self.cut = db, cut
        self.blocks = {r["uid"]: r for r in read(db, "history", cut, wm=wm)}
        self.adjust = {r["uid"]: r for r in read(db, "adjustment", cut, wm=wm)}
        self.listing = {r["uid"]: r for r in read(db, "listing", cut, wm=wm)}
        for k in ("bar", "factor", "action", "trade", "distribution", "event"):
            items = defaultdict(list)
            for row in read(db, k, cut, wm=wm):
                items[row["uid"]].append(row)
            setattr(self, k, items)
        # 日报只合并历史块末日。组合研究还会逐日合并区间，不能用末日倒推。
        from .panel import status_blocks, trading_days

        for block in status_blocks(db, cut, wm, last_only=True):
            if not block["values"] or block["values"][-1][0] > cut[:10]:
                continue
            u = block["uid"]
            day = block["values"][-1][0]
            if self.trade[u] and self.trade[u][-1]["day"] > day:
                continue
            merged = trading_days([block], self.trade[u], day, day)
            if day in merged:
                if self.trade[u] and self.trade[u][-1]["day"] == day:
                    self.trade[u].pop()
                self.trade[u].append(merged[day])
        # 独立保留整理期。改写原始状态会让组合重合并时误判两个数据源冲突。
        self.exit_windows = {r["uid"]: r for r in read(db, "delist_window", cut, wm=wm)}
        self.conflict = defaultdict(set)
        for r in read(db, "paydate", cut, wm=wm):
            if not r["matched"]:
                self.conflict[r["uid"]].add(r["day"])
        for u, days in self.conflict.items():
            for a in self.action[u]:
                if a.get("verified"):
                    days.discard(a["day"])
            self.action[u] = [a for a in self.action[u] if a["day"] not in days]
        self.batches = {
            (r["uid"], r["tag"])
            for r in read(db, "distribution_batch", cut, wm=wm)
            if r.get("total", 0) > 0
        }

    def series(self, u):
        if u in self.blocks:
            return merged(self.db, self.blocks[u], self.bar[u], self.cut)
        rows = [
            r
            for r in self.bar[u]
            if r.get("volume", 0) > 0 and all(k in r for k in FIELDS)
        ]
        return dict(
            date=np.array([num(r["day"]) for r in rows]),
            **{k: np.array([r[k] for r in rows], float) for k in FIELDS},
        )

    def analyse(self, m, cfg, session):
        u = m["uid"]
        a = self.series(u)
        n = len(a["date"])
        if n < 251:
            return None, f"有效交易仅 {n} 根 / 需 251 根"
        pts = points(self.adjust.get(u), self.factor[u])
        stock = m["kind"] == "stock"
        actions = list(self.action[u])
        src = self.adjust.get(u, {}).get("source", "单项因子" if pts else "无因子")
        if not stock and self.factor[u] and src.startswith("BaoStock"):
            src = "新浪 qfq-factor"
        if not stock and not pts:
            tag = "海外分红" if m["board"] == "跨境ETF" else "股票分红"
            recent = iso(int(a["date"][-251]))[:4]
            if all(
                (str(y), k) in self.batches
                for y in range(int(recent), int(session[:4]) + 1)
                for k in ("折算", tag)
            ):
                events = [r for r in self.distribution[u] if r["day"][:4] >= recent]
                if any(r["tag"] == "折算" for r in events):
                    src = "折算生效日待核"
                else:
                    applied = {r["day"] for r in actions}
                    actions.extend(
                        dict(day=e["day"], cash=e["value"], ratio=1)
                        for e in events
                        if e["day"] not in applied
                    )
                    src = (
                        "年度分配表 · 现金除息" if events else "年度分配表无记录 · 原价"
                    )
        scale = scales(a, pts, actions)
        r = latest_features(a, scale, cfg["cooldown"])
        signal = classify(r, cfg, stock)
        reasons = []
        day = iso(int(a["date"][-1]))
        conflict = (
            self.blocks.get(u, {}).get("volume_conflict")
            and self.blocks[u]["last"] == day
        )
        if conflict:
            reasons.append("成交量来源冲突，须核对大宗交易口径")
        if not pts:
            reasons.append("缺逐项因子，暂停确认")
        if day != session:
            reasons.append("末次成交滞后，核对停牌")
        if m.get("pending") and not stock:
            reasons.append(
                m.get("category", "类型未核") + "，指数映射待核，价格可能含溢价"
            )
        trade_ok = False
        if stock:
            from datetime import date, timedelta

            floor = str(date.fromisoformat(session) - timedelta(days=30))
            unresolved = [
                e
                for e in self.event[u]
                if floor <= e["day"] < session
                and e.get("state") != "已核实"
                and any(
                    k in e["title"]
                    for k in (
                        "立案",
                        "退市",
                        "风险警示",
                        "无法表示意见",
                        "减持",
                        "预告修正",
                        "简称变更",
                    )
                )
            ]
            if unresolved:
                e = unresolved[-1]
                reasons.append(
                    f"近30日风险线索 {len(unresolved)} 条，最近 {e['day']} {e['title']}"
                )
            recent_events = [e for e in self.event[u] if e["day"] == session]
            if recent_events:
                reasons.append(
                    "当日公告待核 " + "、".join(e["title"] for e in recent_events[:3])
                )
            if self.trade[u] and self.trade[u][-1]["day"] == session:
                from .delisting import apply_window

                latest = {session: self.trade[u][-1]}
                apply_window(latest, self.exit_windows.get(u))
                status = latest[session]
                if abs(status["close"] - a["close"][-1]) > 0.0001:
                    reasons.append("交易状态与收盘价冲突")
                elif not status["halt"] and status["status"] == "正常":
                    trade_ok = True
                reasons.append(
                    "交易状态 " + ("停牌" if status["halt"] else status["status"])
                )
            if "ST" in m["name"].upper() or "退" in m["name"]:
                reasons.append("风险名称")
            if not r.volume_ok or not 0.006 <= r.vol <= 0.08:
                reasons.append("量价或波动")
            reasons.append("风险事件与行业未核全")
        if r.liq < cfg["min_amount"]:
            reasons.append("成交额不足")
        if r.cool:
            reasons.append("破位冷却")
        elif signal["track"].startswith("A") and not r.recovered:
            reasons.append("短周期未恢复")
        if m["board"] not in cfg["permissions"]:
            reasons.append("权限未知")
        if signal["state"] != "已确认":
            reasons.append("未触发")
        snapshot = day > self.blocks.get(u, {}).get("last", "") and any(
            x["day"] == day and "批量" in x["source"] for x in self.bar[u]
        )
        if snapshot:
            reasons.append("快照推定日期，须确认日线和除权")
        if not pts or day != session or conflict:
            signal["state"] = "暂停"
        return dict(
            uid=u,
            name=m["name"],
            board=m["board"],
            date=day,
            rows=n,
            price=float(a["close"][-1]),
            liq=round(float(r.liq)),
            **(periods(a["date"], a["close"] * scale) if len(pts) else {}),
            pivot=round(float(r.hi / scale[-1]), 5),
            trendline=round(float(r.ma120 / scale[-1]), 5),
            atr=round(float(r.atr / scale[-1]), 5),
            basis=src,
            adjusted=bool(pts),
            bar_ok=bool(
                pts
                and day == session
                and not snapshot
                and not conflict
                and not self.conflict.get(u)
            ),
            trade_ok=trade_ok,
            box=rangebox.analyse(a["close"] * scale, scale[-1], stock, chart=True)
            if pts and day == session and not conflict and not r.cool
            else None,
            reason=" / ".join(reasons),
            **signal,
        ), ""

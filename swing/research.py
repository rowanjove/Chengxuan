"""冻结样本的事件回放。用 PyBroker 账本和 QuantStats 统计，限于择时层。"""

from collections import Counter
import pandas as pd
from .entry import band, outside
from .broker import Broker
from .rules import rule, size, units, D
from .signals import classify, diagnostics, exit_step, frame
from .store import read, encode, atomic, mark, fingerprint

VARIANTS = [
    "双轨",
    "持有",
    "均线",
    "仅A",
    "仅B",
    "ADX",
    "Hurst",
    "OU",
    "30日退出",
    "ATR2.5",
    "ATR3.5",
    "双倍成本",
    "延迟一日",
    "量价",
    "波动",
    "相对宽基",
    "溢价收缩",
]


def payment_dates(db, u, cut, wm):
    days = {r["day"]: r["pay"] for r in read(db, "paydate", cut, u, wm) if r["matched"]}
    days.update(
        {
            r["day"]: r["pay"]
            for r in read(db, "action", cut, u, wm)
            if r.get("verified") and r.get("pay")
        }
    )
    for r in read(db, "distribution", cut, u, wm):
        if r["tag"] != "折算" and r["pay"] >= r["day"] and len(r["pay"]) == 10:
            days[r["day"]] = r["pay"]
    return days


def condition(bar, stop, target):
    if bar["open"] <= stop:
        return (bar["open"], bar["open"])
    if bar["open"] >= target:
        return (bar["open"], bar["open"])
    a = bar["low"] <= stop
    b = bar["high"] >= target
    return (stop if a else target if b else None, target if b else stop if a else None)


def run_one(
    m,
    f,
    cfg,
    variant="双轨",
    benchmark=None,
    diags=None,
    checks=None,
    trade=None,
    sessions=None,
    payouts=None,
    entry_filter=None,
    shallow=False,
):
    cfg = dict(cfg)
    u = m["uid"]
    stock = m["kind"] == "stock"
    if variant.startswith("ATR"):
        cfg["atr_k"] = float(variant[3:])
    if variant == "双倍成本":
        cfg["cost_mult"] = 2
    p = Broker(cfg["capital"], {u: m}, cfg)
    rows = list(f.itertuples())
    curve = []
    order = None
    entry = None
    peak = stop = 0
    track = ""
    cool = -1
    trade = trade or {}
    calendar = {d: i for i, d in enumerate(sessions or [])}
    lag = 1 + int(variant == "延迟一日")

    for i, r in enumerate(rows):
        d = r.Index
        if i < 250:
            continue
        p.action(u, d, r.cash, r.ratio, (payouts or {}).get(d, "9999-12-31"))
        status = trade.get(d, {})
        if order and order["date"] in calendar and d in calendar:
            elapsed = calendar[d] - calendar[order["date"]]
        else:
            elapsed = i - order["due"] + lag if order else 0
        if order and elapsed >= lag:
            side = order["side"]
            q = p.qty(u) if side == "sell" else order["qty"]
            bar = r._asdict()
            if status:
                bar.update(
                    ref=status["ref"],
                    halt=status["halt"] or abs(status["close"] - r.close) > 0.0001,
                )
                if "up" in status:
                    bar.update(up=status["up"], down=status["down"])
            if side == "buy" and elapsed > lag:
                result = p.log(u, d, side, reason="原申请日缺行情，已过期")
            elif side == "buy" and outside(order, r.open):
                result = p.log(u, d, side, reason="开盘超出观察区间")
            elif side == "buy" and (
                r.scale != order["scale"] or r.open <= order["stop"] / r.scale
            ):
                result = p.log(u, d, side, reason="除权重算或跳空失效")
            else:
                if side == "buy" and variant != "持有":
                    q = min(
                        q,
                        size(
                            m,
                            rule(m, d, override=order.get("rule")),
                            r.open,
                            order["stop"] / r.scale,
                            float(p.cash),
                            float(p.cash),
                            float(p.cash),
                            order["liq"],
                            d,
                            cfg,
                        )[0],
                    )
                # 持有基准常会超过单笔上限。先核整单成交量，再逐笔扣费。
                maximum = rule(m, d, override=order.get("rule"))["maximum"]
                split = (
                    variant == "持有"
                    and side == "buy"
                    and 0 < q <= bar.get("volume", 0)
                    and q > maximum
                )
                remaining = q
                filled_part = None
                while True:
                    amount = min(remaining, maximum) if split else remaining
                    result = p.order(
                        u,
                        d,
                        side,
                        amount,
                        bar,
                        order["date"],
                        age=i + 1,
                        override=order.get("rule"),
                        expires=order.get("expires", ""),
                        status=status.get("status", "正常"),
                    )
                    result.update(
                        trade_evidence=status.get("source", "未核"),
                        signal=order["date"],
                        trigger=order.get("track", ""),
                    )
                    if not result["qty"]:
                        if filled_part is not None:
                            result = filled_part
                        break
                    remaining -= result["qty"]
                    if not split or remaining <= 0:
                        break
                    filled_part = result
            result["trade_evidence"] = status.get("source", "未核")
            result["signal"] = order["date"]
            if order.get("snapshot"):
                result["snapshot"] = order["snapshot"]
            result["trigger"] = order.get("reason", order.get("track", ""))
            if result["qty"]:
                if side == "buy":
                    entry = i
                    peak = 0
                    stop = order["stop"]
                    track = order["track"]
                else:
                    result.update(hold=i - entry, track=track)
                    entry = None
                    cool = i + cfg["cooldown"]
                order = None
            elif side == "buy":
                order = None
        p.settle(d)
        invested = p.qty(u) * r.close
        if variant == "溢价收缩" and entry is not None and m["board"] == "跨境ETF":
            if entry == i:
                p.book.cash -= D(round(invested * 0.02, 2))
        curve.append(
            dict(
                day=d,
                equity=float(p.cash + p.pending_cash) + invested,
                receivable=float(p.pending_cash),
                invested=invested,
                track=track if entry is not None else "现金",
                stage="上行" if r.slope > 0 else "下行",
            )
        )
        if order:
            continue
        if entry is not None:
            why, stop, peak = exit_step(
                r, track, stop, peak, i - entry + 1, cfg, variant == "30日退出"
            )
            if variant == "持有":
                why = ""
            if variant == "均线":
                why = "均线下穿" if r.ma20 < r.ma60 else ""
            if status.get("status") in ("ST", "退市整理"):
                why = "风险警示或退市整理"
            if why:
                order = dict(
                    side="sell", date=d, due=i + 1 + (variant == "延迟一日"), reason=why
                )
            continue
        if (
            i <= cool
            or status.get("halt")
            or status.get("status") in ("ST", "退市整理")
            or d < m["listed"]
            or d > m.get("end", "9999")
            or not r.volume
            or not r.liq >= cfg["min_amount"]
        ):
            continue
        if checks is not None:
            frozen = checks.get(d)
            if (
                frozen
                and frozen.get("qty")
                and frozen.get("stop")
                and frozen.get("expires")
            ):
                order = dict(
                    side="buy",
                    qty=int(frozen["qty"]),
                    stop=frozen["stop"] * r.scale,
                    scale=r.scale,
                    track=frozen["track"],
                    date=d,
                    liq=frozen["liquidity"],
                    due=i + 1,
                    rule=frozen["rule"],
                    expires=frozen["expires"],
                    snapshot=frozen["run"],
                )
            continue
        sig = classify(r, cfg, stock, shallow=shallow)
        if variant == "持有":
            sig.update(track="持有", stop=0)
            q = units(int(float(p.cash) * 0.97 / r.close), rule(m, d))
        else:
            if variant == "均线":
                if r.ma20 <= r.ma60:
                    continue
                sig.update(track="均线", stop=r.close * 0.92)
            else:
                if sig["state"] != "已确认" or any(
                    z.broken for z in rows[i - cfg["cooldown"] + 1 : i + 1]
                ):
                    continue
                a = sig["track"].startswith("A")
                if a and not r.recovered:
                    continue
                if entry_filter is not None and not entry_filter(
                    sig["track"], r.ma60, r.ma120
                ):
                    continue
                if (variant == "仅A" and not a) or (variant == "仅B" and a):
                    continue
                if variant == "量价" and not r.volume_ok:
                    continue
                if variant == "波动" and not 0.006 <= r.vol <= 0.08:
                    continue
                if variant == "相对宽基" and (
                    benchmark is None
                    or d not in benchmark.index
                    or not r.strength >= benchmark.loc[d, "strength"]
                ):
                    continue
                if a and variant == "ADX" and not r.adx < 25:
                    continue
                if a and variant in ("Hurst", "OU"):
                    if diags is None:
                        diags = {}
                    if d not in diags:
                        diags[d] = diagnostics(f.c.iloc[: i + 1])
                    z = diags[d]
                    if variant == "Hurst" and z.get("hurst", 1) >= 0.5:
                        continue
                    if variant == "OU" and not 10 <= (z.get("half") or 0) <= 30:
                        continue
            q = size(
                m,
                rule(m, d),
                r.close,
                sig["stop"],
                float(p.cash),
                float(p.cash),
                float(p.cash),
                r.liq,
                d,
                cfg,
            )[0]
        if q:
            order = dict(
                side="buy",
                qty=q,
                stop=sig["stop"] * r.scale,
                scale=r.scale,
                track=sig["track"],
                date=d,
                liq=r.liq,
                due=i + 1 + (variant == "延迟一日"),
            )
            if cfg.get("study_band"):
                order["band"] = band(r.close, sig["stop"], stock)
    return pd.DataFrame(curve).set_index("day"), p.events


def metrics(curve, events, capital):
    from quantstats import stats as qs

    nav = curve.equity.copy()
    nav.index = pd.to_datetime(nav.index)
    ret = nav.pct_change().fillna(0)
    dd = qs.to_drawdown_series(nav)
    trough = dd.idxmin()
    peak = nav.loc[:trough].idxmax()
    recover = nav.loc[trough:][nav.loc[trough:] >= nav[peak]]
    orders = [e for e in events if e["side"] in ["buy", "sell"]]
    filled = [e for e in orders if e["qty"]]
    return dict(
        start=curve.index[0],
        end=curve.index[-1],
        days=len(nav),
        net=round(float(qs.comp(ret)), 6),
        drawdown=round(float(qs.max_drawdown(nav)), 6),
        recovery=None
        if recover.empty
        else int(nav.index.get_loc(recover.index[0]) - nav.index.get_loc(peak)),
        sharpe=round(float(qs.sharpe(ret, periods=242)), 4)
        if ret.std() > 1e-12
        else None,
        exposure=round(float((curve.invested / curve.equity).mean()), 5),
        turnover=round(sum(float(e["price"]) * e["qty"] for e in filled) / capital, 5),
        fills=len(filled),
        holding=[e["hold"] for e in filled if "hold" in e],
        rejection=round(1 - len(filled) / len(orders), 5) if orders else None,
        rejected=dict(Counter(e["reason"] for e in orders if e["reason"])),
    )


def windows(curve, events, capital):
    out = {"全期": metrics(curve, events, capital)}
    for year in sorted(
        {
            d[:4]
            for d in curve.index
            if d[:4] in ("2019", "2020", "2021", "2024", "2025", "2026")
        }
    ):
        part = curve.loc[year + "-01-01" : year + "-12-31"]
        if len(part) < 2:
            continue
        base = curve.loc[curve.index < part.index[0]].tail(1)
        sub = pd.concat([base, part])
        ev = [e for e in events if e["day"].startswith(year)]
        out[year] = metrics(sub, ev, sub.equity.iloc[0])
        out[year].update(days=len(part), start=part.index[0])
    return out


def study(db, cfg, cut, out, full=False, forward=False):
    wm = mark(db)
    meta = {m["uid"]: m for m in read(db, "meta", cut, wm=wm)}
    bench = frame(db, "sh510300", cut, wm, cfg["history_start"])
    summary = []
    sleeves = {}
    curves = {}
    logs = []
    calendars = read(db, "calendar", cut, wm=wm)
    sessions = calendars[-1]["days"] if calendars else []
    frozen = {}
    if forward:
        for row in db.execute(
            "select cut,result from runs where cut<=? order by cut,rowid", (cut,)
        ):
            a = json_load(row["result"])
            if (
                row["cut"][:10] != a["session"]
                or a.get("purpose") != "daily"
                or a["errors"]
            ):
                continue
            frozen[a["session"]] = {
                r["uid"]: dict(r, run=a["run"])
                for r in a["rows"]
                if r["qty"] and not r["gates"] and r["date"] == a["session"]
            }
    for u in cfg["watch"]:
        if u not in meta:
            continue
        m = meta[u]
        f = frame(db, u, cut, wm, cfg["history_start"])
        if (
            len(f) < 252
            or m["kind"] == "otc"
            or not m.get("listed")
            or m["source"] == "新浪ETF待分类"
        ):
            continue
        if "end" in m:
            f = f.loc[: m["end"]]
        if len(f) < 252:
            continue
        from .panel import trading_days

        trade = trading_days(
            read(db, "status_history", cut, u, wm),
            read(db, "trade", cut, u, wm),
            cfg["history_start"],
            cut[:10],
        )
        from .delisting import apply_window

        for window in read(db, "delist_window", cut, u, wm):
            apply_window(trade, window)
        checks = None
        if forward:
            checks = {day: items[u] for day, items in frozen.items() if u in items}
        diags = {}
        for v in VARIANTS if full and not forward else ["双轨"]:
            if v == "溢价收缩" and m["board"] != "跨境ETF":
                continue
            if not stock_variant(m, v):
                continue
            curve, events = run_one(
                m,
                f,
                cfg,
                v,
                bench,
                diags,
                checks,
                trade,
                sessions,
                payment_dates(db, u, cut, wm),
            )
            if v in ["双轨", "均线", "持有"]:
                sleeves.setdefault(v, {})[u] = curve.equity
            if v == "双轨":
                curves[u] = curve.reset_index().to_dict("records")
            logs.extend(dict(e, variant=v) for e in events)
            ret = curve.equity.pct_change().fillna(0)
            stages = {
                k: round(float((1 + ret.loc[g.index]).prod() - 1), 6)
                for k, g in curve.groupby("stage")
            }
            summary.append(
                dict(
                    uid=u,
                    board=m["board"],
                    variant=v,
                    implicit=int(f.implicit.sum()),
                    observed_status_days=len(trade),
                    stages=stages,
                    windows=windows(curve, events, cfg["capital"]),
                )
            )
    if not summary:
        raise ValueError("没有 252 根以上的场内样本")
    basket = {}
    for v, cols in sleeves.items():
        weights = pd.concat(cols, axis=1).sort_index().ffill().fillna(cfg["capital"])
        eq = weights.mean(axis=1)
        basket[v] = {
            year: round(float((1 + part).prod() - 1), 6)
            for year, part in eq.pct_change().fillna(0).groupby(eq.index.str[:4])
        }
    out.mkdir(parents=True, exist_ok=True)
    header = (
        f"冻结信号与数量上限 + 重建价格，交易日快照 {len(frozen)} 个，入场计划 {sum(map(len, frozen.values()))} 笔。快照前区间没有前向证据"
        if forward
        else "事后重建 · 存续样本 · 仅择时，未验证交易约束与优势"
    )
    checks = {}
    for row in summary:
        if row["variant"] != "双轨":
            continue
        u = row["uid"]
        oos = row["windows"].get("2026")
        checks[u] = ["历史池及当时可见交易约束不全"]
        if not oos or oos["days"] < 200:
            checks[u].append("独立期少于 200 日")
        if not oos or len(oos["holding"]) < 30:
            checks[u].append("独立期平仓不足 30 笔")
        if row["implicit"]:
            checks[u].append("部分除权无法还原到账金额")
    result = dict(
        cut=cut,
        watermark=wm,
        code=fingerprint(),
        cfg=cfg,
        mode=header,
        summary=summary,
        basket=basket,
        curves=curves,
        orders=logs,
        disqualifiers=checks,
    )
    atomic(out / "results.json", encode(result))

    def pct(x):
        return "—" if x is None else f"{x:.2%}"

    lines = [
        "# 澄选 · 回放记录",
        "",
        header,
        "",
        cut + " · " + result["code"],
        "",
        "年度固定等权子账户净收益（缺失期留现金，末价冻结）",
        "",
        encode(basket),
        "",
        "|证券|板块|情景|区间|净收益|最大回撤|恢复日数|夏普|占用|换手|成交|未成交率|平仓持有天数|",
        "|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for item in summary:
        for span, z in item["windows"].items():
            if span not in ["全期", "2026"]:
                continue
            lines.append(
                "|"
                + "|".join(
                    map(
                        str,
                        [
                            item["uid"],
                            item["board"],
                            item["variant"],
                            span,
                            pct(z["net"]),
                            pct(z["drawdown"]),
                            z["recovery"] if z["recovery"] is not None else "未恢复",
                            z["sharpe"],
                            pct(z["exposure"]),
                            z["turnover"],
                            z["fills"],
                            pct(z["rejection"]),
                            z["holding"],
                        ],
                    )
                )
                + "|"
            )
    lines[3:3] = [
        "**收益优先与回撤优先均不通过证据门槛。** 历史样本、权限、公告与费用版本未齐全，不能据此推断可执行收益。",
        "",
        *[f"- {u}　{'、'.join(reasons)}" for u, reasons in checks.items()],
        "",
        "净收益含模拟成本。持有情景用 97% 资金尝试买入，双轨和均线受风险预算限制。低仓位可使回撤变小。恢复日数从峰值数到重新到达峰值，未成交率按订单尝试次数计算。空值表示没有可计算的样本。",
        "",
    ]
    atomic(out / "回测.md", "\n".join(lines))
    return len(summary)


def stock_variant(m, v):
    return m["kind"] == "stock" or v not in ["量价", "波动", "相对宽基"]


def json_load(s):
    import json

    return json.loads(s)

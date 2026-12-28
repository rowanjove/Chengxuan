"""同一现金账本的组合研究。复用正式信号、规则、PyBroker 和 QuantStats。"""

from collections import Counter, defaultdict
import csv
from io import StringIO
from types import SimpleNamespace
import numpy as np
import pandas as pd
from .data import BOARDS
from .store import mark, read, encode, atomic, fingerprint
from .scan import Market
from .history import num, points, scales
from .signals import technical, classify, exit_step, frame
from .entry import band, outside
from .broker import Broker
from .rules import size, rule, price_at_open
from .research import windows, run_one, payment_dates


def prepare(db, cfg, cut, wm, panel=None, end=None, *, shallow=False):
    cache = Market(db, cut, wm)
    live = {m["uid"]: m for m in read(db, "meta", cut, wm=wm) if m["kind"] == "stock"}
    universe = {
        u: dict(
            uid=u,
            kind="stock",
            listed=r["ipoDate"],
            end=r["outDate"] or "9999-12-31",
            board=live.get(u, {}).get("board", "历史板块待核"),
        )
        for u, r in cache.listing.items()
        if r["type"] == "1" and u != "sh689009"
    }
    for u, m in live.items():
        if m["board"] == "北交所" and m.get("listed"):
            universe[u] = m
    if panel is not None:
        universe = {u: dict(universe[u], board=b) for u, b in panel.items()}
    from .panel import trading_days, TradeSeries
    from .delisting import apply_window

    exit_windows = {
        r["uid"]: r for r in read(db, "delist_window", cut, wm=wm, until=end)
    }

    calendars = read(db, "calendar", cut, wm=wm)
    if not calendars or not cache.blocks:
        raise ValueError("须先更新名册及交易日历并导入历史日线")
    cal = calendars[-1]["days"]
    last = max(
        [d["last"] for d in cache.blocks.values()]
        + [
            r["day"]
            for rows in cache.bar.values()
            for r in rows
            if r.get("volume", 0) > 0
        ]
    )
    dates = [
        d
        for d in cal
        if cfg["history_start"] <= d <= min(last, cut[:10], end or "9999")
    ]
    if len(dates) < 252:
        raise ValueError("交易日不足")
    days = np.array([num(d) for d in dates])
    day_index = {day: i for i, day in enumerate(dates)}
    table = {}
    counts = defaultdict(Counter)
    signals = defaultdict(list)
    cross = defaultdict(list)
    base = defaultdict(list)
    audit = {}
    payouts = {
        (r["uid"], r["day"]): r for r in read(db, "paydate", cut, wm=wm) if r["matched"]
    }
    panel_actions = defaultdict(dict)
    action_kind = "panel_div" if panel is not None else "study_action"
    for row in read(db, action_kind, cut, wm=wm):
        panel_actions[row["uid"]][row["day"]] = row
    for idx, (u, m) in enumerate(sorted(universe.items())):
        if idx % 500 == 0:
            print("组合预计算", idx, len(universe), flush=True)
        stat = counts[m["board"]]
        stat["名册"] += 1
        a = cache.series(u)
        d = a["date"]
        if not len(d):
            stat["无日线"] += 1
            continue
        mask = (
            (d >= max(days[0], num(m["listed"])))
            & (d <= num(m.get("end", "9999-12-31")))
            & np.isin(d, days)
        )
        if mask.sum() < 251:
            stat["区间或预热不足"] += 1
            continue
        a = {k: v[mask] for k, v in a.items()}
        pts = points(cache.adjust.get(u), cache.factor[u])
        if not pts:
            stat["无因子"] += 1
            continue
        try:
            scale = scales(a, pts, cache.action[u])
        except ValueError:
            stat["因子异常"] += 1
            continue
        ix = np.searchsorted(days, a["date"])
        # 按交易日索引，不给停牌日补造 K 线
        f = technical(pd.DataFrame(dict(a, scale=scale)))
        eligible = (f.liq >= cfg["min_amount"]) & (f.vol > 0) & (f.index >= 250)
        blocks = read(db, "status_history", cut, u, wm, until=dates[-1])
        trading = trading_days(blocks, cache.trade[u], dates[0], dates[-1])
        apply_window(trading, exit_windows.get(u))
        actions = {
            r["day"]: dict(
                r,
                pay=r.get("pay")
                if r.get("verified")
                else payouts.get((u, r["day"]), {}).get("pay"),
            )
            for r in cache.action[u]
        }
        for d, action in panel_actions[u].items():
            prior = actions.get(d)
            if prior and prior.get("verified"):
                continue
            if (
                panel is None
                and prior
                and any(
                    abs(action[key] - prior[key]) > 1e-5 for key in ("cash", "ratio")
                )
            ):
                continue
            actions[d] = action
        st = np.array(
            [
                trading.get(dates[i], {}).get("status", "未知") not in ("正常", "未知")
                for i in ix
            ]
        )
        halted = np.array([trading.get(dates[i], {}).get("halt", False) for i in ix])
        eligible &= ~st & ~halted
        aligned = np.full(len(days), -1, dtype=np.int32)
        aligned[ix] = np.arange(len(ix))
        table[u] = dict(
            index=aligned,
            trade=TradeSeries(day_index, trading) if trading else {},
            full_status=all(dates[i] in trading for i in ix),
            actions=actions,
            **{
                k: f[k].to_numpy(copy=True)
                for k in (
                    "close",
                    "open",
                    "low",
                    "high",
                    "volume",
                    "scale",
                    "atr",
                    "hi",
                    "ma120",
                    "ma20",
                    "ma60",
                    "liq",
                    "vol",
                )
            },
        )
        stat["入池"] += 1
        if m.get("end", "9999") <= dates[-1]:
            stat["含退市"] += 1
        audit[u] = dict(
            start=dates[ix[0]],
            end=dates[ix[-1]],
            rows=len(ix),
            listing=m["listed"],
            delisting=m.get("end"),
            board=m["board"],
            status_days=len(trading),
            events=len(actions),
            adjustments=int((np.diff(scale) != 0).sum()),
        )
        # 初筛压缩为可能触发的日期，最终触发仍使用同一个 classify。
        turn = (
            f.right
            & eligible
            & ~f.broken.rolling(cfg["cooldown"], min_periods=1).max().astype(bool)
        )
        table[u]["box_turn"] = (
            turn & f.volume_ok & f.vol.between(0.006, 0.08)
        ).to_numpy()
        possible = turn & (
            ((f.q120 <= 0.20) & (f.q250 <= 0.45) & f.recovered)
            | f.draw.between(0 if shallow else 0.05, 0.18)
        )
        for r in f.loc[possible].itertuples():
            i = r.Index
            sig = classify(r, cfg, True, shallow=shallow)
            if sig["state"] != "已确认" or (
                sig["track"].startswith("A") and not r.recovered
            ):
                continue
            signals[ix[i]].append(
                (
                    u,
                    sig["track"],
                    sig["score"],
                    sig["stop"],
                    float(r.vol),
                    bool(r.volume_ok),
                )
            )
        for i in np.flatnonzero(
            eligible & (f.ma20 > f.ma60) & (f.ma20.shift() <= f.ma60.shift())
        ):
            cross[ix[i]].append(
                (u, "均线", 0, a["close"][i] * 0.92, float(f.vol.iat[i]), True)
            )
        for i in np.flatnonzero(eligible):
            j = ix[i]
            if j == 250 or dates[j][:7] != dates[j - 1][:7]:
                base[j].append(
                    (u, "等额", 0, a["close"][i] * 0.92, float(f.vol.iat[i]), True)
                )
    return dates, universe, table, signals, cross, base, counts, audit


def at(t, i):
    return SimpleNamespace(
        c=t["close"][i] * t["scale"][i],
        h=t["high"][i] * t["scale"][i],
        ma120=t["ma120"][i],
        hi=t["hi"][i],
        atr=t["atr"][i],
    )


def bar(t, i, day):
    values = {k: t[k][i] for k in ("open", "high", "low", "close", "volume")}
    values["ref"] = t["close"][i - 1] * t["scale"][i - 1] / t["scale"][i]
    evidence = t["trade"].get(day)
    if evidence:
        values["halt"] = (
            evidence["halt"] or abs(evidence["close"] - values["close"]) > 0.0001
        )
        values["ref"] = evidence["ref"]
        if "up" in evidence:
            values.update(up=evidence["up"], down=evidence["down"])
    return values


def run(
    prepared,
    cfg,
    variant,
    board=None,
    *,
    first=250,
    strict=False,
    regime=None,
    alerts=None,
):
    days, meta, table, signals, cross, base, _, _ = prepared
    cfg = dict(cfg, cost_mult=2 if variant == "双倍成本" else 1)
    broker = Broker(cfg["capital"], meta, cfg)
    positions = {}
    pending = {}
    cool = {}
    curve = []
    flags = Counter()
    source = {"均线": cross, "等额": base}.get(variant, signals)
    delay = 2 if variant == "延迟一日" else 1
    for j in range(first, len(days)):
        day = days[j]
        for u, x in list(positions.items()):
            t = table[u]
            i = t["index"][j]
            action = t["actions"].get(day)
            if action:
                if action.get("rights_skipped"):
                    flags["未认购配股"] += 1
                    broker.log(
                        u, day, "配股", reason="未发出缴款指令，保留原股数和现金"
                    )
                if action["ratio"] != 1 and action.get("stock_day", "") > day:
                    x["locked_until"] = action["stock_day"]
                if action["cash"] and not action.get("pay"):
                    flags["派息日未核"] += 1
                broker.action(
                    u,
                    day,
                    action["cash"],
                    action["ratio"],
                    action.get("pay") or "9999-12-31",
                )
            if i < 0:
                if action and action.get("halt_ref") is not None:
                    # 停牌中派息，旧估值须同步除息；复牌首根的因子已在此入账。
                    x["price"] = action["halt_ref"]
                flags["持仓无成交日"] += 1
                continue
            if (
                not action
                and day not in t.get("settled_scales", ())
                and t["scale"][i] != t["scale"][i - 1]
            ):
                flags["在仓隐含权益未结算"] += 1
                broker.log(u, day, "核对", reason="仅有因子，现金与份额未变更")
        for u, order in sorted(
            list(pending.items()), key=lambda x: x[1]["side"] == "buy"
        ):
            if j < order["due"]:
                continue
            t = table[u]
            i = t["index"][j]
            buy = order["side"] == "buy"
            m = meta[u]
            state = t["trade"].get(day, {}).get("status", "未知")
            if state == "未知":
                flags["下单日风险状态未知"] += 1
            status = "正常" if state == "未知" else state
            reason = ""
            q = broker.qty(u)
            if not buy and positions[u].get("locked_until", "") > day:
                reason = "送转股份未上市，整仓退出顺延"
            elif (strict or variant == "状态核验") and state == "未知":
                reason = "无当日交易状态证据"
            elif i < 0:
                reason = "无交易行或停牌"
            else:
                b = bar(t, i, day)
                if buy:
                    r = rule(m, day, status, i + 1)
                    try:
                        p, reason = price_at_open(b, r, "buy", cfg)
                    except ValueError as exc:
                        reason = str(exc)
                    if t["scale"][i] != order["scale"]:
                        reason = "权益变化撤单"
                    elif not reason and outside(order, b["open"]):
                        reason = "开盘超出观察区间"
                    elif not reason and float(p) <= order["stop"]:
                        reason = "跳空失效"
                    if not reason:
                        q = min(
                            order["qty"],
                            size(
                                m,
                                r,
                                float(p),
                                order["stop"],
                                float(broker.cash),
                                order["equity"],
                                order["budget"],
                                order["liq"],
                                day,
                                cfg,
                                order["risk"],
                            )[0],
                        )
                        if not q:
                            reason = "开盘预算不足"
            if reason:
                result = broker.log(u, day, order["side"], reason=reason)
            else:
                result = broker.order(
                    u,
                    day,
                    order["side"],
                    q,
                    b,
                    signal=order["signal"],
                    expires=day if buy else "",
                    status=status,
                    age=i + 1,
                )
            result.update(
                signal=order["signal"],
                track=order["track"],
                status=state,
                board=m["board"],
                trigger=order.get("trigger", ""),
            )
            if buy or result["qty"]:
                pending.pop(u)
            if not result["qty"]:
                continue
            if buy:
                positions[u] = dict(
                    entry=j,
                    track=order["track"],
                    line=order["stop"] * t["scale"][i],
                    peak=0,
                    price=float(result["price"]),
                    scale=t["scale"][i],
                    locked_until="",
                )
                if "target" in order:
                    positions[u]["target"] = order["target"] * t["scale"][i]
            else:
                result["hold"] = j - positions.pop(u)["entry"]
                cool[u] = j + cfg["cooldown"]
        invested = risk = 0
        for u, x in positions.items():
            t = table[u]
            i = t["index"][j]
            if i >= 0:
                x.update(price=t["close"][i], scale=t["scale"][i])
                why, x["line"], x["peak"] = exit_step(
                    at(t, i), x["track"], x["line"], x["peak"], j - x["entry"] + 1, cfg
                )
                if "target" in x and not why:
                    if x["price"] * x["scale"] >= x["target"]:
                        why = "长期箱体卖区"
                    elif j - x["entry"] + 1 >= 60:
                        why = "时间退出"
                if variant == "均线":
                    why = "均线下穿" if t["ma20"][i] < t["ma60"][i] else ""
                if variant == "等额":
                    why = "月度复核" if day[:7] != days[x["entry"]][:7] else ""
                if t["trade"].get(day, {}).get("status") in ("ST", "退市整理"):
                    why = "风险警示或退市整理"
                if why and u not in pending:
                    pending[u] = dict(
                        side="sell",
                        signal=day,
                        due=j + delay,
                        track=x["track"],
                        trigger=why,
                    )
            invested += broker.qty(u) * x["price"]
            risk += broker.qty(u) * max(0, x["price"] - x["line"] / x["scale"])
        broker.settle(day)
        equity = float(broker.cash + broker.pending_cash) + invested
        curve.append(
            dict(
                day=day,
                equity=equity,
                invested=invested,
                cash=float(broker.cash),
                receivable=float(broker.pending_cash),
                positions=len(positions),
            )
        )
        slots = (
            cfg["max_positions"]
            - len(positions)
            - sum(o["side"] == "buy" for o in pending.values())
        )
        if slots <= 0 or j + delay >= len(days):
            continue
        if regime is not None and not regime.get(day, False):
            flags["宽基暂停日"] += 1
            continue
        pool = [
            v
            for v in source.get(j, [])
            if (not board or meta[v[0]]["board"] == board)
            and (
                not strict
                or (
                    table[v[0]]["trade"].get(day, {}).get("status") == "正常"
                    and not bar(table[v[0]], table[v[0]]["index"][j], day).get("halt")
                )
            )
            and (not alerts or day not in alerts.get(v[0], set()))
            and (variant != "状态核验" or table[v[0]]["full_status"])
            and v[0] not in positions
            and v[0] not in pending
            and cool.get(v[0], -1) < j
            and (variant != "量价" or v[-1])
            and (variant != "波动" or 0.006 <= v[4] <= 0.08)
        ]
        chosen = sorted(pool, key=lambda x: (-x[2], x[0]))[:slots]
        if not chosen:
            continue
        remaining = [o for o in pending.values() if o["side"] == "buy"]
        cap = min(float(broker.cash), equity * cfg["stocks_cap"] - invested) - sum(
            o["budget"] for o in remaining
        )
        risk_left = (
            equity * cfg["total_risk"] - risk - sum(o["risk"] for o in remaining)
        )
        weights = [
            1 if variant == "等额" else 1 / max(v[4], cfg["vol_floor"]) for v in chosen
        ]
        for (u, tr, score, stop, vol, detail), weight in zip(chosen, weights):
            t = table[u]
            i = t["index"][j]
            budget = cap * weight / sum(weights)
            q, _, loss = size(
                meta[u],
                rule(meta[u], day),
                t["close"][i],
                stop,
                float(broker.cash),
                equity,
                budget,
                t["liq"][i],
                day,
                cfg,
                risk_left,
            )
            if not q:
                continue
            pending[u] = dict(
                side="buy",
                signal=day,
                due=j + delay,
                qty=q,
                stop=stop,
                scale=t["scale"][i],
                track=tr,
                budget=budget,
                equity=equity,
                liq=t["liq"][i],
                risk=loss,
            )
            if tr == "R 长期箱体":
                pending[u].update(band=detail["bounds"], target=detail["sell"])
            elif cfg.get("study_band"):
                pending[u]["band"] = band(t["close"][i], stop, True)
            risk_left -= loss
    df = pd.DataFrame(curve).set_index("day")
    return dict(
        windows=windows(df, broker.events, cfg["capital"]),
        orders=broker.events,
        curve=curve,
        flags=flags,
        positions=positions,
        pending=pending,
    )


def equal_index(days, table, base, capital, first=250):
    """全池等权研究指数，分数份额，不假设小账户可以买齐。"""
    units, prices, curve, resets = {}, {}, [], []
    cash = float(capital)
    for j in range(first, len(days)):
        if j > first and j - 1 in base:
            target = {v[0] for v in base[j - 1]}
            available = {}
            for u in sorted(target | units.keys()):
                t = table[u]
                i = t["index"][j]
                trade = t["trade"].get(days[j], {})
                if i < 0 or trade.get("halt"):
                    continue
                # 按复权开盘计价。缺行情的旧份额继续保留，以后再调仓。
                price = t["open"][i] * t["scale"][i]
                cash += units.pop(u, 0) * price
                if u in target and trade.get("status") not in ("ST", "退市整理"):
                    available[u] = price
            resets.append(
                dict(
                    day=days[j],
                    signal=days[j - 1],
                    eligible=len(target),
                    allocated=len(available),
                    locked=sorted(units),
                )
            )
            if available:
                weight = cash / len(available)
                units.update({u: weight / p for u, p in available.items()})
                cash = 0.0
        invested = 0.0
        for u, q in units.items():
            t = table[u]
            i = t["index"][j]
            if i >= 0:
                prices[u] = t["close"][i] * t["scale"][i]
            invested += q * prices[u]
        curve.append(
            dict(
                day=days[j],
                equity=cash + invested,
                invested=invested,
                cash=cash,
                positions=len(units),
            )
        )
    return dict(
        curve=curve,
        resets=resets,
        windows=windows(pd.DataFrame(curve).set_index("day"), [], capital),
    )


def missing_status(orders):
    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["kind", "uid", "day", "tag", "published", "source", "json"])
    for d, u in sorted(
        {
            (e["day"], e["uid"])
            for e in orders
            if e.get("status") == "未知" and e["side"] in ("buy", "sell")
        }
    ):
        writer.writerow(
            [
                "trade",
                u,
                d,
                "",
                "",
                "",
                encode(
                    dict(
                        verified=False,
                        status="",
                        halt=None,
                        close=None,
                        ref=None,
                        up=None,
                        down=None,
                    )
                ),
            ]
        )
    return "\ufeff" + output.getvalue()


def study(db, cfg, cut, dest):
    wm = mark(db)
    version = fingerprint()
    data = prepare(db, cfg, cut, wm)
    if not data[2]:
        raise ValueError("没有符合区间的历史样本")
    dest.mkdir(parents=True, exist_ok=True)
    line = [
        "# 股票组合研究 · 仅择时",
        "",
        cut + " · " + version + " · 数据版本 " + str(wm),
        "",
        "按上市与终止日截断，纳入有因子的退市记录。历史板块待核按普通股研究，北交所和分板块统计仍有存续偏差。只在有成交时更新估值，缺失沿用末价。权益仅有因子时不猜现金和份额。风险状态缺失时仅模拟常规规则，不能视作历史可执行。",
        "",
        "等额组按月初代码顺序取可用仓位，等额预算后受整手、风险和现金约束。历史行业未知，没有套用当前行业。均线组用金叉，双轨按各自得分排序。",
        "",
        "状态核验组只保留区间内每根交易日线都有独立状态记录的证券，共 "
        + str(sum(t["full_status"] for t in data[2].values()))
        + " 只。部分交易区间依据早期模拟订单事后补查，覆盖不均，结果仅作压力测试。北交所按当前名册重建片段，沪深退市股仅进入合并组。",
        "",
        "两项目标均未通过证据门槛。历史身份、逐日风险、行业和权益资料不全。",
        "",
        "|范围|2026 净收益|最大回撤|资金占用|成交笔数|拒绝率|未核状态尝试（全期）|仅有因子的在仓权益（全期）|",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    index = equal_index(data[0], data[2], data[5], cfg["capital"])
    results = {}
    regime = None
    fund = read(db, "meta", cut, "sh510300", wm)
    if fund:
        bench = frame(db, "sh510300", cut, wm, cfg["history_start"])
        if len(bench) >= 252:
            regime = {r.Index: bool(r.c >= r.ma120) for r in bench.itertuples()}
            curve, orders = run_one(
                fund[-1],
                bench,
                cfg,
                "持有",
                sessions=data[0],
                payouts=payment_dates(db, "sh510300", cut, wm),
            )
            if curve.index[0] == data[0][250] and curve.index[-1] == data[0][-1]:
                aligned = curve.reindex(data[0][250:]).ffill()
                results["沪深300ETF持有"] = dict(
                    windows=windows(aligned, orders, cfg["capital"]),
                    orders=orders,
                    curve=aligned.reset_index().to_dict("records"),
                )
                x = results["沪深300ETF持有"]["windows"].get("2026")
                if x:
                    rate = (
                        "—" if x["rejection"] is None else format(x["rejection"], ".2%")
                    )
                    line.append(
                        f"|沪深300ETF持有|{x['net']:.2%}|{x['drawdown']:.2%}|{x['exposure']:.2%}|{x['fills']}|{rate}|—|—|"
                    )
    from .disclosures import alert_days

    alerts = alert_days(read(db, "event", cut, wm=wm), data[2])
    extended = (
        {
            "仅公告过滤": "双轨",
            "宽基与公告": "双轨",
            "宽基与公告·延迟": "延迟一日",
            "宽基与公告·双费": "双倍成本",
        }
        if regime
        else {}
    )
    strict_variants = {
        "逐日核验·双轨": "双轨",
        "逐日核验·均线": "均线",
        "逐日核验·宽基与公告": "宽基与公告",
        "逐日核验·宽基与公告·双费": "宽基与公告·双费",
        "逐日核验·宽基与公告·延迟": "宽基与公告·延迟",
    }
    if not extended:
        strict_variants = {
            k: v
            for k, v in strict_variants.items()
            if v not in ("宽基与公告", "宽基与公告·双费", "宽基与公告·延迟")
        }
    for variant, board in [
        (v, None)
        for v in (
            "双轨",
            "均线",
            "等额",
            "量价",
            "波动",
            "双倍成本",
            "延迟一日",
            "状态核验",
            *extended,
            *strict_variants,
        )
    ] + [("双轨", b) for b in BOARDS]:
        name = board or variant
        underlying = strict_variants.get(variant, variant)
        r = run(
            data,
            cfg,
            extended.get(underlying, underlying),
            board,
            strict=variant in strict_variants,
            regime=regime if underlying.startswith("宽基与公告") else None,
            alerts=alerts if underlying in extended else None,
        )
        results[name] = r
        x = r["windows"].get("2026")
        if x:
            rate = "—" if x["rejection"] is None else format(x["rejection"], ".2%")
            line.append(
                f"|{name}|{x['net']:.2%}|{x['drawdown']:.2%}|{x['exposure']:.2%}|{x['fills']}|{rate}|{r['flags']['下单日风险状态未知']}|{r['flags']['在仓隐含权益未结算']}|"
            )
        print(name, len(r["orders"]), flush=True)
    line += [
        "",
        "0.3 扩展组按高危公告标题的次日起 30 个自然日暂停新增。宽基与公告组另外要求 510300 复权收盘不低于 120 日均价。此前已查看本区间，扩展对照只作诊断。",
        "",
        "逐日核验组在信号日检查当时重建的状态和价格，成交日缺状态一律拒单。卖出受阻继续持仓。没有按未来整段状态齐全与否选股。其余组除状态核验组外均对未知状态假设常规规则。严格筛查仍会偏向资料可得的市场，股票日状态不能证明盘中可成交。",
        "",
        "沪深 300 ETF 持有组以 510300 为代理，按初始可用资金 97% 申报，次开成交，受整手与成本约束。仅起止日一致时显示。风险预算组常有较高现金比例。",
        "",
        "## 同池等权指数（毛收益）",
        "",
        "每月首个交易日收盘按相同历史池、预热、已知风险和流动性筛选，次日复权开盘在可用成分间等权。缺交易行的旧仓沿用末价且不释放，直到后续可调仓。指数允许分数份额，不计费用、滑点与涨跌停，供比较市场走势。上表等额组另测有限资金和手数约束。",
        "",
        *[
            f"- {k}　收益 {v['net']:.2%}，最大回撤 {v['drawdown']:.2%}"
            for k, v in index["windows"].items()
        ],
        "",
        "## 样本核算",
        "",
        encode(data[6]),
    ]
    atomic(
        dest / "results.json",
        encode(
            dict(
                cut=cut,
                wm=wm,
                code=version,
                settings=cfg,
                coverage=data[6],
                universe=data[7],
                equal_index=index,
                results=results,
            )
        ),
    )
    atomic(dest / "组合回放.md", "\n".join(line))
    atomic(dest / "待核交易日.csv", missing_status(results["双轨"]["orders"]))
    atomic(
        dest / "各组待核交易日.csv",
        missing_status(e for group in results.values() for e in group["orders"]),
    )

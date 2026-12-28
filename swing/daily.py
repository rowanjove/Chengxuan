from collections import defaultdict, Counter
from datetime import date, timedelta
from .store import mark, read, fingerprint
from .account import account
from .signals import frame, classify, exit_step
from .rules import rule, size, fees, units, tick
from .funds import premium, check_terms, schedule
from . import VERSION
from .selection import periods
from . import rangebox


def latest(rows):
    return {r["uid"]: r for r in rows}


def build(db, cfg, cut, wm=None, errors=None):
    wm = mark(db) if wm is None else wm

    def get(k, **kwargs):
        return read(db, k, cut, wm=wm, **kwargs)

    today = cut[:10]
    acct = account(db, cut, wm)
    cal = get("calendar")
    days = cal[-1]["days"] if cal else []
    session = max(
        [d for d in days if d < today or d == today and cut[11:16] >= "15:10"],
        default=today,
    )
    nxt = next((d for d in days if d > session), "待核日历")
    meta = latest(get("meta"))
    labels = latest(get("category"))
    if cfg.get("sh_only"):
        from .quotes import symbol as in_scope

        meta = {
            u: m for u, m in meta.items() if in_scope(u, m["name"]) or u in acct["lots"]
        }
        labels = {u: m for u, m in labels.items() if u in meta}
    for u, m in meta.items():
        if m.get("pending") and m["kind"] == "etf" and u in labels:
            m["board"] = labels[u]["board"]
            m["category"] = labels[u]["category"]
    health = get("health")
    health = health[-1] if health else {}
    errors = list(errors or []) + health.get("errors", [])
    cache = {
        k: latest(get(k))
        for k in [
            "review",
            "reference",
            "limit",
            "terms",
            "rule",
            "checked",
            "lookthrough",
            "premium_snapshot",
        ]
    }
    if nxt != "待核日历":
        cache["rule"] = latest(get("rule", until=nxt))
        cache["terms"] = latest(get("terms", until=nxt))
    events = defaultdict(list)
    for e in get("event"):
        if e["day"] >= str(date.fromisoformat(today) - timedelta(days=30)):
            events[e["uid"]].append(e)
    n = dict(
        db.execute(
            "select uid,count(distinct day) from facts where kind='bar' and day<=? and seen<=? and published<=? and id<=? group by uid",
            (today, cut, cut, wm),
        )
    )
    stats = defaultdict(Counter)
    skip = []
    rows = []
    holds = []
    frames = {}

    def series(u):
        if u not in frames:
            frames[u] = frame(db, u, cut, wm)
        return frames[u]

    users = set(cfg["watch"]) | set(acct["lots"])
    from .scan import Market

    market = Market(db, cut, wm)
    scan = []
    navs = latest(get("fundsnap"))
    from .navpool import summaries

    nav_signals = {} if cfg.get("sh_only") else summaries(db, cfg, cut, wm, navs)
    funds = []
    for u, label in labels.items():
        if label["board"] != "场外" or u in meta:
            continue
        nav = navs.get(u, {})
        limit = cache["limit"].get(u, {})
        funds.append(
            [
                u,
                label["name"],
                "场外",
                label["category"],
                nav.get("day", "净值缺失"),
                nav.get("close", "—"),
                limit.get("day", "限购未知"),
                limit.get("status", "—"),
                limit.get("quota", "—"),
                nav_signals.get(u, "待补历史"),
            ]
        )
    for u, info in market.blocks.items():
        n[u] = max(
            n.get(u, 0),
            info["rows"] + sum(r["day"] > info["last"] for r in market.bar[u]),
        )
    for uid, m in meta.items():
        b = m["board"]
        st = stats[b]
        st["档案"] += 1
        if uid == "sh689009" or m.get("instrument") in ("CDR", "B股"):
            skip.append((uid, m["name"], b, "范围外，存托凭证或 B 股"))
            continue
        if b == "其他ETF":
            skip.append(
                (
                    uid,
                    m["name"],
                    b,
                    m.get("category", "类型待核") + "，不列入股票 ETF 池",
                )
            )
            continue
        if n.get(uid):
            st["有数据"] += 1
        # 新浪 ETF 截面没有上市日期。兼容旧快照，发现日不能用来否定已有历史。
        listed = None if m["source"] == "新浪ETF待分类" else m.get("listed")
        if (listed and listed > session) or m.get("end", "9999") < session:
            if uid not in users:
                skip.append((uid, m["name"], b, "不在存续区间"))
                continue
        if n.get(uid, 0) < 251 and uid not in users:
            skip.append(
                (
                    uid,
                    m["name"],
                    b,
                    "历史不足 " + str(n.get(uid, 0)) + " 根"
                    if n.get(uid)
                    else "无有效行情",
                )
            )
            continue
        if (
            uid not in users
            and not m.get("verified")
            and m["kind"] != "otc"
            and market.blocks
        ):
            try:
                item, reason = market.analyse(m, cfg, session)
            except (ValueError, ArithmeticError) as exc:
                item, reason = None, "数据异常 " + str(exc)
            if item:
                scan.append(item)
                if item["track"] != "数据不足":
                    st["可计算"] += 1
                if item["adjusted"]:
                    st["有因子"] += 1
                if item["state"] == "已确认":
                    st["研究触发"] += 1
            else:
                skip.append((uid, m["name"], b, reason))
            continue
        f = series(uid)
        if f.empty:
            skip.append((uid, m["name"], b, "无有效行情"))
            continue
        last = f.iloc[-1]
        day = f.index[-1]
        stock = m["kind"] == "stock"
        nav = m["kind"] == "otc"
        anchor = m.get("benchmark")
        source = series(anchor) if anchor else f
        source = source.loc[:day]
        sig = (
            classify(source.iloc[-1], cfg, stock)
            if len(source)
            else dict(
                track="数据不足", state="暂停", why="基准缺失", stop=None, score=0
            )
        )
        if sig["track"] != "数据不足":
            st["可计算"] += 1
        price = float(last.close)
        if anchor and sig["stop"]:
            sig["stop"] = round(sig["stop"] / source.iloc[-1].close * price, 5)
        gates = []
        trade_ok = False
        notes = []
        ref = cache["reference"].get(uid)
        terms = cache["terms"].get(uid)
        review = cache["review"].get(uid, {})
        rver = cache["rule"].get(uid, {})
        if market.conflict.get(uid):
            gates.append("派息金额存在冲突，暂用复权因子，待核公告")
        if sig["state"] != "已确认":
            gates.append("未满足双轨触发")
        if day != session or not days or today > days[-1]:
            gates.append("数据滞后或日历不足")
        if not nav and (
            cache["checked"].get(uid, {}).get("day") != day
            or last.get("volume", 0) <= 0
        ):
            gates.append("复权未核或无量")
        if "批量" in last.source:
            gates.append("快照日期推定，须日线确认")
        if (
            market.blocks.get(uid, {}).get("volume_conflict")
            and market.blocks[uid]["last"] == day
        ):
            gates.append("成交量跨源冲突")
        if nxt != "待核日历" and any(
            e["day"] > session for e in get("action", uid=uid, until=nxt)
        ):
            gates.append("次日有权益事件，撤销旧参考并重算")
        if m.get("pending") or not m.get("verified"):
            gates.append("身份、指数映射或行业待核")
        if m.get("pending") and not stock:
            gates.append("ETF 范围未核，不能确认是否股票型")
        if not listed:
            gates.append("上市日期未知")
        if m.get("end", "9999") < nxt or (listed and listed > session):
            gates.append("不在存续期")
        if b not in cfg["permissions"]:
            gates.append("权限未确认")
        if uid in acct["lots"]:
            gates.append("已有持仓，不加仓")
        if not acct["known"]:
            gates.append("未导入账户余额")
        if not nav and not cfg.get("fees_confirmed", False):
            gates.append("券商费率未确认")
        if not nav and (len(f) < 20 or not last.liq >= cfg["min_amount"]):
            gates.append("成交额不足")
        if not nav and (
            rver.get("end", "") < nxt
            or not rver.get("verified")
            or not rver.get("open")
        ):
            gates.append("次日规则或开市状态未核")
        if any(e.get("state") != "已核实" for e in events[uid]):
            gates.append("近期公告待复核")
        if stock:
            traded = market.trade.get(uid, [])
            if traded and traded[-1]["day"] == day:
                actual = traded[-1]
                notes.append(
                    f"不复权行情核对 {actual['source']} · {actual['status']} · 昨收参考 {actual['ref']}"
                )
                if (
                    actual["status"] != "正常"
                    or actual["halt"]
                    or abs(actual["close"] - price) > 0.0001
                ):
                    gates.append("交易状态或行情冲突")
                else:
                    trade_ok = True
            notes.append(
                "风险复核 "
                + review.get("status", "未覆盖")
                + " · "
                + review.get("source", "缺来源")
            )
            if review.get("conflict"):
                gates.append("公告或财务信息冲突")
            if (
                review.get("day") != session
                or review.get("status") != "正常"
                or not review.get("complete")
            ):
                gates.append("风险警示、停牌及重要事件未排清")
            if any(k in m["name"] for k in ["ST", "退"]):
                gates.append("风险名称待复核")
            if not last.volume_ok or not 0.006 <= last.vol <= 0.08:
                gates.append("量价或波动未通过")
            for key, label in [("broad", "宽基"), ("industry", "行业")]:
                other = series(m[key]) if m.get(key) else None
                if other is None or day not in other.index or len(other.loc[:day]) < 21:
                    gates.append(label + "强弱未知")
                else:
                    rs = last.strength - other.loc[day, "strength"]
                    notes.append(f"相对{label} {rs:+.1%}")
                    if rs < 0:
                        gates.append("弱于" + label)
        elif not anchor:
            notes.append("净值代理" if nav else "产品价格代理，留意溢价回落")
            if b == "跨境ETF" or m.get("fx") != "CNY":
                gates.append("缺人民币同步基准")
        elif source.empty or source.index[-1] != day:
            gates.append("基准错时")
        snap = cache["premium_snapshot"].get(uid)
        if snap:
            notes.append(
                f"原价 {snap['price']} ({snap['day']}) 对净值 {snap['nav']} ({snap['nav_day']}) 差 {snap['gap']:+.2%}，未核同时性，不作有效溢价"
            )
        look = cache["lookthrough"].get(uid)
        if look:
            notes.append(
                f"{look['source']} · {look['day']} · 权重覆盖 {look['coverage']:.1%}"
            )
        if b == "跨境ETF":
            prem, err = premium(price, ref, day, cfg)
            if prem is not None:
                notes.append(
                    f"{ref['basis']} {ref['value']} · {ref['asof']} · 溢价 {prem:+.2%} · {ref['source']}"
                )
            if err == "溢价警示":
                notes.append(err)
            elif err:
                gates.append(err)
        if nav:
            lim = cache["limit"].get(uid, {})
            if lim.get("day", "") < session:
                gates.append("限购快照过期")
            notes.append(
                f"快照 {lim.get('day', '未知')} · {lim.get('status', '未知')} · 限额 {lim.get('quota', '未知')} 元"
            )
            if lim.get("status") not in ["开放申购", "限大额"]:
                gates.append("平台申购状态待核或暂停")
            if lim.get("status") == "限大额" and not isinstance(
                lim.get("quota"), (int, float)
            ):
                gates.append("平台额度未知")
            if (
                isinstance(lim.get("minimum"), (int, float))
                and lim["minimum"] > cfg["otc_amount"]
            ):
                gates.append("低于平台起购金额")
            if (
                isinstance(lim.get("quota"), (float, int))
                and lim["quota"] < cfg["otc_amount"]
            ):
                gates.append("快照额度不足")
            err = check_terms(terms, cfg["otc_amount"], (terms or {}).get("used", 0))
            if err:
                gates.append(err)
            else:
                try:
                    sched = schedule(today, cut[11:16], terms)
                    redemption = schedule(sched["available"], "00:00", terms, "sell")
                    if not terms.get("redeem"):
                        gates.append("暂停赎回")
                    notes.append(
                        f"{terms['channel']} · 申请 {sched['apply']} · 净值 {sched['nav']} · 可赎 {sched['available']} · 最早到账 {redemption['available']} · 赎回阶梯 {terms['tiers']}"
                    )
                except ValueError as ex:
                    gates.append(str(ex))
        if not nxt or nxt == "待核日历":
            gates.append("下次交易日未知")
        if cfg.get("late_view"):
            gates.append("超过策略截止时间，只作盘后查看")
        if errors:
            gates.append("采集有异常，暂停新增")
        if not sig["stop"] or not 0 < sig["stop"] < price:
            gates.append("保护价无效")
        if not source.empty and source.broken.tail(cfg["cooldown"]).any():
            gates.append("破位冷却")
        elif (
            not source.empty
            and sig["track"].startswith("A")
            and not source.iloc[-1].recovered
        ):
            gates.append("短周期未恢复")
        rt = rule(m, nxt, override=rver.get("values"))
        if not nav:
            if sig["stop"]:
                sig["stop"] = float(tick(sig["stop"], rt))
            q = units(int(10000 / price), rt)
            if q:
                fee = fees(m, "buy", price, q, nxt, cfg) + fees(
                    m, "sell", price, q, nxt, cfg
                )
                notes.append(
                    f"成本对比 · 1 万元以内取整 {q} 份，同价往返费 {fee} 元，另计价差滑点"
                )
            else:
                notes.append("1 万元不足最小申报量")
            notes.append("卖出资金按券商结算为准")
        rows.append(
            dict(
                **sig,
                uid=uid,
                name=m["name"],
                board=b,
                kind=m["kind"],
                pivot=round(float(last.hi / last.scale), 5) if len(f) >= 251 else None,
                trendline=round(float(last.ma120 / last.scale), 5)
                if len(f) >= 251
                else None,
                atr=round(float(last.atr / last.scale), 5) if len(f) >= 251 else None,
                asset=m["asset"],
                sector=m["sector"],
                group=m["group"],
                date=day,
                price=price,
                box=rangebox.analyse(f["c"].to_numpy(), last.scale, stock, chart=True)
                if not nav
                and day == session
                and cache["checked"].get(uid, {}).get("day") == day
                and not f.broken.tail(cfg["cooldown"]).any()
                else None,
                notes=notes,
                gates=gates,
                trade_ok=trade_ok,
                verified_sector=m.get("sector")
                if stock and m.get("verified") and not m.get("pending")
                else None,
                bar_ok=bool(
                    not nav
                    and day == session
                    and "批量" not in last.source
                    and cache["checked"].get(uid, {}).get("day") == day
                    and cache["checked"][uid].get("factor")
                    and last.get("volume", 0) > 0
                    and not market.conflict.get(uid)
                    and not (
                        market.blocks.get(uid, {}).get("volume_conflict")
                        and market.blocks[uid]["last"] == day
                    )
                ),
                vol=float(last.vol) if len(f) > 20 and last.vol > 0 else 1,
                **(
                    periods(list(f.index), f["c"].to_numpy())
                    if not nav and cache["checked"].get(uid, {}).get("day") == day
                    else {}
                ),
                liquidity=float(last.liq) if not nav and last.liq > 0 else 0,
                events=events[uid],
                qty=0,
                cost=0,
                loss=0,
                rule=rt,
                seen=last.seen,
                source=last.source,
                expires=nxt,
                through=bool(look),
                indirect=0,
                fx=m.get("fx", "未知"),
                mapping=m.get("mapping", "未核对指数版本、对冲及偏差"),
            )
        )
    value = 0.0
    risk = 0.0
    exposure = Counter()
    assets = set()
    missing = False
    indirect = Counter()
    opaque = False
    for uid, lots in acct["lots"].items():
        m = meta.get(uid)
        f = series(uid)
        review = cache["review"].get(uid, {})
        for lot in lots:
            todo = []
            price = None
            stop = None
            age = 0
            if not m or f.empty:
                todo.append("缺行情或证券档案")
                missing = True
            else:
                price = float(f.close.iloc[-1])
                qty = float(lot["qty"])
                v = price * qty
                unresolved = False
                value += v
                assets.add(m["asset"])
                for k in ["kind", "sector", "group"]:
                    exposure[k, m[k]] += v
                if m["kind"] != "stock":
                    look = cache["lookthrough"].get(uid)
                    if look:
                        for symbol, w in look["weights"].items():
                            indirect[symbol] += w * v
                    else:
                        opaque = True
                if f.index[-1] != session:
                    todo.append("行情滞后")
                    missing = True
                if m["kind"] == "stock" and (
                    review.get("status") != "正常"
                    or review.get("day") != session
                    or not review.get("complete")
                ):
                    todo.append(
                        "风险状态 " + review.get("status", "未知") + "，优先核查"
                    )
                    unresolved = True
                if m["kind"] == "otc":
                    terms = cache["terms"].get(uid)
                    if (
                        not terms
                        or not terms.get("verified")
                        or not terms.get("redeem")
                    ):
                        todo.append("赎回开放状态及到账日未核")
                    else:
                        try:
                            sched = schedule(
                                max(today, lot.get("sellable", today)),
                                cut[11:16]
                                if lot.get("sellable", today) <= today
                                else "00:00",
                                terms,
                                "sell",
                            )
                            todo.append(
                                f"最早赎回申请 {sched['apply']} · 预计可用 {sched['available']}"
                            )
                        except ValueError as exc:
                            todo.append(str(exc))
                if events[uid]:
                    todo.append("复核公告 " + str(len(events[uid])) + " 条")
                if m.get("end", "9999") <= session:
                    todo.append("已终止或变更，核对清算")
                sub = f.loc[lot["day"] :]
                age = len(sub)
                if lot.get("stop") and age and sub.index[0] == lot["day"]:
                    line = float(lot["stop"]) * sub.scale.iloc[0]
                    peak = 0.0
                    for i, r in enumerate(sub.itertuples(), 1):
                        reason, line, peak = exit_step(
                            r, lot.get("track", ""), line, peak, i, cfg
                        )
                        if reason:
                            todo.append(r.Index + " " + reason + "，未见成交继续跟踪")
                            unresolved = True
                            break
                    stop = round(line / f.scale.iloc[-1], 4)
                    risk += v if unresolved else max(0, price - stop) * qty
                else:
                    todo.append("缺原始保护线或建仓日行情")
                    risk += v
                if age >= 15:
                    todo.append(f"已持有 {age} 根，复核退出")
                if unresolved:
                    todo.append("退出未完成或风险未排清，按剩余市值全额占用风险预算")
                if m["kind"] != "otc" and (
                    f.volume.iloc[-1] == 0 or f.high.iloc[-1] == f.low.iloc[-1]
                ):
                    todo.append("无量或一字，不能假定可成交")
            holds.append(
                dict(
                    uid=uid,
                    name=m["name"] if m else uid,
                    qty=lot["qty"],
                    price=price,
                    stop=stop,
                    earliest=max(nxt, lot.get("sellable", nxt)),
                    todo=todo or ["按原轨跟踪"],
                    events=events[uid],
                    day=lot["day"],
                )
            )
    equity = float(acct["cash"]) + value
    cash = float(acct["cash"])
    left = equity * cfg["total_risk"] - risk
    for plan in acct["plans"]:
        plan["invalid"] = (
            bool(
                [
                    e
                    for e in get("action", uid=plan["uid"], until=nxt)
                    if e["day"] > plan["day"]
                ]
            )
            or plan.get("expires", "") < nxt
        )
        if not plan["invalid"]:
            # 方向及已冻结金额无法确定，保守暂停额外分配。
            missing = True
    slots = cfg["max_positions"] - len(acct["lots"])
    for x in rows:
        if cfg.get("sh_only") and not in_scope(x["uid"], x["name"]):
            x["gates"].append("范围外既有持仓，仅保留风险待办")
        if x["kind"] == "stock":
            x["indirect"] = None if opaque else round(indirect[x["uid"]], 2)
            x["notes"].append(
                "间接暴露 "
                + (
                    "未知，持仓覆盖不全"
                    if opaque
                    else "估算 " + str(x["indirect"]) + " 元"
                )
                + " · 已持同行业 "
                + str(round(exposure["sector", x["sector"]], 2))
                + " 元"
            )
    # 先在各自类别中按分排序，再交替分配，避免跨类比较未经校准的分数。
    groups = [
        sorted(
            [x for x in rows if x["kind"] == kind and not x["gates"]],
            key=lambda x: (-x["score"], x["uid"]),
        )
        for kind in ["etf", "stock", "otc"]
    ]
    from itertools import zip_longest

    ready = [r for trio in zip_longest(*groups) for r in trio if r]
    weights = {}
    for x in ready:
        weights.setdefault(x["asset"], 1 / max(x["vol"], cfg["vol_floor"]))
    denom = sum(weights.values())
    quotas = Counter()
    for x in ready:
        g = x["gates"]
        kind = x["kind"]
        stock = kind == "stock"
        if missing:
            g.append("持仓估值不完整或存在未成交计划")
        if slots <= 0:
            g.append("仓位已满")
        if x["asset"] in assets:
            g.append("同底层去重")
        if left <= 0:
            g.append("风险预算已用尽")
        budget = min(
            float(acct["cash"]) * weights[x["asset"]] / denom,
            equity * cfg["group_cap"] - exposure["group", x["group"]],
            equity * cfg["stocks_cap"] - exposure["kind", "stock"]
            if stock
            else equity * cfg["funds_cap"]
            - exposure["kind", "etf"]
            - exposure["kind", "otc"],
        )
        if stock:
            budget = min(
                budget,
                equity * cfg["industry_cap"] - exposure["sector", x["sector"]],
                equity * cfg["stock_cap"] - indirect[x["uid"]],
            )
        if g:
            continue
        if kind == "otc":
            amount = cfg["otc_amount"]
            t = cache["terms"][x["uid"]]
            key = (t["scope"], schedule(today, cut[11:16], t)["apply"])
            if amount + t.get("used", 0) + quotas[key] > t["quota"]:
                g.append("合并其他计划后额度不足")
                continue
            cost = round(
                amount
                * (
                    t["buy_rate"] / (1 + t["buy_rate"])
                    + max(row[1] for row in t["tiers"])
                ),
                2,
            )
            loss = amount * (1 - x["stop"] / x["price"]) + cost
            if amount > min(cash, budget) or loss > min(left, equity * cfg["risk"]):
                g.append("申购超预算")
                continue
            x.update(
                qty=amount, loss=round(loss, 2), cost=f"{cost} 元（按最高赎回档估计）"
            )
            quotas[key] += amount
        else:
            q, cost, loss = size(
                meta[x["uid"]],
                x["rule"],
                x["price"],
                x["stop"],
                cash,
                equity,
                budget,
                x["liquidity"],
                nxt,
                cfg,
                left,
            )
            if not q:
                g.append("整手、风险或资金不足")
                continue
            x.update(qty=q, cost=cost, loss=loss)
            amount = q * x["price"] + cost
        slots -= 1
        cash -= amount
        left -= loss
        assets.add(x["asset"])
        if kind != "stock":
            look = cache["lookthrough"].get(x["uid"])
            if look:
                for symbol, w in look["weights"].items():
                    indirect[symbol] += amount * w
        for k in ["kind", "group", "sector"]:
            exposure[k, x[k]] += amount
    rows.sort(key=lambda x: (x["kind"], not bool(x["qty"]), -x["score"], x["uid"]))
    scan.sort(key=lambda x: (x["state"] != "已确认", x["board"], x["uid"]))
    routes = defaultdict(list)
    for x in rows:
        if x["kind"] != "stock" and x["asset"] != "未知":
            routes[x["asset"]].append(
                dict(
                    uid=x["uid"],
                    name=x["name"],
                    state=x["state"],
                    qty=x["qty"],
                    gates=x["gates"],
                    notes=x["notes"],
                )
            )
    return dict(
        routes={k: v for k, v in routes.items() if len(v) > 1},
        scan=scan,
        funds=funds,
        cut=cut,
        session=session,
        next=nxt,
        stats=stats,
        skip=skip,
        rows=rows,
        holds=holds,
        errors=list(dict.fromkeys(errors)),
        cash=acct["cash"] if acct["known"] else None,
        available=acct["withdrawable"],
        pending=acct["pending"],
        plans=acct["plans"],
        wm=wm,
        equity=round(equity, 2),
        health=health,
        eligible=sum(bool(x["qty"]) for x in rows),
        version=VERSION,
        hash=fingerprint(),
    )

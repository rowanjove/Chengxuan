"""纯计算。价格以首个原始收盘价为锚点向前递推，所有滚动窗口仅向后看。"""

import numpy as np
import pandas as pd
import talib as ta
from statsmodels.tsa.stattools import adfuller
from .store import read


def frame(db, uid, cut, wm=None, start=None):
    bars = read(db, "bar", cut, uid, wm)
    factors = read(db, "factor", cut, uid, wm)
    adj = read(db, "adjustment", cut, uid, wm)
    if adj:
        from .history import points

        factors = [dict(day=d, s=s, u=u) for d, s, u in points(adj[-1], factors)]
    blocks = read(db, "history", cut, uid, wm)
    if blocks:
        from .history import merged, iso, FIELDS

        info = blocks[-1]
        a = merged(db, info, bars, cut)
        extra = {r["day"]: r for r in bars}
        bars = []
        for i, t in enumerate(a["date"]):
            d = iso(int(t))
            if start and d < start:
                continue
            rec = extra.get(d)
            if not rec or "批量" in rec["source"] and d <= info["last"]:
                rec = dict(day=d, source=info["source"], seen=info["seen"])
            bars.append(dict(rec, **{k: a[k][i] for k in FIELDS}))
    if start:
        bars = [b for b in bars if b["day"] >= start]
    if not bars:
        bars = aligned_benchmark(read(db, "benchmark", cut, uid, wm))
    if not bars:
        return pd.DataFrame()
    conflict = {r["day"] for r in read(db, "paydate", cut, uid, wm) if not r["matched"]}
    acts = [
        r
        for r in read(db, "action", cut, uid, wm)
        if r["day"] not in conflict or r.get("verified")
    ]
    return features(bars, factors, acts)


def aligned_benchmark(points):
    """按境内决策日对齐。只接受已经映射的同一指数版本和当时可得的人民币汇率。"""
    bars = []
    identity = None
    for p in points:
        if not p.get("verified") or p.get("holiday"):
            continue
        if (
            not p.get("index_time")
            or p["index_time"] > p["seen"]
            or p["index_time"][:10] > p["day"]
        ):
            continue
        key = (p["version"], p["currency"], p["hedge"])
        if identity and key != identity:
            raise ValueError("基准版本或对冲变化，须另建序列")
        identity = key
        if p["currency"] == "CNY":
            fx = 1.0
        elif (
            p["hedge"] == "未对冲"
            and p.get("fx_time")
            and p["fx_time"] <= p["seen"]
            and p["fx_time"][:10] == p["day"]
        ):
            fx = float(p["cny_per_unit"])
        else:
            continue
        if not np.isfinite(fx) or fx <= 0:
            raise ValueError("汇率异常")
        bars.append(
            dict(
                day=p["day"],
                close=float(p["value"]) * fx,
                seen=p["seen"],
                source=p["source"],
            )
        )
    return bars


def features(bars, factors=(), actions=()):
    f = pd.DataFrame(bars).set_index("day").sort_index()
    if f.index.has_duplicates:
        raise ValueError("重复交易日")
    fac = iter(sorted(factors, key=lambda a: a["day"]))
    nxt = next(fac, None)
    acts = {r["day"]: r for r in actions}
    prev = 0.0
    s = 1.0
    u = 0.0
    scale = 1.0
    out = []
    for day, raw in f.close.items():
        old_s, old_u = s, u
        while nxt and nxt["day"] <= day:
            s, u = nxt["s"], nxt["u"]
            nxt = next(fac, None)
        ref = (prev / old_s - old_u + u) * s
        a = acts.get(day)
        cash, ratio = 0.0, 1.0
        if a:
            cash, ratio = a["cash"], a["ratio"]
            ref = (prev - a.get("price_cash", cash)) / ratio
        elif prev and (s != old_s or u != old_u):
            # ETF 的拆分因子与累计分红，股票无明细时仅标记隐含调整
            if u != old_u or float(old_s / s).is_integer():
                ratio = old_s / s
                cash = (old_u - u) * old_s
        elif prev and "growth" in f and pd.notna(f.loc[day, "growth"]):
            g = f.loc[day, "growth"] / 100
            if g > -1 and abs(raw / prev - 1 - g) > 0.00015:
                ref = raw / (1 + g)
        if prev:
            if ref <= 0 or not np.isfinite(ref):
                raise ValueError("除权参考价无效")
            scale *= prev / ref
        out.append(
            (
                scale,
                ref,
                cash,
                ratio,
                not a
                and prev > 0
                and abs(prev - ref) > 1e-7
                and cash == 0
                and ratio == 1,
            )
        )
        prev = raw
    f[["scale", "ref", "cash", "ratio", "implicit"]] = pd.DataFrame(out, index=f.index)
    return technical(f)


def technical(f):
    c = f["c"] = f.close * f.scale
    if (c <= 0).any() or not np.isfinite(c).all():
        raise ValueError("价格无效")
    if "high" in f:
        h = f["h"] = f.high * f.scale
        low = f.low * f.scale
        f["atr"] = ta.ATR(h, low, c, timeperiod=20)
        f["adx"] = ta.ADX(h, low, c, timeperiod=14)
        f["liq"] = f.amount.rolling(20).median()
        f["volume_ok"] = f.volume >= f.volume.shift().rolling(20).median() * 0.8
    else:
        f["h"] = c
        f["atr"] = c.diff().abs().ewm(alpha=1 / 20, adjust=False, min_periods=20).mean()
        f["adx"] = np.nan
        f["liq"] = np.nan
        f["volume_ok"] = True
    f["vol"] = f.atr / c
    for k in [20, 60, 120, 250]:
        f["ma" + str(k)] = ta.SMA(c, timeperiod=k)
        if k >= 120:
            f["q" + str(k)] = (c.rolling(k + 1).rank(method="max") - 1) / k
    f["slope"] = ta.LINEARREG_SLOPE(f.ma120, timeperiod=20) / f.ma120
    f["lo"] = c.shift().rolling(120).quantile(0.05)
    f["hi"] = c.shift().rolling(120).quantile(0.95)
    f["draw"] = 1 - c / f.h.shift().rolling(40).max()
    f["right"] = (c > c.shift()) & (c.shift() <= c.shift(2))
    f["strength"] = c.pct_change(20)
    f["broken"] = c < f.lo * 0.97
    f["recovered"] = (c >= f.lo).rolling(3).min().eq(1)
    return f


def diagnostics(series):
    y = np.log(np.array(series[-120:], float))
    if len(y) < 120 or not np.isfinite(y).all() or np.ptp(y) < 1e-9:
        return {}
    lags = np.arange(2, 21)
    dev = [np.std(y[k:] - y[:-k]) for k in lags]
    if min(dev) <= 0:
        return {}
    phi = np.polyfit(y[:-1], y[1:], 1)[0]
    try:
        p = float(
            adfuller(y, regression="c", maxlag=4, autolag="AIC", result_object=False)[1]
        )
    except (ValueError, np.linalg.LinAlgError):
        return {}
    return dict(
        hurst=float(np.polyfit(np.log(lags), np.log(dev), 1)[0]),
        adf=p,
        half=float(-np.log(2) / np.log(phi)) if 0 < phi < 1 and p < 0.05 else None,
    )


def classify(r, cfg, stock=False, *, shallow=False):
    if not np.isfinite([r.q250, r.slope, r.vol, r.draw]).all() or r.vol <= 0:
        return dict(
            track="数据不足",
            state="暂停",
            score=0,
            why="预热不足 251 根或波动无效",
            stop=None,
        )
    span = r.hi / r.lo - 1 - cfg["cost_floor"]
    a = span >= cfg["box_net"] and abs(r.slope) <= 0.0015 and not r.broken
    b = r.ma20 > r.ma60 > r.ma120 and r.slope > 0 and r.c >= r.ma120
    low = r.q120 <= (0.2 if stock else 0.25) and r.q250 <= 0.45
    dip = (0.05 if stock else 0.03) <= r.draw <= (0.18 if stock else 0.15)
    tr = "B 趋势" if b and (dip or not (a and low)) else ("A 震荡" if a else "暂不参与")
    hit = (tr[0] == "A" and low) or (tr[0] == "B" and dip)
    if (
        shallow
        and tr.startswith("B")
        and 0 < r.draw < (0.05 if stock else 0.03)
        and r.right
    ):
        tr, hit = "B 浅回调", True
    state = "失效" if r.broken and not b else ("已确认" if hit and r.right else "观察")
    stop = (r.lo * 0.97 if tr[0] == "A" else r.c - cfg["atr_k"] * r.atr) / r.scale
    value = 1 - r.q120 if tr[0] == "A" else max(0, 1 - abs(r.draw - 0.09) / 0.09)
    quality = (
        min(max(span / 0.3, 0), 1) if tr[0] == "A" else min(max(r.slope / 0.003, 0), 1)
    )
    return dict(
        track=tr,
        state=state,
        score=round(100 * (0.6 * value + 0.4 * quality), 2),
        stop=round(stop, 5),
        why=f"分位 {r.q120:.1%} / {r.q250:.1%} · 箱体 {r.lo / r.scale:.3f}–{r.hi / r.scale:.3f} · 净幅 {span:.1%} · 斜率 {r.slope:.3%} · 回撤 {r.draw:.1%} · 右侧{'确认' if r.right else '未确认'} · 相对波动 {r.vol:.2%}",
    )


def exit_step(r, track, stop, peak, age, cfg, force=False):
    peak = max(peak, r.h)
    if track.startswith("B"):
        stop = max(stop, peak - cfg["atr_k"] * r.atr)
    if r.c <= stop:
        return "收盘破保护线", stop, peak
    if track.startswith("A") and r.c >= r.hi:
        return "箱体上沿", stop, peak
    if track.startswith("B") and r.c < r.ma120:
        return "趋势失效", stop, peak
    if age >= 30 and (force or track.startswith("A")):
        return "时间退出", stop, peak
    return "", stop, peak

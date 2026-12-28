"""长期箱体。训练窗与近期检验窗不重叠，只使用截至当日的复权收盘价。"""

import math
import numpy as np
import talib as ta


def analyse(values, scale=1.0, stock=True, *, chart=False):
    if len(values) < 520 or not math.isfinite(scale) or scale <= 0:
        return None
    c = np.asarray(values[-520:], dtype=float) / scale
    if not np.isfinite(c).all() or c.min() <= 0:
        return None
    past, recent = c[:-20], c[-20:]
    price = float(c[-1])
    if price >= c[-6] * 1.06 or price >= c[-21] * 1.10:
        return None
    lo, hi = map(float, np.quantile(past, [0.05, 0.95]))
    width = hi - lo
    if not 0.12 * lo <= width <= 0.55 * lo or not lo <= price <= hi:
        return None
    pos = (recent - lo) / width
    inside = int(np.count_nonzero((pos >= 0) & (pos <= 1)))
    if inside < 16 or pos.min() < -0.10 or pos.max() > 1.10:
        return None
    drift = float(ta.LINEARREG_SLOPE(past, 500)[-1]) * 499 / width
    spread = float(np.ptp(np.median(past.reshape(4, 125), axis=1))) / width
    if abs(drift) > 0.50 or spread > 0.55:
        return None
    buy, sell = lo + 0.2 * width, lo + 0.8 * width
    visits = past[(past <= buy) | (past >= sell)] >= sell
    crosses = int(np.count_nonzero(visits[1:] != visits[:-1]))
    if crosses < 3:
        return None
    units = 100 if stock else 1000

    def up(x):
        return math.ceil(x * units - 1e-8) / units

    def down(x):
        return math.floor(x * units + 1e-8) / units

    lower, upper, target, ceiling = up(lo), down(buy), up(sell), down(hi)
    stop = down(lo - width * 0.1)
    if not 0 < stop < lower <= upper < target <= ceiling:
        return None
    last = round(price, 2 if stock else 3)
    ready = bool(lower <= last <= upper and c[-1] > c[-2] and c[-2] <= c[-3])
    state = (
        "低位回升"
        if ready
        else "等企稳"
        if last <= upper
        else "进入卖区"
        if last >= target
        else "等回落"
    )
    result = dict(
        low=lower,
        buy=upper,
        sell=target,
        high=ceiling,
        stop=stop,
        ready=ready,
        state=state,
        bounds=[lower, min(last, upper)] if ready else None,
        crosses=crosses,
        inside=inside,
        drift=round(drift, 5),
        spread=round(spread, 5),
        position=round(float(pos[-1]), 6),
    )
    if chart:
        result["path"] = np.round(c, 5).tolist()
    return result


def rank(box, liq):
    return (-box["position"], box["crosses"], liq)

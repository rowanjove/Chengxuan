"""按净值披露顺序复核，不假设限额、未知价申购与赎回实际可成交。"""

from bisect import bisect_right
from datetime import date
from statistics import mean, median
from dateutil.relativedelta import relativedelta
from .nav_sample import CODES, load

PERIODS = {"诊断": ("2019-01-01", "2022-12-31"), "后段": ("2023-01-01", "2026-12-25")}
TRIALS = {"正常": (2, 0.005), "双倍摩擦": (2, 0.01), "额外延迟": (3, 0.005)}


def series(rows):
    days, nav, growth, bad = [], [], [], []
    for d, p, r, distribution in rows:
        change = r / 100 if r is not None else 0
        conflict = bool(days) and (
            r is None
            or bool(distribution)
            or abs(p / nav[-1] - 1 - change) > 0.00011
            or (date.fromisoformat(d) - days[-1]).days > 15
        )
        if days and date.fromisoformat(d) <= days[-1]:
            raise ValueError("净值日期异常")
        days.append(date.fromisoformat(d))
        nav.append(p)
        growth.append(growth[-1] * (1 + change) if growth else 1.0)
        bad.append((bad[-1] if bad else 0) + int(conflict))
    return days, nav, growth, bad


def window(rows, start, end, lag, fee):
    # 截断输入，跨界未结束的观察只计数。异常窗口不计收益，不允许重入。
    days, nav, level, bad = series([r for r in rows if r[0] <= end])
    first = next(i for i, d in enumerate(days) if str(d) >= start)
    n = len(days)
    baseline = []
    for i in range(first, n - 30, 30):
        if bad[i + 30] == bad[i]:
            baseline.append(level[i + 30] / level[i] - 1 - fee)
    trades = []
    blocked = unpriced = pending = 0
    i = max(first, 19)
    while i < n - 1:
        anchors = [days[i] - relativedelta(months=m) for m in (1, 3)]
        a, b = [bisect_right(days, x) - 1 for x in anchors]
        if b < 0 or (anchors[0] - days[a]).days > 7 or (anchors[1] - days[b]).days > 7:
            i += 1
            continue
        if bad[i + 1] != bad[b]:
            blocked += 1
            i += 1
            continue
        if not (level[a] > level[i] > level[b] and nav[i + 1] > nav[i]):
            i += 1
            continue
        low = min(nav[i - 19 : i + 1])
        entry = i + 1 + lag
        if entry >= n:
            pending += 1
            break
        trigger = next(
            (j for j in range(entry + 1, min(n, entry + 31)) if nav[j] < low),
            entry + 30,
        )
        exit_at = trigger + lag
        if exit_at >= n:
            pending += 1
            break
        if bad[exit_at] != bad[i + 1]:
            unpriced += 1
        else:
            trades.append(
                dict(
                    signal=str(days[i]),
                    confirmation=str(days[i + 1]),
                    entry=str(days[entry]),
                    exit=str(days[exit_at]),
                    net=level[exit_at] / level[entry] - 1 - fee,
                    fixed=level[entry + 30] / level[entry] - 1 - fee
                    if entry + 30 < n and bad[entry + 30] == bad[entry]
                    else None,
                    low=low,
                    hold=exit_at - entry,
                )
            )
        i = exit_at + 1
    returns = [x["net"] for x in trades]
    # 事后诊断固定持有长度，可能有重叠，不改变原验收。
    fixed = [x["fixed"] for x in trades if x["fixed"] is not None]
    return dict(
        count=len(trades),
        fixed_n=len(fixed),
        fixed_delta=mean(fixed) - mean(baseline) if baseline and fixed else None,
        mean_hold=mean(x["hold"] for x in trades) if trades else None,
        mean=mean(returns) if returns else None,
        median=median(returns) if returns else None,
        win=mean(r > 0 for r in returns) if returns else None,
        base=mean(baseline) if baseline else None,
        base_count=len(baseline),
        delta=mean(returns) - mean(baseline) if baseline and returns else None,
        pending=pending,
        bad_days=bad[-1] - bad[first],
        blocked=blocked,
        unpriced=unpriced,
        trades=trades,
    )


def evaluate():
    info = {u: load(u) for u in CODES}
    reports = {}
    criteria = True
    for label, dates in PERIODS.items():
        reports[label] = {}
        for name, args in TRIALS.items():
            results = {
                u: window(data["rows"], *dates, *args) for u, data in info.items()
            }
            delta = [r["delta"] for r in results.values() if r["delta"] is not None]
            minimum = min(r["count"] for r in results.values())
            passed = (
                len(delta) == len(CODES)
                and median(delta) > 0
                and (label != "后段" or minimum >= 30)
            )
            criteria &= passed
            reports[label][name] = dict(
                products=results,
                median_delta=median(delta) if delta else None,
                min_count=minimum,
                positive=sum(v > 0 for v in delta),
                passed=passed,
            )
    return dict(
        sources={
            u: {k: v for k, v in r.items() if k != "rows"} for u, r in info.items()
        },
        results=reports,
        criteria=criteria,
    )

"""对已落盘的模拟订单做会计拆分，不重新选择参数。"""

from collections import defaultdict
from statistics import median
from decimal import Decimal
import json
from .store import ROOT, atomic
from .rules import D


def closed(orders):
    opened = {}
    done = []
    for e in orders:
        u = e["uid"]
        op = e["side"]
        if op == "权益" and u in opened:
            opened[u]["div"] += D(e["dividend"])
        if op not in ("buy", "sell") or not e["qty"]:
            continue
        amount = D(e["price"]) * e["qty"]
        if op == "buy":
            if u in opened:
                raise ValueError("仅支持单次建仓")
            opened[u] = dict(
                uid=u,
                entry=e["day"],
                signal=e["signal"],
                track=e["track"],
                cost=amount,
                fee=D(e["fee"]),
                div=D(0),
            )
        else:
            if e["left"]:
                raise ValueError("存在部分卖出，需按批次核算")
            p = opened.pop(u)
            p["fee"] += D(e["fee"])
            pnl = amount - p["cost"] + p["div"] - p["fee"]
            done.append(
                dict(
                    p,
                    pnl=pnl,
                    ret=pnl / p["cost"],
                    exit=e["day"],
                    trigger=e["trigger"],
                    hold=e["hold"],
                )
            )
    return done


def describe(name, r, capital):
    trades = closed(r["orders"])
    total = D(str(r["curve"][-1]["equity"])) - D(capital)
    net = sum(t["pnl"] for t in trades)
    fees = sum(D(e["fee"]) for e in r["orders"] if e["side"] in ("buy", "sell"))
    lines = [
        f"## {name}",
        "",
        f"账户总盈亏 {total:,.2f} 元，已平仓盈亏 {net:,.2f} 元，剩余持仓等差额 {total - net:,.2f} 元。显性费用含股息税 {fees:,.2f} 元。固定所有实际模拟成交不变，仅再扣相同的显性费用，账户盈亏为 {total - fees:,.2f} 元。",
        "",
        "|轨道及退出|平仓|盈利占比|持有中位日|单笔收益中位数|盈亏合计（元）|",
        "|---|---:|---:|---:|---:|---:|",
    ]
    groups = defaultdict(list)
    for t in trades:
        groups[t["track"]].append(t)
    for t in trades:
        groups[t["track"] + " · " + t["trigger"]].append(t)
    for g, rows in sorted(groups.items()):
        lines.append(
            f"|{g}|{len(rows)}|{sum(t['pnl'] > 0 for t in rows) / len(rows):.1%}|{median(t['hold'] for t in rows):g}|{median(t['ret'] for t in rows):.2%}|{sum(t['pnl'] for t in rows):,.2f}|"
        )
    positive = sorted([x["pnl"] for x in trades if x["pnl"] > 0], reverse=True)
    top = sum(positive[:5], Decimal(0))
    lines += [
        "",
        f"最好五笔已实现盈亏之和为 {top:,.2f} 元，去掉这五笔的已平仓合计为 {net - top:,.2f} 元。仅衡量集中度，不模拟卖掉后资金再分配。",
        "",
    ]
    return lines


def overlap(a, b, year):
    def keys(r):
        return {
            (e["uid"], e["signal"])
            for e in r["orders"]
            if e["side"] == "buy" and e["qty"] and e["signal"].startswith(year)
        }

    x, y = keys(a), keys(b)
    return len(x), len(y), len(x & y)


def analyse(old, validation):
    a = old["results"]
    v = validation["results"]
    lines = [
        "# 双轨收益归因",
        "",
        "按已实现的买卖价、现金红利及费用逐笔配对。滑点和价差已反映在成交价。表中轨道汇总与明细不能相加。退出原因是成交后的分组，不能推出取消止损后可获得该组损失。",
        "",
        f"旧回放 {old['cut']}，留出回放 {validation['cut']}。",
        "",
        "|2026 入场信号比较|原路径买入|变动路径买入|同代码同信号日都成交|",
        "|---|---:|---:|---:|",
    ]
    for name in ("双倍成本", "延迟一日"):
        x, y, n = overlap(a["双轨"], a[name], "2026")
        lines.append(f"|{name}|{x}|{y}|{n}|")
    lines += [
        "",
        "买入路径的变化会改变仓位、现金及下一笔可用名额。压力测试包含这种连锁变化，固定成交额外扣费可分离直接费用影响。",
        "",
    ]
    for name in ("双轨", "均线", "延迟一日", "双倍成本"):
        lines += describe("原市场回放 · " + name, a[name], old["settings"]["capital"])
    for name in ("原双轨", "宽基过滤", "均线"):
        lines += describe(
            "早期留出 · " + name, v[name], validation["settings"]["capital"]
        )
    return "\n".join(lines)


if __name__ == "__main__":
    base = ROOT / "output/live"
    path = sorted((base / "validation").glob("*/results.json"))[-1]
    old = base / "market/2026-12-26T215932/results.json"
    if not old.exists():
        old = sorted((base / "market").glob("*/results.json"))[-1]
    atomic(
        path.parent / "归因.md",
        analyse(json.loads(old.read_text("utf8")), json.loads(path.read_text("utf8"))),
    )
    print(path.parent / "归因.md")

"""由同一份回放明细生成离线证据，复算不选参。"""

from collections import Counter
from html import escape
from statistics import median
from .attribution import closed, describe, overlap
from .store import atomic

LABEL = {"stocks": "沪市股票", "etfs": "沪市 ETF"}
ORDER = (
    "双轨",
    "候选",
    "均线",
    "持有",
    "双倍成本",
    "延迟一日",
    "仅A",
    "仅B",
    "等权毛指数",
    "沪主板双轨",
    "沪主板候选",
    "科创板双轨",
    "科创板候选",
)


def paired(a, b):
    def table(r):
        return {(x["uid"], x["signal"]): x["pnl"] for x in closed(r["orders"])}

    x, y = table(a), table(b)
    return [
        (len(keys), sum(x.get(k, 0) for k in keys), sum(y.get(k, 0) for k in keys))
        for keys in (x.keys() & y.keys(), x.keys() - y.keys(), y.keys() - x.keys())
    ]


def exposure_match(group):
    base = group["持有"]["windows"]["全期"]
    target = group["候选"]["windows"]["全期"]["exposure"]
    curve = group["持有"]["curve"]
    start = curve[0]["equity"]

    def exposure(w):
        return sum(
            w * r["invested"] / (w * r["equity"] + (1 - w) * start) for r in curve
        ) / len(curve)

    if base["exposure"] < target:
        return "持有组仓位不足，无法匹配。"
    lo, hi = 0, 1
    for _ in range(40):
        mid = (lo + hi) / 2
        if exposure(mid) < target:
            lo = mid
        else:
            hi = mid
    return f"按事后平均仓位匹配，持有账户占 {hi:.2%}，其余为现金，累计 {hi * base['net']:.2%}。仅用于拆解仓位效应，使用全期信息和比例份额，不能用作事前策略。"


def table(group):
    lines = [
        "|路径|累计净收益|最大回撤|恢复日数|夏普|平均仓位|双边换手|平仓|持有日中位数|拒单率|",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k in ORDER:
        if k not in group:
            continue
        w = group[k]["windows"]["全期"]
        rate = "—" if w["rejection"] is None else f"{w['rejection']:.2%}"
        hold = median(w["holding"]) if w["holding"] else "—"
        recovery = "未恢复" if w["recovery"] is None else w["recovery"]
        lines.append(
            f"|{k}|{w['net']:.2%}|{w['drawdown']:.2%}|{recovery}|{w['sharpe']}|{w['exposure']:.2%}|{w['turnover']:.2f} 倍|{len(w['holding'])}|{hold}|{rate}|"
        )
    lines += [
        "",
        exposure_match(group),
        "",
        "|年份|双轨|候选|均线|持有|双倍成本|延迟一日|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for y in sorted(group["候选"]["windows"]):
        if y == "全期":
            continue
        lines.append(
            "|"
            + y
            + "|"
            + "|".join(f"{group[k]['windows'][y]['net']:.2%}" for k in ORDER[:6])
            + "|"
        )
    for a, b in (("双轨", "候选"), ("候选", "延迟一日")):
        x, y, n = overlap(group[a], group[b], "")
        lines += [
            "",
            f"{a}与{b}分别买入 {x} 和 {y} 笔，按代码和入场信号日匹配，共同成交 {n} 笔。",
        ]
    return lines


def report(a):
    lines = [
        "# 沪市股票和 ETF · 冻结检验 0.5",
        "",
        "本次只检验一处变化。震荡回归 A 轨要求当日复权 60 日均价不低于 120 日均价，趋势 B 轨和退出规则不变。数据不满足条件则不新增 A 轨。所有路径只供研究。",
        "",
        f"计算时间 {a['cut']}，数据水位 {a['wm']}，代码 {a['code']}，方案 {a['plan'][:12]}。",
        "",
        "## 验收结论",
        "",
        "2016–2018 是早于设计期的历史留出，部分输入曾用于预热。没有验证未来收益。两个账户各以 200 万起步，跨年延续。费用翻倍和延迟一天分别检验。以下每个目标同时与原双轨、均线和持有比较。",
        "",
        "|账户|情景|收益目标|防守目标|样本门槛|",
        "|---|---|---|---|---|",
    ]
    for k, title in LABEL.items():
        for v, g in a[k]["tests"].items():
            lines.append(
                f"|{title}|{v}|"
                + "|".join(
                    "通过" if g[x] else "未通过" for x in ("收益", "防守", "样本")
                )
                + "|"
            )
    lines += [
        "",
        "收益目标要求至少多 2 个百分点且回撤恶化不超 2 点。防守目标要求回撤幅度相对降低至少 20% 且收益落后不超过 2 点。正常、双倍成本和延迟一日需保住同一目标，各至少 200 日和 30 笔平仓。量化门槛通过也要复核资料完整性。",
    ]
    for k, title in LABEL.items():
        p = a[k]["prefix"]
        lines += [
            "",
            f"{title}数字门槛{'通过' if a[k]['metrics_pass'] else '未通过'}。截至 {p['end']} 截断重建，{p['days']} 日净值与 {p['events']} 项账本事件逐项一致。",
        ]
        for v, (lo, hi) in a[k]["ci"].items():
            lines += [
                "",
                f"{title}候选相对{v}的累计收益差 95% 区间为 {lo * 100:.2f} 至 {hi * 100:.2f} 个百分点。",
            ]
    lines += [
        "",
        "配对日收益按 20 个交易日循环分块重采样 2,000 次。区间包含零表示当前观测不足以区分增益与随机波动。",
    ]
    for part, caption in (("hold", "跨时期留出"), ("diag", "近期诊断，已见样本")):
        r = a[part]
        c = r["coverage"]
        lines += [
            "",
            f"## {caption}　{r['start']} 至 {r['end']}",
            "",
            f"股票名册 {c['样本数']} 只，其中后来退市 {c['后续退市']} 只。入池证券含预热期共 {c['在池状态日']:,} 条交易状态。命中风险标题 {c['公告涉及']} 只，未命中仍需核对。新增过滤前后初筛信号分别为 {c['信号数']:,} 和 {c['候选剩余']:,} 条。",
            "",
            "　".join(
                f"{b}入池 {row['入池']} / {row['名册']}"
                for b, row in sorted(c["名册"].items())
            ),
        ]
        for k, title in LABEL.items():
            group = r[k]
            lines += ["", f"### {title}", "", *table(group)]
            if k == "stocks":
                lines += [
                    "",
                    "按相同证券和入场信号日匹配已平仓交易，金额为元。只在单边平仓的交易还包含另一边期末未平仓的情况。",
                    "",
                    "|平仓分组|笔数|原双轨盈亏|候选盈亏|",
                    "|---|---:|---:|---:|",
                ]
                for name, (n, x, y) in zip(
                    ("共同平仓", "仅原双轨", "仅候选"),
                    paired(group["双轨"], group["候选"]),
                ):
                    lines.append(f"|{name}|{n}|{x:,.2f}|{y:,.2f}|")
                for v in ("双轨", "候选"):
                    rejected = Counter(
                        (e["uid"], e["signal"], e["side"])
                        for e in group[v]["orders"]
                        if e["side"] in ("buy", "sell") and not e["qty"]
                    )
                    details = "无受阻委托。"
                    if rejected:
                        (u, d, side), n = rejected.most_common(1)[0]
                        details = f"{sum(rejected.values())} 次受阻涉及 {len(rejected)} 笔不同信号。最多的一笔来自 {u} 的 {d} {'卖出' if side == 'sell' else '买入'}信号，共受阻 {n} 次。"
                    lines += [
                        "",
                        *describe(
                            caption + " · 股票" + v, group[v], a["settings"]["capital"]
                        ),
                        "",
                        details,
                        "",
                        "，".join(f"{k} {n}" for k, n in group[v]["flags"].items())
                        + "。无成交日按证券日计，包含停牌，保留持仓。",
                    ]
            else:
                lines += [
                    "",
                    "|ETF|原双轨|候选|持有|候选平仓|待核分红日期|",
                    "|---|---:|---:|---:|---:|---|",
                ]
                for u, x in sorted(group["候选"]["parts"].items()):
                    lines.append(
                        f"|{u}|{group['双轨']['parts'][u]['net']:.2%}|{x['net']:.2%}|{group['持有']['parts'][u]['net']:.2%}|{len(x['holding'])}|{', '.join(r['fund_audit'][u]['unknown']) or '未发现差异'}|"
                    )
    lines += [
        "",
        "## 如何解读",
        "",
        "股票为共享资金组合，ETF 为五个各 40 万元的独立账户。股票持有对照为 510300，ETF 持有对照为同五只基金。等权毛指数使用分数份额、无费用，只作背景。仓位为投资市值与权益比的日均值。回撤恢复按峰值至收复所需交易日计算。拒单率按尝试次数计算。",
        "",
        "历史名册包含后来退市的证券。留出沪主板为散列选取的 100 只，科创板仅在近期分析。ETF 选择今天仍存续的五只境内产品，存在选择偏差。缺少完整逐日交易所限制、成交队列、历史折溢价、全量公告与当年数据快照。持有期内不能交易的证券继续估值，卖出受阻不释放资金。没有按表现最好的年份、板块或单轨改选策略。",
    ]
    return "\n".join(lines) + "\n"


def html(md):
    out = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>沪市策略检验</title>',
        '<style>body{background:#f1f5fc;color:#172f52;margin:0;font:15px/1.75 "Microsoft YaHei UI",sans-serif;font-variant-numeric:tabular-nums}main{max-width:1080px;margin:0 auto;padding:24px 4% 80px}h1{font-size:26px}h2{font-size:20px;border-top:1px solid #c9d7ee;padding-top:22px;margin-top:32px}h3{color:#1a57bd}div{overflow:auto;border:1px solid #d8e3f4;border-radius:10px}p{overflow-wrap:anywhere}table{border-collapse:collapse;white-space:nowrap;width:100%;background:white}td,th{padding:9px 12px;text-align:right;border-bottom:1px solid #e3ebf6}th{background:#163869;color:white}td:first-child,th:first-child{text-align:left}tr:nth-child(odd){background:#f7faff}tr:hover{background:#e4eeff}b{color:#ae4323}</style><main>',
    ]
    table_open = False
    for raw in md.splitlines() + [""]:
        if raw.startswith("|"):
            if raw.startswith("|---"):
                continue
            tag = "td" if table_open else "th"
            if not table_open:
                out.append("<div><table>")
            table_open = True
            out.append(
                "<tr>"
                + "".join(
                    f"<{tag}>"
                    + escape(c).replace("未通过", "<b>未通过</b>")
                    + f"</{tag}>"
                    for c in raw.strip("|").split("|")
                )
                + "</tr>"
            )
        else:
            if table_open:
                out.append("</table></div>")
            table_open = False
            if not raw:
                continue
            n = len(raw) - len(raw.lstrip("#"))
            tag = f"h{n}" if n else "p"
            out.append(f"<{tag}>" + escape(raw[n:].strip()) + f"</{tag}>")
    return "\n".join(out) + "</main></html>"


def save(dest, a):
    text = report(a)
    atomic(dest / "沪市验证.md", text)
    atomic(dest / "沪市验证.html", html(text))

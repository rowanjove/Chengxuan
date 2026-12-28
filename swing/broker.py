"""PyBroker 负责场内成交、FIFO 和费用入账。此处只做本地规则前置校验及权益事件适配。"""

from collections import defaultdict
from datetime import date
from dateutil.relativedelta import relativedelta
import numpy as np
from .rules import D, fees, money, price_at_open, units, rule


class Broker:
    def __init__(self, cash, meta, cfg):
        from pybroker.portfolio import Portfolio
        from pybroker.common import PositionMode

        self.cfg, self.meta = cfg, meta
        self.tax = D(0)
        self.book = Portfolio(
            cash,
            fee_mode=lambda f: fees(
                meta[f.symbol], f.order_type, f.fill_price, f.shares, self.day, cfg
            )
            + self.tax,
            position_mode=PositionMode.LONG_ONLY,
        )
        self.events = []
        self.applied = set()
        self.receivables = []
        self.lots = defaultdict(list)

    @property
    def cash(self):
        return self.book.cash

    def qty(self, u):
        return sum(lot["q"] for lot in self.lots[u])

    def log(self, u, d, side, q=0, p=0, fee=0, reason=""):
        rec = dict(
            day=d,
            uid=u,
            side=side,
            qty=q,
            price=str(p),
            fee=str(fee),
            cash=str(self.cash),
            left=self.qty(u),
            reason=reason,
        )
        self.events.append(rec)
        return rec

    @property
    def pending_cash(self):
        return sum((x[2] for x in self.receivables), D(0))

    def settle(self, day):
        outstanding = []
        for u, d, amount in self.receivables:
            if d <= day:
                self.book.cash += amount
                self.log(u, day, "派息到账", p=amount)
            else:
                outstanding.append((u, d, amount))
        self.receivables = outstanding

    def action(self, u, d, cash, ratio=1, pay=None):
        if pay and pay < d:
            raise ValueError("到账早于除权")
        if (u, d) in self.applied:
            return
        self.applied.add((u, d))
        n = self.qty(u)
        if not n or (not cash and ratio == 1):
            return
        pos = self.book.long_positions[u]
        taxable = self.meta[u]["kind"] == "stock" and self.cfg.get("dividend_tax", True)
        early = taxable and self.cfg.get("early_sh") and d < "2012-01-01"
        if taxable and not early:
            for lot in self.lots[u]:
                lot["dividend"] = (lot.get("dividend", D(0)) + D(cash)) / D(ratio)
        if ratio != 1:
            for lot, e in zip(self.lots[u], pos.entries, strict=True):
                lot["q"] = int(D(lot["q"]) * D(ratio))
                e.shares = D(lot["q"])
                e.price /= D(ratio)
            pos.shares = D(self.qty(u))
        amount = money(D(n) * D(cash))
        if early:
            amount -= money(amount * D(".10"))
        if amount and pay:
            self.receivables.append((u, pay, amount))
        else:
            self.book.cash += amount
        rec = self.log(u, d, "权益", self.qty(u) - n, cash)
        rec.update(pay=pay, dividend=str(amount))

    def order(
        self,
        u,
        d,
        side,
        q,
        bar,
        signal="",
        expires="",
        override=None,
        status="正常",
        age=99,
    ):
        self.day = d
        m = self.meta[u]
        r = rule(m, d, status, age, override)

        def reject(reason):
            return self.log(u, d, side, reason=reason)

        if signal and d <= signal:
            return reject("信号当日不可成交")
        if expires and d > expires:
            return reject("信号过期")
        if side == "buy" and status != "正常":
            return reject("风险状态禁止新增")
        if (
            side == "buy"
            and self.cfg.get("enforce_permissions")
            and m["board"] not in self.cfg["permissions"]
        ):
            return reject("板块权限未确认")
        if side == "buy" and (d < m.get("listed", "") or d > m.get("end", "9999")):
            return reject("不在存续期")
        if q <= 0 or int(q) != q:
            return reject("数量无效")
        if side not in ("buy", "sell"):
            raise ValueError("方向无效")
        if side == "sell":
            avail = sum(
                lot["q"] for lot in self.lots[u] if d > lot["day"] or not r["tplus"]
            )
            if not avail:
                return reject("T+1 或无可卖仓")
            q = min(q, avail)
            if q != avail and units(q, r) != q:
                return reject("零股须一次卖完")
        elif units(q, r) != q:
            return reject("不符申报单位")
        if q > r["maximum"]:
            return reject("超过单笔申报上限")
        try:
            p, reason = price_at_open(bar, r, side, self.cfg)
        except ValueError as exc:
            return reject(str(exc))
        if reason:
            return reject(reason)
        if q > bar["volume"]:
            return reject("超过当日实际成交量")
        cost = fees(m, side, p, q, d, self.cfg)
        self.tax = D(0)
        if side == "sell":
            remaining = q
            for lot in self.lots[u]:
                start = date.fromisoformat(lot["day"])
                end = date.fromisoformat(d)
                rate = (
                    0.2
                    if end <= start + relativedelta(months=1)
                    else 0.1
                    if end <= start + relativedelta(years=1)
                    else 0
                )
                used = min(remaining, lot["q"])
                self.tax += money(lot.get("dividend", D(0)) * used * D(rate))
                remaining -= used
                if not remaining:
                    break
            cost += self.tax
        if side == "buy" and p * q + cost > self.cash:
            return reject("可用现金不足")
        fill = getattr(self.book, side)(np.datetime64(d), u, D(q), p)
        if fill is None or fill.shares != q:
            raise RuntimeError("引擎成交差异")
        if side == "buy":
            self.lots[u].append(dict(day=d, q=q))
        else:
            left = q
            for lot in self.lots[u]:
                used = min(left, lot["q"])
                lot["q"] -= used
                left -= used
            self.lots[u] = [lot for lot in self.lots[u] if lot["q"]]
        result = self.log(u, d, side, q, p, cost)
        result["estimated_dividend_tax"] = str(self.tax)
        return result

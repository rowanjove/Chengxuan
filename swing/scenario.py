from .demo import terms
from .funds import OTC
from .broker import Broker
from .store import atomic, encode, config, ROOT
from .data import meta


def simulate(out):
    import pandas as pd

    days = list(pd.bdate_range(start="2026-06-01", periods=45).strftime("%Y-%m-%d"))
    t = terms(days, 5000)
    t["closed"] = [days[1]]
    p = Broker(
        10000,
        {"S": meta("S", "虚构股票", "深主板", "虚构", "2020-01-01")},
        dict(config(ROOT / ".lab/empty"), slippage=0, half_spread=0),
    )
    otc = OTC(p.book)
    order = otc.apply("F", t, days[0], "21:00", 1000)
    flows = []

    def step(d, values):
        otc.settle(d, values)
        flows.append(
            dict(
                day=d,
                cash=p.cash,
                states=[o["state"] for o in otc.orders],
                lots=[lot["qty"] for lot in otc.lots],
            )
        )

    step(days[1], {})
    step(days[5], {("F", order["nav"]): 2})
    b = dict(open=10, high=10, low=10, ref=10, volume=2000)
    p.order("S", days[5], "buy", 100, b)
    p.order("S", days[5], "sell", 100, b)
    p.order("S", days[6], "sell", 100, dict(b, open=9, low=9, high=9))
    p.order("S", days[7], "sell", 100, b)
    sell = otc.apply("F", t, days[7], "14:00", 500, otc.lots[0])
    step(days[8], {("F", sell["nav"]): 2})
    step(days[10], {})
    step(days[12], {})
    dest = out / "模拟对账.json"
    atomic(
        dest,
        encode(
            dict(
                label="虚构订单，非真实交易",
                equity=p.events,
                otc=flows,
                orders=otc.orders,
                cash=p.cash,
            )
        ),
    )
    return dest

"""冻结的 2009–2011 迁移样本及公开资料采集。"""

from contextlib import closing
import sys
from .store import ROOT, connect
from .watch_panel import FUNDS, collect, cohort

START = "2007-01-01"
BEGIN = "2009-01-01"
END = "2011-12-31"
SALT = "chengxuan09:"


def universe(listings):
    return cohort(listings, BEGIN, SALT)


if __name__ == "__main__":
    with closing(connect(ROOT / "local/live.sqlite")) as db:
        if "--news" in sys.argv:
            from .sh_news import collect as news, KEYS

            news(db, [(k, "2008-12-01", "2015-12-31") for k in KEYS])
        else:
            collect(db, start=START, begin=BEGIN, end=END, salt=SALT)
            from .sh_payout import collect as payouts

            payouts(db, ("2009", "2010", "2011"), FUNDS)

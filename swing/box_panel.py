"""长期箱体的异股留出样本。"""

from .watch_panel import cohort, collect, END
from .store import ROOT, connect, read, now

START = "2009-01-01"


def universe(listings):
    old = cohort(listings)
    return cohort([r for r in listings if r["uid"] not in old], salt="chengxuan10:")


if __name__ == "__main__":
    with connect(ROOT / "local/live.sqlite") as db:
        collect(db, start=START, end=END, subset=universe(read(db, "listing", now())))

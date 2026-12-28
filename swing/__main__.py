import argparse
import os
import sys
import time
from datetime import date
from .store import ROOT, config, now, connect, backup, restore, encode


def study_folder(parent, cut):
    """同一截止时间重复运行也保留每次的研究依据和结果。"""
    base = cut.replace(":", "")
    n = 0
    while True:
        dest = parent / (base if not n else f"{base}-{n:04d}")
        try:
            dest.mkdir(parents=True)
            return dest
        except FileExistsError:
            n += 1


def main():
    parser = argparse.ArgumentParser(description="澄选 · 北京时间")
    parser.add_argument(
        "cmd",
        choices=[
            "home",
            "update",
            "daily",
            "report",
            "replay",
            "demo",
            "backtest",
            "import",
            "check",
            "backup",
            "restore",
            "simulate",
            "history",
            "sync-cache",
            "market-study",
            "evidence",
            "validate",
            "fund-history",
        ],
    )
    parser.add_argument("path", nargs="?")
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--snapshot")
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--open", action="store_true")
    parser.add_argument(
        "--full",
        action="store_true",
        help="更新交易所名册与批量快照，或运行全部压力情景",
    )
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--forward", action="store_true")
    parser.add_argument(
        "--latest", action="store_true", help="仅供事后研究，纳入当前已收到的更正"
    )
    parser.add_argument("--sh", action="store_true", help="仅采集沪市 A 股和 ETF")
    opt = parser.parse_args()
    if opt.sh and opt.cmd not in ("daily", "update", "report", "evidence"):
        parser.error("--sh 只用于 daily、update、report 或 evidence")
    if opt.cmd == "home":
        if (
            opt.demo
            or opt.date
            or opt.snapshot
            or opt.forward
            or opt.latest
            or opt.full
            or opt.path
        ):
            parser.error("主页仅支持 home 和 home --open")
        from .home import serve

        serve(opt.open)
        return 0
    if opt.cmd in ("validate", "evidence") and (
        opt.date or opt.snapshot or opt.demo or opt.forward
    ):
        parser.error("该命令只读当前真实库，不支持日期回填或演示")
    if opt.latest and (
        opt.cmd not in ("backtest", "market-study")
        or opt.forward
        or opt.date
        or opt.demo
    ):
        parser.error("--latest 仅适用于实库事后研究")
    demo = opt.cmd in ("demo", "simulate") or opt.demo
    mode = "demo" if demo else "live"
    out = ROOT / "output" / mode
    path = ROOT / "local" / (mode + ".sqlite")
    if demo and opt.cmd in (
        "daily",
        "update",
        "restore",
        "import",
        "history",
        "sync-cache",
        "market-study",
        "fund-history",
    ):
        parser.error("演示库只允许演示与研究")
    if opt.cmd in ("report", "replay") and opt.snapshot is not None:
        if not opt.snapshot.strip():
            parser.error("须指定非空快照 ID")
        from .report import render
        from .store import snapshot_reader

        # 历史设置和截止时间取自冻结记录，不加载当前配置或重建演示数据。
        with snapshot_reader(path) as db:
            report = render(db, None, None, out, demo=demo, frozen=opt.snapshot)
        print(report)
        if opt.open:
            os.startfile(report)
        return 0
    if opt.cmd == "replay" and not opt.date:
        parser.error("须指定 --date 或 --snapshot")
    # routine 持锁直到日报、基金、清单和公告全部完成；仅它的 daily 子进程复用锁。
    inherited = opt.cmd == "daily" and os.environ.pop("SWING_DAILY_LOCK", "") == str(
        ROOT
    )
    if not demo and opt.cmd in (
        "history",
        "restore",
        "import",
        "sync-cache",
        "fund-history",
        "daily",
        "update",
        "report",
        "replay",
    ):
        from .routine import writer

        with writer(ROOT, child=inherited):
            return execute(opt, demo, mode, path, out, parser)
    return execute(opt, demo, mode, path, out, parser)


def execute(opt, demo, mode, path, out, parser):
    if opt.cmd == "restore":
        if not opt.path:
            parser.error("须指定备份文件")
        from pathlib import Path

        restore(Path(opt.path), path)
        print("已恢复，原数据库另存 .before 文件")
        return 0
    if opt.cmd == "validate":
        from .validation import main as validate

        try:
            validate()
        except ValueError as exc:
            parser.error(str(exc))
        return 0
    db = connect(path)
    try:
        if opt.cmd == "evidence":
            from .evidence import render as evidence

            page = evidence(db, out / "风险证据.html", sh_only=opt.sh)
            print(page)
            if opt.open:
                os.startfile(page)
            return 0
        cfg = config() if not demo else None
        if not demo and opt.cmd in ("daily", "update", "report"):
            from .home import personal

            cfg = personal(cfg)
            if opt.sh:
                from .home import watch

                cfg = dict(cfg, sh_only=True, watch=watch(cfg))
        if demo:
            from .demo import seed, CUT

            cfg = seed(db)
        if opt.cmd == "backup":
            dest = ROOT / "backups" / f"{mode}-{now().replace(':', '')}.sqlite"
            backup(db, dest)
            print(dest)
            return 0
        if opt.cmd == "history":
            from pathlib import Path
            from .history import import_zip

            if not opt.path:
                parser.error("须指定通达信日线 ZIP")
            data = import_zip(db, Path(opt.path), path.parent, out)
            print(data["archive"], encode(data["stats"]))
            return int(any(s.get("拒绝") for s in data["stats"].values()))
        if opt.cmd == "fund-history":
            from .navpool import fill

            if opt.limit < 1:
                parser.error("批量上限必须为正数")
            print("新增场外净值历史", fill(db, cfg, opt.limit))
            return 0
        if opt.cmd == "sync-cache":
            from .history import supplements

            print("同步外部缓存，名册", len(supplements(db, path.parent)))
            return 0
        if opt.cmd == "check":
            from importlib import import_module

            for package in (
                "numpy",
                "pandas",
                "talib",
                "akshare",
                "pybroker",
                "statsmodels",
                "quantstats",
                "jinja2",
            ):
                import_module(package)
            from .store import check_database

            check_database(db)
            print(
                "依赖与数据库正常 · Python", sys.version.split()[0], "SQLite", path.name
            )
            return 0
        if opt.cmd == "import":
            from pathlib import Path
            from .account import ingest

            if not opt.path:
                parser.error("须指定 CSV")
            print("新增或修订", ingest(db, Path(opt.path)), "行")
            return 0
        errors = []
        if (
            not demo
            and opt.cmd in ("daily", "update", "report")
            and not opt.date
            and not opt.snapshot
        ):
            from .history import sync_adjustments

            synced = sync_adjustments(db, path.parent)
            if synced:
                print("新增复权依据", synced)
        if opt.cmd in ("daily", "update"):
            from .data import collect

            try:
                errors, stats = collect(db, cfg, opt.full, sh_only=opt.sh)
                print(encode(stats))
            except Exception as exc:
                db.rollback()
                errors = ["更新中断 · " + type(exc).__name__]
            if errors:
                print(" / ".join(errors))
            if opt.cmd == "update":
                return int(bool(errors))
            if opt.sh and opt.full and not errors and not (opt.date or opt.snapshot):
                from .box_check import confirm

                # 命令行在专用日更进程内限制第三方库的默认超时，嵌入式调用不修改宿主。
                if __name__ == "__main__":
                    import socket

                    original = socket.getdefaulttimeout()
                    try:
                        socket.setdefaulttimeout(12)
                        confirm(db, cfg)
                    finally:
                        socket.setdefaulttimeout(original)
                else:
                    confirm(db, cfg)
        clock = CUT if demo else now()
        cut = min(
            clock,
            (str(opt.date) if opt.date else clock[:10]) + "T" + cfg["cutoff"] + ":00",
        )
        # 晚间界面使用实际入库时间，此类快照不进入截止时刻的前向样本。
        if (
            opt.sh
            and opt.cmd in ("daily", "report")
            and not (opt.date or opt.snapshot)
            and clock > cut
        ):
            cfg = dict(cfg, late_view=True)
            cut = clock
        if opt.latest:
            cut = clock
        if opt.cmd == "market-study":
            from .portfolio import study

            dest = study_folder(out / "market", cut)
            study(db, cfg, cut, dest)
            print(dest)
            return 0
        if opt.cmd == "backtest":
            from .research import study

            dest = study_folder(out / ("forward" if opt.forward else "research"), cut)
            count = study(db, cfg, cut, dest, opt.full, opt.forward)
            print("完成", count, "组", dest)
            return 0
        if opt.cmd == "simulate":
            from .scenario import simulate

            print(simulate(out / "simulation"))
            return 0
        from .report import render

        if demo and not db.execute("select 1 from runs where cut<?", (CUT,)).fetchone():
            render(db, cfg, "2026-06-25T21:00:00", out, True)
        report = render(
            db,
            cfg,
            cut,
            out,
            demo,
            opt.cmd == "replay" or bool(opt.date),
            errors,
            opt.snapshot,
        )
        print(report)
        if opt.open:
            os.startfile(report)
        return int(bool(errors) or report.name == "采集异常.html")
    finally:
        db.close()


if __name__ == "__main__":
    start = time.monotonic()
    try:
        sys.exit(main())
    except Exception as exc:
        print(
            "操作失败，原有归档保留。",
            type(exc).__name__,
            str(exc)[:150]
            if isinstance(exc, (ValueError, FileNotFoundError))
            else "请检查输入格式及依赖。",
            file=sys.stderr,
        )
        sys.exit(1)
    finally:
        print(f"耗时 {time.monotonic() - start:.1f} 秒")

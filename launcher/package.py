"""白名单收集程序与已构建的运行目录。对生成的 ZIP 做完整性核验。"""

from base64 import urlsafe_b64encode
import csv
from hashlib import sha256
from io import StringIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import re
import sys

PATTERNS = (
    "swing/*.py",
    "swing/*.js",
    "swing/*.css",
    "swing/*.html",
    "templates/账户.csv",
    "templates/账户示例-虚构勿导入.csv",
    "templates/补录.csv",
    "templates/校正示例-虚构勿导入.csv",
    "templates/退市整理依据.csv",
    "templates/差异化分派依据.csv",
    "tests/test_*.py",
    "docs/screenshots/daily.png",
    "docs/screenshots/watch.png",
    "docs/screenshots/screener.png",
    "澄选.exe",
    "launcher/Launcher.cs",
    "launcher/app.manifest",
    "launcher/build.ps1",
    "launcher/runtime.py",
    "launcher/package.py",
    "README.md",
    "README_EN.md",
    "LICENSE",
    "NOTICE",
    "config.example.json",
    "THIRD_PARTY_NOTICES.txt",
    "requirements.in",
    "requirements.lock",
    "requirements-history.lock",
    ".gitignore",
    ".gitattributes",
)


# Remove fixed request credentials in unused AKShare providers. Keep the
# package structure intact because AKShare imports providers on startup.
CREDENTIAL = re.compile(
    rb"""(?im)(["'](?:token|key|x-csrf-token)["']\s*:\s*|^xq_a_token\s*=\s*)(["'])[^"'\r\n]{12,}\2"""
)


def assemble(stage, name):
    runtime = stage / "runtime"
    if len(list((runtime / "packages").glob("*.dist-info"))) != 76:
        raise ValueError("离线依赖数量异常")
    for rel in (
        "python.exe",
        "python311._pth",
        "LICENSE.txt",
        "DLLs/_sqlite3.pyd",
        "packages/pybroker/__init__.py",
    ):
        if not (runtime / rel).is_file():
            raise ValueError(rel)
    entries = {f.as_posix(): f for pattern in PATTERNS for f in Path(".").glob(pattern)}
    for pattern in PATTERNS:
        if not any(Path(".").glob(pattern)):
            raise ValueError(f"缺少发布文件 {pattern}")
    for f in runtime.rglob("*"):
        if f.is_symlink():
            raise ValueError(f)
        if not f.is_file():
            continue
        rel = f.relative_to(stage)
        if "__pycache__" in rel.parts or rel.parts[1:3] in (
            ("packages", "Scripts"),
            ("packages", "bin"),
        ):
            continue
        if (
            f.suffix.lower() in {".pyc", ".pyo", ".whl", ".log", ".sqlite", ".db"}
            or f.name == "direct_url.json"
            or (
                f.parent.name == "PIL"
                and f.name.startswith(("ImageMath.", "_imagingmath."))
            )
        ):
            continue
        entries[rel.as_posix()] = f
    # Keep installed-file metadata consistent with the trimmed runtime.
    changed = {}
    for key, path in entries.items():
        if key.startswith("runtime/packages/akshare/") and key.endswith(".py"):
            raw = path.read_bytes()
            clean = CREDENTIAL.sub(rb"\1\2\2", raw)
            if clean != raw:
                print("Removed unused request constants:", key)
                changed[key] = clean
    for key, path in entries.items():
        if not key.endswith(".dist-info/RECORD"):
            continue
        data = StringIO()
        writer = csv.writer(data)
        with path.open(encoding="utf8", newline="") as stream:
            for row in csv.reader(stream):
                target = "runtime/packages/" + row[0]
                if target not in entries:
                    continue
                if target in changed:
                    raw = changed[target]
                    digest = (
                        urlsafe_b64encode(sha256(raw).digest()).rstrip(b"=").decode()
                    )
                    row[1:] = ["sha256=" + digest, str(len(raw))]
                writer.writerow(row)
        changed[key] = data.getvalue().encode()
    with ZipFile(name, "x", compression=ZIP_DEFLATED, compresslevel=3) as archive:
        for key, path in sorted(entries.items()):
            if path.is_symlink() or key.split("/")[0] in {
                "local",
                "output",
                "private",
                "backups",
                ".lab",
            }:
                raise ValueError(path)
            if key in changed:
                archive.writestr(key, changed[key])
            else:
                archive.write(path, key)
    with ZipFile(name) as archive:
        if archive.testzip() is not None:
            raise ValueError("ZIP 校验失败")
    digest = sha256(name.read_bytes()).hexdigest()
    name.with_suffix(".sha256").write_text(digest + "  " + name.name + "\n", "utf8")
    print(len(entries), name, name.stat().st_size, digest, flush=True)


if __name__ == "__main__":
    assemble(Path(sys.argv[1]), Path(sys.argv[2]))

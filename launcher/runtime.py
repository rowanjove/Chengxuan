"""从原版 CPython 3.11.9 x64 和本地离线依赖生成独立运行目录。"""

from pathlib import Path
import os
import shutil
import subprocess
import sys


def prepare(dest):
    base = Path(sys.base_prefix)
    if sys.version_info[:3] != (3, 11, 9) or os.name != "nt" or sys.maxsize <= 2**32:
        raise RuntimeError("Use official CPython 3.11.9 x64")
    dest.mkdir(parents=True, exist_ok=True)
    for file in (
        "python.exe",
        "python311.dll",
        "python3.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
        "LICENSE.txt",
    ):
        shutil.copyfile(base / file, dest / file)
    (dest / "DLLs").mkdir(exist_ok=True)
    for path in (base / "DLLs").iterdir():
        if path.suffix.lower() in {".dll", ".pyd"} and not path.name.startswith(
            ("_test", "_ctypes_test", "tcl", "tk", "_tkinter")
        ):
            shutil.copyfile(path, dest / "DLLs" / path.name)
    skip = {
        "site-packages",
        "__pycache__",
        "test",
        "tests",
        "turtledemo",
        "tkinter",
        "idlelib",
        "ensurepip",
        "venv",
        "sitecustomize.py",
        "usercustomize.py",
    }
    for path in (base / "Lib").rglob("*.py"):
        sub = path.relative_to(base)
        if skip.intersection(sub.parts):
            continue
        (dest / sub).parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, dest / sub)
    (dest / "python311._pth").write_text(
        ".\nDLLs\nLib\npackages\n..\nimport site\n", encoding="ascii"
    )


if __name__ == "__main__":
    target = Path(sys.argv[1]) / "runtime"
    if target.exists():
        raise SystemExit("Please choose a new output directory")
    prepare(target)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-index",
            "--find-links",
            "wheelhouse",
            "--no-compile",
            "--target",
            str(target / "packages"),
            "-r",
            "requirements.lock",
        ],
        check=True,
    )

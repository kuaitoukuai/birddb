# -*- coding: utf-8 -*-
"""rust_accel.py —— 把纯 Rust birddb-rs 的 group/score 接到 Python CLI 的可选桥。

birddb-rs 需要本机 Windows 自带的 winsqlite3.dll，且只接受显式数据库路径。
查找顺序：$BIRDDB_RS → 仓库 rust-birddb/target/release → C:\\Users\\admin\\birdrs-target\\release。
找不到时由调用方决定回退 Python；显式 --engine rust 则报错，不静默改后端。
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = (
    r"C:\Users\admin\birdrs-target\release\birddb-rs.exe",
    os.path.join(HERE, "rust-birddb", "target", "release", "birddb-rs.exe"),
)


def find_binary():
    """返回可用 birddb-rs.exe 绝对路径；找不到返回 None。"""
    cands = []
    env = os.environ.get("BIRDDB_RS")
    if env:
        cands.append(env)
    cands.extend(CANDIDATES)
    which = shutil.which("birddb-rs")
    if which:
        cands.append(which)
    for p in cands:
        if p and os.path.isfile(p):
            return os.path.abspath(p)
    return None


def run_command(db, argv, stream=True):
    """执行 birddb-rs <db> <argv...>。返回 (returncode, stdout)。stream=True 时实时透传。"""
    exe = find_binary()
    if not exe:
        raise FileNotFoundError(
            "找不到 birddb-rs.exe。先 cargo build --release --manifest-path rust-birddb/Cargo.toml"
            "（或设 BIRDDB_RS），或使用 --engine python。")
    cmd = [exe, os.path.abspath(db)] + list(argv)
    if stream:
        return subprocess.run(cmd).returncode, None
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        sys.stderr.write(p.stderr or "")
    else:
        sys.stdout.write(p.stdout or "")
    return p.returncode, p.stdout


def group(db, rebuild=False, gap=3.0):
    argv = ["group"]
    if rebuild:
        argv.append("--rebuild")
    argv += ["--gap", str(gap)]
    return run_command(db, argv)


def score(db):
    return run_command(db, ["score"])

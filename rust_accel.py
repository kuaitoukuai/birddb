# -*- coding: utf-8 -*-
"""rust_accel.py —— 把纯 Rust birddb-rs 的 group/score 接到 Python CLI 的可选桥。

birddb-rs 需要本机 Windows 自带的 winsqlite3.dll，且只接受显式数据库路径。
查找顺序：$BIRDDB_RS → 仓库 rust-birddb/target/release → C:\\Users\\admin\\birdrs-target\\release。
找不到时由调用方决定回退 Python；显式 --engine rust 则报错，不静默改后端。
只接受支持 `group`/`score` 的 0.3.0+ 二进制；旧版（如 0.2.0 只读版）会被跳过并回退 Python。
"""
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CANDIDATES = (
    os.path.join(HERE, "rust-birddb", "target", "release", "birddb-rs.exe"),
    r"C:\Users\admin\birdrs-target\release\birddb-rs.exe",
)
MIN_WRITER_VERSION = (0, 3, 0)
_checked = {}  # (exe, mtime_ns, size) -> bool


def _supports_group_score(exe):
    """True iff this birddb-rs is 0.3.0+ and exposes native group/score.

    结果按 (路径, mtime, size) 缓存，避免每次查找重复启动子进程；rebuilt 二进制会重新检查。
    """
    try:
        st = os.stat(exe)
        key = (exe, int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return False
    if key in _checked:
        return _checked[key]
    ok = False
    try:
        p = subprocess.run([exe, "version"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=20)
        if p.returncode == 0:
            m = re.search(r"birddb-rs\s+(\d+)\.(\d+)\.(\d+)", p.stdout or "")
            if m:
                ok = tuple(int(x) for x in m.groups()) >= MIN_WRITER_VERSION
        if not ok:  # version 输出不可解析时退回探测 --help 的能力列表
            h = subprocess.run([exe, "--help"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=20)
            txt = (h.stdout or "") + (h.stderr or "")
            ok = ("group" in txt) and ("score" in txt)
    except (OSError, subprocess.SubprocessError, ValueError):
        ok = False
    _checked[key] = ok
    if not ok:
        print("[rust_accel] 跳过不支持 group/score 的 birddb-rs（需要 >=0.3.0）：%s" % exe,
              file=sys.stderr)
    return ok


def find_binary():
    """返回可用的 birddb-rs.exe 绝对路径（0.3.0+）；找不到/不支持 group/score 返回 None。"""
    cands = []
    env = os.environ.get("BIRDDB_RS")
    if env:
        cands.append(env)
    cands.extend(CANDIDATES)
    which = shutil.which("birddb-rs")
    if which:
        cands.append(which)
    seen = set()
    for p in cands:
        if not p or not os.path.isfile(p):
            continue
        ap = os.path.abspath(p)
        if ap in seen:
            continue
        seen.add(ap)
        if _supports_group_score(ap):
            return ap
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

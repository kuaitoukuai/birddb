# -*- coding: utf-8 -*-
"""rust_accel 查找顺序 / 0.3.0+ 能力探测的单元测试（不启动真的 birddb-rs）。"""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import rust_accel


class _P:
    def __init__(self, out="", rc=0, err=""):
        self.stdout = out
        self.stderr = err
        self.returncode = rc


def _mkexe(p):
    p.write_bytes(b"fake-exe")
    return str(p)


def test_find_binary_prefers_repo_target_and_rejects_old_version(monkeypatch, tmp_path):
    """仓库 target 在 admin 绝对路径之前；0.2.0 只读版必须被跳过。"""
    repo = tmp_path / "repo.exe"
    admin = tmp_path / "admin.exe"
    _mkexe(repo)
    _mkexe(admin)
    monkeypatch.setattr(rust_accel, "CANDIDATES", (str(repo), str(admin)))
    monkeypatch.delenv("BIRDDB_RS", raising=False)
    monkeypatch.setattr(rust_accel.shutil, "which", lambda *a, **k: None)

    def fake_run(cmd, **kw):
        if cmd[0] == str(repo):
            return _P("birddb-rs 0.2.0\n")       # 旧版：无 group/score
        return _P("birddb-rs 0.3.0\n")

    monkeypatch.setattr(rust_accel.subprocess, "run", fake_run)
    rust_accel._checked.clear()
    assert rust_accel.find_binary() == os.path.abspath(str(admin))


def test_find_binary_returns_none_when_only_old_version(monkeypatch, tmp_path):
    exe = tmp_path / "only.exe"
    _mkexe(exe)
    monkeypatch.setattr(rust_accel, "CANDIDATES", (str(exe),))
    monkeypatch.delenv("BIRDDB_RS", raising=False)
    monkeypatch.setattr(rust_accel.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(rust_accel.subprocess, "run", lambda cmd, **kw: _P("birddb-rs 0.2.0\n"))
    rust_accel._checked.clear()
    assert rust_accel.find_binary() is None


def test_find_binary_falls_back_to_help_capability(monkeypatch, tmp_path):
    """version 输出不可解析时，用 --help 里的 group/score 能力判断。"""
    exe = tmp_path / "help.exe"
    _mkexe(exe)
    monkeypatch.setattr(rust_accel, "CANDIDATES", (str(exe),))
    monkeypatch.delenv("BIRDDB_RS", raising=False)
    monkeypatch.setattr(rust_accel.shutil, "which", lambda *a, **k: None)

    def fake_run(cmd, **kw):
        if "version" in cmd:
            return _P("weird-output\n")
        return _P("birddb-rs 0.3.0\ngroup [--rebuild]\nscore\n")

    monkeypatch.setattr(rust_accel.subprocess, "run", fake_run)
    rust_accel._checked.clear()
    assert rust_accel.find_binary() == os.path.abspath(str(exe))


def test_birddb_rs_env_still_first(monkeypatch, tmp_path):
    env_exe = tmp_path / "env.exe"
    repo = tmp_path / "repo.exe"
    _mkexe(env_exe)
    _mkexe(repo)
    monkeypatch.setattr(rust_accel, "CANDIDATES", (str(repo),))
    monkeypatch.setenv("BIRDDB_RS", str(env_exe))
    monkeypatch.setattr(rust_accel.shutil, "which", lambda *a, **k: None)
    monkeypatch.setattr(rust_accel.subprocess, "run", lambda cmd, **kw: _P("birddb-rs 0.3.0\n"))
    rust_accel._checked.clear()
    assert rust_accel.find_binary() == os.path.abspath(str(env_exe))

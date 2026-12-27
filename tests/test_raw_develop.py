# -*- coding: utf-8 -*-
"""raw_develop.py 的参数/路径/依赖/命令/失败逻辑测试。

全部使用临时数据库、占位 RAW 与假 rawtherapee-cli（.cmd 包 Python 脚本），
不读取生产 RAW、不写生产库，也不需要安装 RawTherapee。真实 CLI 只做人工冒烟。
"""
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import raw_develop as RD


def _sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _make_db(tmp_path):
    raw1 = tmp_path / "bird one.CR2"
    raw2 = tmp_path / "bird two.CR2"
    jpg = tmp_path / "not raw.JPG"
    missing = tmp_path / "missing.CR2"
    raw1.write_bytes(b"placeholder RAW one")
    raw2.write_bytes(b"placeholder RAW two")
    jpg.write_bytes(b"placeholder JPG")
    db = tmp_path / "toy.db"
    con = sqlite3.connect(str(db))
    con.execute("""CREATE TABLE photos (
        id INTEGER PRIMARY KEY, path TEXT, ext TEXT, iso REAL, W INTEGER, H INTEGER,
        name TEXT, online INTEGER DEFAULT 1)""")
    rows = [
        (1, str(raw1), ".CR2", 160.0, 5760, 3840, raw1.name, 1),
        (2, str(raw2), ".cr2", 6400.0, 5760, 3840, raw2.name, 1),
        (3, str(jpg), ".jpg", 100.0, 6000, 4000, jpg.name, 1),
        (4, str(raw1), ".cr2", 100.0, 5760, 3840, raw1.name, 0),
        (5, str(missing), ".CR2", 100.0, 5760, 3840, missing.name, 1),
    ]
    con.executemany("INSERT INTO photos VALUES(?,?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return db, raw1, raw2, jpg


def _fake_rt(tmp_path):
    """写一个假 CLI：-v 打印版本；-O 写输出；也记录是否真的被启动过。"""
    marker = tmp_path / "fake_rt_called.txt"
    script = tmp_path / "fake_rt.py"
    script.write_text(
        "import sys, pathlib\n"
        "args = sys.argv[1:]\n"
        "pathlib.Path(%r).write_text('called', encoding='utf-8')\n"
        "if '-v' in args:\n"
        "    print('RawTherapee 5.13-fake')\n"
        "    sys.exit(0)\n"
        "out = pathlib.Path(args[args.index('-O') + 1])\n"
        "src = pathlib.Path(args[args.index('-c') + 1])\n"
        "if 'fail' in src.stem.lower():\n"
        "    print('fake failure for ' + src.name, file=sys.stderr)\n"
        "    sys.exit(3)\n"
        "if out.exists() and '-Y' not in args:\n"
        "    sys.exit(4)\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_bytes(('FAKE-RT-OUTPUT:' + src.name).encode('utf-8'))\n"
        "pathlib.Path(str(out) + '.pp3').write_text('[Exposure]\\nHistogramMatching=true\\n', encoding='utf-8')\n"
        "print('fake processed ' + str(src))\n" % str(marker),
        encoding="utf-8",
    )
    exe = tmp_path / "rawtherapee-cli.cmd"
    exe.write_text(
        '@echo off\r\n"%s" "%s" %%*\r\n' % (sys.executable, str(script)), encoding="ascii"
    )
    profile = tmp_path / "profiles" / RD.DEFAULT_PROFILE_NAME
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("[Exposure]\nHistogramMatching=true\n", encoding="utf-8")
    return exe, profile, marker


def test_output_filename_is_deterministic_and_separate():
    j = {"source": r"D:\pics\9L5A1695.CR2", "photo_id": 15597}
    a = RD.output_filename(j, "jpeg", 95, "profile-sha-a")
    b = RD.output_filename(j, "jpeg", 95, "profile-sha-a")
    assert a == b and a.startswith("15597_9L5A1695_rt_") and a.endswith(".jpg")
    assert "profile-sha-a" not in a          # sha 被摘要，不直接进文件名
    assert RD.output_filename(j, "tiff16", 95, "profile-sha-a").endswith(".tif")
    # 缓存键含 quality 与 profile sha256：任一变化 → 新名字（不会静默复用旧成片）
    assert RD.output_filename(j, "jpeg", 96, "profile-sha-a") != a
    assert RD.output_filename(j, "jpeg", 95, "profile-sha-b") != a
    assert RD.output_filename(j, "jpeg", 95, "") != a
    assert a != j["source"] and not a.lower().endswith(".cr2")
    r = {"source": r"D:\other\9L5A1695.CR2", "photo_id": None}
    q = {"source": r"D:\pics\9L5A1695.CR2", "photo_id": None}
    assert RD.output_filename(r, "jpeg", 95, "x") != RD.output_filename(q, "jpeg", 95, "x")  # 同 stem 不同路径不碰名
    assert RD.output_filename({"source": r"D:\x\bad:name?.CR2", "photo_id": 7}, "jpeg", 95, "x").startswith("7_bad_name__rt_")


def test_db_inputs_readonly_and_path_rejections(tmp_path):
    db, raw1, raw2, jpg = _make_db(tmp_path)
    before = _sha(db)
    out = tmp_path / "out"
    jobs = RD.resolve_jobs(ids=(2, 1), db=db, out_dir=out)
    assert [j["photo_id"] for j in jobs] == [2, 1]
    assert all(Path(j["output"]).parent == out.resolve() for j in jobs)
    assert jobs[0]["source"] == str(raw2.resolve())
    assert _sha(db) == before  # 只读，连 mtime 格式/内容都不被改

    with pytest.raises(RD.UsageError, match="不是 RAW"):
        RD.resolve_jobs(ids=(3,), db=db, out_dir=out)
    with pytest.raises(RD.UsageError, match="offline"):
        RD.resolve_jobs(ids=(4,), db=db, out_dir=out)
    with pytest.raises(RD.UsageError, match="不存在"):
        RD.resolve_jobs(ids=(5,), db=db, out_dir=out)
    with pytest.raises(RD.UsageError, match="id 不存在"):
        RD.resolve_jobs(ids=(999,), db=db, out_dir=out)
    assert _sha(db) == before


def test_raw_paths_dedupe_limit_and_all_raw(tmp_path):
    db, raw1, raw2, jpg = _make_db(tmp_path)
    out = tmp_path / "out"
    jobs = RD.resolve_jobs(raws=[str(raw1), str(raw1)], db=db, out_dir=out)
    assert len(jobs) == 1 and jobs[0]["photo_id"] is None    # 同一 RAW 路径只留一项
    # 显式 RAW + id 指向同一文件时只保留第一项（id 先于 raw 解析）
    jobs = RD.resolve_jobs(ids=(1,), raws=[str(raw1)], db=db, out_dir=out)
    assert len(jobs) == 1 and jobs[0]["photo_id"] == 1
    jobs = RD.resolve_jobs(raws=[str(raw1), str(raw2)], db=db, out_dir=out, limit=1)
    assert len(jobs) == 1 and jobs[0]["photo_id"] is None
    jobs = RD.resolve_jobs(all_raw=True, db=db, out_dir=out, limit=2)
    assert [j["photo_id"] for j in jobs] == [2, 1]  # id 倒序，跳过 jpg/offline/missing
    with pytest.raises(RD.UsageError, match="RAW 文件不存在"):
        RD.resolve_jobs(raws=[str(tmp_path / "no.CR2")], db=db, out_dir=out)
    with pytest.raises(RD.UsageError, match="不支持"):
        RD.resolve_jobs(raws=[str(jpg)], db=db, out_dir=out)
    with pytest.raises(RD.UsageError):
        RD.resolve_jobs(ids=(), raws=(), all_raw=False, db=db, out_dir=out)


def test_command_flags_follow_documented_cli():
    exe, profile, raw, out = r"C:\rt\rawtherapee-cli.exe", r"C:\rt\profiles\x.pp3", r"C:\in\鸟.CR2", r"C:\out\x.jpg"
    cmd = RD.build_command(exe, profile, raw, out, "jpeg", quality=95)
    assert cmd[:5] == [exe, "-O", out, "-p", profile]
    assert "-j95" in cmd and "-js3" in cmd and "-Y" not in cmd
    assert cmd[-2:] == ["-c", raw]
    tiff = RD.build_command(exe, profile, raw, out[:-4] + ".tif", "tiff16", overwrite=True)
    assert "-tz" in tiff and "-b16" in tiff and "-Y" in tiff
    assert not any(x.startswith("-j") for x in tiff)
    assert tiff[-2:] == ["-c", raw]
    with pytest.raises(ValueError):
        RD.build_command(exe, profile, raw, out, "jpeg", quality=0)
    with pytest.raises(ValueError):
        RD.build_command(exe, profile, raw, out, "bmp")


def test_dependency_errors_are_actionable(tmp_path):
    with pytest.raises(RD.UsageError) as ei:
        RD.resolve_exe(str(tmp_path / "absent.exe"))
    msg = str(ei.value)
    assert "rawtherapee-cli.exe" in msg and "releases" in msg and "_external" in msg


def test_profiles_resolve_from_portable_tree(tmp_path):
    exe, profile, _ = _fake_rt(tmp_path)
    assert RD.resolve_profile(exe) == profile.resolve()
    assert RD.resolve_profile(exe, str(profile)) == profile.resolve()
    with pytest.raises(RD.UsageError, match="找不到 RawTherapee 处理 profile"):
        RD.resolve_profile(exe, str(tmp_path / "missing.pp3"))


def test_dry_run_plans_without_launch_or_writes(tmp_path, capsys):
    exe, profile, marker = _fake_rt(tmp_path)
    raw = tmp_path / "dry bird.CR2"
    raw.write_bytes(b"placeholder")
    out = tmp_path / "never_created"
    rc = RD.main(["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out), "--dry-run", "--json"])
    assert rc == 0
    man = json.loads(capsys.readouterr().out)
    assert man["dry_run"] and man["planned"] == 1 and man["ok"] == 0
    assert man["jobs"][0]["status"] == "planned"
    assert man["jobs"][0]["command"][-2:] == ["-c", str(raw.resolve())]
    assert not marker.exists()  # 连 -v 也不探测
    assert not out.exists() and not (out / RD.MANIFEST_NAME).exists()


def test_real_mock_run_manifest_skip_overwrite_and_failure(tmp_path, capsys):
    exe, profile, marker = _fake_rt(tmp_path)
    raw = tmp_path / "bird photo.CR2"
    raw.write_bytes(b"original RAW bytes must stay")
    before = _sha(raw)
    out = tmp_path / "out"
    args = ["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out)]
    assert RD.main(args) == 0
    texts = capsys.readouterr()
    assert marker.exists()
    mp = out / RD.MANIFEST_NAME
    man = json.loads(mp.read_text(encoding="utf-8"))
    assert man["engine"] == "rawtherapee-cli" and man["total"] == 1
    assert man["ok"] == 1 and man["skipped"] == 0 and man["failed"] == 0
    assert man["tool_version"] == "RawTherapee 5.13-fake"
    assert man["profile"] == str(profile.resolve())
    job = man["jobs"][0]
    assert job["status"] == "ok" and job["returncode"] == 0
    assert job["elapsed_seconds"] >= 0 and job["bytes"] > 0 and len(job["output_sha256"]) == 64
    assert Path(job["output"]).is_file()
    assert Path(str(job["output"]) + ".pp3").is_file()
    assert _sha(raw) == before  # 原片绝不动
    out_sha = _sha(job["output"])

    # 已存在默认跳过，不调用 CLI、不改输出
    marker.unlink()
    assert RD.main(args) == 0
    capsys.readouterr()
    man2 = json.loads(mp.read_text(encoding="utf-8"))
    assert man2["skipped"] == 1 and man2["ok"] == 0
    assert man2["jobs"][0]["status"] == "skipped" and man2["jobs"][0]["reason"] == "output_exists"
    assert _sha(job["output"]) == out_sha
    # 注意：main() 会做一次 -v 版本探测，所以不在此断言 marker 不存在；
    # 是否重新写输出由 mtime/内容与 manifest 的 skipped 共同证明。

    # --overwrite 才带 -Y 并重新写
    assert RD.main(args + ["--overwrite"]) == 0
    capsys.readouterr()
    man3 = json.loads(mp.read_text(encoding="utf-8"))
    assert man3["ok"] == 1 and "-Y" in man3["jobs"][0]["command"]
    assert _sha(raw) == before

    # 假 CLI 返回 3：单张失败不会被伪装成成功，manifest 保留诊断
    bad = tmp_path / "fail bird.CR2"
    bad.write_bytes(b"placeholder")
    rc = RD.main(["--raw", str(bad), "--exe", str(exe), "--out-dir", str(tmp_path / "out_fail")])
    capsys.readouterr()
    assert rc == 1
    m4 = json.loads((tmp_path / "out_fail" / RD.MANIFEST_NAME).read_text(encoding="utf-8"))
    assert m4["failed"] == 1 and m4["jobs"][0]["returncode"] == 3
    assert "fake failure" in m4["jobs"][0]["stderr_tail"]


def test_explicit_ids_csv_form_and_db_in_cli(tmp_path, capsys):
    db, raw1, raw2, jpg = _make_db(tmp_path)
    exe, profile, _ = _fake_rt(tmp_path)
    out = tmp_path / "out ids"
    rc = RD.main(["--ids", "1, 2", "--db", str(db), "--exe", str(exe), "--out-dir", str(out), "--json"])
    assert rc == 0
    man = json.loads(capsys.readouterr().out)
    assert [j["photo_id"] for j in man["jobs"]] == [1, 2]
    assert all(j["status"] == "ok" for j in man["jobs"])
    assert all(Path(j["output"]).parent == out.resolve() for j in man["jobs"])


def _read_manifest(out):
    return json.loads((Path(out) / RD.MANIFEST_NAME).read_text(encoding="utf-8"))


def _fake_rt_partial(tmp_path):
    """假 CLI：先往 -O 目标写一半再 exit 3（模拟崩溃/超时留下残缺文件）。"""
    script = tmp_path / "fake_rt_partial.py"
    script.write_text(
        "import sys, pathlib\n"
        "a=sys.argv[1:]\n"
        "if '-v' in a:\n    print('RawTherapee 5.13-fake'); sys.exit(0)\n"
        "out=pathlib.Path(a[a.index('-O')+1])\n"
        "out.parent.mkdir(parents=True, exist_ok=True)\n"
        "out.write_bytes(b'PARTIAL-ONLY')\n"
        "print('crash after partial write', file=sys.stderr)\n"
        "sys.exit(3)\n", encoding="utf-8")
    exe = tmp_path / "rawtherapee-cli-partial.cmd"
    exe.write_text('@echo off\r\n"%s" "%s" %%*\r\n' % (sys.executable, str(script)), encoding="ascii")
    profile = tmp_path / "profiles2" / RD.DEFAULT_PROFILE_NAME
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("[Exposure]\n", encoding="utf-8")
    return exe, profile


def test_existing_garbage_output_without_manifest_is_regenerated(tmp_path, capsys):
    """上次没有成功记录（崩溃残留/手放文件）不能被 skip；要重新生成并原子替换。"""
    exe, profile, _ = _fake_rt(tmp_path)
    raw = tmp_path / "bird.CR2"
    raw.write_bytes(b"raw")
    out = tmp_path / "out"
    out.mkdir()
    jobs = RD.resolve_jobs(raws=[str(raw)], out_dir=out, quality=95,
                           profile_sha256=RD._sha256(profile))
    target = Path(jobs[0]["output"])
    target.write_bytes(b"PARTIAL-ONLY")        # 没有 manifest 的垃圾输出
    rc = RD.main(["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out)])
    capsys.readouterr()
    assert rc == 0
    man = _read_manifest(out)
    assert man["ok"] == 1 and man["skipped"] == 0
    assert b"FAKE-RT-OUTPUT" in target.read_bytes()
    assert list(out.glob("*.part*")) == []


def test_skip_requires_matching_manifest_size(tmp_path, capsys):
    exe, profile, _ = _fake_rt(tmp_path)
    raw = tmp_path / "bird.CR2"
    raw.write_bytes(b"raw")
    out = tmp_path / "out"
    args = ["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out)]
    assert RD.main(args) == 0
    capsys.readouterr()
    man = _read_manifest(out)
    target = Path(man["jobs"][0]["output"])
    # 第二次：manifest ok + 大小/哈希一致 → skipped
    assert RD.main(args) == 0
    capsys.readouterr()
    assert _read_manifest(out)["skipped"] == 1
    # 把输出截断（模拟被别的进程改坏）→ 不能 skip，应重新生成
    target.write_bytes(target.read_bytes()[:5])
    assert RD.main(args) == 0
    capsys.readouterr()
    man3 = _read_manifest(out)
    assert man3["ok"] == 1 and man3["skipped"] == 0
    assert target.stat().st_size == man3["jobs"][0]["bytes"] > 5


def test_failed_run_cleans_part_tmp_and_never_replaces_final(tmp_path, capsys):
    exe, profile = _fake_rt_partial(tmp_path)
    raw = tmp_path / "bird.CR2"
    raw.write_bytes(b"raw")
    out = tmp_path / "out"
    rc = RD.main(["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out)])
    capsys.readouterr()
    assert rc == 1
    man = _read_manifest(out)
    assert man["failed"] == 1 and man["ok"] == 0
    assert list(out.glob("*.part*")) == []          # tmp 与 tmp.pp3 都清掉
    assert list(out.glob("*_rt_*.jpg")) == []       # 残缺内容没有变成正式输出
    # 重跑仍会尝试，不会因为 manifest 里有 failed / 有残缺 tmp 就 skipped
    rc2 = RD.main(["--raw", str(raw), "--exe", str(exe), "--out-dir", str(out)])
    capsys.readouterr()
    assert rc2 == 1
    man2 = _read_manifest(out)
    assert man2["failed"] == 1 and man2["skipped"] == 0

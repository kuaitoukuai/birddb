# -*- coding: utf-8 -*-
"""P4 超分设备选择 / 重点片 showcase 的单元测试。

本机 torch 为 CPU 版：验证 auto==cpu、cuda 明确报错、旧 CPU 缓存键不变、
OOM 提示可操作；showcase 用 x4v3（更快）走通成片+拼图+报告。
GPU 实机路径（model.to('cuda')、tensor.to('cuda')、CUDA OOM）在无 CUDA 环境无法执行，
只用静态/单测覆盖契约；实测见 ops_p1234_1227/p4_superres_report.md。
"""
import hashlib
import os
import sqlite3
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import photo_enhance as PE


def _torch():
    import torch
    return torch


def _has_weight(kind="x4v3"):
    return os.path.isfile(PE._model_file(kind))


def test_resolve_device_choices():
    torch = _torch()
    assert PE.resolve_device("cpu") == "cpu"
    assert PE.resolve_device(None) == ("cuda" if torch.cuda.is_available() else "cpu")
    assert PE.resolve_device("auto") == ("cuda" if torch.cuda.is_available() else "cpu")
    with pytest.raises(ValueError):
        PE.resolve_device("tpu")
    if torch.cuda.is_available():
        assert PE.resolve_device("cuda") == "cuda"
    else:
        with pytest.raises(RuntimeError) as ei:
            PE.resolve_device("cuda")
        assert "--device cpu" in str(ei.value)


def test_cache_key_cpu_is_legacy_and_cuda_is_distinct():
    photo = {"id": 21276, "sha256": "abc", "mtime": 1.0}
    kw = ("crop", 0.15, "natural", "auto", 108.0, 0.0, "x4v3", 768)
    legacy = PE._cache_key(photo, *kw)               # v3.7.0 的调用方式（无 sr_device）
    assert PE._cache_key(photo, *kw, None) == legacy
    assert PE._cache_key(photo, *kw, "cpu") == legacy  # 本机旧 CPU 缓存仍能命中
    assert PE._cache_key(photo, *kw, "cuda") != legacy  # GPU 成片单独成键
    # sr=none 时设备无关
    assert PE._cache_key(photo, "crop", 0.15, "natural", "auto", 108.0, 0.0, "none", 768, None) == \
        PE._cache_key(photo, "crop", 0.15, "natural", "auto", 108.0, 0.0, "none", 768, "cuda")


def test_oom_error_classification_and_actionable_message():
    import torch
    assert PE._is_cuda_oom(RuntimeError("CUDA out of memory. Tried to allocate 1 GiB"))
    assert not PE._is_cuda_oom(RuntimeError("shape mismatch"))
    oom_cls = getattr(torch.cuda, "OutOfMemoryError", None) or getattr(torch, "OutOfMemoryError", None)
    if oom_cls is not None:
        assert PE._is_cuda_oom(oom_cls("CUDA out of memory"))
    msg = PE.oom_message(RuntimeError("CUDA out of memory. Tried to allocate 8 GiB"),
                         tile=256, tile_pad=16, shape=(606, 820, 3))
    assert "显存不足" in msg and "--sr-max-input" in msg and "--tile" in msg and "--device cpu" in msg
    assert "820x606" in msg and "tile=256" in msg


@pytest.mark.skipif(not _has_weight("x4v3"), reason="x4v3 权重未下载（可选）")
def test_load_sr_model_cpu_and_cuda_without_gpu():
    torch = _torch()
    model, dev = PE.load_sr_model("x4v3", threads=1, device="cpu")
    assert dev == "cpu"
    assert all(p.device.type == "cpu" for p in model.parameters())
    if not torch.cuda.is_available():
        with pytest.raises(RuntimeError):
            PE.load_sr_model("x4v3", threads=1, device="cuda")


@pytest.mark.skipif(not _has_weight("x4v3"), reason="x4v3 权重未下载（可选）")
def test_super_resolve_auto_matches_cpu_on_this_host():
    torch = _torch()
    rng = np.random.default_rng(3)
    img = rng.integers(0, 256, (40, 48, 3), dtype=np.uint8)
    out_cpu = PE.super_resolve(img, kind="x4v3", threads=2, tile=64, tile_pad=8, device="cpu")
    assert out_cpu.shape == (160, 192, 3) and out_cpu.dtype == np.uint8
    if torch.cuda.is_available():
        pytest.skip("GPU 机器：auto 会走 GPU，不与 CPU 逐像素比较（CPU 路径见 device=cpu 断言）")
    out_auto = PE.super_resolve(img, kind="x4v3", threads=2, tile=64, tile_pad=8, device="auto")
    assert np.array_equal(out_cpu, out_auto)
    # 传入已加载模型时沿用模型设备，并允许显式 device 覆盖
    model, _ = PE.load_sr_model("x4v3", threads=2, device="cpu")
    out_model = PE.super_resolve(img, threads=2, tile=64, tile_pad=8, model=model)
    assert np.array_equal(out_cpu, out_model)


def _make_toy_db(tmp_path):
    import cv2
    path = tmp_path / "toy_bird_p4.jpg"
    h, w = 96, 128
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.dstack([40 + xx / w * 60, 45 + yy / h * 60, 55 + (xx + yy) / (w + h) * 50]).clip(0, 255).astype(np.uint8)
    img[25:70, 35:95] = np.clip(img[25:70, 35:95].astype(np.int16) + 40, 0, 255)
    cv2.imwrite(str(path), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
    db = tmp_path / "toy_p4.db"
    con = sqlite3.connect(str(db))
    con.executescript("""
        CREATE TABLE photos (
            id INTEGER PRIMARY KEY, path TEXT, name TEXT, ext TEXT, mtime REAL,
            iso REAL, box TEXT, W INTEGER, H INTEGER, online INTEGER DEFAULT 1,
            sha256 TEXT, score REAL, species_ai2 TEXT, q_bright REAL
        );
    """)
    con.execute("INSERT INTO photos VALUES(1,?,?,?,?,?,?,?,?,1,?,?,?,?)", (
        str(path), path.name, ".jpg", path.stat().st_mtime, 800.0,
        f"[{w*0.2},{h*0.2},{w*0.8},{h*0.8}]", w, h,
        hashlib.sha256(path.read_bytes()).hexdigest(), 82.0, "玩具池鹭", 60.0))
    con.commit()
    con.close()
    return db, path


@pytest.mark.skipif(not _has_weight("x4v3"), reason="x4v3 权重未下载（可选）")
def test_showcase_writes_image_report_and_json(tmp_path, monkeypatch):
    import cv2
    from PIL import Image
    monkeypatch.setattr(PE, "ENH_DIR", str(tmp_path / "enhanced"))
    db, src = _make_toy_db(tmp_path)
    src_bytes = src.read_bytes()
    out = PE.showcase_photos(str(db), [1], out_dir=str(tmp_path / "p4_out"), sr="x4v3",
                              device="auto", kind="full", profile="none", denoise="off",
                              sr_max_input=0, tile=64, tile_pad=8, threads=2,
                              compare=False, prefix="../p4_test", verbose=False)
    assert len(out["items"]) == 1
    it = out["items"][0]
    assert it["sr_device"] == "cpu" and it["sr_ms"] is not None
    assert it["width"] == 128 * 4 and it["height"] == 96 * 4
    assert os.path.isfile(it["out_path"]) and os.path.isfile(it["sheet"])
    assert os.path.isfile(out["report"]) and os.path.isfile(out["json"])
    # prefix 里的 ../ 被清洗：所有新产物仍在 out_dir 内
    from pathlib import Path
    p4out = (tmp_path / "p4_out").resolve()
    assert Path(out["report"]).parent == p4out
    assert Path(out["json"]).parent == p4out
    assert Path(it["sheet"]).parent == p4out
    report = open(out["report"], encoding="utf-8").read()
    assert "重点片" in report and os.path.basename(it["sheet"]) in report and "幻觉" in report
    # 表格里的成片链接必须是有效文件（旧版只写 basename，链接是断的）
    import re as _re
    links = _re.findall(r"\[JPG\]\(<([^>]+)>\)", report)
    assert links and os.path.isfile(links[0]) and links[0].lower().endswith(".jpg")
    im = Image.open(it["sheet"])
    assert im.width > 1200 and im.height > 500  # 上排整图 + 下排 1:1 细节
    # 非破坏：原文件字节不变；enhancements 有 x4v3 与 none 两条，photos 未动
    assert src.read_bytes() == src_bytes
    con = sqlite3.connect(str(db))
    assert con.execute("SELECT COUNT(*) FROM enhancements").fetchone()[0] == 2
    assert con.execute("SELECT score,species_ai2 FROM photos WHERE id=1").fetchone() == (82.0, "玩具池鹭")
    con.close()


def test_safe_prefix_strips_separators_and_traversal():
    for bad in ("../x", "..\\x", "a/b", "a:b", "  ..  "):
        s = PE._safe_prefix(bad, default="d")
        assert s and "/" not in s and "\\" not in s and not s.startswith(".")
    assert PE._safe_prefix("", default="d") == "d"
    assert PE._safe_prefix("ok_name-1", default="d") == "ok_name-1"


def test_superres_bench_rejects_foreign_photo_without_patches(tmp_path, monkeypatch):
    """默认 patches 只适用于 21276；换 photo-id 没给 patches-json 必须报错（防静默错 ROI）。"""
    import superres_bench as SB
    monkeypatch.setattr(sys, "argv", ["superres_bench.py", "--photo-id", "123",
                                      "--out-dir", str(tmp_path / "bench")])
    with pytest.raises(SystemExit) as ei:
        SB.main()
    assert ei.value.code == 2
    assert SB.DEFAULT_PHOTO_ID == 21276


def test_pick_detail_xy_selects_textured_window():
    # 覆盖 showcase 自动挑细节窗口（dim 足够大时才会走积分图分支）
    rng = np.random.default_rng(1)
    img = np.full((180, 240, 3), 90, dtype=np.uint8)
    img[90:140, 140:190] = rng.integers(0, 256, (50, 50, 3), dtype=np.uint8)
    x, y = PE._pick_detail_xy(img, 50, stride=5)
    assert 0 <= x <= 240 - 50 and 0 <= y <= 180 - 50
    assert x < 190 and x + 50 > 140 and y < 140 and y + 50 > 90  # 窗口与高纹理区域重叠


def test_cli_help_mentions_device_and_showcase():
    import subprocess
    py = sys.executable
    root = os.path.dirname(os.path.abspath(PE.__file__))
    r = subprocess.run([py, os.path.join(root, "photo_enhance.py"), "run", "--help"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "--device" in r.stdout and "x4plus" in r.stdout
    r = subprocess.run([py, os.path.join(root, "photo_enhance.py"), "showcase", "--help"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0 and "--sr-max-input" in r.stdout and "--detail-xy" in r.stdout

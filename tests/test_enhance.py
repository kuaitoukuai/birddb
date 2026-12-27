# -*- coding: utf-8 -*-
"""v3.7.0 后期增强单元测试：保真后期、非破坏性登记、同参数缓存、可选超分。"""
import hashlib
import os
import sqlite3
import sys

import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import photo_enhance as PE


def _dark_bird_image():
    """160x120 暗底，中间一块较亮的羽色渐变（模拟欠曝鸟片）。"""
    h, w = 120, 160
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.dstack([
        35 + xx / w * 25,          # B
        32 + yy / h * 30,          # G
        38 + (xx + yy) / (w + h) * 40,  # R
    ]).clip(0, 255).astype(np.uint8)
    img[35:85, 50:115] = np.clip(img[35:85, 50:115].astype(np.int16) + 35, 0, 255)
    return img


def _make_db(tmp_path):
    import cv2
    # OpenCV 在 Windows 上的 imwrite 对中文临时路径不一定可靠，这里用 ASCII 文件名
    p = tmp_path / "toy_bird.jpg"
    cv2.imwrite(str(p), _dark_bird_image(), [cv2.IMWRITE_JPEG_QUALITY, 95])
    db = tmp_path / "toy.db"
    c = sqlite3.connect(str(db))
    c.executescript("""
        CREATE TABLE photos (
            id INTEGER PRIMARY KEY, path TEXT, name TEXT, ext TEXT, mtime REAL,
            iso REAL, box TEXT, W INTEGER, H INTEGER, online INTEGER DEFAULT 1,
            sha256 TEXT, score REAL, species_ai2 TEXT, q_bright REAL
        );
    """)
    data = cv2.imread(str(p))
    h, w = data.shape[:2]
    c.execute("INSERT INTO photos VALUES(1,?,?,?,?,?,?,?,?,1,?,?,?,?)", (
        str(p), p.name, ".jpg", p.stat().st_mtime, 6400.0,
        f"[{w*0.25},{h*0.2},{w*0.75},{h*0.8}]", w, h,
        hashlib.sha256(p.read_bytes()).hexdigest(), 88.8, "玩具鸟", 55.0))
    c.commit()
    c.close()
    return db, p


def test_finish_image_lifts_dark_and_keeps_shape():
    img = _dark_bird_image()
    before = PE.image_metrics(img)
    out, info = PE.finish_image(img, iso=6400, profile="natural", denoise="off", target=108)
    after = PE.image_metrics(out)
    assert out.shape == img.shape
    assert info["gamma"] < 1.0
    assert after["median"] > before["median"] + 20
    assert after["clip_hi"] <= before["clip_hi"] + 0.01
    assert after["sharpness"] > before["sharpness"] * 1.2


def test_finish_image_protects_highlights():
    # 背景已经偏亮：自动曝光不应继续猛提亮造成大面积新增高光溢出
    h, w = 100, 140
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    img = np.dstack([165 + xx / w * 55, 165 + yy / h * 55, 168 + xx / w * 50]).clip(0, 255).astype(np.uint8)
    before = PE.image_metrics(img)
    out, info = PE.finish_image(img, iso=800, profile="natural", denoise="off")
    after = PE.image_metrics(out)
    assert info["gamma"] >= 0.97
    assert after["median"] <= before["median"] + 8
    assert after["clip_hi"] <= before["clip_hi"] + 0.015


def test_finish_image_detail_profile_is_stronger():
    img = _dark_bird_image()
    nat, ni = PE.finish_image(img, iso=0, profile="natural", denoise="off")
    det, di = PE.finish_image(img, iso=0, profile="detail", denoise="off")
    assert det.shape == img.shape
    assert di["local_contrast_alpha"] > ni["local_contrast_alpha"]
    assert di["usm_amount"] > ni["usm_amount"]


def test_enhance_photo_is_nondestructive_registers_and_caches(tmp_path, monkeypatch):
    import cv2
    monkeypatch.setattr(PE, "ENH_DIR", str(tmp_path / "enhanced"))
    db, src = _make_db(tmp_path)
    raw_before = src.read_bytes()
    c = sqlite3.connect(str(db))
    orig_fields = c.execute("SELECT score,species_ai2,q_bright FROM photos WHERE id=1").fetchone()
    c.close()

    r1 = PE.enhance_photo(str(db), 1, kind="crop", profile="natural", pad=0.0,
                          denoise="off", sr="none")
    assert r1["cached"] is False
    assert r1["photo_id"] == 1 and r1["mode"] == "finish"
    assert os.path.isfile(r1["out_path"]) and r1["out_path"] != str(src)
    out_img = cv2.imdecode(np.fromfile(r1["out_path"], dtype=np.uint8), cv2.IMREAD_COLOR)
    m = PE.image_metrics(out_img)
    assert m["median"] > 70  # 原图欠曝，成片中位亮度明显提高
    assert src.read_bytes() == raw_before, "原件绝不能被子进程/库改写"

    c = sqlite3.connect(str(db))
    assert c.execute("SELECT COUNT(*) FROM enhancements").fetchone()[0] == 1
    assert c.execute("SELECT score,species_ai2,q_bright FROM photos WHERE id=1").fetchone() == orig_fields
    c.close()

    r2 = PE.enhance_photo(str(db), 1, kind="crop", profile="natural", pad=0.0,
                          denoise="off", sr="none")
    assert r2["id"] == r1["id"] and r2["cached"] is True
    c = sqlite3.connect(str(db))
    assert c.execute("SELECT COUNT(*) FROM enhancements").fetchone()[0] == 1
    c.close()


def test_prepared_crop_maps_box_with_padding():
    import cv2
    img = np.zeros((100, 200, 3), dtype=np.uint8)
    row = {"box": "[50,25,150,75]", "W": 400, "H": 200}
    crop, roi = PE.prepared_crop(img, row, kind="crop", pad=0.1)
    # 预览是原图一半：框 -> [25,12.5,75,37.5]，各边外扩 5 / 2.5 像素
    assert roi == {"x": 20, "y": 10, "w": 60, "h": 30}
    assert crop.shape == (30, 60, 3)
    full, froi = PE.prepared_crop(img, row, kind="full")
    assert froi == {"x": 0, "y": 0, "w": 200, "h": 100} and full.shape == img.shape


def test_list_enhancements_is_readonly_and_missing_table_is_empty(tmp_path):
    """list_enhancements 不再 ensure_schema/写库；老库无表返回 []（/api/detail 热路径）。"""
    db = tmp_path / "noenh.db"
    c = sqlite3.connect(str(db))
    c.execute("CREATE TABLE photos (id INTEGER PRIMARY KEY)")
    c.commit()
    c.close()
    before = db.read_bytes()
    assert PE.list_enhancements(str(db)) == []
    assert db.read_bytes() == before          # 没写库/没建表
    c = sqlite3.connect(str(db))
    tabs = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    c.close()
    assert "enhancements" not in tabs          # 旧实现会在这里 executeScript 建表

    # 表存在 + 一行数据：只读查询能读出来
    c = sqlite3.connect(str(db))
    PE.ensure_schema(c)
    c.execute("""INSERT INTO enhancements(photo_id,engine_version,mode,kind,out_path,
                width,height,bytes,cache_key,created_at)
                VALUES(1,'test','finish','crop','out.jpg',10,10,1,'k1','now')""")
    c.commit()
    c.close()
    rows = PE.list_enhancements(str(db))
    assert len(rows) == 1 and rows[0]["cache_key"] == "k1"
    rows = PE.list_enhancements(str(db), photo_id=1, limit=5)
    assert len(rows) == 1

    # 只读文件也能查（只读连接不开写事务）
    os.chmod(db, 0o444)
    try:
        assert len(PE.list_enhancements(str(db))) == 1
    finally:
        os.chmod(db, 0o666)
    # 库文件不存在也不崩（OperationalError → []）
    assert PE.list_enhancements(str(tmp_path / "absent.db")) == []


@pytest.mark.skipif(not os.path.isfile(PE._model_file("x4v3")),
                    reason="Real-ESRGAN compact 权重未下载（可选模型，不随仓库分发）")
def test_superres_x4v3_small_patch_shape_and_range():
    rng = np.random.default_rng(0)
    img = rng.integers(0, 256, (32, 40, 3), dtype=np.uint8)
    out = PE.super_resolve(img, kind="x4v3", threads=2, tile=64, tile_pad=8)
    assert out.shape == (128, 160, 3) and out.dtype == np.uint8
    assert int(out.min()) >= 0 and int(out.max()) <= 255

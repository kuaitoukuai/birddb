# -*- coding: utf-8 -*-
"""v3.11.1 审计 Bug 修复与性能改造回归测试。

Bug 覆盖：
- /api/star 超大/非法 id 不得抛 OverflowError 泄漏写事务锁死数据库（实测曾锁库 32s）；
- 不存在的 id 不得返回假成功 ok=True；
- 老库无 stars 列时 order=stars / 导出 / PDF / HTML 不得 500，星级筛选给明确 400 而非静默忽略；
- 非法星级筛选参数返回 400；ids 先截断再校验；
- thumb_of 原子写 + /api/thumbs_batch 二进制包完整可解码；
- 星级写入不清空重模型缓存（meta 不重算）。
"""
import argparse
import json
import os
import sqlite3
import struct
import sys

import cv2
import numpy as np
import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
PROD_DB = os.path.join(HERE, "鸟片库.db")


def _make_jpg(path):
    img = np.full((480, 640, 3), 128, dtype=np.uint8)
    cv2.rectangle(img, (200, 150, 360, 300), (40, 180, 230), -1)
    cv2.imencode(".jpg", img)[1].tofile(str(path))


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = str(tmp_path / "test.db")
    import birddb
    birddb.cmd_init(argparse.Namespace(db=db))
    con = birddb.connect(db)
    ids = []
    for i in range(6):
        fp = tmp_path / ("p%d.jpg" % i)
        _make_jpg(fp)
        con.execute("""INSERT INTO photos(path,dir,name,ext,size,status,online,score_final,W,H,box,shot_at)
                       VALUES(?,?,?,'.jpg',50000,'bird',1,?,?,?,?,?)""",
                    (str(fp), str(tmp_path), "p%d.jpg" % i, 90.0 - i, 640, 480,
                     json.dumps([200, 150, 360, 300]), "2026:12:2%d 10:00:00" % i))
    con.commit()
    ids = [r[0] for r in con.execute("SELECT id FROM photos ORDER BY id")]
    con.close()

    import viewer
    monkeypatch.setattr(viewer, "DB", db)
    monkeypatch.setattr(viewer, "THUMB_DIR", str(tmp_path / "thumbs"))
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    os.makedirs(viewer.THUMB_DIR, exist_ok=True)
    viewer._LIST_CACHE.clear()
    viewer._DETAIL_CACHE.clear()
    viewer._stars_col_ok.clear()
    viewer._READ_CACHE.clear()
    c = viewer.app.test_client()
    return c, db, ids, viewer


def test_huge_or_invalid_id_never_leaks_db_lock(env, tmp_path):
    c, db, ids, viewer = env
    bad_payloads = [
        {"ids": [ids[0], 9223372036854775808], "stars": 5},   # 超 int64 上限（原 OverflowError 泄漏写锁）
        {"id": -1, "stars": 3},
        {"id": 0, "stars": 3},
        {"id": True, "stars": 3},
        {"id": 1.5, "stars": 3},
        {"id": "abc", "stars": 3},
        {"ids": [], "stars": 3},
        {"id": ids[0], "stars": 6},
        {"id": ids[0], "stars": True},
    ]
    for payload in bad_payloads:
        r = c.post("/api/star", json=payload)
        assert r.status_code == 400, (payload, r.status_code, r.get_json())
        assert r.get_json()["ok"] is False

    # 每一次异常响应后数据库都必须立即可写（没有遗留未提交事务持锁）
    raw = sqlite3.connect(db, timeout=1.0)
    raw.execute("UPDATE photos SET stars=0 WHERE id=?", (ids[0],))
    raw.commit()
    raw.close()

    # 不存在的合法 id 返回 404 而非假成功 ok=True
    r = c.post("/api/star", json={"id": 999999999, "stars": 5})
    assert r.status_code == 404 and r.get_json()["ok"] is False
    # 先截断再校验：501 个 id 中最后一个是非法超大值，被截断后前 500 个照常执行
    r = c.post("/api/star", json={"ids": [ids[0]] + [ids[1]] * 499 + [9223372036854775808], "stars": 2})
    assert r.status_code == 200 and r.get_json()["ok"] is True and r.get_json()["updated"] == 2


def test_invalid_star_filters_rejected_not_silently_ignored(env):
    c, db, ids, viewer = env
    c.post("/api/star", json={"id": ids[0], "stars": 5})
    for qs in ("stars=abc", "stars=-1", "stars=6", "star_min=99", "star_max=x"):
        r = c.get("/api/list?" + qs)
        assert r.status_code == 400, (qs, r.status_code)
        assert r.get_json()["ok"] is False
        r2 = c.get("/api/export?" + qs)
        assert r2.status_code == 400


def test_heavy_cache_not_invalidated_by_star_only_writes(env, monkeypatch):
    c, db, ids, viewer = env
    called = []
    viewer._READ_CACHE.clear()
    viewer._heavy_sig()   # 初始化基准签名
    sig_before = viewer._heavy_sig()
    # 打星只应使列表缓存失效，不应改变重读模型（meta/report/...）的签名
    assert c.post("/api/star", json={"id": ids[0], "stars": 4}).status_code == 200
    assert viewer._heavy_sig() == sig_before
    # 写标注会影响 labels 统计 → 重模型签名允许更新
    assert c.post("/api/label", json={"id": ids[0], "verdict": "pick"}).status_code == 200
    assert viewer._heavy_sig() != sig_before


def test_old_db_without_stars_column_never_500(tmp_path, monkeypatch):
    import birddb, viewer
    db = str(tmp_path / "old.db")
    # 先建完整新 schema，再移除星级相关列/索引，模拟 v3.10.0（有 species_ai2 但无 stars）的老库
    birddb.cmd_init(argparse.Namespace(db=db))
    con = sqlite3.connect(db)
    con.execute("DROP INDEX IF EXISTS ix_photos_stars_pos")
    con.execute("DROP INDEX IF EXISTS idx_photos_stars_order")
    con.execute("ALTER TABLE photos DROP COLUMN star_at")
    con.execute("ALTER TABLE photos DROP COLUMN stars")
    con.execute("INSERT INTO photos(path,dir,name,ext,status,online) VALUES('/tmp/a.jpg','/tmp','a.jpg','.jpg','bird',1)")
    con.commit(); con.close()
    chk = sqlite3.connect(db)
    assert "stars" not in {r[1] for r in chk.execute("PRAGMA table_info(photos)")}
    chk.close()

    monkeypatch.setattr(viewer, "DB", db)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache_old"))
    viewer._LIST_CACHE.clear(); viewer._DETAIL_CACHE.clear(); viewer._stars_col_ok.clear()

    with viewer.app.test_client() as c:
        assert c.get("/api/list?order=stars&size=5").status_code == 200
        assert c.get("/api/list?size=5").status_code == 200
        assert c.get("/api/export?order=stars").status_code == 200
        assert c.get("/starred_album.html").status_code == 200
        rp = c.get("/api/starred.pdf")
        assert rp.status_code == 400 and rp.get_json()["ok"] is False   # 无星标提示，不是 500
        rf = c.get("/api/list?stars=5")
        assert rf.status_code == 400 and "stars" in rf.get_json()["msg"]  # 明确提示未迁移，不静默忽略


def test_thumb_batch_binary_bundle_and_atomic_thumb(env):
    c, db, ids, viewer = env
    r = c.post("/api/thumbs_batch", json={"ids": ids})
    assert r.status_code == 200
    buf = r.data
    n = struct.unpack_from("<I", buf, 0)[0]
    assert n == len(ids)
    off = 4
    got = []
    for _ in range(n):
        pid, ln = struct.unpack_from("<II", buf, off)
        off += 8
        jpg = buf[off:off + ln]
        off += ln
        img = cv2.imdecode(np.frombuffer(jpg, np.uint8), cv2.IMREAD_COLOR)
        assert img is not None and img.size > 0, "缩略图必须是完整可解码的 JPEG（原子写保证无半截文件）"
        got.append(pid)
    assert got == ids and off == len(buf)
    assert not list(filter(lambda p: p.endswith(".tmp"), os.listdir(viewer.THUMB_DIR)))

    # 内存字节缓存第二次调用直接命中内存（结果字节完全一致）
    r2 = c.post("/api/thumbs_batch", json={"ids": ids})
    assert r2.data == buf

    assert c.post("/api/thumbs_batch", json={"ids": [9223372036854775808]}).status_code == 400


def test_covering_indexes_eliminate_temp_btree(env):
    c, db, ids, viewer = env
    con = sqlite3.connect(db)
    base = "SELECT p.id FROM photos p LEFT JOIN labels l ON l.photo_id=p.id WHERE p.status='bird' AND p.online=1 ORDER BY %s LIMIT 60"
    for key in ("time", "box", "group", "score", "stars"):
        q = base % viewer.ORDER_MAP[key]
        plan = " | ".join(r[3] for r in con.execute("EXPLAIN QUERY PLAN " + q))
        assert "idx_photos_" in plan, (key, plan)
        assert "USE TEMP B-TREE FOR ORDER BY" not in plan, (key, plan)
    con.close()

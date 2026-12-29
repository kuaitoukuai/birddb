# -*- coding: utf-8 -*-
"""人工星级 1-5（photos.stars）功能测试：API 写入/清除/校验/筛选/排序/CSV/星标精选 HTML。"""
import csv
import io
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
PROD_DB = os.path.join(HERE, "鸟片库.db")


@pytest.fixture
def star_client(tmp_path, monkeypatch):
    # 用全新临时库避免复制 80MB 生产库，直接建几个鸟记录测试
    db = str(tmp_path / "star.db")
    import birddb
    import argparse
    birddb.cmd_init(argparse.Namespace(db=db))
    con = birddb.connect(db)
    for i in range(5):
        p = str(tmp_path / ("img_%d.CR2" % i))
        with open(p, "wb") as f:
            f.write(b"dummy")
        con.execute("""INSERT INTO photos(path,dir,name,ext,size,status,online,score_final,species_ai2)
                       VALUES(?,?,?,'.cr2',100,'bird',1,?,?)""",
                    (p, str(tmp_path), "img_%d.CR2" % i, 80.0 - i, "池鹭" if i % 2 == 0 else "红耳鹎"))
    con.commit()
    ids = [r[0] for r in con.execute("SELECT id FROM photos ORDER BY id").fetchall()]
    con.close()

    import viewer
    monkeypatch.setattr(viewer, "DB", db)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    viewer._READ_CACHE.clear()
    viewer._LIST_CACHE.clear()
    viewer._stars_col_ok.clear()
    c = viewer.app.test_client()
    return c, db, ids, viewer


def test_star_set_clear_persist_and_filter(star_client, tmp_path):
    c, db, ids, viewer = star_client
    # 初始全部 0 星
    j = c.get("/api/list?size=50").get_json()
    assert all(x["stars"] == 0 for x in j["items"])

    # 标 5 星给 ids[0]、3 星给 ids[1]
    r = c.post("/api/star", json={"id": ids[0], "stars": 5})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    assert c.post("/api/star", json={"id": ids[1], "stars": 3}).get_json()["ok"] is True
    # 批量
    r = c.post("/api/star", json={"ids": [ids[2], ids[3]], "stars": 4})
    assert r.get_json()["updated"] == 2

    # 重启模拟：直接新 sqlite 连接读库，确认已落盘（不是内存变量）
    raw = sqlite3.connect(db)
    assert raw.execute("SELECT stars FROM photos WHERE id=?", (ids[0],)).fetchone()[0] == 5
    raw.close()

    # star_stats
    st = c.get("/api/star_stats").get_json()
    assert st["total_starred"] == 4 and st["counts"]["5"] == 1 and st["counts"]["4"] == 2 and st["counts"]["3"] == 1

    # 精确筛选与区间筛选
    j5 = c.get("/api/list?stars=5&size=50").get_json()
    assert [x["id"] for x in j5["items"]] == [ids[0]]
    j4 = c.get("/api/list?star_min=4&size=50").get_json()
    assert sorted(x["id"] for x in j4["items"]) == sorted([ids[0], ids[2], ids[3]])
    j0 = c.get("/api/list?stars=0&size=50").get_json()
    assert [x["id"] for x in j0["items"]] == [ids[4]]

    # 按星级排序：5, 4, 4, 3, 0
    ja = c.get("/api/list?order=stars&size=50").get_json()
    assert [x["stars"] for x in ja["items"]] == [5, 4, 4, 3, 0]

    # 详情包含 stars
    det = c.get("/api/detail/%d" % ids[0]).get_json()
    assert det["photo"]["stars"] == 5

    # 清除星级
    r = c.post("/api/star", json={"id": ids[0], "stars": 0})
    assert r.get_json()["ok"] is True
    assert c.get("/api/list?stars=5&size=50").get_json()["total"] == 0
    det = c.get("/api/detail/%d" % ids[0]).get_json()
    assert det["photo"]["stars"] == 0 and det["photo"]["star_at"] is None

    # 非法参数拒绝且不写库
    assert c.post("/api/star", json={"id": ids[0], "stars": 6}).status_code == 400
    assert c.post("/api/star", json={"id": ids[0], "stars": -1}).status_code == 400
    assert c.post("/api/star", json={"stars": 3}).status_code == 400
    assert c.get("/api/list?stars=3&size=50").get_json()["total"] == 1  # 仅 ids[1] 仍为 3 星


def test_star_export_csv_and_album_html(star_client):
    c, db, ids, viewer = star_client
    c.post("/api/star", json={"id": ids[0], "stars": 5})
    c.post("/api/star", json={"id": ids[1], "stars": 4})

    r = c.get("/api/export?star_min=4&order=stars")
    assert r.status_code == 200
    text = r.data.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert "星级" in rows[0]
    scol = rows[0].index("星级")
    data = rows[1:]
    assert len(data) == 2 and sorted(int(x[scol]) for x in data) == [4, 5]

    # HTML 相册结构可生成（图片解码失败不影响文字结构）
    import starred_album as SA
    rows_q = SA.load_starred(db, min_stars=4, group_by="stars")
    assert [r["stars"] for r in rows_q] == [5, 4]
    html = SA.build_album_html(rows_q, min_stars=4, per_page=2, group_by="stars", uris={})
    assert "星标精选集" in html and "★★★★★" in html and "4" in html
    # load_starred 空集判断（PDF 实机渲染另用冒烟脚本验证，单测保持轻量）
    assert SA.load_starred(db, min_stars=1) and len(SA.load_starred(db, min_stars=5)) == 1
    c.post("/api/star", json={"id": ids[0], "stars": 0})
    assert SA.load_starred(db, min_stars=5) == []


def test_album_html_species_grouping(star_client):
    c, db, ids, viewer = star_client
    for pid in ids[:3]:
        c.post("/api/star", json={"id": pid, "stars": 2})
    import starred_album as SA
    rows_q = SA.load_starred(db, min_stars=2, group_by="species")
    assert len(rows_q) == 3
    # 组内/排序合理
    html = SA.build_album_html(rows_q, min_stars=2, per_page=2, group_by="species", uris={})
    assert "本页：" in html

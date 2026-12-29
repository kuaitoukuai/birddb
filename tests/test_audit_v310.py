# -*- coding: utf-8 -*-
"""v3.10.0 审计回归：fresh init、scan 源变更、label 唯一定位、force EXIF、缓存、口径/人工优先。"""
import argparse
import csv
import os
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
DB = os.path.join(HERE, "鸟片库.db")


def _backup(tmp_path, name="copy.db"):
    dst = str(tmp_path / name)
    a = sqlite3.connect(DB)
    b = sqlite3.connect(dst)
    a.backup(b)
    b.close()
    a.close()
    return dst


@pytest.fixture
def db_copy(tmp_path):
    return _backup(tmp_path)


# ---------------------------------------------------------------- fresh init / label / exif
def test_fresh_init_has_full_schema_and_viewer_works(tmp_path, monkeypatch):
    fresh = str(tmp_path / "fresh.db")
    r = subprocess.run([sys.executable, os.path.join(HERE, "birddb.py"), "--db", fresh, "init"],
                       capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stdout + r.stderr
    prod_cols = [x[1] for x in sqlite3.connect("file:" + DB.replace("\\", "/") + "?mode=ro", uri=True)
                 .execute("PRAGMA table_xinfo(photos)")]
    fresh_cols = [x[1] for x in sqlite3.connect(fresh).execute("PRAGMA table_xinfo(photos)")]
    assert set(prod_cols) <= set(fresh_cols), sorted(set(prod_cols) - set(fresh_cols))

    import viewer
    monkeypatch.setattr(viewer, "DB", fresh)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    viewer._READ_CACHE.clear()
    viewer._LIST_CACHE.clear()
    c = viewer.app.test_client()
    assert c.get("/api/meta").status_code == 200
    j = c.get("/api/list?size=5&status=bird&online=1").get_json()
    assert j["total"] == 0 and j["items"] == []


def test_scan_source_change_retires_old_row_and_keeps_old_label(tmp_path):
    import birddb
    photos = tmp_path / "photos"
    photos.mkdir()
    fp = photos / "toy.jpg"
    fp.write_bytes(b"X" * 40000)
    db = str(tmp_path / "scan.db")
    birddb.cmd_init(argparse.Namespace(db=db))
    birddb.cmd_scan(argparse.Namespace(db=db, src=str(photos), recursive=True, scan_workers=1))
    con = sqlite3.connect(db)
    pid = con.execute("SELECT id FROM photos").fetchone()[0]
    con.execute("UPDATE photos SET status='bird',score=88.5,score_final=77.7,species_ai2='池鹭',"
                "ai_extra_at='old',pose_at='old',group_id=1,processed_at='old' WHERE id=?", (pid,))
    con.execute("INSERT INTO groups(id,dir,t0,t1,n) VALUES(1,?,?,?,1)", (str(photos), "2026:01:01", "2026:01:01"))
    con.execute("INSERT INTO labels(photo_id,species,verdict,by,at) VALUES(?,?,?,?,?)",
                (pid, "人工池鹭", "pick", "test", "old"))
    con.commit(); con.close()
    with open(fp, "ab") as f:
        f.write(b"Y" * 100)
    os.utime(fp, (time.time() + 10, time.time() + 10))
    birddb.cmd_scan(argparse.Namespace(db=db, src=str(photos), recursive=True, scan_workers=1))
    con = sqlite3.connect(db); con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id,path,status,online,score,score_final,species_ai2,group_id FROM photos ORDER BY id").fetchall()
    assert len(rows) == 2
    old, new = rows
    assert old["id"] == pid and old["online"] == 0 and old["status"] == "replaced" and "#replaced#" in old["path"]
    assert new["status"] == "pending" and new["online"] == 1 and new["score"] is None
    assert new["score_final"] is None and new["species_ai2"] is None and new["group_id"] is None
    lab = con.execute("SELECT photo_id,species FROM labels").fetchall()
    assert [(r[0], r[1]) for r in lab] == [(pid, "人工池鹭")]   # 旧人工标签留在旧记录，不污染新片
    con.close()


def test_label_duplicate_name_rejected_and_id_path_work(db_copy, tmp_path):
    import birddb
    dup = tmp_path / "dup.csv"
    dup.write_text("file,species,verdict\n9L5A0001.CR2,测试鸟,pick\n", encoding="utf-8-sig")
    con = sqlite3.connect(db_copy)
    before = con.execute("SELECT COUNT(*) FROM labels").fetchone()[0]
    con.close()
    birddb.cmd_label(argparse.Namespace(db=db_copy, csv=str(dup), by="manual"))
    con = sqlite3.connect(db_copy)
    assert con.execute("SELECT COUNT(*) FROM labels").fetchone()[0] == before  # 重名必须不猜
    target = con.execute("SELECT id FROM photos WHERE name='9L5A0001.CR2' AND status='bird' LIMIT 1").fetchone()[0]
    con.close()
    good = tmp_path / "id.csv"
    good.write_text("id,species,verdict\n%d,测试鸟,pick\n" % target, encoding="utf-8-sig")
    birddb.cmd_label(argparse.Namespace(db=db_copy, csv=str(good), by="manual"))
    con = sqlite3.connect(db_copy)
    assert con.execute("SELECT species,verdict FROM labels WHERE photo_id=?", (target,)).fetchone() == ("测试鸟", "pick")
    con.close()


def test_exif_force_overwrites_where_default_coalesce_preserves(db_copy):
    import birddb
    con = birddb.connect(db_copy)
    row = con.execute("SELECT id FROM photos WHERE iso IS NOT NULL LIMIT 1").fetchone()
    pid = row["id"] if isinstance(row, sqlite3.Row) else row[0]
    old = con.execute("SELECT iso,lens,shutter FROM photos WHERE id=?", (pid,)).fetchone()
    buf = [({"iso": 1234.0, "lens": "NEWLENS", "shutter": "1/9999", "shot_at": None, "fnum": None,
             "focal": None, "shutter_s": None, "camera": None, "ev": None, "meter": None,
             "wb": None, "prog": None, "body_sn": None}, pid)]
    birddb._write_exif(con, buf, overwrite=False)
    assert tuple(con.execute("SELECT iso,lens,shutter FROM photos WHERE id=?", (pid,)).fetchone()) == tuple(old)
    birddb._write_exif(con, buf, overwrite=True)
    assert tuple(con.execute("SELECT iso,lens,shutter FROM photos WHERE id=?", (pid,)).fetchone()) == (1234.0, "NEWLENS", "1/9999")
    con.close()


# ---------------------------------------------------------------- viewer cache / consistency / manual label priority
def test_disk_cache_hits_after_memory_clear_and_invalidates_on_db_change(tmp_path, monkeypatch, db_copy):
    import viewer
    monkeypatch.setattr(viewer, "DB", db_copy)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    monkeypatch.setattr(viewer, "_DISK_CACHE_ENABLED", True)
    viewer._READ_CACHE.clear(); viewer._LIST_CACHE.clear()
    assert viewer._warm_all_caches() is True
    assert any(f.startswith("meta_") for f in os.listdir(viewer._CACHE_DIR))
    viewer._READ_CACHE.clear()
    called = []
    data = viewer._cached_json("report", lambda: called.append(1) or {"bad": 1})
    assert called == [] and "summary" in data           # 磁盘命中，不重建
    st = os.stat(db_copy)
    os.utime(db_copy, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    data2 = viewer._cached_json("report", lambda: called.append(2) or {"fresh": 1})
    assert data2 == {"fresh": 1} and called == [2]       # 签名变→失效重建


def test_manual_label_priority_clear_and_species_model_confidence(tmp_path, monkeypatch, db_copy):
    import viewer
    monkeypatch.setattr(viewer, "DB", db_copy)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    viewer._READ_CACHE.clear(); viewer._LIST_CACHE.clear()
    c = viewer.app.test_client()
    # 取当前默认排序首行做测试（避免数据复核/评分重算后某固定 id 不再是第 1 名）
    pid = c.get("/api/list?size=1&status=bird&online=1").get_json()["items"][0]["id"]
    con = sqlite3.connect(db_copy)
    con.execute("INSERT OR REPLACE INTO labels(photo_id,species,verdict,by,at) VALUES(?,?,?,?,?)",
                (pid, "人工测试种", "pick", "pytest", "now")); con.commit(); con.close()
    j = c.get("/api/list?size=1&status=bird&online=1").get_json()
    first = j["items"][0]
    assert first["id"] == pid and first["sp_show"] == "人工测试种" and first["label_species"] == "人工测试种"
    # 显式清除：必须删除行，不能留下自动物种
    r = c.post("/api/label", json={"id": pid, "verdict": "", "species": ""})
    assert r.status_code == 200 and r.get_json()["ok"] is True
    con = sqlite3.connect(db_copy)
    assert con.execute("SELECT COUNT(*) FROM labels WHERE photo_id=?", (pid,)).fetchone()[0] == 0
    # 无 species 字段的保存：保留已有别的标注物种（这里重新写入一个）
    con.execute("INSERT INTO labels(photo_id,species,verdict,by,at) VALUES(?,?,?,?,?)", (pid, "人工保留", "pick", "pytest", "now")); con.commit(); con.close()
    c.post("/api/label", json={"id": pid, "verdict": "pick"})
    con = sqlite3.connect(db_copy)
    assert con.execute("SELECT species,verdict FROM labels WHERE photo_id=?", (pid,)).fetchone() == ("人工保留", "pick")
    con.close()
    # 物种相册置信列跟随 model=bt，不再永远平均 species_ai2_p
    viewer._READ_CACHE.clear()
    items = c.get("/api/species?model=bt").get_json()["items"]
    x = next(it for it in items if it["species"] == "池鹭")
    con = sqlite3.connect(db_copy)
    exp = con.execute("SELECT ROUND(AVG(species_bt_p),3) FROM photos WHERE online=1 AND status='bird' AND species_bt='池鹭'").fetchone()[0]
    con.close()
    assert exp is not None and abs(x["ap"] - exp) < 0.002


def test_meta_report_counts_use_online_bird_scope_and_index_used(tmp_path, monkeypatch, db_copy):
    import viewer
    monkeypatch.setattr(viewer, "DB", db_copy)
    monkeypatch.setattr(viewer, "_CACHE_DIR", str(tmp_path / "vcache"))
    viewer._READ_CACHE.clear(); viewer._LIST_CACHE.clear()
    c = viewer.app.test_client()
    meta = c.get("/api/meta").get_json()
    rep = c.get("/api/report").get_json()
    con = sqlite3.connect(db_copy)
    n_bird = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'").fetchone()[0]
    n_arb = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(species_ai2,'')<>''").fetchone()[0]
    n_extra = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(ai_extra_at,'')<>''").fetchone()[0]
    assert meta["total_bird"] == n_bird == rep["summary"]["bird"]
    assert meta["n_arb"] == n_arb
    assert rep["summary"]["n_extra"] == n_extra
    assert meta["n_extra"] == n_extra
    # 复合索引必须被默认主列表查询计划选中
    plan = "\n".join(r[3] for r in con.execute(
        "EXPLAIN QUERY PLAN SELECT id FROM photos WHERE online=1 AND status='bird' "
        "ORDER BY score_final DESC NULLS LAST, score DESC NULLS LAST, id LIMIT 60"))
    assert "idx_photos_online_status_final" in plan, plan
    con.close()

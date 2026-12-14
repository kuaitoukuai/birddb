# -*- coding: utf-8 -*-
"""把 2026-12-10 那批已算好的结果迁进数据库，作为基线。

不重新跑检测 —— 直接复用 _work 下的 json：
  exif_all.json      3097 张 EXIF
  birds2.json        1698 张有鸟（框 + 质量）
  focus_center.json  中心锐度比
  groups_all.json    121 个连拍组
  export_index.json  156 张精选（含人工校正后的物种）
  finalize.py 的 BAD 表 + 剔除组 G061/G063
"""
import os
import sys
import json
import sqlite3
import time
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = r"C:/Users/admin/Desktop/望远镜2026.10.10/鸟片精华2026.12.10/_work"
DB = os.path.join(HERE, "鸟片库.db")
SRC = ["I:/DCIM/100EOS5D", "I:/DCIM/101EOS5D"]

sys.path.insert(0, HERE)
import birddb

# 人工核验判定为"无鸟/废帧"
BAD = {
    "9L5A2364.CR2": "树干，无鸟", "9L5A1823.CR2": "果实，无鸟", "9L5A1824.CR2": "果实，无鸟",
    "9L5A1822.CR2": "果实，无鸟", "9L5A2098.CR2": "枯叶，无鸟", "9L5A2064.CR2": "树桩，无鸟",
    "9L5A1800.CR2": "果实，无鸟", "9L5A1831.CR2": "树枝，无鸟", "9L5A1850.CR2": "树枝，无鸟",
    "9L5A1591.CR2": "果实，无鸟", "9L5A1858.CR2": "树枝，无鸟", "9L5A1594.CR2": "果实，无鸟",
    "9L5A1599.CR2": "果实，无鸟", "9L5A1859.CR2": "树枝，无鸟", "9L5A1579.CR2": "果实，无鸟",
    "9L5A1589.CR2": "果实，无鸟", "9L5A2210.CR2": "树枝，无鸟", "9L5A1596.CR2": "果实，无鸟",
    "9L5A2090.CR2": "飞行动态糊", "9L5A2017.CR2": "叶片遮挡+虚", "9L5A1925.CR2": "倒挂虚焦",
    "9L5A2461.CR2": "暗部虚焦", "9L5A1971.CR2": "暗部虚焦", "9L5A0807.CR2": "池鹭虚焦",
    "9L5A0862.CR2": "池鹭虚焦", "9L5A1860.CR2": "树枝，无鸟", "9L5A1849.CR2": "树枝，无鸟",
    "9L5A1581.CR2": "果实，无鸟", "9L5A1853.CR2": "树枝，无鸟", "9L5A1857.CR2": "树枝，无鸟",
}
# 整组误检（果实组 / 树枝组）
BAD_GROUPS = {61, 63}


def jload(name):
    p = os.path.join(WORK, name)
    if not os.path.exists(p):
        print("  缺 %s，跳过" % name)
        return None
    return json.load(open(p, encoding='utf-8'))


def main():
    if os.path.exists(DB):
        print("数据库已存在：%s" % DB)
        ans = input("覆盖重建？(y/N) ").strip().lower()
        if ans != 'y':
            print("已取消")
            return
        os.remove(DB)

    con = birddb.connect(DB)
    con.executescript(birddb.SCHEMA)
    con.commit()

    # ---------- 1. 扫描 ----------
    print("[1/6] 扫描文件 ...")
    iid = con.execute("INSERT INTO imports(src,started,note) VALUES(?,?,?)",
                      ("I:/DCIM", datetime.now().isoformat(timespec='seconds'), "migrate-20261210")).lastrowid
    con.commit()
    n = 0
    batch = []
    now = datetime.now().isoformat(timespec='seconds')
    for d in SRC:
        for fn in sorted(os.listdir(d)):
            p = os.path.join(d, fn)
            if os.path.splitext(fn)[1].lower() not in birddb.ALL_EXT:
                continue
            st = os.stat(p)
            batch.append((os.path.abspath(p), d, fn, os.path.splitext(fn)[1].lower(),
                          st.st_size, st.st_mtime, iid, now))
            n += 1
    con.executemany("""INSERT OR IGNORE INTO photos(path,dir,name,ext,size,mtime,import_id,created_at,status)
                       VALUES(?,?,?,?,?,?,?,?,'pending')""", batch)
    con.commit()
    print("      入库 %d 张" % n)

    # ---------- 2. EXIF ----------
    print("[2/6] 回填 EXIF ...")
    ex = jload("exif_all.json") or []
    upd = []
    for r in ex:
        upd.append((r.get('t') or None, r.get('iso'), r.get('f'), r.get('focal'),
                    r.get('shutter') or '', r.get('lens') or '', r.get('model') or '', r['file']))
    con.executemany("""UPDATE photos SET shot_at=?, iso=?, fnum=?, focal=?,
                       shutter=?, lens=?, camera=? WHERE name=?""", upd)
    con.commit()
    print("      %d 张" % len(upd))

    # ---------- 3. 检测结果 ----------
    print("[3/6] 回填检测 + 质量 ...")
    birds = jload("birds2.json") or []
    fc = {r['file']: r for r in (jload("focus_center.json") or []) if 'center_ratio' in r}
    # 只有原批次检测过的 CR2 才能标 nobird；JPG 等未检测的留 pending 待真跑
    con.execute("UPDATE photos SET status='nobird' WHERE status='pending' AND ext='.cr2'")
    upd = []
    for r in birds:
        c = fc.get(r['file'], {})
        upd.append((
            'bird', r.get('n_bird', 1), r.get('conf'),
            json.dumps(r['box']) if r.get('box') else None,
            r.get('box_long'), r.get('box_frac'),
            r.get('q_focus'), r.get('q_lap'), r.get('roi_std'),
            c.get('center_ratio'),
            # over/under 这批没单独存，按 q_focus 同源估算留空
            None, None,
            r.get('W'), r.get('H'), r['file']))
    con.executemany("""UPDATE photos SET status=?, n_bird=?, conf=?, box=?, box_long=?, box_frac=?,
                       q_focus=?, q_lap=?, roi_std=?, center_ratio=?, over=?, under=?,
                       W=COALESCE(?,W), H=COALESCE(?,H) WHERE name=?""", upd)
    con.commit()
    print("      有鸟 %d 张" % len(upd))

    # 最优框也写进 detections（原批次只存了最优框，多鸟明细没留）
    con.execute("DELETE FROM detections")
    det = []
    for r in birds:
        if not r.get('box'):
            continue
        pid = con.execute("SELECT id FROM photos WHERE name=?", (r['file'],)).fetchone()
        if not pid:
            continue
        x1, y1, x2, y2 = r['box']
        det.append((pid[0], r.get('conf'), x1, y1, x2, y2, r.get('box_long'), r.get('box_frac'), 1))
    con.executemany("""INSERT INTO detections(photo_id,conf,x1,y1,x2,y2,box_long,box_frac,ok)
                       VALUES(?,?,?,?,?,?,?,?,?)""", det)
    con.commit()
    print("      检测框 %d 条" % len(det))

    # ---------- 4. 分组 ----------
    print("[4/6] 建连拍组 ...")
    gs = jload("groups_all.json") or []
    gs.sort(key=lambda g: g['t0'])
    for gi, g in enumerate(gs, 1):
        fs = g['files']
        d = None
        for f in fs:
            row = con.execute("SELECT dir FROM photos WHERE name=?", (f,)).fetchone()
            if row:
                d = row[0]
                break
        t1 = None
        for f in reversed(fs):
            row = con.execute("SELECT shot_at FROM photos WHERE name=?", (f,)).fetchone()
            if row and row[0]:
                t1 = row[0]
                break
        con.execute("INSERT INTO groups(id,dir,t0,t1,n) VALUES(?,?,?,?,?)",
                    (gi, d, g['t0'], t1, len(fs)))
        con.executemany("UPDATE photos SET group_id=? WHERE name=?", [(gi, f) for f in fs])
    con.commit()
    print("      %d 组" % len(gs))

    # ---------- 5. 人工标注 ----------
    print("[5/6] 回填标注 ...")
    idx = jload("export_index.json") or []
    sp_of = {}
    for r in idx:
        sp_of[r['文件']] = r.get('物种_机器识别') or r.get('物种') or '待定'
    at = datetime.now().isoformat(timespec='seconds')
    npick = 0
    for f, sp in sp_of.items():
        pid = con.execute("SELECT id FROM photos WHERE name=?", (f,)).fetchone()
        if not pid:
            continue
        con.execute("""INSERT INTO labels(photo_id,species,verdict,note,by,at) VALUES(?,?,'pick',?,?,?)
                       ON CONFLICT(photo_id) DO UPDATE SET species=excluded.species,
                       verdict='pick', note=excluded.note, by=excluded.by, at=excluded.at""",
                    (pid[0], sp, "2026-12-10 批次入选", "migrate", at))
        npick += 1
    nbad = 0
    for f, why in BAD.items():
        pid = con.execute("SELECT id FROM photos WHERE name=?", (f,)).fetchone()
        if not pid:
            continue
        con.execute("""INSERT INTO labels(photo_id,verdict,reason,by,at) VALUES(?,'reject',?,'migrate',?)
                       ON CONFLICT(photo_id) DO UPDATE SET verdict='reject',
                       reason=excluded.reason, by=excluded.by, at=excluded.at""",
                    (pid[0], why, at))
        nbad += 1
    for gi in BAD_GROUPS:
        for row in con.execute("SELECT id FROM photos WHERE group_id=?", (gi,)):
            con.execute("""INSERT INTO labels(photo_id,verdict,reason,by,at)
                           VALUES(?,'reject','整组误检（果实/树枝）','migrate',?)
                           ON CONFLICT(photo_id) DO UPDATE SET verdict='reject',
                           reason=excluded.reason, by=excluded.by, at=excluded.at""", (row[0], at))
            nbad += 1
    con.commit()
    print("      入选 %d，剔除 %d" % (npick, nbad))

    con.execute("UPDATE imports SET finished=?, n_seen=?, n_new=?, n_bird=? WHERE id=?",
                (datetime.now().isoformat(timespec='seconds'), n, n, len(birds), iid))
    con.commit()
    con.close()

    # ---------- 6. 评分 ----------
    print("[6/6] 计算综合评分 ...")
    birddb.cmd_score(type("A", (), {"db": DB})())
    print("\n迁移完成")


if __name__ == "__main__":
    main()

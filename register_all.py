# -*- coding: utf-8 -*-
"""register_all.py —— 把目录里的**所有**文件都登记进库（含视频/边车/其他）

为什么单独写一个：
    birddb 的 scan 有过滤规则：ALL_EXT 只认 RAW/图片，MIN_BYTES=30KB 过滤缩略图，
    SKIP_DIRS 忽略 resources 等。这是**为照片识别设计的**，不该动。

    但用户要求「Z 盘的照片全部都进数据库」——包括：
      · 26 个 MOV 视频
      · 11 个 PNG（相机缩略图）
      · 11 个 .jpg-lx2（徕卡格式？）
      · 2 个 .CTG（佳能相机目录文件）
      · 2 个 .XMP（边车元数据）
      · 2 个 .db

    做法：把这些文件**也写进 photos 表**，标记 status='other'、file_type 按扩展名，
    online=1，但**不参与检测/物种/AI 流程**（它们本来就不是照片）。
    这样「库里有几个文件」和「Z 盘有几个文件」能对得上。

用法：
    python register_all.py              # 扫描 Z 盘全目录，登记未入库的
    python register_all.py --report     # 看还有多少个没登记
    python register_all.py --dry-run
"""
import os
import sys
import sqlite3
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
ROOT = r"Z:\罗-97.3 GB\照片"

EXTS = {
    ".mov": "video", ".mp4": "video", ".avi": "video", ".mkv": "video", ".m4v": "video",
    ".jpg": "jpg", ".jpeg": "jpg", ".png": "sidecar", ".tif": "jpg", ".tiff": "jpg",
    ".cr2": "raw", ".cr3": "raw", ".nef": "raw", ".arw": "raw", ".dng": "raw",
    ".xmp": "sidecar", ".ctg": "sidecar", ".db": "sidecar", ".jpg-lx2": "sidecar",
    ".thm": "sidecar", ".lrprev": "sidecar",
}


def ftype(name):
    e = os.path.splitext(name)[1].lower()
    return EXTS.get(e, "other")


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    n = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    print("库里记录: %d" % n)
    print("\n=== 按 file_type ===")
    for r in con.execute("SELECT file_type t, COUNT(*) c FROM photos GROUP BY t ORDER BY c DESC"):
        print("  %-10s %6d" % (r[0] or "null", r[1]))
    print("\n=== 按 status ===")
    for r in con.execute("SELECT status s, COUNT(*) c FROM photos GROUP BY s ORDER BY c DESC"):
        print("  %-10s %6d" % (r[0], r[1]))
    con.close()


def cmd_register(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    have = {os.path.normcase(r[0]) for r in con.execute("SELECT path FROM photos")}
    print("库里已有路径: %d" % len(have))

    found = []
    for dp, dns, fns in os.walk(a.root):
        for fn in fns:
            p = os.path.join(dp, fn)
            found.append(p)
    print("目录实有文件: %d" % len(found))

    todo = [p for p in found if os.path.normcase(p) not in have]
    print("未登记: %d" % len(todo))
    if not todo:
        print("✓ 全部已登记")
        con.close()
        return
    if a.dry_run:
        for p in todo[:20]:
            print("  [dry-run] %-60s %s" % (os.path.basename(p), ftype(os.path.basename(p))))
        if len(todo) > 20:
            print("  ...共 %d" % len(todo))
        con.close()
        return

    now = datetime.now().isoformat(timespec="seconds")
    # 找 imports 记录
    cur = con.execute("INSERT INTO imports(src,started,note) VALUES(?,?,?)",
                      (a.root, now, "register_all"))
    iid = cur.lastrowid
    rows = []
    for p in todo:
        try:
            st = os.stat(p)
        except OSError:
            continue
        name = os.path.basename(p)
        ft = ftype(name)
        # 关键：RAW/JPG 是照片，必须标 pending（等检测），不能标 other。
        # 否则它们永远不进识别流程（v3.5.0 修：2026-12-15 的 1062 张 CR2
        # 曾被错标成 other）。
        status = "pending" if ft in ("raw", "jpg") else "other"
        rows.append((p, os.path.dirname(p), name, os.path.splitext(name)[1].lower(),
                     st.st_size, st.st_mtime, iid, ft, status))
    con.executemany("""INSERT INTO photos
        (path,dir,name,ext,size,mtime,import_id,file_type,status)
        VALUES(?,?,?,?,?,?,?,?,?)""", rows)
    con.commit()
    print("已登记 %d 个非照片文件（status=other，不参与识别流程）" % len(rows))
    n = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    print("库内总数: %d" % n)
    print("\n=== 新登记的按类型 ===")
    for r in con.execute("""SELECT file_type t, COUNT(*) c FROM photos
                            WHERE status='other' GROUP BY t ORDER BY c DESC"""):
        print("  %-10s %6d" % (r[0], r[1]))
    con.close()


def main():
    ap = argparse.ArgumentParser(description="登记目录里的全部文件")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--root", default=ROOT)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)
    p = sub.add_parser("register")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_register)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

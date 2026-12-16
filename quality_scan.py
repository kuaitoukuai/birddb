# -*- coding: utf-8 -*-
"""画质体检（照片优化方向）：曝光/高光溢出/暗部死黑/噪点/对比度

数据来源：**本机已有的缩略图缓存**（viewer 的 _thumbs/*.jpg，已按鸟框裁切），
不读 Z 盘，零 I/O 压力。缩略图是 384px 左右，足够判断曝光与噪点。

指标（全部写入 photos 表，可筛选）：
    q_bright    平均亮度 0-255
    q_clip_hi   高光溢出比例 0-1 （>=250 的像素占比）→ 过曝
    q_clip_lo   暗部死黑比例 0-1 （<=5 的像素占比） → 欠曝/死黑
    q_contrast  亮度标准差 0-255 → 对比度
    q_noise     噪点估计（Laplacian 残差的 MAD，值越大越噪）
    q_sharp     整图拉普拉斯方差（与 q_lap 互补，这里基于缩略图，统一尺度）

判读（阈值经实测标定，v3.4.0）：
    实测 1697 张缩略图的分布：
      q_noise   P10=5.9  P25=5.9  P50=8.9  P75=14.8  P90=23.7  P95=35.6
      q_bright  中位 129（范围 0-220）
      q_clip_hi >0.15 的只有 11 张
      q_clip_lo >0.20 的只有 1 张

    **阈值必须用「分位」而不是拍脑袋**：
      · 噪点：缩略图是 JPEG（quality 84），自带约 6-9 的压缩噪声基线。
        所以 q_noise 的 8 是「正常」而不是「噪点多」。
        取 P90≈24 为阈值：q_noise > 24 才算真正噪点多（约 10% 的片）。
      · 欠曝：亮度 < 45（约占 0.4%）
      · 过曝：高光溢出 > 0.15（约 0.6%）
      · 死黑：暗部 > 0.20（约 0.06%）
      · 对比扁平：对比度 < 22（约 5%，P5 附近）

用法：
    python quality_scan.py            # 全量（有缓存的）
    python quality_scan.py --report
"""
import os
import sys
import hashlib
import sqlite3
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
THUMB_DIR = os.path.join(HERE, "_thumbs")
THUMB_W = 480          # 必须与 viewer.py 的 THUMB_W 一致，否则缓存键对不上


def thumb_path(row):
    key = hashlib.md5(("%s|%s|%s|%s" % (row["path"], row["mtime"], row["box"], THUMB_W)).encode()).hexdigest()[:16]
    p = os.path.join(THUMB_DIR, key + ".jpg")
    return p if os.path.isfile(p) else None


def measure(path):
    import cv2
    import numpy as np
    buf = np.fromfile(path, dtype=np.uint8)
    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    # 亮度
    bright = float(g.mean())
    clip_hi = float((g >= 250).mean())
    clip_lo = float((g <= 5).mean())
    contrast = float(g.std())
    # 噪点：Laplacian 残差的中位绝对偏差（平滑区域为主）
    lap = cv2.Laplacian(g, cv2.CV_32F, ksize=3)
    noise = float(np.median(np.abs(lap - np.median(lap))) * 1.4826)
    # 锐度：拉普拉斯方差
    sharp = float(lap.var())
    return bright, clip_hi, clip_lo, contrast, noise, sharp


def ensure_cols(con):
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c in ("q_bright", "q_clip_hi", "q_clip_lo", "q_contrast", "q_noise", "q_sharp", "q_at"):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, "REAL" if c != "q_at" else "TEXT"))
    con.commit()


def cmd_scan(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    ensure_cols(con)
    q = """SELECT id,path,mtime,box FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if not a.redo:
        q += " AND q_bright IS NULL"
    rows = [dict(r) for r in con.execute(q)]
    print("待体检 %d 张" % len(rows))
    if not rows:
        con.close(); return

    todo = []
    miss = 0
    for r in rows:
        p = thumb_path(r)
        if p:
            todo.append((r["id"], p))
        else:
            miss += 1
    print("有缩略图缓存 %d，无缓存 %d（跳过）" % (len(todo), miss))
    if not todo:
        con.close(); return

    import time
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    t0 = time.time()
    BATCH = 200
    done = 0
    for i in range(0, len(todo), BATCH):
        chunk = todo[i:i + BATCH]
        vals = []
        for pid, p in chunk:
            try:
                m = measure(p)
                if m:
                    vals.append((m[0], m[1], m[2], m[3], m[4], m[5], now, pid))
                    done += 1
            except Exception:
                pass
        con.executemany("""UPDATE photos SET q_bright=?,q_clip_hi=?,q_clip_lo=?,
                           q_contrast=?,q_noise=?,q_sharp=?,q_at=? WHERE id=?""", vals)
        con.commit()
        if (i // BATCH) % 5 == 0 or i + BATCH >= len(todo):
            print("  %d/%d  完成 %d  %.0f 张/s" % (i + len(chunk), len(todo), done, done / max(1, time.time() - t0)), flush=True)
    con.close()
    print("完成 %d 张，用时 %.1f 秒" % (done, time.time() - t0))


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    n = con.execute("SELECT COUNT(*) FROM photos WHERE q_bright IS NOT NULL").fetchone()[0]
    print("=== 画质体检覆盖: %d 张 ===" % n)
    if not n:
        con.close(); return
    for r in con.execute("""SELECT COUNT(*) n,
            SUM(q_bright<45) dark, SUM(q_clip_hi>0.15) over, SUM(q_clip_lo>0.2) dead,
            SUM(q_noise>24) noisy, SUM(q_contrast<22) flat,
            ROUND(AVG(q_bright),1) ab, ROUND(AVG(q_contrast),1) ac, ROUND(AVG(q_noise),2) an
        FROM photos WHERE q_bright IS NOT NULL"""):
        print("  欠曝(亮度<45): %d   过曝(高光>15%%): %d   死黑(暗部>20%%): %d" % (r[1] or 0, r[2] or 0, r[3] or 0))
        print("  噪点多(>24, P90): %d   对比扁平(<22): %d" % (r[4] or 0, r[5] or 0))
        print("  均值：亮度 %.1f  对比度 %.1f  噪点 %.2f" % (r[6] or 0, r[7] or 0, r[8] or 0))
    con.close()


def main():
    ap = argparse.ArgumentParser(description="画质体检（曝光/噪点/对比度）")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("scan"); p.add_argument("--redo", action="store_true"); p.set_defaults(func=cmd_scan)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

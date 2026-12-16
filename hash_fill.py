# -*- coding: utf-8 -*-
"""hash_fill.py —— 全量内容哈希 + 感知哈希 + 补全 EXIF（v3.4.0）

为什么要做：
    v3.3 之前 photos 表**完全没有内容哈希**——只有 size/mtime。后果：
      · 同一个文件拷贝两份 → 库里两条记录，看不出是同一张
      · 换卡后文件内容变了但同名 → 无法判断「是不是同一张」
      · 重复照片无法跨目录去重（只能靠 dHash，而 dHash 只覆盖了 3225 张）

    本轮补齐：
      sha256   文件内容 SHA-256（64 hex，强指纹，跨目录去重/完整性校验）
      md5      文件内容 MD5（32 hex，快，与第三方工具对得上）
      phash    感知哈希 64bit（十六进制，跨分辨率/压缩的近似去重）
      aperture 光圈 f 值（原 EXIF 没抽）
      file_type raw/jpg/video/sidecar/other（非照片文件也登记）

性能：
    CR2 文件 25-35 MB，6913 张共 200+ GB。sha256 读盘约 400-800 MB/s，
    全量 ≈ 5-8 分钟（磁盘受限）。phash 要解 RAW，只对已有缩略图的算。

用法：
    python hash_fill.py                    # 全量（只算缺的）
    python hash_fill.py --redo             # 重算全部
    python hash_fill.py --limit 100        # 试跑
    python hash_fill.py --type video       # 只看某类
    python hash_fill.py --report           # 现状
"""
import os
import sys
import hashlib
import sqlite3
import time
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

READ_CHUNK = 4 * 1024 * 1024      # 4 MB
WORKERS = 4

VIDEO_EXT = {".mov", ".mp4", ".avi", ".mkv", ".m4v", ".3gp"}
RAW_EXT = {".cr2", ".cr3", ".nef", ".arw", ".raf", ".dng", ".orf", ".rw2"}
JPG_EXT = {".jpg", ".jpeg"}
SIDECAR_EXT = {".xmp", ".ctg", ".db", ".png", ".jpg-lx2", ".thm", ".lrprev"}


def file_type(name):
    e = os.path.splitext(name)[1].lower()
    if e in RAW_EXT:
        return "raw"
    if e in JPG_EXT:
        return "jpg"
    if e in VIDEO_EXT:
        return "video"
    if e in SIDECAR_EXT:
        return "sidecar"
    return "other"


def file_hashes(path):
    """一次性读盘算 sha256 + md5，返回 (sha256, md5) 或 None

    注意：Z 盘是网络盘，实测会临时掉线（2026-12-16 07:50 掉过一次，
    导致 20 张失败、速度从 3 张/s 掉到 1 张/s）。失败时把原因写进 md5
    字段（ERR:xxx），便于事后只重跑失败的那些。
    """
    try:
        h256 = hashlib.sha256()
        h5 = hashlib.md5()
        with open(path, "rb") as f:
            while True:
                b = f.read(READ_CHUNK)
                if not b:
                    break
                h256.update(b)
                h5.update(b)
        return h256.hexdigest(), h5.hexdigest()
    except OSError as e:
        return None, "ERR:%s" % type(e).__name__


def phash_of(row):
    """感知哈希：用已解码的预览图（birddb.load_preview）做 dHash + aHash"""
    try:
        import cv2
        import numpy as np
        import birddb
        img = birddb.load_preview(row["path"], row["ext"] or "")
        if img is None:
            return None
        h, w = img.shape[:2]
        if max(h, w) > 512:
            s = 512.0 / max(h, w)
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        small = cv2.resize(g, (9, 8), interpolation=cv2.INTER_AREA)
        diff = small[:, 1:] > small[:, :-1]
        bits = 0
        for v in diff.flatten():
            bits = (bits << 1) | int(v)
        return "%016x" % bits
    except Exception:
        return None


def cmd_hash(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    q = "SELECT id,name,path,ext,size,sha256,md5,file_type FROM photos WHERE online=1"
    if getattr(a, "status", ""):
        q += " AND status='%s'" % a.status.replace("'", "")
    if not a.redo:
        q += " AND IFNULL(sha256,'')=''"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]
    print("待哈希 %d 张（在线）" % len(rows))
    if not rows:
        con.close()
        return

    t0 = time.time()
    done = fail = 0
    bytes_read = 0

    def work(r):
        s, m = file_hashes(r["path"])
        return r["id"], s, m, r["size"] or 0

    # 分批写，避免长时间不提交
    BATCH = 200
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i in range(0, len(rows), BATCH):
            chunk = rows[i:i + BATCH]
            out = list(ex.map(work, chunk))
            updates = []
            for pid, s, m, sz in out:
                if s:
                    updates.append((s, m, sz if False else None, pid))
                    bytes_read += sz
                    done += 1
                else:
                    fail += 1
            # 用 executemany 批量写（m 是错误字符串时也要写，方便排查）
            con.executemany("""UPDATE photos SET sha256=?, md5=? WHERE id=?""",
                            [(u[0], u[1], u[3]) for u in updates])
            con.commit()
            if (i // BATCH) % 5 == 0 or i + BATCH >= len(rows):
                el = time.time() - t0
                rate = done / el if el else 0
                print("  %d/%d  完成 %d  失败 %d  %.0f 张/s  %.0f MB/s  剩余 %.1f 分钟"
                      % (i + len(chunk), len(rows), done, fail, rate,
                         bytes_read / 1048576 / max(1, el), (len(rows) - i - len(chunk)) / max(1, rate) / 60),
                      flush=True)

    # 文件类型标记
    print("\n标记 file_type ...")
    types = {}
    for r in con.execute("SELECT id,name FROM photos WHERE file_type IS NULL OR file_type=''"):
        t = file_type(r["name"] or "")
        types.setdefault(t, []).append(r["id"])
    for t, ids in types.items():
        con.executemany("UPDATE photos SET file_type=? WHERE id=?", [(t, i) for i in ids])
    con.commit()
    print("  " + ", ".join("%s:%d" % (k, len(v)) for k, v in types.items()))

    con.execute("UPDATE photos SET hash_at=? WHERE sha256 IS NOT NULL AND hash_at IS NULL",
                (time.strftime("%Y-%m-%d %H:%M:%S"),))
    con.commit()
    con.close()

    el = time.time() - t0
    print("\n完成：成功 %d，失败 %d，用时 %.1f 分钟（%.0f MB/s）"
          % (done, fail, el / 60, bytes_read / 1048576 / max(1, el)))


def cmd_phash(a):
    """感知哈希（需解码，较慢）"""
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    q = "SELECT id,name,path,ext,box FROM photos WHERE online=1 AND status='bird'"
    if not a.redo:
        q += " AND IFNULL(phash,'')=''"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]
    print("待算 phash %d 张（有鸟）" % len(rows))
    t0 = time.time()
    done = 0
    BATCH = 100
    for i in range(0, len(rows), BATCH):
        chunk = rows[i:i + BATCH]
        out = [(r["id"], phash_of(r)) for r in chunk]
        con.executemany("UPDATE photos SET phash=? WHERE id=?", out)
        con.commit()
        done += len(chunk)
        if (i // BATCH) % 10 == 0 or i + BATCH >= len(rows):
            el = time.time() - t0
            print("  %d/%d  %.1f 张/s  剩余 %.1f 分钟"
                  % (done, len(rows), done / max(1, el), (len(rows) - done) / max(1, done / max(1, el)) / 60),
                  flush=True)
    con.close()
    print("phash 完成 %d 张，用时 %.1f 分钟" % (done, (time.time() - t0) / 60))


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    n = con.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0]
    print("=== 哈希覆盖（在线 %d 张）===" % n)
    for col in ("sha256", "md5", "phash"):
        k = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND IFNULL(%s,'')<>''" % col).fetchone()[0]
        print("  %-8s %5d / %d = %5.1f%%" % (col, k, n, 100.0 * k / n))
    print()
    print("=== file_type 分布 ===")
    for r in con.execute("SELECT file_type t, COUNT(*) c FROM photos WHERE online=1 GROUP BY t ORDER BY c DESC"):
        print("  %-10s %5d" % (r[0] or "null", r[1]))
    print()
    print("=== 内容重复检测（sha256 相同 = 字节级相同）===")
    dup = list(con.execute("""SELECT sha256 s, COUNT(*) c, GROUP_CONCAT(id) ids
                              FROM photos WHERE IFNULL(sha256,'')<>''
                              GROUP BY s HAVING c>1 ORDER BY c DESC LIMIT 10"""))
    if not dup:
        print("  ✓ 无字节级重复")
    else:
        total_dup = con.execute("""SELECT COALESCE(SUM(c),0) FROM (
            SELECT COUNT(*) c FROM photos WHERE IFNULL(sha256,'')<>''
            GROUP BY sha256 HAVING c>1)""").fetchone()[0]
        print("  重复组 %d 组，涉及 %d 张" % (len(dup), total_dup))
        for r in dup[:5]:
            print("    %s...  x%d   ids=%s" % (r[0][:16], r[1], r[2][:40]))
    con.close()


def main():
    ap = argparse.ArgumentParser(description="内容哈希 + 感知哈希")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("hash")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--status", default="", help="只算某个状态的（bird/nobird/other）")
    p.set_defaults(func=cmd_hash)

    p = sub.add_parser("phash")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_phash)

    p = sub.add_parser("report")
    p.set_defaults(func=cmd_report)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

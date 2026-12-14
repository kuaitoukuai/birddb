# -*- coding: utf-8 -*-
"""把 I 盘新批次照片按 EXIF 拍摄日期分类复制到 Z 盘。
只处理本次新入库的 1628 张（processed_at > 2026-12-14），
不碰库里已有的老照片，不删除任何源文件。

用法：
  PYTHONIOENCODING=utf-8 <venv-python> backup_by_date.py --dry-run
  PYTHONIOENCODING=utf-8 <venv-python> backup_by_date.py --run
"""
import os, sys, shutil, sqlite3, argparse, hashlib, time

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "鸟片库.db")
DST_ROOT = r"Z:\罗-97.3 GB\照片"
DATE_FROM = "2026-12-14"     # processed_at 晚于这个时间 = 新批次
IMG_EXT = {".cr2", ".jpg", ".jpeg", ".mov"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="只统计不复制")
    ap.add_argument("--run", action="store_true", help="实际复制")
    ap.add_argument("--verify", action="store_true", help="复制后抽检哈希")
    args = ap.parse_args()
    if not (args.dry_run or args.run):
        ap.error("需指定 --dry-run 或 --run")

    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    rows = list(con.execute("""
        SELECT id,name,path,shot_at,size FROM photos
        WHERE processed_at > ? AND status IN ('bird','nobird')
        ORDER BY shot_at,name""", (DATE_FROM,)))
    con.close()

    # 按日期分组（EXIF 格式 2026:12:13 -> 2026-12-13）
    groups = {}
    for r in rows:
        ext = os.path.splitext(r["name"])[1].lower()
        if ext not in IMG_EXT:
            continue
        shot = (r["shot_at"] or "")[:10].replace(":", "-")
        if len(shot) != 10:
            shot = "未知日期"
        groups.setdefault(shot, []).append(r)

    total = sum(len(v) for v in groups.values())
    print("=== 备份计划：%d 张 → %s ===" % (total, DST_ROOT))
    for d in sorted(groups):
        mb = sum(x["size"] or 0 for x in groups[d]) / 1e6
        print("  %-12s %5d 张  %8.1f MB" % (d, len(groups[d]), mb))

    if args.dry_run:
        print("\n[dry-run] 未复制任何文件")
        return

    t0 = time.time()
    done = skip = fail = 0
    for d in sorted(groups):
        dst_dir = os.path.join(DST_ROOT, d)
        os.makedirs(dst_dir, exist_ok=True)
        for r in groups[d]:
            src = r["path"]
            dst = os.path.join(dst_dir, r["name"])
            if not os.path.exists(src):
                print("  ! 源不存在:", src)
                fail += 1
                continue
            # 目标已存在且大小相同则跳过（可断点续传）
            if os.path.exists(dst) and os.path.getsize(dst) == r["size"]:
                skip += 1
                continue
            try:
                shutil.copy2(src, dst)
                done += 1
            except Exception as e:
                print("  ! 复制失败 %s: %s" % (r["name"], str(e)[:60]))
                fail += 1
            if (done + skip) % 200 == 0:
                print("  %d/%d %.0fs" % (done + skip, total, time.time() - t0), flush=True)

    print("\n完成：复制 %d / 跳过 %d / 失败 %d，用时 %.0f 秒" %
          (done, skip, fail, time.time() - t0))

    if args.verify and done:
        print("\n=== SHA256 抽检 5 张 ===")
        import random
        sample = random.sample([x for g in groups.values() for x in g], min(5, total))
        for r in sample:
            d = (r["shot_at"] or "")[:10].replace(":", "-")
            dst = os.path.join(DST_ROOT, d, r["name"])
            if not os.path.exists(dst):
                print("  MISS", r["name"]); continue
            h1 = hashlib.sha256(open(r["path"], "rb").read()).hexdigest()
            h2 = hashlib.sha256(open(dst, "rb").read()).hexdigest()
            print("  %-16s %s" % (r["name"], "OK" if h1 == h2 else "MISMATCH"))


if __name__ == "__main__":
    main()

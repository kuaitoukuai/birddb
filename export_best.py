# -*- coding: utf-8 -*-
"""export_best.py —— 一键导出「每组最佳帧」与精选集（P4-1）

背景：
    全库 6913 张 → 有鸟 3264 张 → 连拍组 380 组。
    之前缺最后一步：「每组挑一张最好的导出来」。现在补上。

判定「最佳帧」的三种口径（可组合）：
    1. ai_aes_in_group = 100   组内美学分最高（AI 判断）
    2. 组内综合分最高          传统 CV 打分
    3. 组内头部锐度最高        鸟眼对焦最实

用法：
    python export_best.py --dry-run                    # 只看会导出多少
    python export_best.py --out 精华_最佳帧            # 全部物种
    python export_best.py --species 池鹭,白鹭          # 只要指定物种
    python export_best.py --min-aes 70                 # 只要美学≥70 的
    python export_best.py --top 100                    # 只导最好的 100 张
    python export_best.py --by score                   # 改用综合分挑
"""
import os
import sys
import csv
import shutil
import sqlite3
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

ORDER_BY = {
    "aes": "p.ai_aesthetic DESC NULLS LAST, p.score DESC NULLS LAST",
    "aesnorm": "p.ai_aes_norm DESC NULLS LAST, p.score DESC NULLS LAST",
    "score": "p.score DESC NULLS LAST",
    "head": "p.q_head DESC NULLS LAST, p.score DESC NULLS LAST",
    "best": "p.ai_aes_in_group DESC NULLS LAST, p.score DESC NULLS LAST",
}


def pick_best(con, mode="aes", species=None, min_aes=None, min_quality=None,
              exclude_quality=None, per_group=1):
    """每组按口径取前 N 张"""
    where = ["p.online=1", "p.status='bird'", "p.box IS NOT NULL",
             "p.group_id IS NOT NULL",
             # 「无法判断」不是物种，导精选集时排除（可用 --include-unknown 打开）
             "IFNULL(p.species_ai2,'')<>''", "p.species_ai2<>'无法判断'"]
    args = []
    if species:
        ph = ",".join("?" * len(species))
        where.append("p.species_ai2 IN (%s)" % ph)
        args.extend(species)
    if min_aes is not None:
        where.append("IFNULL(p.ai_aesthetic,0) >= ?")
        args.append(min_aes)
    if min_quality:
        ph = ",".join("?" * len(min_quality))
        where.append("p.ai_quality IN (%s)" % ph)
        args.extend(min_quality)
    if exclude_quality:
        ph = ",".join("?" * len(exclude_quality))
        where.append("IFNULL(p.ai_quality,'') NOT IN (%s)" % ph)
        args.extend(exclude_quality)

    ob = ORDER_BY.get(mode, ORDER_BY["aes"])
    sql = """
        SELECT p.id, p.name, p.path, p.ext, p.group_id, p.species_ai2,
               p.score, p.ai_aesthetic, p.ai_aes_norm, p.ai_aes_in_group,
               p.q_head, p.ai_quality, p.ai_light, p.ai_pose, p.shot_at,
               p.W, p.H
        FROM photos p
        WHERE %s
        ORDER BY p.group_id, %s
    """ % (" AND ".join(where), ob)
    rows = [dict(r) for r in con.execute(sql, args)]

    # 每组截前 per_group
    out = []
    seen = {}
    for r in rows:
        g = r["group_id"]
        seen[g] = seen.get(g, 0)
        if seen[g] < per_group:
            out.append(r)
            seen[g] += 1
    return out


def copy_files(rows, outdir, as_jpeg=False, jpeg_quality=95, rename=True):
    """把选中的照片拷（或转 JPEG）到目标目录"""
    import cv2
    import birddb
    os.makedirs(outdir, exist_ok=True)
    copied = failed = 0
    index = []
    for i, r in enumerate(rows, 1):
        name = r["name"]
        base = os.path.splitext(name)[0]
        sp = r["species_ai2"] or "未定种"
        # 文件名带上物种，方便直接看
        if rename:
            newname = "%03d_%s_%s" % (i, sp, base)
        else:
            newname = base
        try:
            if as_jpeg:
                img = birddb.load_preview(r["path"], r["ext"] or "")
                if img is None:
                    raise RuntimeError("读图失败")
                dst = os.path.join(outdir, newname + ".jpg")
                ok, buf = cv2.imencode(".jpg", img,
                                       [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
                if not ok:
                    raise RuntimeError("编码失败")
                buf.tofile(dst)
            else:
                dst = os.path.join(outdir, newname + (r["ext"] or ".CR2"))
                shutil.copy2(r["path"], dst)
            copied += 1
            index.append({"序号": i, "文件名": os.path.basename(dst),
                          "物种": sp, "连拍组": r["group_id"],
                          "美学分": r["ai_aesthetic"],
                          "组内美学": r["ai_aes_in_group"],
                          "综合分": round(r["score"] or 0, 1),
                          "头部锐度": round(r["q_head"] or 0),
                          "可辨识度": r["ai_quality"],
                          "光线": r["ai_light"], "姿态": r["ai_pose"],
                          "拍摄时间": r["shot_at"],
                          "原路径": r["path"]})
        except Exception as e:
            failed += 1
            print("  跳过 %s：%s" % (name, type(e).__name__))
    return copied, failed, index


def main():
    ap = argparse.ArgumentParser(description="导出每组最佳帧")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default="", help="输出目录（默认 精华_最佳帧_<日期>）")
    ap.add_argument("--by", default="aes", choices=list(ORDER_BY),
                    help="挑帧口径：aes=美学分（默认）/best=组内最佳/score/head")
    ap.add_argument("--species", default="", help="只导指定物种，逗号分隔")
    ap.add_argument("--min-aes", type=float, default=None)
    ap.add_argument("--quality", default="", help="只要这些可辨识度，如 优良")
    ap.add_argument("--exclude-quality", default="", help="排除这些可辨识度，如 差")
    ap.add_argument("--per-group", type=int, default=1, help="每组取几张")
    ap.add_argument("--top", type=int, default=0, help="只导最好的 N 张")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--as-jpeg", action="store_true", help="转成 JPEG（默认原样拷贝）")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row

    species = [s.strip() for s in a.species.split(",") if s.strip()] or None
    qs = [c for c in a.quality] if a.quality else None
    exq = [c for c in a.exclude_quality] if a.exclude_quality else None

    rows = pick_best(con, a.by, species, a.min_aes, qs, exq, a.per_group)
    if a.limit:
        rows = rows[:a.limit]
    if a.top:
        # 跨组排名后取前 N
        key = {"aes": lambda r: r["ai_aesthetic"] or 0,
               "aesnorm": lambda r: r["ai_aes_norm"] or 0,
               "score": lambda r: r["score"] or 0,
               "head": lambda r: r["q_head"] or 0,
               "best": lambda r: r["ai_aes_in_group"] or 0}[a.by]
        rows = sorted(rows, key=key, reverse=True)[:a.top]

    n_sp = len({r["species_ai2"] for r in rows})
    print("=== 选中 %d 张（%d 个物种 / %d 个连拍组）==="
          % (len(rows), n_sp, len({r["group_id"] for r in rows})))
    if not rows:
        print("没有符合条件的照片")
        con.close()
        return

    print("\n=== 前 10 张预览 ===")
    for r in rows[:10]:
        print("  G%-4s %-14s 美学%-3s 组内%-3s 综合%-5s %s"
              % (r["group_id"], r["species_ai2"],
                 int(r["ai_aesthetic"]) if r["ai_aesthetic"] else "-",
                 int(r["ai_aes_in_group"]) if r["ai_aes_in_group"] else "-",
                 round(r["score"], 1) if r["score"] else "-",
                 r["name"]))

    if a.dry_run:
        print("\n[dry-run] 未实际拷贝")
        con.close()
        return

    outdir = a.out or ("精华_最佳帧_%s" % datetime.now().strftime("%Y%m%d"))
    outdir = os.path.join(HERE, outdir)
    print("\n导出到：%s" % outdir)
    copied, failed, index = copy_files(rows, outdir, a.as_jpeg)

    # 写清单 CSV
    csvpath = os.path.join(outdir, "_清单.csv")
    if index:
        with open(csvpath, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(index[0].keys()))
            w.writeheader()
            w.writerows(index)
    print("\n完成：成功 %d，失败 %d" % (copied, failed))
    print("清单：%s" % csvpath)

    # 按物种统计
    from collections import Counter
    print("\n=== 按物种 ===")
    for sp, n in Counter(r["species_ai2"] for r in rows).most_common(20):
        print("  %-14s %3d" % (sp, n))
    con.close()


if __name__ == "__main__":
    main()

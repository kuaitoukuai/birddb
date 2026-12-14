# -*- coding: utf-8 -*-
"""backfill_final.py —— 回填 species_final（新批次入库后 corrections.py 没跑导致的空值）

为什么需要：
    12-14 那批 1628 张只跑了 scan/process/group/score/species.py，
    没跑 corrections.py，所以 photos.species_final 全是 NULL。
    老 viewer 只读 species_final，于是 12-13 的 395 张有鸟片在页面上"没有物种"。

规则（与 corrections.py 保持一致，且只补空值，不动已有的人工结论）：
    1. species_final IS NULL 且 species_ai 有值   -> species_final = species_ai, src='clip'
    2. labels.species 有值（人工逐张）            -> 覆盖，src='human_label'
    3. GLOBAL_FIX 全局替换（CLIP 系统性偏差）      -> 仅对 src='clip' 的生效
    4. FIX_GROUP 组级改正                          -> 不动 human_label

用法：
    python backfill_final.py            # 回填
    python backfill_final.py --dry-run  # 只看会改多少
"""
import os
import sys
import sqlite3
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")

# 与 corrections.py 完全一致，改这里要同步改那边
GLOBAL_FIX = {
    "中白鹭": "白鹭",
}
FIX_GROUP = {
    152: "普通翠鸟", 174: "普通翠鸟", 175: "普通翠鸟", 177: "普通翠鸟", 179: "普通翠鸟",
    240: "鸭雏(疑似家鸭)", 241: "鸭雏(疑似家鸭)", 242: "鸭雏(疑似家鸭)",
    247: "鸭雏(疑似家鸭)", 248: "鸭雏(疑似家鸭)", 249: "鸭雏(疑似家鸭)",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in [("species_final", "TEXT"), ("species_final_src", "TEXT")]:
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    before_null = con.execute("SELECT COUNT(*) FROM photos WHERE species_final IS NULL").fetchone()[0]
    print("回填前 species_final 为空：%d 张" % before_null)
    if a.dry_run:
        n = con.execute("""SELECT COUNT(*) FROM photos
                           WHERE species_final IS NULL AND IFNULL(species_ai,'')<>''""").fetchone()[0]
        print("[dry-run] 将按 species_ai 回填 %d 张" % n)
        con.close()
        return

    now = datetime.now().isoformat(timespec="seconds")

    # 1) final = ai（只补空，不覆盖）
    n1 = con.execute("""UPDATE photos SET species_final=species_ai, species_final_src='clip'
                        WHERE species_final IS NULL AND IFNULL(species_ai,'')<>''""").rowcount
    print("1) 按 CLIP 回填：%d 张" % n1)

    # 2) 人工逐张标注优先
    n2 = con.execute("""
        UPDATE photos SET
            species_final=(SELECT l.species FROM labels l
                           WHERE l.photo_id=photos.id AND l.species IS NOT NULL AND l.species<>''),
            species_final_src='human_label'
        WHERE id IN (SELECT photo_id FROM labels WHERE species IS NOT NULL AND species<>'')
          AND IFNULL(species_final_src,'')<>'human_label'""").rowcount
    print("2) 人工标注覆盖：%d 张" % n2)

    # 3) 全局替换（只动 clip 来源）
    for bad, good in GLOBAL_FIX.items():
        n = con.execute("""UPDATE photos SET species_final=?, species_final_src='human_global'
                           WHERE online=1 AND species_ai=? AND species_final=?
                             AND species_final_src='clip'""", (good, bad, bad)).rowcount
        print("3) 全局替换 %s -> %s：%d 张" % (bad, good, n))

    # 4) 组级改正
    for gid, sp in FIX_GROUP.items():
        n = con.execute("""UPDATE photos SET species_final=?, species_final_src='human_group'
                           WHERE online=1 AND group_id=? AND status='bird'
                             AND IFNULL(species_final_src,'')<>'human_label'""", (sp, gid)).rowcount
        if n:
            print("4) G%03d -> %s：%d 张" % (gid, sp, n))

    con.commit()

    after_null = con.execute("SELECT COUNT(*) FROM photos WHERE species_final IS NULL").fetchone()[0]
    still = con.execute("""SELECT COUNT(*) FROM photos
                           WHERE species_final IS NULL AND status='bird'""").fetchone()[0]
    print("\n回填后 species_final 为空：%d 张（其中有鸟片 %d 张）" % (after_null, still))
    print("\n=== 最终物种分布（在线有鸟，排除 reject）===")
    for r in con.execute("""
        SELECT IFNULL(species_final,'(空)') sp, COUNT(*) n, COUNT(DISTINCT group_id) g
        FROM photos WHERE online=1 AND status='bird'
          AND id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        GROUP BY species_final ORDER BY n DESC"""):
        print("  %-18s %4d 张  %3d 组" % (r["sp"], r["n"], r["g"]))
    con.close()


if __name__ == "__main__":
    main()

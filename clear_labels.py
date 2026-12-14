# -*- coding: utf-8 -*-
"""清空人工标注（labels 表），并解除 corrections.py 造成的循环引用

背景：
    库里 373 条 labels 全都不是用户手动点的：
      · 156 条 species + 16 条 reject  by=migrate  ← migrate_20261210.py 从
        export_index.json 的「物种_机器识别」字段导入，**本质是机器结论**
      · 201 条 reject/unsure  by=human  ← corrections.py 按组批量写死（芦苇穗/枯荷叶/水面圆形物）

    而且 corrections.py 又把 labels.species 抄进 photos.species_final 并标成
    'human_label'，形成循环引用 —— 拿它当准确率基准等于自己验自己。

本脚本：
    1. 备份 labels 全表到 _labels_backup_<ts>.json（可还原）
    2. 清空 labels
    3. 把 species_final 的 'human_label' 降级为 'clip'（恢复为 CLIP 结论）
    4. 不动 species_bt / species_alt / species_ens / species_ai2 等模型结论

用法：
    python clear_labels.py --dry-run
    python clear_labels.py
"""
import os
import sys
import json
import sqlite3
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-program-rejects", action="store_true",
                    help="保留 corrections.py 写的 reject/unsure（默认也清）")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row

    rows = [dict(r) for r in con.execute("SELECT * FROM labels ORDER BY photo_id")]
    print("labels 现有 %d 条" % len(rows))
    from collections import Counter
    for k, v in Counter((r["by"] or "-") for r in rows).most_common():
        print("  by=%-10s %d" % (k, v))
    for k, v in Counter((r["verdict"] or "-") for r in rows).most_common():
        print("  verdict=%-10s %d" % (k, v))

    if a.keep_program_rejects:
        rows = [r for r in rows if (r["by"] or "") != "human"]
        print("保留程序写入的 reject/unsure，实际清 %d 条" % len(rows))

    if a.dry_run:
        print("\n[dry-run] 将清空 %d 条 labels" % len(rows))
        n = con.execute("SELECT COUNT(*) FROM photos WHERE species_final_src='human_label'").fetchone()[0]
        print("[dry-run] 将把 %d 张的 species_final 从 human_label 降级为 clip" % n)
        con.close()
        return

    # 1) 备份
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(HERE, "_labels_backup_%s.json" % ts)
    with open(bak, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    print("\n已备份 labels -> %s（%d 条）" % (os.path.basename(bak), len(rows)))

    # 2) 清空
    if a.keep_program_rejects:
        ids = [r["photo_id"] for r in rows]
        if ids:
            con.executemany("DELETE FROM labels WHERE photo_id=?", [(i,) for i in ids])
    else:
        con.execute("DELETE FROM labels")
    n_del = con.total_changes

    # 3) species_final 降级：human_label -> clip
    n_dg = con.execute("""UPDATE photos SET species_final_src='clip'
                          WHERE species_final_src='human_label'""").rowcount
    # human_group / human_global 也是人工校正，一并降级
    n_dg2 = con.execute("""UPDATE photos SET species_final_src='clip'
                           WHERE species_final_src IN ('human_group','human_global')""").rowcount
    con.commit()

    print("已删除 labels 影响 %d 行" % n_del)
    print("species_final_src 降级：human_label %d 张，human_group/global %d 张" % (n_dg, n_dg2))
    print("\n=== 清空后状态 ===")
    print("  labels 行数:", con.execute("SELECT COUNT(*) FROM labels").fetchone()[0])
    for r in con.execute("""SELECT species_final_src s, COUNT(*) n FROM photos
                            WHERE species_final IS NOT NULL GROUP BY s ORDER BY n DESC"""):
        print("  species_final_src=%-12s %5d" % (r["s"], r["n"]))
    print("\n  模型结论未受影响：")
    for col in ("species_bt", "species_alt", "species_ens", "species_ai2", "species_ai"):
        n = con.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(%s,'')<>''" % col).fetchone()[0]
        print("    %-12s %5d" % (col, n))
    print("\n还原方法：从 %s 读回并 INSERT 到 labels" % os.path.basename(bak))
    con.close()


if __name__ == "__main__":
    main()

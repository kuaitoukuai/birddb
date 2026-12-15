# -*- coding: utf-8 -*-
"""protect_check.py —— 保护物种清单与合规预警（P4-4）

背景：
    保护级别现在已改为**查表**（species_meta.py，数据源 china_protection 1538 条 +
    《国家重点保护野生动物名录》2021 版），不再是 AI 逐张猜，所以可以作为合规依据。

    但"能查"和"能用于合规"之间还差一步：
      · 名录有版本年份，业务上要知道依据哪一版
      · 一级/二级的用途限制不同（一级严禁商业利用）
      · 需要一个能导出的清单，给合作方/图库看

用法：
    python protect_check.py               # 全库预警报告
    python protect_check.py --csv         # 导出清单 CSV
    python protect_check.py --level 1     # 只看国家一级
    python protect_check.py --species 普通翠鸟
"""
import os
import sys
import csv
import sqlite3
import argparse
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

# 名录版本（写进报告，避免以后混淆）
REDLIST_VERSION = "《国家重点保护野生动物名录》2021年版"
THREE_LIST_NOTE = "《有重要生态、科学、社会价值的陆生野生动物名录》（三有名录）"

LEVEL_NOTE = {
    "国家一级": "严禁猎捕、杀害、收购、运输、出售；商业性利用需国家林草局批准",
    "国家二级": "禁止猎捕、出售、收购；特殊情况需省级林草部门批准",
    "三有名录": "禁止在禁猎区/禁猎期猎捕；商业利用需备案",
    "无": "非保护物种（家禽或非我国分布种）",
    "不确定": "未能匹配到名录，建议人工核实",
}


def ensure_src(con):
    """确认保护级别来自查表（而不是旧的 AI 猜测）"""
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    if "ai_protect_src" not in cols:
        return False
    n = con.execute("SELECT COUNT(*) FROM photos WHERE ai_protect_src='china_protection'").fetchone()[0]
    return n > 0


def report(a):
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    from_lookup = ensure_src(con)

    print("=" * 72)
    print("保护物种清单与合规预警")
    print("=" * 72)
    print("依据：%s" % REDLIST_VERSION)
    print("       %s" % THREE_LIST_NOTE)
    if not from_lookup:
        print("\n⚠ 警告：保护级别还不是查表结果，可能不可靠。")
        print("  请先跑 python species_meta.py fix-photos")
    else:
        n_src = con.execute("SELECT COUNT(*) FROM photos "
                            "WHERE ai_protect_src='china_protection'").fetchone()[0]
        print("数据来源：查表（%d 张已回填）" % n_src)

    # 按级别汇总物种
    rows = [dict(r) for r in con.execute("""
        SELECT species_ai2 sp, ai_protect lv, COUNT(*) n,
               COUNT(DISTINCT group_id) g,
               MIN(shot_at) t0, MAX(shot_at) t1,
               MAX(score) best, ROUND(AVG(ai_aesthetic),1) aes
        FROM photos
        WHERE online=1 AND status='bird' AND IFNULL(species_ai2,'')<>''
          AND species_ai2<>'无法判断'
        GROUP BY sp, lv ORDER BY
          CASE lv WHEN '国家一级' THEN 1 WHEN '国家二级' THEN 2
                  WHEN '三有名录' THEN 3 ELSE 9 END, n DESC""")]

    levels = defaultdict(list)
    for r in rows:
        levels[r["lv"] or "不确定"].append(r)

    order = ["国家一级", "国家二级", "三有名录", "无", "不确定"]
    for lv in order:
        lst = levels.get(lv) or []
        if not lst:
            continue
        n_sp = len(lst)
        n_ph = sum(x["n"] for x in lst)
        if a.level and str(a.level) not in ({"1": "国家一级", "2": "国家二级",
                                             "3": "三有名录"}.get(str(a.level), "") or ""):
            continue
        print("\n" + "-" * 72)
        print("【%s】%d 个物种 / %d 张照片" % (lv, n_sp, n_ph))
        print("合规提示：%s" % LEVEL_NOTE.get(lv, ""))
        print("-" * 72)
        print("%-14s %6s %6s %8s %6s  %s" % ("物种", "照片", "组数", "最高分", "美学", "拍摄时间"))
        for x in lst[:a.show]:
            if a.species and a.species not in x["sp"]:
                continue
            print("%-14s %6d %6d %8s %6s  %s"
                  % (x["sp"], x["n"], x["g"],
                     round(x["best"], 1) if x["best"] else "-",
                     x["aes"] or "-",
                     (x["t0"] or "")[:10]))
        if len(lst) > a.show:
            print("  ...（共 %d 个物种，--show 调整）" % len(lst))

    # 高危提示
    n1 = sum(x["n"] for x in levels.get("国家一级", []))
    n2 = sum(x["n"] for x in levels.get("国家二级", []))
    print("\n" + "=" * 72)
    print("汇总")
    print("=" * 72)
    print("  国家一级：%d 张" % n1)
    print("  国家二级：%d 张" % n2)
    print("  三有名录：%d 张" % sum(x["n"] for x in levels.get("三有名录", [])))
    if n1:
        print("\n⚠ 有国家一级保护物种照片 %d 张，严禁任何商业性使用。" % n1)
    if n2:
        print("⚠ 有国家二级保护物种照片 %d 张，商业使用需省级林草部门批准。" % n2)

    if a.csv:
        out = os.path.join(HERE, "保护物种清单_%s.csv"
                           % __import__("datetime").datetime.now().strftime("%Y%m%d"))
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["保护级别", "物种", "照片数", "连拍组数",
                        "最高综合分", "平均美学", "最早拍摄", "最晚拍摄",
                        "合规提示", "名录依据"])
            for lv in order:
                for x in levels.get(lv) or []:
                    w.writerow([lv, x["sp"], x["n"], x["g"],
                                round(x["best"], 1) if x["best"] else "",
                                x["aes"] or "", (x["t0"] or "")[:10],
                                (x["t1"] or "")[:10],
                                LEVEL_NOTE.get(lv, ""), REDLIST_VERSION])
        print("\n已导出：%s" % out)
    con.close()


def main():
    ap = argparse.ArgumentParser(description="保护物种清单与合规预警")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--show", type=int, default=25)
    ap.add_argument("--level", default="", help="1/2/3 只看某级别")
    ap.add_argument("--species", default="", help="只看名字含此关键词的")
    ap.add_argument("--csv", action="store_true", help="导出 CSV")
    a = ap.parse_args()
    report(a)


if __name__ == "__main__":
    main()

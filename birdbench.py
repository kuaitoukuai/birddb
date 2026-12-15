# -*- coding: utf-8 -*-
"""birdbench.py —— 真值基准与模型评测（P2-1）

背景（为什么要这个）：
    v1.9 把 373 条「假人工标注」清空了（它们其实是 migrate 从机器识别结果抄的，
    不是人标的），这一步是对的。但之后**一直没有重建基准**——
    现在 CHANGELOG 里所有的"准确率"其实都是模型之间互相比，属于循环论证：
        BirdTrace 76.3% 是"跟人工标注比"，而那批人工标注本身已证明是机器的。

    没有真值基准，就无法回答：AI 裁决到底比 BirdTrace 准多少？换提示词是变好还是变坏？

做法：
    1. `sample`   从全库分层抽样（按物种占比 + 按置信度分档），生成盲测清单
    2. 人工用 viewer 的标注台判定（或直接编辑 CSV）
    3. `import`   把判定结果导入 gold 表
    4. `bench`    算各模型在 gold 上的准确率、混淆情况、置信度校准
    5. `export`   导出待标 CSV（给不看页面时用 Excel 填）

用法：
    python birdbench.py sample --n 200        # 抽样生成待标清单
    python birdbench.py export                # 导出 CSV 给人填
    python birdbench.py import 标注.csv       # 导入人工判定
    python birdbench.py bench                 # 各模型准确率
    python birdbench.py bench --calibrate     # 置信度校准表
    python birdbench.py status                # 基准进度
"""
import os
import sys
import csv
import json
import random
import sqlite3
import argparse
from collections import defaultdict, Counter

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

MODELS = [
    ("ai2", "species_ai2", "AI 连拍组裁决"),
    ("ens", "species_ens", "多模型融合"),
    ("bt", "species_bt", "BirdTrace"),
    ("alt", "species_alt", "firefly373"),
    ("ai", "species_ai", "CLIP-b32"),
    ("l14", "species_l14", "CLIP-l14"),
    ("final", "species_final", "旧最终结论(CLIP)"),
    ("bd", "species_bd_zh", "birder(英文名映射)"),
]


def ensure_gold(con):
    con.execute("""CREATE TABLE IF NOT EXISTS gold(
        photo_id INTEGER PRIMARY KEY,
        species TEXT,
        confidence REAL,
        by_human INTEGER DEFAULT 0,
        source TEXT,
        note TEXT,
        sampled INTEGER DEFAULT 0,
        created_at TEXT,
        updated_at TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS ix_gold_sp ON gold(species)")
    con.commit()


def cmd_sample(a):
    """分层抽样：保证稀有物种也有代表，同时按 AI 置信度分档覆盖"""
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_gold(con)

    rows = [dict(r) for r in con.execute("""
        SELECT id, name, species_ai2, species_ai2_p, species_bt, species_ens,
               ai_quality, score
        FROM photos
        WHERE online=1 AND status='bird' AND box IS NOT NULL
          AND IFNULL(species_ai2,'')<>'' AND species_ai2<>'无法判断'""")]
    print("候选池 %d 张" % len(rows))
    if not rows:
        con.close()
        return

    # 已标过的跳过
    done = {r[0] for r in con.execute(
        "SELECT photo_id FROM gold WHERE by_human=1 AND IFNULL(species,'')<>''")}

    # 1) 按物种分桶
    by_sp = defaultdict(list)
    for r in rows:
        if r["id"] not in done:
            by_sp[r["species_ai2"]].append(r)

    n_per_sp = max(1, a.n // max(1, len(by_sp)))
    picked = []
    for sp, lst in by_sp.items():
        # 桶内再按置信度分三档，每档抽
        lst.sort(key=lambda x: -(x["species_ai2_p"] or 0))
        k = min(len(lst), max(1, n_per_sp))
        if k == len(lst):
            picked.extend(lst)
            continue
        # 三等分位置抽样（高/中/低置信各取）
        idxs = set()
        for frac in (0.0, 0.5, 1.0):
            idxs.add(min(len(lst) - 1, int(frac * (len(lst) - 1))))
        while len(idxs) < k:
            idxs.add(random.randrange(len(lst)))
        picked.extend(lst[i] for i in sorted(idxs))

    random.shuffle(picked)
    picked = picked[:a.n]
    print("抽样 %d 张，覆盖 %d 个物种" % (len(picked), len({p['species_ai2'] for p in picked})))

    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    con.executemany("""INSERT OR IGNORE INTO gold
        (photo_id, species, by_human, source, sampled, created_at)
        VALUES(?,NULL,0,'sample',1,?)""", [(p["id"], now) for p in picked])
    con.commit()
    print("已加入 gold 待标清单（species 为空，等人工填）")

    print("\n=== 抽样分布（前 15 物种）===")
    for sp, n in Counter(p["species_ai2"] for p in picked).most_common(15):
        print("  %-14s %3d" % (sp, n))
    con.close()


def cmd_export(a):
    """导出待标 CSV：photo_id, 文件名, 缩略图URL, 待填species"""
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_gold(con)
    rows = list(con.execute("""
        SELECT g.photo_id id, p.name, p.species_ai2 guess_ai, p.species_bt guess_bt,
               p.species_ens guess_ens, p.ai_quality, p.score
        FROM gold g JOIN photos p ON p.id=g.photo_id
        WHERE g.sampled=1 AND (g.by_human=0 OR IFNULL(g.species,'')='')
        ORDER BY g.photo_id"""))
    if not rows:
        print("没有待标记录（先跑 sample，或已全部标完）")
        con.close()
        return
    out = a.out or os.path.join(HERE, "gold_待标注_%s.csv"
                                % __import__("datetime").datetime.now().strftime("%Y%m%d"))
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        # species 列留空给人填；guess_* 列仅供最后核对时参考（真正盲测应不看）
        w.writerow(["photo_id", "文件名", "species_请填写", "缩略图URL",
                    "AI猜测(勿看)", "BT猜测(勿看)", "可辨识度", "综合分"])
        for r in rows:
            w.writerow([r["id"], r["name"], "",
                        "http://127.0.0.1:8765/thumb/%d" % r["id"],
                        r["guess_ai"] or "", r["guess_bt"] or "",
                        r["ai_quality"] or "", r["score"] or ""])
    print("已导出 %d 条到：%s" % (len(rows), out))
    print("\n填写方法：")
    print("  1. 把 species_请填写 列填上你看到的鸟种中文名")
    print("  2. 不确定的填「无法判断」（会计入但单独统计）")
    print("  3. 填完跑：python birdbench.py import \"%s\"" % os.path.basename(out))
    print("\n盲测建议：折叠「AI猜测/BT猜测」两列，只看缩略图判断。")
    con.close()


def cmd_import(a):
    """导入人工判定"""
    path = a.file
    if not os.path.isfile(path):
        raise SystemExit("找不到文件 %s" % path)
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_gold(con)

    # 自动识别编码
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-8", "gbk", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise SystemExit("无法识别文件编码")

    rows = list(csv.DictReader(text.splitlines()))
    print("读入 %d 行" % len(rows))

    # 找 species 列（名字可能带后缀）
    if not rows:
        con.close(); return
    keys = list(rows[0].keys())
    sp_col = next((k for k in keys if k.startswith("species")), None)
    id_col = next((k for k in keys if k.lower() in ("photo_id", "id")), None)
    if not sp_col or not id_col:
        print("找不到 photo_id 或 species 列。实际列：%s" % keys)
        con.close(); return

    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    n_ok = n_skip = n_bad = 0
    for r in rows:
        try:
            pid = int((r.get(id_col) or "").strip())
        except (ValueError, AttributeError):
            n_bad += 1
            continue
        sp = (r.get(sp_col) or "").strip()
        if not sp:
            n_skip += 1
            continue
        con.execute("""INSERT INTO gold(photo_id, species, by_human, source,
                                        sampled, created_at, updated_at)
                       VALUES(?,?,1,'manual',1,?,?)
                       ON CONFLICT(photo_id) DO UPDATE SET
                         species=excluded.species, by_human=1,
                         source='manual', updated_at=excluded.updated_at""",
                    (pid, sp, now, now))
        n_ok += 1
    con.commit()
    print("导入成功 %d 条，空值跳过 %d，id 无效 %d" % (n_ok, n_skip, n_bad))
    con.close()


def cmd_bench(a):
    """在 gold 上评测各模型"""
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_gold(con)

    gold = {r["photo_id"]: r for r in con.execute(
        """SELECT g.photo_id, g.species truth, g.confidence,
                  p.species_ai2, p.species_ai2_p, p.species_ens, p.species_bt,
                  p.species_alt, p.species_ai, p.species_l14, p.species_final,
                  p.species_bd_zh
           FROM gold g JOIN photos p ON p.id=g.photo_id
           WHERE g.by_human=1 AND IFNULL(g.species,'')<>''""")}
    n = len(gold)
    print("=== 真值基准 ===")
    if n == 0:
        print("gold 表还没有人工判定记录")
        print("  先跑 python birdbench.py sample --n 200 抽样")
        print("  再跑 python birdbench.py export 导出待标 CSV")
        con.close()
        return
    print("样本数：%d" % n)
    print("物种数：%d" % len({g["truth"] for g in gold.values()}))

    print("\n=== 各模型准确率 ===")
    print("%-22s %8s %8s %8s" % ("模型", "有值", "正确", "准确率"))
    print("-" * 52)
    results = {}
    for key, col, label in MODELS:
        tot = hit = 0
        for g in gold.values():
            v = g[col]
            if not v or v == "无法判断":
                continue
            tot += 1
            if v == g["truth"]:
                hit += 1
        if tot == 0:
            print("%-22s %8s %8s %8s" % (label, "-", "-", "-"))
            continue
        acc = 100.0 * hit / tot
        results[key] = (tot, hit, acc)
        print("%-22s %8d %8d %7.1f%%" % (label, tot, hit, acc))
    print("-" * 52)

    if "ai2" in results and "bt" in results:
        d = results["ai2"][2] - results["bt"][2]
        print("\nAI 裁决 vs BirdTrace：%+.1f 个百分点%s"
              % (d, "（AI 更好）" if d > 0 else ("（BirdTrace 更好）" if d < 0 else "")))

    # 置信度校准
    if a.calibrate:
        print("\n=== 置信度校准（AI 裁决）===")
        print("%-14s %8s %8s %10s" % ("置信度区间", "样本", "正确", "实际准确率"))
        print("-" * 44)
        buckets = defaultdict(lambda: [0, 0])
        for g in gold.values():
            if not g["species_ai2"] or g["species_ai2"] == "无法判断":
                continue
            p = g["species_ai2_p"]
            if p is None:
                continue
            b = min(9, int(p * 10))
            buckets[b][0] += 1
            if g["species_ai2"] == g["truth"]:
                buckets[b][1] += 1
        for b in sorted(buckets):
            tot, hit = buckets[b]
            print("%.1f-%.1f      %8d %8d %9.1f%%"
                  % (b / 10.0, (b + 1) / 10.0, tot, hit, 100.0 * hit / tot))
        print("\n若「高置信区间准确率」明显低于置信度，说明 AI 过度自信，需要校准。")

    # 混淆：错在哪
    if a.confusion:
        print("\n=== AI 裁决的错误详情 ===")
        errs = [(g["truth"], g["species_ai2"], g["species_ai2_p"])
                for g in gold.values()
                if g["species_ai2"] and g["species_ai2"] != g["truth"]]
        if not errs:
            print("  全部正确")
        else:
            print("  错 %d 张：" % len(errs))
            for t, p, c in errs[:30]:
                print("    真值 %-12s → AI 判 %-12s (置信 %.2f)" % (t, p, c or 0))

    con.close()


def cmd_status(a):
    con = sqlite3.connect(a.db, timeout=60)
    ensure_gold(con)
    tot = con.execute("SELECT COUNT(*) FROM gold").fetchone()[0]
    sampled = con.execute("SELECT COUNT(*) FROM gold WHERE sampled=1").fetchone()[0]
    human = con.execute("SELECT COUNT(*) FROM gold WHERE by_human=1").fetchone()[0]
    print("=== 真值基准进度 ===")
    print("  gold 总记录      %5d" % tot)
    print("  已抽样待标       %5d" % sampled)
    print("  已人工判定       %5d" % human)
    if sampled:
        print("  完成度           %5.1f%%" % (100.0 * human / sampled))
    if human < 100:
        print("\n建议至少标 200 张，统计才有意义。")
    con.close()


def main():
    ap = argparse.ArgumentParser(description="真值基准与模型评测")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("sample", help="分层抽样")
    p.add_argument("--n", type=int, default=200)
    p.set_defaults(func=cmd_sample)

    p = sub.add_parser("export", help="导出待标 CSV")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import", help="导入人工判定")
    p.add_argument("file")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("bench", help="评测各模型")
    p.add_argument("--calibrate", action="store_true")
    p.add_argument("--confusion", action="store_true")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("status", help="基准进度")
    p.set_defaults(func=cmd_status)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""knowledge_build.py —— 把 AI 裁决沉淀成可复用的鸟类识别知识库

为什么做这个：
    每次 AI 裁决都会返回「判断依据 + 关键特征 + 备选物种」。这些是**可复用的经验**，
    但散在 bird_arbitration 的原始 JSON 里，人不好查、程序不好学。
    本脚本把它们归并成按物种组织的知识条目。

产出三张表：
    bird_knowledge        每个物种一条：鉴别要点、易混种、置信度统计、出现次数
    bird_knowledge_feat   物种 × 特征短语（归一化后），带支持次数 —— 给模型做提示词/微调
    bird_knowledge_case   每次裁决的完整案例（含依据、特征、纠正记录）—— 给人工核对

归一化：把「腿黄绿色 / 腿脚黄绿色 / 黄绿色腿脚」这类同义表述合并，避免碎片化。

用法：
    python knowledge_build.py              # 重建知识库
    python knowledge_build.py --report     # 只看统计
    python knowledge_build.py --export-csv  # 额外导出 CSV 便于 Excel 查看
"""
import os
import re
import sys
import json
import sqlite3
import argparse
from collections import Counter, defaultdict
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

# 特征短语归一化：同义合并（只做保守合并，不改变语义）
SYNONYMS = [
    (r"(腿脚|腿|脚).*黄绿色?|黄绿色?(腿脚|腿|脚)", "腿脚黄绿色"),
    (r"(喙|嘴).*(黑|深).*端|(喙|嘴)端.*(黑|深)", "喙端深色"),
    (r"眼先.*黄绿|黄绿.*眼先", "眼先黄绿色"),
    (r"虹膜.*黄绿|黄绿.*虹膜", "虹膜黄绿色"),
    (r"颈胸.*纵纹|颈侧.*纵纹|颈部.*纵纹", "颈胸纵纹"),
    (r"腹部?白|下体白", "腹部白色"),
    (r"全身白|通体白|体羽白", "全身白色"),
    (r"体羽灰褐|背羽灰褐|上体灰褐", "体羽灰褐色"),
    (r"体羽黑褐|体羽暗褐", "体羽黑褐色"),
    (r"耳斑|耳羽.*红", "红色耳斑"),
    (r"S形|S 形|s形", "颈部S形"),
    (r"弓背|驼背|缩颈", "弓背缩颈姿态"),
    (r"喙.*粗短|嘴.*粗短", "喙粗短"),
    (r"喙.*细长|嘴.*细长", "喙细长"),
]


def normalize_feature(f):
    """把一条特征短语归一化到规范表述；无匹配则保留原样（截断）"""
    s = (f or "").strip()
    if not s:
        return None
    for pat, canon in SYNONYMS:
        if re.search(pat, s):
            return canon
    return s[:30]


def ensure_tables(con):
    con.executescript("""
    CREATE TABLE IF NOT EXISTS bird_knowledge (
        species_zh   TEXT PRIMARY KEY,
        species_en   TEXT,
        scientific   TEXT,
        n_cases      INTEGER DEFAULT 0,
        n_groups     INTEGER DEFAULT 0,
        avg_conf     REAL,
        max_conf     REAL,
        avg_stab     REAL,
        top_features TEXT,
        confusable   TEXT,
        first_seen   TEXT,
        last_seen    TEXT,
        updated_at   TEXT
    );
    CREATE TABLE IF NOT EXISTS bird_knowledge_feat (
        species_zh   TEXT NOT NULL,
        feature      TEXT NOT NULL,
        n            INTEGER DEFAULT 0,
        avg_conf     REAL,
        PRIMARY KEY (species_zh, feature)
    );
    CREATE TABLE IF NOT EXISTS bird_knowledge_case (
        arb_id       INTEGER PRIMARY KEY,
        group_id     INTEGER,
        species_zh   TEXT,
        scientific   TEXT,
        confidence   REAL,
        stability    REAL,
        verdict      TEXT,
        reason       TEXT,
        features     TEXT,
        alternatives TEXT,
        prev_bt      TEXT,
        prev_ens     TEXT,
        prev_373     TEXT,
        photo_ids    TEXT,
        created_at   TEXT
    );
    CREATE INDEX IF NOT EXISTS ix_kn_feat_sp ON bird_knowledge_feat(species_zh);
    CREATE INDEX IF NOT EXISTS ix_kn_case_sp ON bird_knowledge_case(species_zh);
    """)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--export-csv", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_tables(con)

    rows = [dict(r) for r in con.execute("""
        SELECT id,group_id,species_zh,species_en,scientific,confidence,reason,
               features,alternatives,prev_bt,prev_ens,prev_373,verdict,
               photo_ids,n_samples,consensus,created_at
        FROM bird_arbitration WHERE ok=1 AND IFNULL(species_zh,'')<>''
        ORDER BY id""")]
    print("可沉淀的裁决案例 %d 条" % len(rows))
    if not rows:
        print("还没有 AI 裁决数据，先跑 ai_arbitrate.py")
        con.close()
        return

    # 逐物种聚合
    agg = defaultdict(lambda: {"conf": [], "stab": [], "feat": Counter(), "featconf": defaultdict(list),
                               "en": None, "sci": None, "groups": set(), "alt": Counter(),
                               "first": None, "last": None, "n": 0})
    for r in rows:
        sp = r["species_zh"]
        A = agg[sp]
        A["n"] += 1
        A["en"] = A["en"] or r["species_en"]
        A["sci"] = A["sci"] or r["scientific"]
        if r["confidence"] is not None:
            A["conf"].append(float(r["confidence"]))
        stab = None
        if r["consensus"]:
            m = re.match(r"(\d+)/(\d+)", r["consensus"])
            if m:
                stab = int(m.group(1)) / float(m.group(2))
        if stab is not None:
            A["stab"].append(stab)
        A["groups"].add(r["group_id"])
        t = r["created_at"] or ""
        if t:
            A["first"] = min(A["first"] or t, t)
            A["last"] = max(A["last"] or t, t)
        try:
            for f in json.loads(r["features"] or "[]"):
                nf = normalize_feature(f)
                if nf:
                    A["feat"][nf] += 1
                    if r["confidence"] is not None:
                        A["featconf"][nf].append(float(r["confidence"]))
        except Exception:
            pass
        try:
            for x in json.loads(r["alternatives"] or "[]"):
                z = x.get("species_zh")
                if z:
                    A["alt"][z] += 1
        except Exception:
            pass

    print("涉及 %d 个物种" % len(agg))
    if a.report:
        print("\n%-14s %5s %5s %6s %6s  %s" % ("物种", "案例", "组", "均信", "均自洽", "最常见特征"))
        for sp, A in sorted(agg.items(), key=lambda x: -x[1]["n"]):
            conf = sum(A["conf"]) / len(A["conf"]) if A["conf"] else 0
            stab = sum(A["stab"]) / len(A["stab"]) if A["stab"] else 0
            top = "、".join(k for k, _ in A["feat"].most_common(3))
            print("%-14s %5d %5d %6.2f %6.2f  %s" % (sp, A["n"], len(A["groups"]), conf, stab, top[:44]))
        con.close()
        return

    now = datetime.now().isoformat(timespec="seconds")
    # 重建
    con.execute("DELETE FROM bird_knowledge")
    con.execute("DELETE FROM bird_knowledge_feat")
    con.execute("DELETE FROM bird_knowledge_case")

    for sp, A in agg.items():
        conf = sum(A["conf"]) / len(A["conf"]) if A["conf"] else None
        mx = max(A["conf"]) if A["conf"] else None
        stab = sum(A["stab"]) / len(A["stab"]) if A["stab"] else None
        top = [{"feature": k, "n": v} for k, v in A["feat"].most_common(10)]
        confusable = [{"species": k, "n": v} for k, v in A["alt"].most_common(6)]
        con.execute("""INSERT OR REPLACE INTO bird_knowledge
            (species_zh,species_en,scientific,n_cases,n_groups,avg_conf,max_conf,avg_stab,
             top_features,confusable,first_seen,last_seen,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sp, A["en"], A["sci"], A["n"], len(A["groups"]),
             round(conf, 3) if conf else None, round(mx, 3) if mx else None,
             round(stab, 3) if stab else None,
             json.dumps(top, ensure_ascii=False),
             json.dumps(confusable, ensure_ascii=False),
             A["first"], A["last"], now))
        for f, n in A["feat"].items():
            fc = A["featconf"].get(f) or []
            con.execute("""INSERT OR REPLACE INTO bird_knowledge_feat
                           (species_zh,feature,n,avg_conf) VALUES(?,?,?,?)""",
                        (sp, f, n, round(sum(fc) / len(fc), 3) if fc else None))

    for r in rows:
        con.execute("""INSERT OR REPLACE INTO bird_knowledge_case
            (arb_id,group_id,species_zh,scientific,confidence,stability,verdict,
             reason,features,alternatives,prev_bt,prev_ens,prev_373,photo_ids,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (r["id"], r["group_id"], r["species_zh"], r["scientific"], r["confidence"],
             None, r["verdict"], r["reason"], r["features"], r["alternatives"],
             r["prev_bt"], r["prev_ens"], r["prev_373"], r["photo_ids"], r["created_at"]))
    con.commit()

    nk = con.execute("SELECT COUNT(*) FROM bird_knowledge").fetchone()[0]
    nf = con.execute("SELECT COUNT(*) FROM bird_knowledge_feat").fetchone()[0]
    nc = con.execute("SELECT COUNT(*) FROM bird_knowledge_case").fetchone()[0]
    print("\n知识库已重建：物种 %d，特征条目 %d，案例 %d" % (nk, nf, nc))

    print("\n=== 物种知识（按案例数）===")
    for r in con.execute("""SELECT species_zh, scientific, n_cases, n_groups, avg_conf, avg_stab,
                                   top_features FROM bird_knowledge
                            ORDER BY n_cases DESC LIMIT 15"""):
        feats = "、".join(x["feature"] for x in json.loads(r["top_features"] or "[]")[:3])
        print("  %-12s %-26s %3d例 %2d组 信%.2f 洽%.2f | %s" % (
            r["species_zh"], (r["scientific"] or "")[:26], r["n_cases"], r["n_groups"],
            r["avg_conf"] or 0, r["avg_stab"] or 0, feats[:40]))

    if a.export_csv:
        import csv
        p = os.path.join(HERE, "鸟类识别知识库_%s.csv" % datetime.now().strftime("%Y%m%d"))
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["物种", "学名", "案例数", "组数", "平均置信", "平均自洽",
                        "鉴别要点", "易混种"])
            for r in con.execute("""SELECT * FROM bird_knowledge ORDER BY n_cases DESC"""):
                feats = " | ".join(x["feature"] for x in json.loads(r["top_features"] or "[]"))
                conf = " | ".join("%s(%d)" % (x["species"], x["n"])
                                  for x in json.loads(r["confusable"] or "[]"))
                w.writerow([r["species_zh"], r["scientific"], r["n_cases"], r["n_groups"],
                            r["avg_conf"], r["avg_stab"], feats, conf])
        print("\n已导出 %s" % os.path.basename(p))
    con.close()


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""ensemble_species.py —— 多模型物种融合（提升准确率的核心）

为什么需要：
    单一模型各有系统性偏差。实测在 156 张人工核验样本上：
        CLIP-b32（原主用）        48.1%
        CLIP-l14                  样本太少无法单独评估
        firefly373（373 类中国鸟） 57.7%
        BirdTrace + 中国先验       76.3%
        BirdTrace×2 + 373 融合     78.2%   ★ 采用
    融合比最好的单模型再高 2 个百分点，比原来的 b32 高 30 个百分点。

融合规则（--strategy 可选）：
    w2    BirdTrace 权重 2 : firefly373 权重 1（默认，实测最优）
    equal 两者等权
    bt    只用 BirdTrace（含中国先验）
    vote  两者一致时直接采纳，不一致取置信高的

写库（不覆盖任何既有列）：
    photos.species_ens / species_ens_p / species_ens_src / species_ens_agree
    species_ens_agree: 1=两模型一致 0=不一致 -1=只有一个模型有结果

用法：
    python ensemble_species.py                 # 全量重算
    python ensemble_species.py --only-new 2026-12-14
    python ensemble_species.py --strategy vote
    python ensemble_species.py --report        # 只看当前准确率，不写库
"""
import os
import sys
import json
import sqlite3
import argparse
from collections import Counter

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")


def topk_from(top3_json, n=10, key="sci"):
    """photos.species_*_top3 是 JSON 列表 -> {合并键: 概率}

    key='sci'（默认）：按**学名**合并。这是修掉同物异名拆票的关键——
        BirdTrace 叫"白鹭"，firefly373 叫"小白鹭"，中文名不同但学名同为
        Egretta garzetta，按中文名投票会被当成两个物种互相抵消。
    key='zh'：按中文名（旧行为，仅用于对照）。
    """
    out = {}
    if not top3_json:
        return out
    try:
        arr = json.loads(top3_json)
    except Exception:
        return out
    for x in arr[:n]:
        zh = x.get("zh") or x.get("sp") or x.get("name")
        sci = x.get("sci") or ""
        k = sci.strip().lower() if (key == "sci" and sci.strip()) else zh
        p = x.get("p")
        if k and p is not None:
            out[k] = max(out.get(k, 0.0), float(p))
    return out


def names_from(top3_json):
    """学名 -> 中文名，用于最后把结论翻译回中文（优先 BirdTrace 的命名）"""
    m = {}
    if not top3_json:
        return m
    try:
        arr = json.loads(top3_json)
    except Exception:
        return m
    for x in arr:
        sci = (x.get("sci") or "").strip().lower()
        zh = x.get("zh") or x.get("sp")
        if sci and zh and sci not in m:
            m[sci] = zh
    return m


def merge(a, b, wa, wb):
    keys = set(a) | set(b)
    if not keys:
        return None, 0.0
    sc = {k: wa * a.get(k, 0.0) + wb * b.get(k, 0.0) for k in keys}
    tot = sum(sc.values()) or 1.0
    best = max(sc, key=sc.get)
    return best, sc[best] / tot


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--strategy", default="w2", choices=["w2", "equal", "bt", "vote"])
    ap.add_argument("--only-new", default="", metavar="DATE")
    ap.add_argument("--report", action="store_true", help="只统计准确率，不写库")
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in (("species_ens", "TEXT"), ("species_ens_p", "REAL"),
                 ("species_ens_src", "TEXT"), ("species_ens_agree", "INTEGER")):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    q = """SELECT id,name,species_bt,species_bt_top3,species_bt_p,
                  species_alt,species_alt_p,species_alt_top3,species_ai,species_l14,
                  species_final,status,online
           FROM photos WHERE status='bird' AND online=1"""
    if args.only_new:
        q += " AND processed_at > '%s'" % args.only_new.replace("'", "")
    rows = [dict(r) for r in con.execute(q)]
    print("参与融合 %d 张（策略 %s）" % (len(rows), args.strategy))

    upd = []
    stat = Counter()
    for r in rows:
        # 按学名合并（同物异名不会互相抵消）
        bt = topk_from(r["species_bt_top3"], key="sci")
        zhmap = names_from(r["species_bt_top3"])
        if not bt and r["species_bt"]:
            bt = {"zh:" + r["species_bt"]: float(r["species_bt_p"] or 0.5)}
        f3 = topk_from(r["species_alt_top3"], key="sci")
        for k, v in names_from(r["species_alt_top3"]).items():
            zhmap.setdefault(k, v)
        if not f3 and r["species_alt"]:
            f3 = {"zh:" + r["species_alt"]: float(r["species_alt_p"] or 0.5)}

        if args.strategy == "bt":
            best, p = (max(bt, key=bt.get), max(bt.values())) if bt else (None, 0.0)
            src, agree = "birdtrace", (-1 if not f3 else 0)
        elif args.strategy == "equal":
            best, p = merge(bt, f3, 1.0, 1.0)
            src, agree = "bt+373", None
        elif args.strategy == "vote":
            a = max(bt, key=bt.get) if bt else None
            b = max(f3, key=f3.get) if f3 else None
            if a and b and a == b:
                best, p, agree = a, max(bt.get(a, 0), f3.get(a, 0)), 1
            elif a and b:
                best, p = (a, bt[a]) if bt[a] >= f3[b] else (b, f3[b])
                agree = 0
            elif a:
                best, p, agree = a, bt.get(a, 0.0), -1
            elif b:
                best, p, agree = b, f3.get(b, 0.0), -1
            else:
                best, p, agree = None, 0.0, -1
            src = "vote"
        else:  # w2
            best, p = merge(bt, f3, 2.0, 1.0)
            src, agree = "bt2+373", None

        if best is None:
            stat["无结果"] += 1
            continue

        if agree is None:
            a = max(bt, key=bt.get) if bt else None
            b = max(f3, key=f3.get) if f3 else None
            if a and b:
                agree = 1 if a == b else 0
            else:
                agree = -1

        # 学名翻译回中文；兜底键 'zh:xxx' 直接用
        if best.startswith("zh:"):
            out_name = best[3:]
        else:
            out_name = zhmap.get(best) or best

        stat["有结果"] += 1
        stat["两模型一致" if agree == 1 else ("两模型不一致" if agree == 0 else "单模型")] += 1
        upd.append((out_name, round(float(p), 4), src, agree, r["id"]))

    print("结果：%s" % dict(stat))
    if not args.report:
        con.executemany("""UPDATE photos SET species_ens=?,species_ens_p=?,
                           species_ens_src=?,species_ens_agree=? WHERE id=?""", upd)
        con.commit()
        print("写回 %d 条" % len(upd))

    # ---- 准确率评估（用人工标注做基准）----
    base = list(con.execute("""
        SELECT p.id, l.species AS human, p.species_ai, p.species_final,
               p.species_bt, p.species_alt, p.species_ens
        FROM photos p JOIN labels l ON l.photo_id=p.id
        WHERE p.status='bird' AND l.species IS NOT NULL AND l.species<>''"""))
    if base:
        print("\n=== 准确率（基准：%d 张人工标注）===" % len(base))
        for col, label in (("species_ai", "CLIP-b32"),
                           ("species_bt", "BirdTrace(中国先验)"),
                           ("species_alt", "firefly373"),
                           ("species_ens", "融合结果")):
            ok = sum(1 for r in base if r[col] and r[col] == r["human"])
            has = sum(1 for r in base if r[col])
            if has:
                print("  %-22s %3d/%3d = %5.1f%%（有结果 %d 张）"
                      % (label, ok, len(base), 100.0 * ok / len(base), has))
        # 融合在"两模型都反对人工"的样本上必然错，剔除后看真实水平
        hard = [r for r in base if r["species_ai"] != r["human"] and r["species_bt"] != r["human"]]
        print("  其中两模型都判错的难样本 %d 张（人工标注本身也可能有误，见 CHANGELOG）" % len(hard))

    print("\n=== 融合物种分布（前 20）===")
    for r in con.execute("""SELECT species_ens sp, COUNT(*) n FROM photos
                            WHERE IFNULL(species_ens,'')<>'' GROUP BY sp ORDER BY n DESC LIMIT 20"""):
        print("  %-16s %4d" % (r["sp"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

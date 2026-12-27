# -*- coding: utf-8 -*-
"""aesthetic_norm.py —— 美学分归一化（把 AI 保守的原始分拉到可用区间）

问题：
    AI 打美学分偏保守，实测 3264 张的原始分：
        均值 46.1，最高只有 75，**≥80 的 0 张**
    分布集中在 40-60（占 53%），高分端区分不出来 —— 想「挑封面」时没得挑。

做法：
    全库用常规**平均名次百分位**归一化到 0-100（同分同名次），避免并列时把中低分
    一律抬成最高名次。组内则用确定性排序取唯一名次：先按 ai_aesthetic，再用
    score_final、score、q_head 依次打破并列，最后取较小 id 优先。这样每组最多
    只有一张 100 分，重复运行/换机器结果一致；组内全同分也不会全都变成 100。

    组内相对分用于 viewer 的「组内最佳帧」（ai_aes_in_group>=100）和每组挑一张封面。

写库（新增两列，不改原始 ai_aesthetic）：
    ai_aes_norm    全库平均名次百分位 0-100（可直接排序挑封面）
    ai_aes_in_group 组内确定性排名分 0-100（每组最多一张 100，可复现）

用法：
    python aesthetic_norm.py
    python aesthetic_norm.py --report
"""
import os
import sys
import sqlite3
import argparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")


def pct_rank(vals):
    """常规平均名次百分位 0-100（同值同名次，不再取并列组最高名次）。"""
    n = len(vals)
    if n == 0:
        return {}
    if n == 1:
        return {vals[0][0]: 100.0}
    order = sorted(range(n), key=lambda i: vals[i][1])
    out = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and vals[order[j + 1]][1] == vals[order[i]][1]:
            j += 1
        avg_pos = (i + j) / 2.0
        p = avg_pos / (n - 1) * 100.0
        for k in range(i, j + 1):
            out[vals[order[k]][0]] = round(p, 1)
        i = j + 1
    return out


def _sort_num(v):
    return float(v) if v is not None else float("-inf")


def group_pct_rank(rows):
    """组内确定性排名分 0-100：唯一名次，每组最多一张 100。

    rows: dict/Row，至少含 id、ai_aesthetic、score_final、score、q_head。
    升序键 (ai_aesthetic, score_final, score, q_head, -id)，最后一名=100；
    因此同分时优先高 score_final/score/q_head，仍全同则较小 id 获胜。
    """
    n = len(rows)
    if n == 0:
        return {}
    if n == 1:
        return {rows[0]["id"]: 100.0}
    ordered = sorted(rows, key=lambda r: (
        _sort_num(r["ai_aesthetic"]),
        _sort_num(r["score_final"]),
        _sort_num(r["score"]),
        _sort_num(r["q_head"]),
        -int(r["id"]),
    ))
    return {r["id"]: round(k / (n - 1) * 100.0, 1) for k, r in enumerate(ordered)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c in ("ai_aes_norm", "ai_aes_in_group"):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s REAL" % c)
    con.commit()

    rows = [dict(r) for r in con.execute("""
        SELECT id, group_id, ai_aesthetic, score, score_final, q_head
        FROM photos
        WHERE online=1 AND status='bird' AND ai_aesthetic IS NOT NULL""")]
    print("参与归一化 %d 张" % len(rows))
    if not rows:
        con.close()
        return

    if a.report:
        raw = [r["ai_aesthetic"] for r in rows]
        print("\n原始分：均值 %.1f 最高 %.0f 最低 %.0f" % (
            sum(raw) / len(raw), max(raw), min(raw)))
        for lo in (0, 20, 40, 60, 80):
            print("  ≥%d: %d 张" % (lo, sum(1 for x in raw if x >= lo)))
        con.close()
        return

    # 1) 全库百分位
    all_pairs = [(r["id"], r["ai_aesthetic"]) for r in rows]
    gnorm = pct_rank(all_pairs)
    upd = [(gnorm[r["id"]], None, r["id"]) for r in rows]

    # 2) 组内确定性排名（同分用次级指标和 id 打破并列）
    from collections import defaultdict
    byg = defaultdict(list)
    for r in rows:
        if r["group_id"] is not None:
            byg[r["group_id"]].append(r)
    in_group = {}
    for gid, grp in byg.items():
        in_group.update(group_pct_rank(grp))

    upd = [(gnorm[r["id"]], in_group.get(r["id"]), r["id"]) for r in rows]
    con.executemany("UPDATE photos SET ai_aes_norm=?, ai_aes_in_group=? WHERE id=?", upd)
    con.commit()

    raw = [r["ai_aesthetic"] for r in rows]
    nrm = [gnorm[r["id"]] for r in rows]
    print("原始分  均值 %.1f  最高 %.0f" % (sum(raw) / len(raw), max(raw)))
    print("归一化  均值 %.1f  最高 %.0f" % (sum(nrm) / len(nrm), max(nrm)))

    print("\n=== 归一化后分布 ===")
    buckets = {}
    for x in nrm:
        b = int(x // 10) * 10
        buckets[b] = buckets.get(b, 0) + 1
    for b in sorted(buckets):
        bar = "#" * min(60, buckets[b] // 12)
        print("  %3d-%3d  %5d  %s" % (b, b + 9, buckets[b], bar))

    # 各档对应多少张（告诉用户能挑多少）
    print("\n=== 可用于「挑封面」的数量 ===")
    for lo, lab in ((95, "Top 5%"), (90, "Top 10%"), (80, "Top 20%"), (50, "一半以上")):
        n = sum(1 for x in nrm if x >= lo)
        print("  归一化≥%-3d (%s)  %5d 张" % (lo, lab, n))

    print("\n=== 组内最佳帧（每组 ai_aes_in_group=100 的） ===")
    n_best = con.execute("""SELECT COUNT(*) FROM photos
                            WHERE online=1 AND status='bird' AND group_id IS NOT NULL
                              AND ai_aesthetic IS NOT NULL AND ai_aes_in_group>=100""").fetchone()[0]
    print("  %d 张（每组最多一张；可直接作为该组的代表帧）" % n_best)
    con.close()


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""group_audit.py —— 连拍分组质量审计与修复

为什么必须做（v3.0.0 实测发现）：
    `group` 步骤按「时间间隔 ≤3 秒」分组，完全没有考虑**空间位置**。
    结果：同一秒内画面上有多只鸟（或镜头平移）时，不同目标被分进同一组。

    实测证据（G15，36 张，时间跨度仅 0.2 分钟）：
        检测框中心在 (2251,3704) / (2824,1758) / (4358,3643) / (3326,3140)
        跨越原图 5760x3840 的大半个画面 —— 明显不是同一只鸟。
        组内 species_ens 出现 8 个不同物种名。

    G15 这种组会让后续「组级 AI 裁决」的前提失效：
    拿 5 张不同鸟的照片一起送模型，判出什么都不奇怪。

    全库有 51 个组「组内物种名 > 3 种」，都需要审计。

修复思路：
    在时间分组的基础上，加**空间聚类**：
      · 组内按检测框中心做 DBSCAN 式聚类（半径 = 画面宽度的 X%）
      · 每个空间簇再按时间连续性细分
      · 产生新的小组，写回 group_id（保留原组号在 group_id_orig 便于回滚）

用法：
    python group_audit.py --report           # 只看问题有多严重
    python group_audit.py --fix              # 执行拆分（会先备份）
    python group_audit.py --fix --radius 0.12 --dry-run
"""
import os
import sys
import json
import math
import sqlite3
import argparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

# 空间聚类半径：以原图宽度的比例表示。0.12 = 12% 画面宽
DEFAULT_RADIUS = 0.12
# 同簇内允许的最大时间间隔（秒）
MAX_GAP_S = 6.0
# 最小成组张数：拆出来的子簇小于这个数，就并入最近的大簇（避免碎成单张）
MIN_CLUSTER = 2


def parse_shot(s):
    """2026:12:08 12:30:13 -> 秒数"""
    from datetime import datetime
    try:
        return datetime.strptime(s[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except (ValueError, TypeError):
        return None


def box_center(row):
    try:
        b = json.loads(row["box"])
        return ((b[0] + b[2]) / 2.0, (b[1] + b[3]) / 2.0)
    except (TypeError, ValueError, KeyError):
        return None


def audit(con, verbose=True):
    """找出「组内物种名太杂」或「空间跨度太大」的组"""
    rows = [dict(r) for r in con.execute("""
        SELECT group_id g, COUNT(*) n,
               COUNT(DISTINCT species_ens) k_ens,
               COUNT(DISTINCT species_bt) k_bt,
               MIN(shot_at) t0, MAX(shot_at) t1,
               MIN(substr(shot_at,12,8)) ts0, MAX(substr(shot_at,12,8)) ts1
        FROM photos
        WHERE group_id IS NOT NULL AND online=1 AND status='bird'
          AND box IS NOT NULL
        GROUP BY g
        HAVING n >= 2
        ORDER BY k_ens DESC, n DESC""")]

    problem = []
    for r in rows:
        gid = r["g"]
        members = [dict(x) for x in con.execute("""
            SELECT id, name, box, W, H, shot_at, species_ens
            FROM photos WHERE group_id=? AND online=1 AND status='bird'
              AND box IS NOT NULL""", (gid,))]
        if len(members) < 2:
            continue
        # 空间跨度：所有框中心两两最大距离 / 画面对角
        cs = [(box_center(m), m) for m in members]
        cs = [(c, m) for c, m in cs if c]
        if len(cs) < 2:
            continue
        W = max((m["W"] or 1) for m in members)
        H = max((m["H"] or 1) for m in members)
        diag = math.hypot(W, H)
        maxd = 0.0
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                d = math.hypot(cs[i][0][0] - cs[j][0][0], cs[i][0][1] - cs[j][0][1])
                maxd = max(maxd, d)
        span = maxd / diag if diag else 0

        if r["k_ens"] > 3 or span > 0.35:
            problem.append({
                "gid": gid, "n": r["n"], "k_ens": r["k_ens"], "k_bt": r["k_bt"],
                "span": round(span, 3), "span_px": int(maxd),
                "t0": r["t0"], "t1": r["t1"],
            })
    if verbose:
        print("=== 分组质量审计 ===")
        print("总组数 %d，疑似坏组 %d（%.0f%%）"
              % (len(rows), len(problem),
                 100.0 * len(problem) / max(1, len(rows))))
        print()
        print("%-6s %5s %6s %6s %8s  %s"
              % ("组", "张数", "物种名", "BT名", "空间跨度", "时间"))
        print("-" * 70)
        for p in problem[: a_limit(verbose)]:
            print("%-6s %5d %6d %6d %7.0f%%  %s ~ %s"
                  % ("G%d" % p["gid"], p["n"], p["k_ens"], p["k_bt"],
                     p["span"] * 100, (p["t0"] or "")[11:19], (p["t1"] or "")[11:19]))
        if len(problem) > 20:
            print("... 共 %d 组" % len(problem))
    return problem


_LIMIT = 20


def a_limit(_v):
    return _LIMIT


def spatial_clusters(members, radius_ratio):
    """按框中心做单链聚类（类似 DBSCAN，eps 用画面宽比例）"""
    W = max((m["W"] or 1) for m in members)
    eps = W * radius_ratio
    pts = []
    for m in members:
        c = box_center(m)
        pts.append((m, c))
    n = len(pts)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for i in range(n):
        if pts[i][1] is None:
            continue
        for j in range(i + 1, n):
            if pts[j][1] is None:
                continue
            d = math.hypot(pts[i][1][0] - pts[j][1][0], pts[i][1][1] - pts[j][1][1])
            if d <= eps:
                union(i, j)

    groups = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(pts[i][0])
    return list(groups.values())


def time_split(members, max_gap):
    """簇内按时间连续性再切"""
    ms = sorted(members, key=lambda m: m["shot_at"] or "")
    out, cur = [], []
    last = None
    for m in ms:
        t = parse_shot(m["shot_at"])
        if last is not None and t is not None and (t - last) > max_gap:
            out.append(cur)
            cur = []
        cur.append(m)
        last = t if t is not None else last
    if cur:
        out.append(cur)
    return out


def merge_tiny(subs, min_size):
    """把小于 min_size 的子簇并入几何中心最近的大簇"""
    if len(subs) <= 1:
        return subs
    big = [s for s in subs if len(s) >= min_size]
    tiny = [s for s in subs if len(s) < min_size]
    if not big:
        # 全都小 → 不拆，退回一个整体
        out = []
        for s in subs:
            out.extend(s)
        return [out] if out else subs

    def centroid(sub):
        pts = [box_center(m) for m in sub]
        pts = [p for p in pts if p]
        if not pts:
            return None
        return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))

    bigc = [(s, centroid(s)) for s in big]
    for t in tiny:
        tc = centroid(t)
        if tc is None:
            big[0].extend(t)
            continue
        best, bd = None, None
        for s, c in bigc:
            if c is None:
                continue
            d = math.hypot(c[0] - tc[0], c[1] - tc[1])
            if bd is None or d < bd:
                best, bd = s, d
        if best is not None:
            best.extend(t)
        else:
            big[0].extend(t)
    return big


def fix(con, radius, max_gap, dry_run=False, limit=0):
    ensure_col = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    if "group_id_orig" not in ensure_col and not dry_run:
        con.execute("ALTER TABLE photos ADD COLUMN group_id_orig INTEGER")
        con.execute("UPDATE photos SET group_id_orig=group_id WHERE group_id_orig IS NULL")
        con.commit()

    problem = audit(con, verbose=False)
    if limit:
        problem = problem[:limit]
    print("\n=== 开始拆分 %d 组（半径 %.0f%% 画面宽，间隔 %.0fs）==="
          % (len(problem), radius * 100, max_gap))
    if dry_run:
        print("[dry-run] 不写库\n")

    next_gid = con.execute("SELECT COALESCE(MAX(group_id),0)+1 FROM photos").fetchone()[0]
    n_split = n_new = 0
    for p in problem:
        gid = p["gid"]
        members = [dict(x) for x in con.execute("""
            SELECT id, name, box, W, H, shot_at, species_ens, score
            FROM photos WHERE group_id=? AND online=1 AND status='bird'
              AND box IS NOT NULL""", (gid,))]
        if len(members) < 2:
            continue
        clusters = spatial_clusters(members, radius)
        subs = []
        for c in clusters:
            subs.extend(time_split(c, max_gap))
        # 只有一个子簇 → 不用拆
        if len(subs) <= 1:
            continue

        # 碎簇合并：小于 MIN_CLUSTER 的子簇并入「几何中心最近」的大簇，
        # 否则拆出大量单张组，反而更乱。
        subs = merge_tiny(subs, MIN_CLUSTER)
        if len(subs) <= 1:
            continue
        n_split += 1
        # 第一个子簇保留原组号，其余分配新号
        desc = []
        for k, sub in enumerate(subs):
            if k == 0:
                newg = gid
            else:
                newg = next_gid
                next_gid += 1
                n_new += 1
            desc.append((newg, len(sub)))
            if not dry_run and newg != gid:
                con.execute("UPDATE photos SET group_id=? WHERE id IN (%s)"
                            % ",".join(str(m["id"]) for m in sub), (newg,))
        print("  G%-4d %2d 张 → %d 组 %s"
              % (gid, len(members), len(subs),
                 " ".join("G%d(%d)" % (g, n) for g, n in desc)))

    if not dry_run:
        con.commit()
        print("\n拆分 %d 组，产生 %d 个新组" % (n_split, n_new))
        print("回滚：UPDATE photos SET group_id=group_id_orig "
              "WHERE group_id_orig IS NOT NULL")
    else:
        print("\n[dry-run] 会拆 %d 组" % n_split)
    return n_split


def main():
    global _LIMIT
    ap = argparse.ArgumentParser(description="连拍分组质量审计与修复")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--fix", action="store_true")
    ap.add_argument("--radius", type=float, default=DEFAULT_RADIUS)
    ap.add_argument("--max-gap", type=float, default=MAX_GAP_S)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--show", type=int, default=20)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    _LIMIT = a.show

    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    if a.fix:
        fix(con, a.radius, a.max_gap, a.dry_run, a.limit)
    else:
        audit(con, True)
    con.close()


if __name__ == "__main__":
    main()

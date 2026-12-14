# -*- coding: utf-8 -*-
"""CLIP 物种结果组内投票校正

同一连拍组（≤3 秒）基本是同一只鸟，但 CLIP 单帧噪声大（同组会出现绿鹭/夜鹭/中白鹭乱跳）。
做法：
  1. 组内按物种累加概率做加权投票
  2. 票数占比 >= --thresh 的，全组统一为该物种（置信度取组内均值）
  3. 否则保留单帧原结果（组内可能真有多只鸟）

用法：python group_vote.py [--thresh 0.6] [--dry-run]
"""
import os, sys, json, sqlite3, argparse
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--thresh", type=float, default=0.55, help="全组统一门槛")
    ap.add_argument("--weak", type=float, default=0.35, help="低可信统一门槛")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = [r[1] for r in con.execute("PRAGMA table_info(photos)")]
    if "species_src" not in cols:
        con.execute("ALTER TABLE photos ADD COLUMN species_src TEXT")
        con.commit()

    rows = [dict(r) for r in con.execute("""
        SELECT id, group_id, species_ai, species_p, species_top3
        FROM photos
        WHERE online=1 AND status='bird' AND species_ai IS NOT NULL
          AND species_ai NOT IN ('识别失败')
    """)]
    print("参与投票 %d 张" % len(rows))

    byg = defaultdict(list)
    solo = []
    for r in rows:
        if r["group_id"] is None:
            solo.append(r)
        else:
            byg[r["group_id"]].append(r)

    upd, kept, mixed = [], 0, 0
    for gid, grp in sorted(byg.items()):
        votes = defaultdict(float)
        cnt = defaultdict(int)
        for r in grp:
            votes[r["species_ai"]] += float(r["species_p"] or 0)
            cnt[r["species_ai"]] += 1
        n = len(grp)
        top = max(votes, key=votes.get)
        share = cnt[top] / n
        ps = [float(r["species_p"] or 0) for r in grp if r["species_ai"] == top]
        avgp = sum(ps) / len(ps)
        if share >= args.thresh:
            for r in grp:
                upd.append((top, round(avgp, 4), "group", r["id"]))
        elif share >= args.weak:
            # 相对多数但不够强：统一但标记低可信
            for r in grp:
                upd.append((top, round(avgp * 0.8, 4), "group_weak", r["id"]))
        else:
            mixed += 1
            for r in grp:
                upd.append((r["species_ai"], r["species_p"], "frame", r["id"]))
        kept += 1

    for r in solo:
        upd.append((r["species_ai"], r["species_p"], "frame", r["id"]))

    print("组数 %d（一致 %d，混杂 %d），单帧 %d" % (len(byg), len(byg) - mixed, mixed, len(solo)))
    if args.dry_run:
        print("--- 组投票结果（前 25 组）---")
        for gid, grp in sorted(byg.items())[:25]:
            votes = defaultdict(int)
            for r in grp:
                votes[r["species_ai"]] += 1
            top = max(votes, key=votes.get)
            print("  G%03d n=%2d %-12s %d/%d  %s" % (gid, len(grp), top, votes[top], len(grp),
                  dict(votes) if len(votes) > 1 else ""))
        con.close()
        return

    con.executemany("UPDATE photos SET species_ai=?, species_p=?, species_src=? WHERE id=?", upd)
    con.commit()
    print("写回 %d 条" % len(upd))
    for r in con.execute("""SELECT species_ai, COUNT(*) n FROM photos
                            WHERE online=1 AND status='bird' AND species_ai IS NOT NULL
                            GROUP BY species_ai ORDER BY n DESC"""):
        print("  %-14s %4d" % (r["species_ai"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

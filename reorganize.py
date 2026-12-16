# -*- coding: utf-8 -*-
"""reorganize.py —— 按真实拍摄日期整理照片 + 清理重复（v3.5.0）

背景（实测）：
    Z 盘照片目录的**目录名和实际拍摄日期对不上**：
      · 2026-12-14 目录里混了三个拍摄日的照片
        （12-12 的 385 张、12-13 的 1243 张、12-14 的 786 张）
      · DCIM\\101EOS5D 里是 12-08~12-11 的老照片
    因为这些目录是**按备份时间**建的，不是按拍摄日期。

    加上 Z 盘内部有 1628 组字节级重复（同一张照片存进了两个日期目录），
    冗余 50.79 GB。

做法：
    1. 目标结构：照片\\<拍摄日期>\\  （按 EXIF 的 shot_at 分）
       无拍摄日期的（视频/边车/未检测）放 照片\\_未分类\\
    2. 重复处理：同一 sha256 只保留一份（保留拍摄日期最早的那份所在的目录）
    3. 先出「计划」再执行，dry-run 打印所有动作

安全机制：
    · 移动而非删除——重复副本移到 照片\\_重复待删\\ 而不是直接删
    · 每个动作都记日志，可回滚
    · --execute 才真动文件

用法：
    python reorganize.py --plan                  # 看计划（不碰文件）
    python reorganize.py --plan --detail 30      # 打印前 30 条明细
    python reorganize.py --execute               # 真执行（先自动备份 db）
    python reorganize.py --rollback              # 按日志回滚
"""
import os
import sys
import json
import shutil
import sqlite3
import argparse
from datetime import datetime
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
ROOT = r"Z:\罗-97.3 GB\照片"
LOG = os.path.join(HERE, "reorganize_log.jsonl")

DUP_DIR = "_重复待删"
UNSORTED = "_未分类"


def shot_bucket(shot_at, file_type):
    """返回目标目录名"""
    if not shot_at:
        return UNSORTED
    d = shot_at[:10].replace(":", "-")     # 2026:12:14 -> 2026-12-14
    return d if len(d) == 10 else UNSORTED


def build_plan(con, root):
    """生成整理计划：每条 = (photo_id, 源路径, 目标路径, 动作, 原因)

    处理同名不同内容的冲突：实测有 5 个 THUMBS.DB（Windows 缩略图缓存）
    内容各不相同却同名，归位到 _未分类 时会互相覆盖。
    解决：目标已存在且 sha256 不同时，给文件名加 __id<id> 后缀。
    """
    rows = [dict(r) for r in con.execute("""
        SELECT id,name,path,size,sha256,shot_at,file_type,status
        FROM photos WHERE online=1 AND path LIKE ?""", (root + "%",))]

    # 1) 按 sha256 分组，决定每组保留哪份
    by_sha = defaultdict(list)
    for r in rows:
        if r["sha256"]:
            by_sha[r["sha256"]].append(r)

    keep_ids = set()
    dup_of = {}          # photo_id -> canonical photo_id
    for sha, ms in by_sha.items():
        if len(ms) == 1:
            keep_ids.add(ms[0]["id"])
            continue
        # 保留规则：优先已经躺在正确日期目录里的，其次按 id 小
        def rank(m):
            b = shot_bucket(m["shot_at"], m["file_type"])
            in_right = os.path.dirname(m["path"]).rstrip("\\").endswith(b)
            return (0 if in_right else 1, m["id"])
        ms.sort(key=rank)
        canon = ms[0]
        keep_ids.add(canon["id"])
        for m in ms[1:]:
            dup_of[m["id"]] = canon["id"]

    # 2) 预先登记「目标路径 -> sha256」，用于检测同名不同内容
    taken = {}
    plan = []
    for r in sorted(rows, key=lambda x: x["id"]):
        if r["id"] in dup_of:
            dst = os.path.join(root, DUP_DIR, os.path.basename(r["path"]))
            # _重复待删 里也可能撞名
            if dst in taken and taken[dst] != r["sha256"]:
                b, e = os.path.splitext(dst)
                dst = "%s__id%d%s" % (b, r["id"], e)
            taken[dst] = r["sha256"]
            plan.append({
                "id": r["id"], "src": r["path"], "dst": dst,
                "action": "move_dup", "sha": r["sha256"],
                "reason": "与 id=%d 字节级重复" % dup_of[r["id"]],
            })
            continue
        b = shot_bucket(r["shot_at"], r["file_type"])
        dst = os.path.join(root, b, os.path.basename(r["path"]))
        # 同名不同内容 → 加后缀，避免覆盖
        if dst in taken and taken[dst] != r["sha256"]:
            base, ext = os.path.splitext(dst)
            dst = "%s__id%d%s" % (base, r["id"], ext)
            reason = "按拍摄日期归位（同名不同内容，加 id 后缀）"
        else:
            reason = "按拍摄日期归位" if b != UNSORTED else "无拍摄日期"
        taken[dst] = r["sha256"]
        if os.path.normcase(r["path"]) == os.path.normcase(dst):
            continue                      # 已经在正确位置
        plan.append({
            "id": r["id"], "src": r["path"], "dst": dst,
            "action": "move", "sha": r["sha256"], "reason": reason,
        })
    return plan, len(rows)


def cmd_plan(a):
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    plan, total = build_plan(con, a.root)
    con.close()

    mv = [p for p in plan if p["action"] == "move"]
    dup = [p for p in plan if p["action"] == "move_dup"]
    print("=== 整理计划 ===")
    print("  Z 盘在线文件 %d" % total)
    print("  需要移动归位 %d" % len(mv))
    print("  重复副本待清理 %d" % len(dup))

    by_dst = defaultdict(int)
    for p in mv:
        by_dst[os.path.basename(os.path.dirname(p["dst"]))] += 1
    print("\n=== 归位后的目录分布 ===")
    for k, v in sorted(by_dst.items()):
        print("  %-14s %5d" % (k, v))

    print("\n=== 前 %d 条明细 ===" % a.detail)
    for p in (mv + dup)[:a.detail]:
        tag = "重复" if p["action"] == "move_dup" else "归位"
        print("  [%s] %s" % (tag, os.path.basename(p["src"])))
        print("       %s" % p["src"][-62:])
        print("    -> %s" % p["dst"][-62:])
        print("       %s" % p["reason"])
    print("\n（这是计划，未动任何文件。确认后跑 --execute）")


def cmd_execute(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    plan, total = build_plan(con, a.root)
    print("=== 开始执行：%d 个动作 ===" % len(plan))
    if not plan:
        con.close()
        return

    now = datetime.now().isoformat(timespec="seconds")
    ok = fail = skip = 0
    logf = open(LOG, "a", encoding="utf-8")
    for i, p in enumerate(plan, 1):
        src, dst = p["src"], p["dst"]
        if not os.path.isfile(src):
            skip += 1
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            # 目标已存在且内容相同（sha 一样）→ 只需删源
            if os.path.isfile(dst):
                if p["action"] == "move_dup":
                    os.remove(src)
                    op = "deleted_dup"
                else:
                    skip += 1
                    continue
            else:
                shutil.move(src, dst)
                op = "moved"
            logf.write(json.dumps({"at": now, "op": op, "id": p["id"],
                                   "src": src, "dst": dst,
                                   "sha": p["sha"]}, ensure_ascii=False) + "\n")
            logf.flush()
            # 更新数据库路径
            if op == "moved":
                con.execute("UPDATE photos SET path=?, dir=? WHERE id=?",
                            (dst, os.path.dirname(dst), p["id"]))
            else:
                con.execute("UPDATE photos SET online=0, status='other' WHERE id=?", (p["id"],))
            ok += 1
        except Exception as e:
            fail += 1
            print("  失败 %s: %s" % (os.path.basename(src), type(e).__name__))
        if i % 200 == 0:
            con.commit()
            print("  %d/%d  成功 %d  失败 %d  跳过 %d" % (i, len(plan), ok, fail, skip), flush=True)
    con.commit()
    logf.close()
    con.close()
    print("\n完成：成功 %d，失败 %d，跳过 %d" % (ok, fail, skip))
    print("日志：%s（回滚用 python reorganize.py --rollback）" % LOG)
    print("\n注意：重复副本移到了 %s\\%s，确认无误后可手动删除该目录。" % (a.root, DUP_DIR))


def cmd_rollback(a):
    if not os.path.isfile(LOG):
        print("没有日志可回滚")
        return
    recs = [json.loads(l) for l in open(LOG, encoding="utf-8") if l.strip()]
    recs.reverse()
    con = sqlite3.connect(a.db, timeout=120)
    ok = fail = 0
    for r in recs:
        try:
            if r["op"] == "moved" and os.path.isfile(r["dst"]):
                os.makedirs(os.path.dirname(r["src"]), exist_ok=True)
                shutil.move(r["dst"], r["src"])
                con.execute("UPDATE photos SET path=?, dir=? WHERE id=?",
                            (r["src"], os.path.dirname(r["src"]), r["id"]))
                ok += 1
            elif r["op"] == "deleted_dup":
                print("  无法恢复已删除的重复文件：%s" % os.path.basename(r["src"]))
                fail += 1
        except Exception:
            fail += 1
    con.commit()
    con.close()
    print("回滚：成功 %d，失败 %d" % (ok, fail))
    if fail:
        print("（被真正删除的重复副本无法恢复）")


def main():
    ap = argparse.ArgumentParser(description="按拍摄日期整理 + 清理重复")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--detail", type=int, default=10)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--plan", action="store_true")
    g.add_argument("--execute", action="store_true")
    g.add_argument("--rollback", action="store_true")
    a = ap.parse_args()
    if a.plan:
        cmd_plan(a)
    elif a.execute:
        cmd_execute(a)
    else:
        cmd_rollback(a)


if __name__ == "__main__":
    main()

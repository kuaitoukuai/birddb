# -*- coding: utf-8 -*-
"""dup_analyze.py —— 重复照片分析与去重建议

背景：
    Z 盘照片目录里发现同一批照片存在多份副本：
      · 2026-12-12/13/14/15  是按日期的备份
      · DCIM\\101EOS5D      是相机原始目录结构的另一份
    实测 1629 个文件名有 2 份副本（涉及 3261 个文件）。
    但「同名」不等于「内容相同」——必须用哈希确认。

三种重复口径（从严到宽）：
    L1 字节级   sha256 相同          → 完全相同，可安全删除副本
    L2 同名同大  name + size 相同     → 高度疑似，等哈希确认
    L3 近似     phash 汉明距离 <= 阈值 → 同一画面的不同压缩/裁切

输出：
    dup_report  表（每组重复一行：canonical + 各副本）
    终端报告 + 可选 CSV

用法：
    python dup_analyze.py --report              # 只看现状
    python dup_analyze.py --scan                # 建 dup_report 表
    python dup_analyze.py --scan --csv          # 同时导出 CSV
    python dup_analyze.py --plan                # 生成删除建议（不执行）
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

# 目录优先级：数字越小越「应该保留」
# 原则：保留日期目录（有组织），DCIM 是原始拷贝
KEEP_PRIORITY = [
    ("2026-12-15", 0), ("2026-12-14", 1), ("2026-12-13", 2), ("2026-12-12", 3),
    ("DCIM", 9),
]


def keep_rank(path):
    """返回 (优先级, 是否在 I 盘)。越小越该保留"""
    p = path or ""
    if p.upper().startswith("I:"):
        return (-1, "I盘")          # I 盘是相机原始卡，最优先
    for key, rank in KEEP_PRIORITY:
        if key in p:
            return (rank, key)
    return (5, "其他")


def ensure_table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS dup_report(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        level TEXT,              -- sha256 / name_size / phash
        key TEXT,                -- 重复键
        n INTEGER,               -- 副本数
        canonical_id INTEGER,    -- 建议保留的 photo id
        canonical_path TEXT,
        dup_ids TEXT,            -- 可删的 photo id（JSON）
        dup_paths TEXT,
        total_bytes INTEGER,     -- 冗余占用（可删部分）
        created_at TEXT)""")
    con.commit()


def zdir(path):
    """把路径归到「位置桶」，用于判断重复发生在盘内还是跨盘"""
    p = path or ""
    u = p.upper()
    if u.startswith("I:"):
        return "I盘"
    if "2026-12-12" in p:
        return "Z-1212"
    if "2026-12-13" in p:
        return "Z-1213"
    if "2026-12-14" in p:
        return "Z-1214"
    if "2026-12-15" in p:
        return "Z-1215"
    if "DCIM" in u:
        return "Z-DCIM"
    if u.startswith("Z:"):
        return "Z-其他"
    return "其他"


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    n = con.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0]
    nh = con.execute("""SELECT COUNT(*) FROM photos WHERE online=1
                        AND length(IFNULL(sha256,''))=64""").fetchone()[0]
    print("=== 现状 ===")
    print("  在线记录 %d，已算 sha256 %d（%.1f%%）" % (n, nh, 100.0 * nh / max(1, n)))

    print("\n=== L1 字节级重复（sha256 相同）===")
    rows = list(con.execute("""SELECT sha256 s, COUNT(*) c FROM photos
                               WHERE length(IFNULL(sha256,''))=64
                               GROUP BY s HAVING c>1 ORDER BY c DESC"""))
    if not rows:
        print("  ✓ 无")
        con.close()
        return
    print("  %d 组，多出 %d 份副本" % (len(rows), sum(r["c"] - 1 for r in rows)))

    # 按位置组合分类（修：原来只判 I/Z 前缀，漏掉了「Z 盘内部不同目录」的重复）
    groups = defaultdict(list)
    for r in con.execute("""SELECT id,name,path,size,sha256 FROM photos
                            WHERE online=1 AND length(IFNULL(sha256,''))=64"""):
        groups[r["sha256"]].append(dict(r))
    kinds = defaultdict(lambda: [0, 0])
    for k, v in groups.items():
        if len(v) < 2:
            continue
        sig = tuple(sorted(zdir(m["path"]) for m in v))
        kinds[sig][0] += 1
        kinds[sig][1] += sum(m["size"] or 0 for m in v[1:])

    print("\n=== 重复组构成（按位置组合）===")
    for sig, (cnt, b) in sorted(kinds.items(), key=lambda x: -x[1][0]):
        print("  %-44s %5d 组  冗余 %7.2f GB" % (" + ".join(sig), cnt, b / 1073741824))

    # 盘内冗余：同一块盘上有 >=2 份就算（不管组里有没有别的盘）
    # 之前错在「整组是否同盘」——像 I盘+Z-1213+Z-1214 这种，Z 盘内部其实就有 2 份
    z_inner = z_inner_b = i_inner = i_inner_b = 0
    for k, v in groups.items():
        if len(v) < 2:
            continue
        for prefix, tag in (("Z:", "z"), ("I:", "i")):
            copies = [m for m in v if (m["path"] or "").upper().startswith(prefix)]
            if len(copies) >= 2:
                extra = sum(m["size"] or 0 for m in copies[1:])
                if tag == "z":
                    z_inner += 1
                    z_inner_b += extra
                else:
                    i_inner += 1
                    i_inner_b += extra

    print("\n=== 盘内冗余（同盘 >=2 份）===")
    print("  Z 盘内部重复 %5d 组，冗余 %.2f GB  ← 这是真冗余" % (z_inner, z_inner_b / 1073741824))
    print("  I 盘内部重复 %5d 组，冗余 %.2f GB" % (i_inner, i_inner_b / 1073741824))
    print("\n  说明：跨盘（I↔Z）不算冗余，那是备份关系。")
    print("        真正的浪费是「同一块盘的不同目录里存了同一张照片」。")

    print("\n=== 按目录文件数 ===")
    for r in con.execute("""SELECT dir, COUNT(*) c FROM photos
                            WHERE online=1 GROUP BY dir ORDER BY c DESC LIMIT 8"""):
        print("  %-58s %5d" % (r["dir"][-56:], r["c"]))
    con.close()


def cmd_scan(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    ensure_table(con)
    con.execute("DELETE FROM dup_report")
    con.commit()

    import time
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    n_groups = n_dups = 0
    total_bytes = 0

    def pick_canonical(members):
        """选该保留的那份：I盘 > 日期目录 > 编号小"""
        return min(members, key=lambda m: (keep_rank(m["path"])[0], m["id"]))

    # ---- L1 字节级 ----
    print("=== 扫描 L1（sha256 字节级）===")
    groups = defaultdict(list)
    for r in con.execute("""SELECT id,path,name,size,sha256 FROM photos
                            WHERE online=1 AND length(IFNULL(sha256,''))=64"""):
        groups[r["sha256"]].append(dict(r))
    import json
    for key, ms in groups.items():
        if len(ms) < 2:
            continue
        canon = pick_canonical(ms)
        dups = [m for m in ms if m["id"] != canon["id"]]
        red = sum(m["size"] or 0 for m in dups)
        con.execute("""INSERT INTO dup_report
            (level,key,n,canonical_id,canonical_path,dup_ids,dup_paths,total_bytes,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
                    ("sha256", key, len(ms), canon["id"], canon["path"],
                     json.dumps([m["id"] for m in dups]),
                     json.dumps([m["path"] for m in dups], ensure_ascii=False),
                     red, now))
        n_groups += 1
        n_dups += len(dups)
        total_bytes += red
    con.commit()
    print("  %d 组，多出 %d 份，冗余 %.2f GB" % (n_groups, n_dups, total_bytes / 1073741824))

    # ---- L2 同名同大（排除已在 L1 里的）----
    print("\n=== 扫描 L2（同名同大小，排除已按字节确认的）===")
    l1_keys = {r[0] for r in con.execute("SELECT key FROM dup_report WHERE level='sha256'")}
    groups2 = defaultdict(list)
    for r in con.execute("""SELECT id,path,name,size,sha256 FROM photos
                            WHERE online=1 AND size IS NOT NULL"""):
        groups2[(r["name"].upper(), r["size"])].append(dict(r))
    g2 = d2 = b2 = 0
    for key, ms in groups2.items():
        if len(ms) < 2:
            continue
        # 已经按 sha256 确认过就跳过
        shas = {m["sha256"] for m in ms if m["sha256"]}
        if len(shas) == 1 and len(ms) == 2:
            continue
        canon = pick_canonical(ms)
        dups = [m for m in ms if m["id"] != canon["id"]]
        red = sum(m["size"] or 0 for m in dups)
        con.execute("""INSERT INTO dup_report
            (level,key,n,canonical_id,canonical_path,dup_ids,dup_paths,total_bytes,created_at)
            VALUES(?,?,?,?,?,?,?,?,?)""",
                    ("name_size", "%s|%s" % key, len(ms), canon["id"], canon["path"],
                     json.dumps([m["id"] for m in dups]),
                     json.dumps([m["path"] for m in dups], ensure_ascii=False),
                     red, now))
        g2 += 1
        d2 += len(dups)
        b2 += red
    con.commit()
    print("  %d 组，多出 %d 份，冗余 %.2f GB" % (g2, d2, b2 / 1073741824))

    tot_g = n_groups + g2
    tot_d = n_dups + d2
    tot_b = total_bytes + b2
    print("\n" + "=" * 66)
    print("合计：%d 组重复，%d 份副本，冗余 %.2f GB" % (tot_g, tot_d, tot_b / 1073741824))
    print("（冗余 = 删掉副本能省的空间）")

    if a.csv:
        out = os.path.join(HERE, "重复照片清单_%s.csv" % time.strftime("%Y%m%d"))
        with open(out, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["级别", "重复键", "副本数", "保留路径", "可删路径", "冗余MB"])
            for r in con.execute("SELECT * FROM dup_report ORDER BY total_bytes DESC"):
                w.writerow([r["level"], r["key"][:40], r["n"], r["canonical_path"],
                            " | ".join(json.loads(r["dup_paths"])),
                            round((r["total_bytes"] or 0) / 1048576, 1)])
        print("已导出：%s" % out)
    con.close()


def cmd_plan(a):
    """生成删除建议（只打印，不执行）"""
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    import json
    rows = list(con.execute("SELECT * FROM dup_report ORDER BY level, total_bytes DESC"))
    if not rows:
        print("dup_report 为空，先跑 --scan")
        con.close()
        return
    print("=== 删除建议（仅 L1 字节级重复可安全删）===")
    l1 = [r for r in rows if r["level"] == "sha256"]
    l2 = [r for r in rows if r["level"] == "name_size"]
    print("  L1 字节级：%d 组，可安全删除" % len(l1))
    print("  L2 同名同大：%d 组，**需先算哈希确认再删**" % len(l2))
    print()
    print("=== L1 前 10 组 ===")
    for r in l1[:10]:
        paths = json.loads(r["dup_paths"])
        print("  保留 %s" % r["canonical_path"][-60:])
        for p in paths:
            print("    删 %s" % p[-60:])
        print("    省 %.1f MB" % ((r["total_bytes"] or 0) / 1048576))
    print()
    tot = sum(r["total_bytes"] or 0 for r in l1)
    print("L1 全部删除可省 %.2f GB" % (tot / 1073741824))
    print("\n**执行前务必人工抽查**。删除脚本尚未实现（避免误删）。")
    con.close()


def main():
    ap = argparse.ArgumentParser(description="重复照片分析")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)
    p = sub.add_parser("scan")
    p.add_argument("--csv", action="store_true")
    p.set_defaults(func=cmd_scan)
    p = sub.add_parser("plan"); p.set_defaults(func=cmd_plan)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

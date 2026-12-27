# -*- coding: utf-8 -*-
"""db_optimize.py —— 数据库索引与查询优化（P1-4 / P1-5）

问题（实测）：
    viewer 的 _build_where 里大量用 substr(shot_at,1,10)、IFNULL(col,'')<>''，
    这些表达式用不上索引。6913 行时还看不出来，但每次 /api/list 都要
    COUNT(*) + LEFT JOIN labels + 4 个 50+ 列 SELECT。

做法：
    1. 加 shot_date 生成列（把 substr(shot_at,1,10) 物化）+ 索引
    2. 给高频筛选列加索引（species_ai2 / status+online / group_id / score）
    3. 加 WAL + 合适的 cache_size（已经是 WAL，这里确认）
    4. ANALYZE 让查询计划器有统计信息
    5. 报告每个索引的实际使用情况与体积

用法：
    python db_optimize.py            # 建索引 + ANALYZE
    python db_optimize.py --report   # 只看现状
    python db_optimize.py --vacuum   # 顺带 VACUUM 回收空间
"""
import os
import sys
import sqlite3
import argparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

# (索引名, 表, 列表达式, 说明)
INDEXES = [
    ("idx_photos_online_status_final", "photos", "online, status, score_final DESC, score DESC, id",
                                        "主列表：在线有鸟+后置综合分排序（v3.10 106×）"),
    ("idx_photos_score_final",   "photos", "score_final", "后置综合分"),
    ("idx_photos_online_status", "photos", "online, status", "列表默认条件"),
    ("idx_photos_shot_date",     "photos", "shot_date", "按日期筛选/分组"),
    ("idx_photos_species_ai2",   "photos", "species_ai2", "物种筛选"),
    ("idx_photos_group",         "photos", "group_id", "连拍组"),
    ("idx_photos_score",         "photos", "score", "排序"),
    ("idx_photos_ai_aesthetic",  "photos", "ai_aesthetic", "美学排序"),
    ("idx_photos_ai_aes_norm",   "photos", "ai_aes_norm", "归一化美学"),
    ("idx_photos_ai_quality",    "photos", "ai_quality", "可辨识度筛选"),
    ("idx_photos_ai_resident",   "photos", "ai_resident", "居留型筛选"),
    ("idx_photos_ai_protect",    "photos", "ai_protect", "保护级别筛选"),
    ("idx_photos_ai_pose",       "photos", "ai_pose", "姿态筛选"),
    ("idx_photos_name",          "photos", "name", "文件名查重"),
]


def table_cols(con, table):
    return {r[1] for r in con.execute("PRAGMA table_info(%s)" % table)}


def ensure_shot_date(con, verbose=True):
    """加 shot_date 生成列（SQLite 3.31+ 支持 STORED 生成列）"""
    cols = table_cols(con, "photos")
    if "shot_date" in cols:
        return False
    try:
        con.execute("""ALTER TABLE photos ADD COLUMN shot_date TEXT
                       GENERATED ALWAYS AS (substr(shot_at,1,10)) STORED""")
        con.commit()
        if verbose:
            print("  已加生成列 photos.shot_date（substr(shot_at,1,10) 物化）")
        return True
    except sqlite3.OperationalError as e:
        # 老版本 SQLite 不支持生成列 → 退化为普通列 + 触发器
        print("  生成列不支持（%s），改用普通列 + 触发器" % str(e)[:60])
        con.execute("ALTER TABLE photos ADD COLUMN shot_date TEXT")
        con.execute("""UPDATE photos SET shot_date = substr(shot_at,1,10)
                       WHERE shot_at IS NOT NULL""")
        con.execute("""CREATE TRIGGER IF NOT EXISTS trg_shot_date_ins
                       AFTER INSERT ON photos
                       BEGIN
                         UPDATE photos SET shot_date = substr(NEW.shot_at,1,10)
                         WHERE id = NEW.id;
                       END""")
        con.execute("""CREATE TRIGGER IF NOT EXISTS trg_shot_date_upd
                       AFTER UPDATE OF shot_at ON photos
                       BEGIN
                         UPDATE photos SET shot_date = substr(NEW.shot_at,1,10)
                         WHERE id = NEW.id;
                       END""")
        con.commit()
        return True


def build_indexes(db=DB, verbose=True):
    con = sqlite3.connect(db, timeout=120)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.execute("PRAGMA cache_size=-64000")     # 64 MB
    con.execute("PRAGMA temp_store=MEMORY")

    print("=== 1. 生成列 ===")
    ensure_shot_date(con, verbose)

    print("\n=== 2. 索引 ===")
    cols = table_cols(con, "photos")
    created = skipped = 0
    for name, table, colspec, desc in INDEXES:
        first_col = colspec.split(",")[0].strip()
        if first_col not in table_cols(con, table) and first_col != "shot_date":
            print("  %-28s 跳过（列 %s 不存在）" % (name, first_col))
            skipped += 1
            continue
        exists = con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
        if exists:
            skipped += 1
            continue
        con.execute("CREATE INDEX IF NOT EXISTS %s ON %s(%s)" % (name, table, colspec))
        created += 1
        if verbose:
            print("  %-28s ON (%s)  %s" % (name, colspec, desc))
    con.commit()
    print("  新建 %d 个，已存在/跳过 %d 个" % (created, skipped))

    print("\n=== 3. ANALYZE（给查询计划器统计信息）===")
    con.execute("ANALYZE")
    con.commit()
    print("  完成")

    con.close()
    return created


def report(db=DB):
    con = sqlite3.connect(db, timeout=60)
    con.row_factory = sqlite3.Row

    print("=== 数据库 ===")
    print("  文件大小: %.1f MB" % (os.path.getsize(db) / 1048576))
    for r in con.execute("PRAGMA page_count"):
        pc = r[0]
    for r in con.execute("PRAGMA page_size"):
        ps = r[0]
    print("  页数 %d × %d 字节" % (pc, ps))

    print("\n=== 索引清单 ===")
    rows = list(con.execute("""SELECT name, tbl_name FROM sqlite_master
                               WHERE type='index' AND sql IS NOT NULL ORDER BY tbl_name, name"""))
    for r in rows:
        try:
            n = con.execute("SELECT COUNT(*) FROM %s" % r["tbl_name"]).fetchone()[0]
            print("  %-30s %s (%d 行)" % (r["name"], r["tbl_name"], n))
        except sqlite3.Error:
            print("  %-30s %s" % (r["name"], r["tbl_name"]))
    print("  共 %d 个索引" % len(rows))

    print("\n=== 典型查询耗时（各 5 次取平均）===")
    import time
    queries = [
        ("列表首页", "SELECT * FROM photos WHERE online=1 AND status='bird' ORDER BY score DESC LIMIT 60"),
        ("按物种", "SELECT COUNT(*) FROM photos WHERE online=1 AND species_ai2='池鹭'"),
        ("按日期", "SELECT COUNT(*) FROM photos WHERE shot_date='2026-12-13'"),
        ("美学排序", "SELECT id FROM photos WHERE online=1 ORDER BY ai_aes_norm DESC LIMIT 60"),
        ("保护级别", "SELECT COUNT(*) FROM photos WHERE ai_protect='国家二级'"),
    ]
    for lab, sql in queries:
        try:
            t0 = time.time()
            for _ in range(5):
                con.execute(sql).fetchall()
            ms = (time.time() - t0) / 5 * 1000
            print("  %-10s %7.1f ms" % (lab, ms))
        except sqlite3.Error as e:
            print("  %-10s 失败: %s" % (lab, str(e)[:60]))
    con.close()


def main():
    ap = argparse.ArgumentParser(description="数据库索引与查询优化")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--vacuum", action="store_true")
    a = ap.parse_args()

    if a.report:
        report(a.db)
        return

    build_indexes(a.db)
    if a.vacuum:
        print("\n=== VACUUM ===")
        con = sqlite3.connect(a.db, timeout=300)
        t0 = __import__("time").time()
        con.execute("VACUUM")
        con.close()
        print("  完成，用时 %.1f 秒" % (__import__("time").time() - t0))
    print()
    report(a.db)


if __name__ == "__main__":
    main()

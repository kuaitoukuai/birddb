# -*- coding: utf-8 -*-
"""intake.py —— 新批次入库：优先 I 盘，掉盘自动切 Z 盘

场景：
    相机卡在 I 盘时，I 盘是「第一手」数据（读最快、RAW 在本地）。
    卡拔了/盘取了，I 盘路径失效，就该去 Z 盘读备份。
    本脚本自动挑一个**可读的**源，跑完「基础参数 + 识别」的整条链路。

源选择顺序：
    1. I:\\DCIM\\101EOS5D   （优先，本地盘最快）
    2. I:\\DCIM\\100EOS5D
    3. Z:\\罗-97.3 GB\\照片   （I 盘不可用时）
    可用 --src 强制指定；--prefer z 则反过来先看 Z 盘。

跑的步骤（全部幂等，可中断续跑）：
    1 scan        登记文件（秒级）
    2 process     YOLO 检测「有没有鸟」+ 质量指标
    3 exif        补焦距/光圈/镜头/尺寸（exif_fill.py）
    4 hash        SHA256 + MD5（hash_fill.py）
    5 group       连拍分组（时间+空间）
    6 score       综合评分
    7 species_bt  BirdTrace 10480 类 + 中国先验
    8 species_373 firefly373 373 类
    9 ensemble    多模型融合
   10 birdpose    鸟眼关键点 + 头部锐度 + 飞版
   11 quality     曝光/噪点/对比度体检（quality_scan.py）
   12 topiq       TOPIQ 客观画质（--cached-only 快）

用法：
    python intake.py                     # 自动选源，跑全链路
    python intake.py --dry-run           # 只看会跑什么
    python intake.py --src "Z:\\..."     # 强制指定源
    python intake.py --prefer z          # 优先 Z 盘
    python intake.py --steps scan,process,group   # 只跑指定步
    python intake.py --limit 50          # 每步只处理 50 张（试跑）
"""
import os
import sys
import json
import time
import sqlite3
import argparse
import subprocess
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
DB = DEFAULT_DB
PY = sys.executable

# 子脚本都支持 --db，且必须放在脚本名之后、子命令/业务参数之前。
DB_SUPPORTED_SCRIPTS = {
    "birddb.py", "exif_fill.py", "hash_fill.py", "species_bt.py",
    "species_373.py", "ensemble_species.py", "birdpose.py",
    "quality_scan.py", "topiq_score.py",
}

I_ROOT = r"I:\DCIM"
Z_ROOT = r"Z:\罗-97.3 GB\照片"

# (键, 说明, 命令模板, 完成判据 SQL 或 None)
STEPS = [
    ("scan", "登记文件",
     ["birddb.py", "scan", "{src}", "--recursive"], None),
    ("process", "YOLO 检测有没有鸟 + 质量",
     ["birddb.py", "process", "--jobs", "{jobs}"],
     "SELECT COUNT(*) FROM photos WHERE status IN ('pending','failed')"),
    ("exif", "补焦距/光圈/镜头/尺寸",
     ["exif_fill.py", "fill"], None),
    ("hash", "SHA256 + MD5 内容哈希",
     ["hash_fill.py", "hash"], None),
    ("group", "连拍分组（时间+空间）",
     ["birddb.py", "group"], None),
    ("score", "综合评分",
     ["birddb.py", "score"],
     "SELECT COUNT(*) FROM photos WHERE status='bird' AND online=1 AND score IS NULL"),
    ("species_bt", "BirdTrace 物种（10480类+中国先验）",
     ["species_bt.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(species_bt,'')=''"),
    ("species_373", "firefly373 物种（373类中国鸟）",
     ["species_373.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(species_alt,'')=''"),
    ("ensemble", "多模型融合（按学名）",
     ["ensemble_species.py"], "SELECT COUNT(*) FROM photos WHERE status='bird' AND IFNULL(species_ens,'')=''"),
    ("birdpose", "鸟眼关键点 + 头部锐度 + 飞版",
     ["birdpose.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(pose_at,'')=''"),
    ("quality", "曝光/噪点/对比度体检",
     ["quality_scan.py", "scan"], None),
    ("topiq", "TOPIQ 客观画质（只跑有缓存的）",
     ["topiq_score.py", "run", "--cached-only"], None),
]

STEP_KEYS = [s[0] for s in STEPS]


def probe(path):
    """路径可读且非空 → 返回文件数，否则 None"""
    if not path or not os.path.isdir(path):
        return None
    try:
        n = 0
        for dp, _dn, fns in os.walk(path):
            n += len(fns)
        return n if n else None
    except OSError:
        return None


def pick_source(prefer_z=False, forced=None):
    """挑一个可读的源。返回 (路径, 描述)"""
    if forced:
        n = probe(forced)
        if n is None:
            raise SystemExit("指定的源不可读或为空：%s" % forced)
        return forced, "强制指定（%d 文件）" % n

    cands = []
    if not prefer_z:
        cands += [(os.path.join(I_ROOT, "101EOS5D"), "I 盘 101EOS5D"),
                  (os.path.join(I_ROOT, "100EOS5D"), "I 盘 100EOS5D")]
    cands.append((Z_ROOT, "Z 盘照片目录"))
    if prefer_z:
        cands += [(os.path.join(I_ROOT, "101EOS5D"), "I 盘 101EOS5D"),
                  (os.path.join(I_ROOT, "100EOS5D"), "I 盘 100EOS5D")]

    for p, desc in cands:
        n = probe(p)
        if n:
            return p, "%s（%d 文件）" % (desc, n)
    raise SystemExit("I 盘和 Z 盘都不可读或为空，请检查盘是否挂载")


def pending_of(sql, db=None):
    path = os.path.abspath(db or DB)
    if not sql or not os.path.isfile(path):
        return None
    try:
        c = sqlite3.connect(path, timeout=60)
        n = c.execute(sql).fetchone()[0]
        c.close()
        return n
    except sqlite3.Error:
        return None


def _resolve_db(a=None):
    raw = getattr(a, "db", None) if a is not None else None
    return os.path.abspath(raw or DB)


def _with_db(tokens, db):
    """把 --db 放到脚本名之后、子命令/参数之前；未知脚本拒绝非默认库。"""
    script, rest = tokens[0], list(tokens[1:])
    if script in DB_SUPPORTED_SCRIPTS:
        return [script, "--db", db] + rest
    if os.path.normcase(os.path.abspath(db)) == os.path.normcase(os.path.abspath(DEFAULT_DB)):
        return [script] + rest
    raise ValueError("脚本 %s 不支持 --db，拒绝操作非默认数据库 %s" % (script, db))


def run_step(step, a, src):
    key, desc, tmpl, sql = step
    db = _resolve_db(a)
    n = pending_of(sql, db)
    if n == 0 and not a.force:
        print("  %-14s %-34s 已完成，跳过" % (key, desc))
        return True, 0.0
    args = [t.format(src=src, jobs=a.jobs) for t in tmpl]
    cmd = [PY] + _with_db(args, db)
    if a.limit and key in ("process", "species_bt", "species_373", "birdpose"):
        cmd += ["--limit", str(a.limit)]
    if a.dry_run:
        print("  %-14s %-34s → %s" % (key, desc, " ".join(os.path.basename(x) if x == PY else x for x in cmd)))
        return True, 0.0
    print("  %-14s %-34s %s" % (key, desc, ("待处理 %d" % n) if n else ""))
    t0 = time.time()
    p = subprocess.run(cmd, cwd=HERE, text=True, encoding="utf-8", errors="replace")
    el = time.time() - t0
    ok = p.returncode == 0
    print("  %-14s %-34s %s  用时 %.1f 分钟" % ("", "", "完成" if ok else "失败(%d)" % p.returncode, el / 60))
    return ok, el


def main():
    global DB
    ap = argparse.ArgumentParser(description="新批次入库（I 盘优先，掉盘切 Z 盘）")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--src", default="", help="强制指定源目录")
    ap.add_argument("--prefer", default="i", choices=["i", "z"], help="优先哪个盘")
    ap.add_argument("--steps", default="", help="只跑这些步，逗号分隔")
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0, help="每步最多 N 张（试跑）")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip", default="", help="跳过这些步，逗号分隔")
    a = ap.parse_args()
    DB = os.path.abspath(a.db)
    a.db = DB

    src, desc = pick_source(prefer_z=(a.prefer == "z"), forced=a.src or None)
    print("=" * 72)
    print("新批次入库  %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    print("数据源：%s" % desc)
    print("      %s" % src)
    if a.dry_run:
        print("（dry-run，只打印命令）")
    print("=" * 72)

    todo = STEPS
    if a.steps:
        want = [s.strip() for s in a.steps.split(",") if s.strip()]
        bad = [w for w in want if w not in STEP_KEYS]
        if bad:
            raise SystemExit("未知步骤：%s\n可选：%s" % (bad, ", ".join(STEP_KEYS)))
        todo = [s for s in STEPS if s[0] in want]
    if a.skip:
        sk = [s.strip() for s in a.skip.split(",") if s.strip()]
        todo = [s for s in todo if s[0] not in sk]

    t0 = time.time()
    done = 0
    for step in todo:
        ok, el = run_step(step, a, src)
        if not ok:
            print("\n✗ 在「%s」失败。修好后从这步续跑：" % step[1])
            print("  python intake.py --steps %s" % step[0])
            sys.exit(1)
        done += 1

    print("=" * 72)
    print("全部完成：%d 步，用时 %.1f 分钟" % (done, (time.time() - t0) / 60))
    if not a.dry_run:
        c = sqlite3.connect(a.db, timeout=60)
        q = lambda s: c.execute(s).fetchone()[0]
        print("\n库内现状：")
        print("  记录总数 %d / 在线 %d" % (q("SELECT COUNT(*) FROM photos"), q("SELECT COUNT(*) FROM photos WHERE online=1")))
        print("  有鸟 %d  无鸟 %d  其他 %d" % (
            q("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'"),
            q("SELECT COUNT(*) FROM photos WHERE online=1 AND status='nobird'"),
            q("SELECT COUNT(*) FROM photos WHERE online=1 AND status='other'")))
        c.close()


if __name__ == "__main__":
    main()

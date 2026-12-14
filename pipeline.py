# -*- coding: utf-8 -*-
"""pipeline.py —— 一键流水线：把 45 个脚本按正确顺序串起来

为什么需要：
    新批次入库要按固定顺序跑十几步，记顺序、记参数、记哪步会失败，很容易漏。
    本脚本把整条链路固化成命令，每步都能单独重跑，失败自动停并给出原因。

链路（每步幂等，可中断续跑）：
    L0  scan        登记文件（不读内容，秒级）
    L1  process     YOLO 检测 + 质量指标（最慢，6 进程）
    L2  group       连拍分组（增量）
    L2  score       综合评分
    L3  species_bt  BirdTrace 物种（10480 类 + 中国先验）
    L3  species_373 firefly373 物种（373 类中国鸟）
    L3  ensemble    多模型融合
    L4  birdpose    鸟眼关键点 + 头部锐度 + 飞版动作
    L5  ai_arbitrate AI 连拍组裁决（物种，需 API）
    L6  ai_extra    AI 七维判断（年龄/性别/姿态/生境/羽色/行为/可辨识度，需 API）
    L7  knowledge   知识库沉淀

用法：
    python pipeline.py status                # 看当前断在哪
    python pipeline.py run                   # 跑完整链路（跳过已完成的）
    python pipeline.py run --from score      # 从某步开始
    python pipeline.py run --only ai         # 只跑 AI 相关步骤
    python pipeline.py run --scan I:/DCIM    # 带扫描源
    python pipeline.py run --dry-run         # 只打印将执行的命令

参数（按需传，不传用默认）：
    --jobs 6            检测进程数
    --ai-jobs 8         AI 并发
    --samples 3         AI 裁决采样次数
    --limit N           每步最多处理 N 张（试跑用）
"""
import os
import sys
import time
import sqlite3
import argparse
import subprocess
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
PY = sys.executable


# 每步： (键, 层级, 说明, 命令模板, 完成判据SQL)
STEPS = [
    ("scan", "L0", "扫描登记文件",
     ["birddb.py", "scan", "{src}", "--recursive"], None),

    ("process", "L1", "YOLO 检测 + 质量",
     ["birddb.py", "process", "--jobs", "{jobs}"],
     "SELECT COUNT(*) FROM photos WHERE status='pending'"),

    ("group", "L2", "连拍分组",
     ["birddb.py", "group"], None),

    ("score", "L2", "综合评分",
     ["birddb.py", "score"],
     "SELECT COUNT(*) FROM photos WHERE status='bird' AND online=1 AND score IS NULL"),

    ("species_bt", "L3", "BirdTrace 物种（10480类+中国先验）",
     ["species_bt.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(species_bt,'')=''"),

    ("species_373", "L3", "firefly373 物种（373类中国鸟）",
     ["species_373.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(species_alt,'')=''"),

    ("ensemble", "L3", "多模型融合",
     ["ensemble_species.py"], "SELECT COUNT(*) FROM photos WHERE status='bird' AND IFNULL(species_ens,'')=''"),

    ("birdpose", "L4", "鸟眼关键点 + 头部锐度 + 飞版",
     ["birdpose.py"], "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(pose_at,'')=''"),

    ("ai_arbitrate", "L5", "AI 连拍组裁决（物种）",
     ["ai_arbitrate.py", "--jobs", "{ai_jobs}", "--samples", "{samples}"],
     "SELECT COUNT(DISTINCT group_id) FROM photos WHERE status='bird' AND group_id IS NOT NULL AND IFNULL(species_ai2,'')=''"),

    ("ai_extra", "L6", "AI 七维判断（年龄/性别/姿态/生境/羽色/行为/可辨识度）",
     ["ai_extra.py", "--jobs", "{ai_jobs}", "--group-images", "3"],
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(ai_extra_at,'')=''"),

    ("ai_extra2", "L6", "AI 生态美学（居留型/保护级别/美学/光线/构图/环境）",
     ["ai_extra2.py", "--jobs", "{ai_jobs}", "--group-images", "3"],
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(ai_extra2_at,'')=''"),

    ("knowledge", "L7", "知识库沉淀",
     ["knowledge_build.py", "--export-csv"], None),
]

# 只跑 AI 相关
AI_KEYS = {"ai_arbitrate", "ai_extra", "ai_extra2", "knowledge"}

# 传统模型（可跳过）
TRAD_KEYS = {"species_bt", "species_373", "ensemble", "birdpose"}


def con():
    c = sqlite3.connect(DB, timeout=60)
    c.row_factory = sqlite3.Row
    return c


def pending_of(key, sql):
    """返回该步还剩多少未完成；None 表示无法判断"""
    if not sql or not os.path.isfile(DB):
        return None
    try:
        c = con()
        n = c.execute(sql).fetchone()[0]
        c.close()
        return n
    except sqlite3.Error:
        return None


def build_cmd(step, a):
    key, layer, desc, tmpl, _ = step
    src = a.scan or "I:/DCIM"
    cmd = [PY] + [t.format(src=src, jobs=a.jobs, ai_jobs=a.ai_jobs, samples=a.samples)
                  for t in tmpl]
    if a.limit and key not in ("scan", "group", "score", "ensemble", "knowledge"):
        # 这些脚本支持 --limit
        cmd += ["--limit", str(a.limit)]
    return cmd


def run_step(step, a):
    key, layer, desc, tmpl, sql = step
    n = pending_of(key, sql)
    if n == 0 and not a.force:
        print("  %-6s %-46s 已完成，跳过" % (layer, desc))
        return True, 0.0
    cmd = build_cmd(step, a)
    if a.dry_run:
        print("  %-6s %-46s → %s" % (layer, desc, " ".join(os.path.basename(x) if i == 0 else x
                                                          for i, x in enumerate(cmd))))
        return True, 0.0
    print("  %-6s %-46s %s" % (layer, desc, ("待处理 %d" % n) if n else ""))
    t0 = time.time()
    p = subprocess.run(cmd, cwd=HERE, text=True, encoding="utf-8", errors="replace")
    el = time.time() - t0
    ok = p.returncode == 0
    print("         %s  用时 %.1f 分钟" % ("完成" if ok else "失败(退出码 %d)" % p.returncode, el / 60))
    return ok, el


def cmd_status(a):
    print("=" * 74)
    print("%-6s %-46s %s" % ("层级", "步骤", "剩余"))
    print("=" * 74)
    total_left = 0
    for step in STEPS:
        key, layer, desc, _t, sql = step
        n = pending_of(key, sql)
        if n is None:
            s = "—"
        elif n == 0:
            s = "完成"
        else:
            s = "%d" % n
            total_left += n
        print("%-6s %-46s %s" % (layer, desc, s))
    print("=" * 74)
    print("剩 %d 项待处理（跨步骤求和，仅参考）" % total_left)
    if total_left:
        print("\n继续跑：python pipeline.py run")


def cmd_run(a):
    print("鸟片库流水线  开始 %s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    if a.dry_run:
        print("（dry-run 模式，只打印命令）\n")

    # 选步骤
    keys = [s[0] for s in STEPS]
    todo = STEPS
    if a.only == "ai":
        todo = [s for s in STEPS if s[0] in AI_KEYS]
    elif a.only == "model":
        todo = [s for s in STEPS if s[0] in TRAD_KEYS]
    elif a.only:
        if a.only not in keys:
            print("未知步骤：%s\n可选：%s" % (a.only, ", ".join(keys)))
            return
        todo = [s for s in STEPS if s[0] == a.only]
    if a.start:
        if a.start not in keys:
            print("未知起点：%s" % a.start)
            return
        i = keys.index(a.start)
        todo = [s for s in todo if keys.index(s[0]) >= i]

    t0 = time.time()
    done = 0
    for step in todo:
        ok, el = run_step(step, a)
        if not ok:
            print("\n✗ 在「%s」失败，已停止。修好后可从这步续跑：" % step[2])
            print("  python pipeline.py run --from %s" % step[0])
            sys.exit(1)
        done += 1

    el = time.time() - t0
    print("\n全部完成：%d 步，用时 %.1f 分钟" % (done, el / 60))
    if not a.dry_run:
        cmd_status(a)


def main():
    # 公共参数抽出来，父解析器和子解析器各注册一份，
    # 这样既支持 `pipeline.py --dry-run run` 也支持 `pipeline.py run --dry-run`
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=DB)
    common.add_argument("--jobs", type=int, default=6, help="YOLO 检测进程数")
    common.add_argument("--ai-jobs", type=int, default=8, help="AI 并发")
    common.add_argument("--samples", type=int, default=3, help="AI 裁决采样次数")
    common.add_argument("--limit", type=int, default=0, help="每步最多 N 张（试跑）")
    common.add_argument("--force", action="store_true", help="已完成的也重跑")
    common.add_argument("--dry-run", action="store_true")

    ap = argparse.ArgumentParser(description="鸟片库一键流水线", parents=[common])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="看断在哪", parents=[common])
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("run", help="跑流水线", parents=[common])
    p.add_argument("--scan", default="", help="扫描源目录（默认 I:/DCIM）")
    p.add_argument("--from", dest="start", default="", help="从某步开始")
    p.add_argument("--only", default="", help="all 或 ai 或 model 或单步名")
    p.set_defaults(func=cmd_run)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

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
    L6  ai_extra2   AI 生态美学（美学/光线/构图/环境，需 API）
    L6  aesthetic_norm  AI 美学分归一化（全库/组内百分位）
    L7  knowledge   知识库沉淀
    L7  final_score 后置综合评分 v2：全部详细指标完成后才算（写 score_final，不改旧 score）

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
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
DB = DEFAULT_DB
PY = sys.executable

# 子脚本都支持 --db，且必须放在脚本名之后、子命令/业务参数之前。
DB_SUPPORTED_SCRIPTS = {
    "birddb.py", "species_bt.py", "species_373.py", "ensemble_species.py",
    "birdpose.py", "ai_arbitrate.py", "ai_extra.py", "ai_extra2.py",
    "aesthetic_norm.py", "knowledge_build.py", "final_score.py",
}


# 每步： (键, 层级, 说明, 命令模板, 完成判据SQL)
STEPS = [
    ("scan", "L0", "扫描登记文件",
     ["birddb.py", "scan", "{src}", "--recursive"], None),

    ("process", "L1", "YOLO 检测 + 质量",
     ["birddb.py", "process", "--jobs", "{jobs}"],
     "SELECT COUNT(*) FROM photos WHERE status IN ('pending','failed')"),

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
     # 修复（v3.2）：判据要同时认「仲裁表有成功记录」和「photos 已有物种名」。
     # 原因：Agent 桥接（ai_agent_bridge）写回时只更新 photos，不一定插仲裁记录，
     # 原来只看 bird_arbitration 会把已判完的组反复算作未完成。
     """SELECT COUNT(DISTINCT p.group_id) FROM photos p
        WHERE p.status='bird' AND p.online=1 AND p.group_id IS NOT NULL
          AND IFNULL(p.species_ai2,'')=''
          AND NOT EXISTS (
            SELECT 1 FROM bird_arbitration b
            WHERE b.group_id=p.group_id AND b.ok=1 AND IFNULL(b.species_zh,'')<>''
          )"""),

    ("ai_extra", "L6", "AI 七维判断（年龄/性别/姿态/生境/羽色/行为/可辨识度）",
     ["ai_extra.py", "--jobs", "{ai_jobs}", "--group-images", "3"],
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(ai_extra_at,'')=''"),

    ("ai_extra2", "L6", "AI 生态美学（居留型/保护级别/美学/光线/构图/环境）",
     ["ai_extra2.py", "--jobs", "{ai_jobs}", "--group-images", "3"],
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND IFNULL(ai_extra2_at,'')=''"),

    ("aesthetic_norm", "L6", "AI 美学分归一化（全库/组内百分位）",
     ["aesthetic_norm.py"],
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND ai_aesthetic IS NOT NULL "
     "AND (ai_aes_norm IS NULL OR (group_id IS NOT NULL AND ai_aes_in_group IS NULL))"),
    ("knowledge", "L7", "知识库沉淀",
     ["knowledge_build.py", "--export-csv"], None),
    ("final_score", "L7", "后置综合评分 v2（细项完成后）",
     ["final_score.py"],
     # 判据必须覆盖所有未评分在线有鸟：缺细项的照片不应被静默当成“已完成”。
     "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND score_final IS NULL"),
]

# 只跑 AI 相关
AI_KEYS = {"ai_arbitrate", "ai_extra", "ai_extra2", "knowledge"}

# 传统模型（可跳过）
TRAD_KEYS = {"species_bt", "species_373", "ensemble", "birdpose"}


def con(db=None):
    c = sqlite3.connect(os.path.abspath(db or DB), timeout=60)
    c.row_factory = sqlite3.Row
    return c


def _resolve_db(a=None):
    """调用方传入的库路径统一成绝对路径（子进程 cwd=HERE 时也指向同一库）。"""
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


def pending_of(key, sql, db=None):
    """返回该步还剩多少未完成；None 表示无法判断"""
    path = os.path.abspath(db or DB)
    if not sql or not os.path.isfile(path):
        return None
    try:
        c = con(path)
        n = c.execute(sql).fetchone()[0]
        c.close()
        return n
    except sqlite3.Error:
        return None


def build_cmd(step, a):
    key, layer, desc, tmpl, _ = step
    src = a.scan or "I:/DCIM"
    db = _resolve_db(a)
    args = [t.format(src=src, jobs=a.jobs, ai_jobs=a.ai_jobs, samples=a.samples)
            for t in tmpl]
    cmd = [PY] + _with_db(args, db)
    if a.limit and key not in ("scan", "group", "score", "ensemble", "knowledge", "ai_arbitrate",
                               "aesthetic_norm", "final_score"):
        # 这些脚本支持 --limit
        cmd += ["--limit", str(a.limit)]
    # 只重试失败项：birddb.py process 用 --retry；AI 裁决用 --retry-failed。
    if getattr(a, "retry_failed", False):
        if key == "ai_arbitrate":
            cmd += ["--retry-failed"]
        elif key == "process":
            cmd += ["--retry"]
    return cmd


def run_step(step, a):
    key, layer, desc, tmpl, sql = step
    db = _resolve_db(a)
    n = pending_of(key, sql, db)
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
    db = _resolve_db(a)
    for step in STEPS:
        key, layer, desc, _t, sql = step
        n = pending_of(key, sql, db)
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


def cmd_failures(a):
    """看哪些项失败过（读 ai_failures 表）"""
    db = _resolve_db(a)
    if not os.path.isfile(db):
        print("数据库不存在")
        return
    try:
        c = con(db)
        c.execute("""CREATE TABLE IF NOT EXISTS ai_failures(
            id INTEGER PRIMARY KEY AUTOINCREMENT, photo_id INTEGER, group_id INTEGER,
            step TEXT, prompt_ver TEXT, model TEXT, err TEXT, attempts INTEGER,
            created_at TEXT)""")
        c.commit()
        rows = list(c.execute("""SELECT step, COUNT(*) n, COUNT(DISTINCT photo_id) p
                                 FROM ai_failures GROUP BY step ORDER BY n DESC"""))
        if not rows:
            print("✓ 没有失败记录")
            c.close()
            return
        print("=" * 62)
        print("%-24s %8s %8s" % ("步骤", "记录数", "涉及照片"))
        print("=" * 62)
        for r in rows:
            print("%-24s %8d %8d" % (r[0], r[1], r[2]))
        print("=" * 62)
        print("\n最近 10 条：")
        for r in c.execute("""SELECT step,photo_id,group_id,err,attempts,created_at
                              FROM ai_failures ORDER BY id DESC LIMIT 10"""):
            print("  %-20s #%-6s G%-5s %-38s x%s %s"
                  % (r[0], r[1], r[2] or "-", (r[3] or "")[:38], r[4], r[5]))
        print("\n重试：python pipeline.py run --retry-failed")
        c.close()
    except sqlite3.Error as e:
        print("读取失败：%s" % e)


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
    global DB
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=DEFAULT_DB)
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
    p.add_argument("--retry-failed", action="store_true",
                   help="重试失败的 process 项与历史失败 AI 裁决组（读 ai_failures 表）")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("failures", help="看失败记录", parents=[common])
    p.set_defaults(func=cmd_failures)

    a = ap.parse_args()
    DB = os.path.abspath(a.db)
    a.db = DB
    a.func(a)


if __name__ == "__main__":
    main()

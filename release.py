# -*- coding: utf-8 -*-
"""release.py —— 版本管理工具（发版、查看状态、对比、回滚提示）

为什么需要：
    项目此前靠手工改 `_version.py` + 手写 CHANGELOG，容易漏步骤。本脚本把
    README 里那套「发版四步」固化成一个命令，并自动做一致性校验。

子命令：
    status      当前版本 / schema / git 状态 / 组件版本一致性
    check       只做校验（CI 用），有问题返回非 0
    bump        升版本号：release.py bump patch|minor|major
    tag         给当前提交打 annotated tag（自动用 _version.py 的版本）
    log         列出版本历史（git tag + CHANGELOG 版本表）
    doctor      体检：代码/数据库/依赖/模型文件是否齐全

用法示例：
    python release.py status
    python release.py check
    python release.py bump minor --note "AI 八维判断"
    python release.py tag
    python release.py doctor
"""
import os
import re
import sys
import json
import sqlite3
import argparse
import subprocess
from datetime import date

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
VER_FILE = os.path.join(HERE, "_version.py")
CHANGELOG = os.path.join(HERE, "CHANGELOG.md")
README = os.path.join(HERE, "README.md")


def sh(args, cwd=HERE):
    """跑 git，返回 (ok, stdout)"""
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=60,
                           encoding="utf-8", errors="replace")
        return p.returncode == 0, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return False, "%s: %s" % (type(e).__name__, e)


def load_version():
    """从 _version.py 读（不 import，避免副作用）"""
    out = {}
    with open(VER_FILE, encoding="utf-8") as f:
        src = f.read()
    for key in ("PROJECT", "VERSION", "RELEASE_DATE", "STATUS"):
        m = re.search(r'^%s\s*=\s*"([^"]*)"' % key, src, re.M)
        if m:
            out[key] = m.group(1)
    m = re.search(r'^SCHEMA_VERSION\s*=\s*(\d+)', src, re.M)
    if m:
        out["SCHEMA_VERSION"] = int(m.group(1))
    m = re.search(r"^COMPONENTS\s*=\s*\{(.*?)^\}", src, re.M | re.S)
    if m:
        comps = {}
        for mm in re.finditer(r'"([^"]+)"\s*:\s*"([^"]+)"', m.group(1)):
            comps[mm.group(1)] = mm.group(2)
        out["COMPONENTS"] = comps
    return out


def check_component_drift(verbose=True):
    """P3-5：检查「代码改了但组件版本没升」

    做法：看 git 上一次提交之后，哪些登记的脚本被改过。
    如果被改过但 _version.py 里的版本号没变，说明忘了升组件版本。
    """
    V = load_version()
    comps = V.get("COMPONENTS") or {}
    ok, _ = sh(["git", "rev-parse", "--is-inside-work-tree"])
    if not ok:
        return [], ["不是 git 仓库，跳过组件版本检查"]

    # 工作区改动
    ok2, dirty = sh(["git", "status", "--porcelain"])
    changed = set()
    if ok2:
        for line in dirty.splitlines():
            if not line.strip():
                continue
            path = line[3:].strip().strip('"')
            if path in comps:
                changed.add(path)

    # 与上一个 tag 相比的改动
    ok3, tag = sh(["git", "describe", "--tags", "--abbrev=0"])
    if ok3 and tag.strip():
        ok4, diff = sh(["git", "diff", "--name-only", tag.strip() + "..HEAD"])
        if ok4:
            for p in diff.splitlines():
                p = p.strip()
                if p in comps:
                    changed.add(p)

    warns = []
    for f in sorted(changed):
        warns.append("组件 %s 有改动，但版本仍是 %s（考虑升一下）" % (f, comps.get(f, "?")))
    if verbose and warns:
        print("[组件版本] %d 个组件有改动未升版" % len(warns))
        for w in warns[:8]:
            print("  ! " + w)
    return [], warns


def check_all(verbose=True):
    """返回 (errors, warnings)"""
    V = load_version()
    errs, warns = [], []

    # 1) 版本号格式
    ver = V.get("VERSION", "")
    if not re.match(r"^\d+\.\d+\.\d+$", ver):
        errs.append("VERSION 不是 主.次.修订 格式：%r" % ver)

    # 2) 组件版本格式
    for name, v in (V.get("COMPONENTS") or {}).items():
        if not re.match(r"^\d+\.\d+\.\d+$", v):
            errs.append("组件 %s 版本格式错误：%r" % (name, v))

    # 3) 组件脚本是否存在
    for name in (V.get("COMPONENTS") or {}):
        if name.endswith(".py") and not os.path.isfile(os.path.join(HERE, name)):
            errs.append("组件登记的脚本不存在：%s" % name)

    # 4) 数据库 schema 是否与代码一致
    if os.path.isfile(DB):
        try:
            c = sqlite3.connect(DB, timeout=30)
            # 老库可能还没被 birddb.connect() 升级过；先看实际值
            uv = c.execute("PRAGMA user_version").fetchone()[0]
            c.close()
            if uv != V.get("SCHEMA_VERSION"):
                # 若是落后且未初始化过，提示跑一次 birddb.connect 即可自动升
                errs.append("数据库 schema=%s，代码期望 %s（跑 python birddb.py version 会自动升级）"
                            % (uv, V.get("SCHEMA_VERSION")))
        except sqlite3.Error as e:
            warns.append("无法读数据库 schema：%s" % e)
    else:
        warns.append("数据库不存在（未 init）")

    # 5) CHANGELOG 是否包含当前版本
    if os.path.isfile(CHANGELOG):
        txt = open(CHANGELOG, encoding="utf-8").read()
        if ver and ("v" + ver) not in txt:
            errs.append("CHANGELOG.md 里找不到 v%s" % ver)
        else:
            # 头部声明的版本应与 _version.py 一致
            m = re.search(r">\s*版本\s*v([\d.]+)", txt)
            if m and m.group(1) != ver:
                errs.append("CHANGELOG 头部声明 v%s，_version.py 是 v%s" % (m.group(1), ver))
        # 版本总表里应有当前版本行
        if ver and not re.search(r"^\|\s*\*\*v%s\*\*" % re.escape(ver), txt, re.M):
            warns.append("CHANGELOG 版本总表缺少 v%s 行" % ver)

    # 6) README 版本标注
    if os.path.isfile(README):
        txt = open(README, encoding="utf-8").read()
        m = re.search(r"（v([\d.]+)）", txt)
        if m and m.group(1) != ver:
            warns.append("README 标注 v%s，与当前 v%s 不一致" % (m.group(1), ver))

    # 7) git 状态
    ok, out = sh(["git", "rev-parse", "--is-inside-work-tree"])
    if not ok:
        warns.append("不是 git 仓库，无法追溯代码差异")
    else:
        ok2, out2 = sh(["git", "status", "--porcelain"])
        if ok2 and out2.strip():
            n = len([x for x in out2.splitlines() if x.strip()])
            warns.append("有 %d 个未提交改动" % n)
        ok3, out3 = sh(["git", "tag", "-l", "v" + ver])
        if ok3 and not out3.strip():
            warns.append("当前版本还没打 tag（跑 release.py tag）")

    # 8) 组件版本漂移（P3-5）
    _c_err, c_warns = check_component_drift(verbose=False)
    warns.extend(c_warns)

    if verbose:
        print("版本 %s  (%s, %s)" % (ver, V.get("RELEASE_DATE"), V.get("STATUS")))
        print("schema v%s" % V.get("SCHEMA_VERSION"))
        if errs:
            print("\n[错误] %d 项" % len(errs))
            for e in errs:
                print("  ✗ " + e)
        if warns:
            print("\n[提醒] %d 项" % len(warns))
            for w in warns[:12]:
                print("  ! " + w)
            if len(warns) > 12:
                print("  ...（共 %d 项）" % len(warns))
        if not errs and not warns:
            print("\n✓ 全部检查通过")
    return errs, warns


def cmd_status(a):
    V = load_version()
    print("=" * 62)
    print("%s v%s  (%s, %s)" % (V.get("PROJECT"), V.get("VERSION"),
                                V.get("RELEASE_DATE"), V.get("STATUS")))
    print("=" * 62)
    print("schema 版本  v%s" % V.get("SCHEMA_VERSION"))
    print("\n组件版本：")
    for name, v in sorted((V.get("COMPONENTS") or {}).items()):
        mark = "" if os.path.isfile(os.path.join(HERE, name)) else "  (缺文件)"
        print("  %-24s %-8s%s" % (name, v, mark))

    ok, out = sh(["git", "rev-parse", "--is-inside-work-tree"])
    if ok:
        _, br = sh(["git", "rev-parse", "--abbrev-ref", "HEAD"])
        _, last = sh(["git", "log", "-1", "--format=%h %ad %s", "--date=short"])
        _, dirty = sh(["git", "status", "--porcelain"])
        _, tags = sh(["git", "tag", "-l"])
        print("\ngit：分支 %s" % br.strip())
        print("  最后提交 %s" % last.strip())
        print("  未提交改动 %d 个" % len([x for x in dirty.splitlines() if x.strip()]))
        print("  tag 共 %d 个：%s" % (len(tags.split()), " ".join(sorted(tags.split())[-6:])))
    else:
        print("\ngit：不是仓库")

    if os.path.isfile(DB):
        c = sqlite3.connect(DB)
        print("\n数据：")
        for lab, sql in (("照片", "SELECT COUNT(*) FROM photos"),
                         ("在线", "SELECT COUNT(*) FROM photos WHERE online=1"),
                         ("有鸟", "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'"),
                         ("连拍组", "SELECT COUNT(*) FROM groups"),
                         ("AI 裁决", "SELECT COUNT(*) FROM bird_arbitration WHERE ok=1"),
                         ("知识物种", "SELECT COUNT(*) FROM bird_knowledge")):
            try:
                print("  %-10s %d" % (lab, c.execute(sql).fetchone()[0]))
            except sqlite3.Error:
                print("  %-10s (表不存在)" % lab)
        c.close()
    print()
    check_all(True)


def cmd_check(a):
    errs, warns = check_all(True)
    sys.exit(1 if errs else 0)


def cmd_bump(a):
    V = load_version()
    cur = V["VERSION"]
    major, minor, patch = [int(x) for x in cur.split(".")]
    if a.part == "major":
        major, minor, patch = major + 1, 0, 0
    elif a.part == "minor":
        minor, patch = minor + 1, 0
    else:
        patch += 1
    new = "%d.%d.%d" % (major, minor, patch)

    src = open(VER_FILE, encoding="utf-8").read()
    src = re.sub(r'^VERSION\s*=\s*"[^"]*"', 'VERSION = "%s"' % new, src, count=1, flags=re.M)
    src = re.sub(r'^RELEASE_DATE\s*=\s*"[^"]*"',
                 'RELEASE_DATE = "%s"' % date.today().isoformat(), src, count=1, flags=re.M)
    open(VER_FILE, "w", encoding="utf-8", newline="").write(src)
    print("版本号 %s → %s" % (cur, new))

    # 同步 CHANGELOG 头部声明
    if os.path.isfile(CHANGELOG):
        txt = open(CHANGELOG, encoding="utf-8").read()
        txt = re.sub(r"(>\s*版本\s*v)[\d.]+", r"\g<1>" + new, txt, count=1)
        txt = re.sub(r"(发布日期\s*)\d{4}-\d{2}-\d{2}",
                     r"\g<1>" + date.today().isoformat(), txt, count=1)
        open(CHANGELOG, "w", encoding="utf-8", newline="").write(txt)
        print("CHANGELOG 头部已同步")
    print("\n接下来：")
    print("  1) 在 CHANGELOG.md 版本总表加一行 | **v%s** | ... |" % new)
    print("  2) 补写本版本详细记录")
    print("  3) python release.py check")
    print("  4) python release.py tag")


def cmd_tag(a):
    V = load_version()
    tag = "v" + V["VERSION"]
    ok, out = sh(["git", "rev-parse", "--is-inside-work-tree"])
    if not ok:
        print("不是 git 仓库"); return
    ok, out = sh(["git", "tag", "-l", tag])
    if out.strip():
        print("tag %s 已存在，跳过" % tag); return
    msg = a.message or ("%s %s (%s)" % (V["PROJECT"], tag, V["RELEASE_DATE"]))
    ok, out = sh(["git", "tag", "-a", tag, "-m", msg])
    if ok:
        print("已打 tag %s：%s" % (tag, msg))
    else:
        print("打 tag 失败：%s" % out[:300])


def cmd_log(a):
    ok, out = sh(["git", "rev-parse", "--is-inside-work-tree"])
    if ok:
        _, tags = sh(["git", "log", "--tags", "--simplify-by-decoration",
                      "--format=%ad  %h  %D  %s", "--date=short"])
        print("=== git 标签历史 ===")
        for line in tags.splitlines()[:30]:
            if line.strip():
                print("  " + line.strip())
    print("\n=== CHANGELOG 版本总表 ===")
    if os.path.isfile(CHANGELOG):
        txt = open(CHANGELOG, encoding="utf-8").read()
        for line in txt.splitlines():
            if re.match(r"^\|\s*\*\*v[\d.]+\*\*", line):
                cells = [c.strip() for c in line.strip("|").split("|")]
                if len(cells) >= 2:
                    print("  %-12s %-14s %s" % (cells[0], cells[1],
                                                (cells[3] if len(cells) > 3 else "")[:50]))


def cmd_doctor(a):
    """体检：依赖、模型权重、数据库表是否齐全"""
    print("=== 依赖 ===")
    import importlib.util
    need = ["numpy", "cv2", "torch", "PIL", "flask", "exifread", "rawpy",
            "ultralytics", "transformers", "timm", "safetensors", "birder"]
    miss = []
    for m in need:
        ok = importlib.util.find_spec(m) is not None
        print("  %-14s %s" % (m, "OK" if ok else "缺失"))
        if not ok:
            miss.append(m)
    if miss:
        print("  → pip install %s" % " ".join(miss))

    print("\n=== 模型权重 ===")
    files = [
        ("firefly373", "_external/firefly373/model_v1base.pth"),
        ("BirdTrace", "_external/SuperPicky-master/models/birdtrace_fastvit_ma36_10k.safetensors"),
        ("鸟眼关键点", "_external/SuperPicky-master/models/cub200_keypoint_resnet50_slim.pth"),
        ("飞版检测", "_external/SuperPicky-master/models/superFlier_efficientnet.pth"),
        ("birder eu-common", "_external/birder/convnext_v2_tiny_eu-common.pt"),
        ("birder il-all", "_external/birder/davit_tiny_il-all.pt"),
        ("YOLO11n", os.path.expanduser("~/.cache/modelscope/models/AI-ModelScope--YOLO11/snapshots/master/yolo11n.pt")),
        ("CLIP-b32", os.path.expanduser("~/.cache/modelscope/models/openai-mirror--clip-vit-base-patch32/snapshots/master")),
    ]
    for name, p in files:
        full = p if os.path.isabs(p) else os.path.join(HERE, p)
        exists = os.path.exists(full)
        size = ""
        if exists and os.path.isfile(full):
            size = "%.0f MB" % (os.path.getsize(full) / 1048576)
        print("  %-18s %-8s %s" % (name, "OK" if exists else "缺失", size))
        if not exists:
            print("     预期路径: %s" % full)

    print("\n=== 数据库表 ===")
    if os.path.isfile(DB):
        c = sqlite3.connect(DB)
        tabs = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for t in tabs:
            print("  %-24s %d 行" % (t, c.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0]))
        c.close()
    else:
        print("  数据库不存在，先跑 python birddb.py init")


def main():
    ap = argparse.ArgumentParser(description="鸟片库版本管理工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="当前版本与状态")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("check", help="一致性校验（CI 用）")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("bump", help="升版本号")
    p.add_argument("part", choices=["major", "minor", "patch"])
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_bump)

    p = sub.add_parser("tag", help="给当前提交打 tag")
    p.add_argument("--message", default="")
    p.set_defaults(func=cmd_tag)

    p = sub.add_parser("log", help="版本历史")
    p.set_defaults(func=cmd_log)

    p = sub.add_parser("doctor", help="体检依赖/模型/数据库")
    p.set_defaults(func=cmd_doctor)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

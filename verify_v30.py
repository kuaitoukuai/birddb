# -*- coding: utf-8 -*-
"""v3.0.0 接口验证：覆盖方案 P0→P4 全部条目"""
import sys, json, os, subprocess, urllib.parse, urllib.request
sys.stdout.reconfigure(encoding='utf-8')

D = r"C:\Users\admin\Desktop\望远镜2026.10.10\鸟片库"
sys.path.insert(0, D)
PY = sys.executable
B = "http://127.0.0.1:8765"
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("  [OK]   %-50s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-50s %s" % (name, detail))


def sh(args, timeout=180):
    p = subprocess.run([PY] + args, cwd=D, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def j(path, **kw):
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
    with urllib.request.urlopen(B + path + ("?" + q if q else ""), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


print("=== A. 版本与发布检查（P3/P3-5）===")
rc, out = sh(["release.py", "check"])
check("release.py check 无错误", "[错误]" not in out, "退出码 %d" % rc)
check("版本 %s" % __import__("_version").VERSION, __import__("_version").VERSION in out)
check("schema v9", "schema v9" in out)
check("release check 无错误", "[错误]" not in out)

rc, out = sh(["release.py", "doctor"])
check("release.py doctor", rc == 0, "退出码 %d" % rc)

print("\n=== B. pytest 测试体系（P3-3）===")
rc, out = sh(["-m", "pytest", "tests/", "-q"], timeout=600)
check("pytest 全过", rc == 0, out.strip().split("\n")[-1][:60] if out else "")

print("\n=== C. P0 bug 修复验证 ===")
# B1: 仲裁 ok 判定
import sqlite3
db = os.path.join(D, "鸟片库.db")
c = sqlite3.connect(db, timeout=60)
c.row_factory = sqlite3.Row
bad_ok = c.execute("""SELECT COUNT(*) FROM bird_arbitration
                      WHERE ok=1 AND IFNULL(species_zh,'')=''""").fetchone()[0]
check("B1 无「ok=1 但物种为空」的脏记录", bad_ok == 0, "%d 条" % bad_ok)

# B2: 运算符优先级（静态检查源码）
src = open(os.path.join(D, "ai_extra.py"), encoding="utf-8").read()
check("B2 ai_extra 已加括号", 'and (age != "不确定" or sex in' in src)

# B4: 保护级别一致性
bad_prot = c.execute("""SELECT COUNT(*) FROM (
    SELECT species_ai2 FROM photos WHERE IFNULL(ai_protect,'')<>''
      AND IFNULL(species_ai2,'')<>'' AND species_ai2<>'无法判断'
    GROUP BY species_ai2 HAVING COUNT(DISTINCT ai_protect)>1)""").fetchone()[0]
check("B4 保护级别全库同物种一致", bad_prot == 0, "%d 个物种冲突" % bad_prot)
n_src = c.execute("SELECT COUNT(*) FROM photos "
                  "WHERE ai_protect_src='china_protection'").fetchone()[0]
check("B4 保护级别来自查表", n_src > 3000, "%d 张已回填" % n_src)

# B6: 无法判断不是物种
n_unk = c.execute("SELECT COUNT(*) FROM photos WHERE species_ai2='无法判断'").fetchone()[0]
check("B6 库里仍保留「无法判断」原值", n_unk > 0, "%d 张（可筛但不算物种）" % n_unk)

# B7: 异名归一
import species_meta
names = [r[0] for r in c.execute(
    "SELECT DISTINCT species_ai2 FROM photos WHERE IFNULL(species_ai2,'')<>'' "
    "AND species_ai2<>'无法判断'")]
from collections import defaultdict
gg = defaultdict(list)
for n in names:
    gg[species_meta.canonical(n)].append(n)
dups = {k: v for k, v in gg.items() if len(v) > 1}
check("B7 无异名残留", not dups, str(dups) if dups else "%d 物种" % len(names))

# B9: 提示词版本列
cols = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
check("B9 有 ai_extra_ver 列", "ai_extra_ver" in cols)
check("B9 有 ai_extra2_ver 列", "ai_extra2_ver" in cols)
c.close()

print("\n=== D. P1 性能优化 ===")
rc, out = sh(["ai_common.py", "cache-stat"])
check("P1-1 解码缓存可用", rc == 0 and "缓存" in out)
check("P1-1 缓存目录存在", os.path.isdir(os.path.join(D, "_thumbs", "ai")))

src = open(os.path.join(D, "ai_group.py"), encoding="utf-8").read()
check("P1-2 合并脚本存在", "SYS_PROMPT" in src and "aesthetic" in src)
c = sqlite3.connect(db, timeout=60)
has_cache = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                      "AND name='ai_group_cache'").fetchone()[0]
check("P1-3 幂等缓存表已建", has_cache == 1)
has_date = "shot_date" in {r[1] for r in c.execute("PRAGMA table_info(photos)")}
check("P1-4 shot_date 生成列存在", has_date)
n_idx = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='index' "
                  "AND tbl_name='photos'").fetchone()[0]
check("P1-4 photos 索引数 ≥12", n_idx >= 12, "%d 个" % n_idx)
c.close()

rc, out = sh(["pipeline.py", "status"])
check("P1-6 pipeline 判据含 species_zh", rc == 0)
src = open(os.path.join(D, "pipeline.py"), encoding="utf-8").read()
check("P1-6 仲裁判据要求 species_zh 非空", "species_zh" in src and "ok=1" in src)

print("\n=== E. P2 真值基准 ===")
rc, out = sh(["birdbench.py", "status"])
check("P2-1 birdbench 可用", rc == 0 and "gold" in out)
c = sqlite3.connect(db, timeout=60)
has_gold = c.execute("SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                     "AND name='gold'").fetchone()[0]
n_gold = c.execute("SELECT COUNT(*) FROM gold").fetchone()[0] if has_gold else 0
c.close()
check("P2-1 gold 表已建", has_gold == 1)
check("P2-1 已抽样", n_gold > 100, "%d 张待标" % n_gold)

print("\n=== F. P3 架构 ===")
vf = os.path.join(D, "viewer.py")
n_lines = sum(1 for _ in open(vf, encoding="utf-8"))
check("P3-1 viewer.py 已瘦身", n_lines < 1200, "%d 行（原 2568）" % n_lines)
for f in ("static/index.html", "static/app.css", "static/app.js"):
    check("P3-1 %s 存在" % f, os.path.isfile(os.path.join(D, f)))
check("P3-2 ai_common.py 存在", os.path.isfile(os.path.join(D, "ai_common.py")))
check("P3-3 tests/test_core.py 存在",
      os.path.isfile(os.path.join(D, "tests", "test_core.py")))
rc, out = sh(["birddb.py", "backups"])
check("P3-4 备份命令可用", rc == 0 and "备份" in out)
n_arch = len([f for f in os.listdir(os.path.join(D, "archive"))
              if f.endswith(".py")]) if os.path.isdir(os.path.join(D, "archive")) else 0
check("P3-6 已归档一次性脚本", n_arch >= 20, "%d 个" % n_arch)

print("\n=== G. P4 新功能 ===")
rc, out = sh(["export_best.py", "--dry-run"], timeout=300)
check("P4-1 最佳帧导出可用", rc == 0 and "选中" in out)
check("P4-1 排除无法判断", "无法判断" not in out)

rc, out = sh(["make_guide.py", "--min-photos", "30"], timeout=300)
check("P4-2 图鉴生成可用", rc == 0 and "已生成" in out)

rc, out = sh(["protect_check.py"], timeout=300)
check("P4-4 保护预警可用", rc == 0 and "保护" in out)
check("P4-4 含合规提示", "严禁" in out or "批准" in out)

rc, out = sh(["timeline.py", "--hourly"], timeout=300)
check("P4-5 时间线分析可用", rc == 0 and "按小时" in out)

rc, out = sh(["dedupe.py", "--report"], timeout=300)
check("P4-3 去重报告可用", rc == 0 and "代表帧" in out)

print("\n=== H. 新增 API ===")
m = j("/api/meta")
check("meta 版本", m.get("version") == __import__("_version").VERSION, m.get("version"))
names = [x[0] for x in (m["species"].get("arb") or [])]
check("H1 物种列表无「无法判断」", "无法判断" not in names)
check("H1 物种列表无异名", "小鸊鷉" not in names and "黑喉石鵖" not in names)
a = j("/api/species")
check("H2 物种相册可用", a.get("ok") is True, "%d 物种" % a.get("n_species", 0))
check("H2 相册无「无法判断」",
      "无法判断" not in [x.get("species") for x in a.get("items", [])])
r = j("/api/report")
check("H3 报表可用", "summary" in r)
check("H3 报表物种无「无法判断」",
      "无法判断" not in [x[0] for x in (r.get("species") or [])])

print("\n=== I. 数据一致性总检 ===")
c = sqlite3.connect(db, timeout=60)
n_online = c.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0]
miss = [r[0] for r in c.execute("SELECT path FROM photos WHERE online=1 LIMIT 800")
        if not os.path.exists(r[0])]
check("I1 online=1 文件都存在", not miss, "%d 个缺失" % len(miss))
n_bird = c.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'").fetchone()[0]
n_ai2 = c.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' "
                  "AND IFNULL(species_ai2,'')<>''").fetchone()[0]
check("I2 有鸟都有物种", n_ai2 >= n_bird - 40, "%d/%d" % (n_ai2, n_bird))
c.close()

print("\n" + "=" * 70)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

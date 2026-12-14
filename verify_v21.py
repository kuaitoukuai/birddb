# -*- coding: utf-8 -*-
"""v2.1.0 验证：版本管理 + 流水线 + AI 生态美学 + 相册报表"""
import sys, os, json, subprocess, urllib.parse, urllib.request
sys.stdout.reconfigure(encoding='utf-8')

D = r"C:\Users\admin\Desktop\望远镜2026.10.10\鸟片库"
PY = sys.executable
B = "http://127.0.0.1:8765"
ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("  [OK]   %-46s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-46s %s" % (name, detail))


def sh(args):
    p = subprocess.run([PY] + args, cwd=D, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=180)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def j(path, **kw):
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
    with urllib.request.urlopen(B + path + ("?" + q if q else ""), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


print("=== A. 版本管理工具 ===")
rc, out = sh(["release.py", "status"])
check("release.py status 可跑", rc == 0, "退出码 %d" % rc)
check("显示版本 v2.1.0", "2.1.0" in out, out.split("\n")[1].strip()[:50] if out else "")
check("显示 schema v9", "schema" in out and "9" in out)
ok_git = "git" in out
check("显示 git 信息", ok_git)

rc, out = sh(["release.py", "check"])
check("release.py check 通过", rc == 0, "退出码 %d" % rc)
check("check 无错误", "[错误]" not in out, out.split("\n")[-1].strip()[:50])

rc, out = sh(["release.py", "doctor"])
check("release.py doctor 可跑", rc == 0, "退出码 %d" % rc)
check("doctor 列出依赖", "依赖" in out)
check("doctor 列出模型", "模型权重" in out)
check("doctor 列出数据表", "数据库表" in out)

rc, out = sh(["release.py", "log"])
check("release.py log 可跑", rc == 0)
check("log 含版本表", "CHANGELOG" in out)

print("\n=== B. 流水线 ===")
rc, out = sh(["pipeline.py", "status"])
check("pipeline status 可跑", rc == 0, "退出码 %d" % rc)
for layer in ("L0", "L1", "L2", "L3", "L4", "L5", "L6", "L7"):
    check("含层级 %s" % layer, layer in out)
check("含进度提示", "剩" in out)

rc, out = sh(["pipeline.py", "run", "--dry-run"])
check("pipeline run --dry-run 可跑", rc == 0, "退出码 %d" % rc)
check("dry-run 打印命令", "birddb.py" in out or "process" in out)

print("\n=== C. git 版本管理 ===")
rc, out = sh(["-c", "import subprocess;print(subprocess.run(['git','tag','-l'],cwd=r'%s',capture_output=True,text=True).stdout)" % D])
check("已有 tag", "v2.0.0" in out, out.strip()[:40])
rc, out = sh(["-c", "import subprocess;r=subprocess.run(['git','log','--oneline'],cwd=r'%s',capture_output=True,text=True);print(r.stdout)" % D])
check("有提交历史", "baseline" in out or "chore" in out or "feat" in out,
      out.split("\n")[0][:50] if out else "")

print("\n=== D. AI 生态美学维度 ===")
m = j("/api/meta")
check("版本 2.1.0", m.get("version") == "2.1.0", m.get("version"))
check("有生态美学覆盖", m.get("n_extra2", 0) > 0, "%d 张" % m.get("n_extra2", 0))
ex = m.get("extra") or {}
for k in ("ai_resident", "ai_protect", "ai_rarity", "ai_light", "ai_comp", "ai_env"):
    check("meta 含 %s" % k, k in ex and len(ex[k]) > 0,
          dict(list(ex.get(k, {}).items())[:3]))

print("\n=== E. 生态美学筛选 ===")
for key, val, label in (("ai_resident", "留鸟", "居留型=留鸟"),
                        ("ai_resident", "冬候鸟", "居留型=冬候鸟"),
                        ("ai_protect", "三有名录", "保护=三有名录"),
                        ("ai_rarity", "常见", "少见度=常见"),
                        ("ai_light", "顺光", "光线=顺光"),
                        ("ai_light", "逆光", "光线=逆光"),
                        ("ai_comp", "居中", "构图=居中"),
                        ("ai_env", "有水", "环境=有水")):
    r = j("/api/list", status="bird", size=1, **{key: val})
    check(label, "total" in r, "%d 张" % r.get("total", -1))

r = j("/api/list", status="bird", aesthetic_min=70, size=1)
check("美学≥70", "total" in r, "%d 张" % r.get("total", -1))
r = j("/api/list", status="bird", aesthetic_min=85, size=1)
check("美学≥85（精品）", "total" in r, "%d 张" % r.get("total", -1))
r = j("/api/list", status="bird", bgclean_min=0.8, size=1)
check("背景净度≥0.8", "total" in r, "%d 张" % r.get("total", -1))
r = j("/api/list", status="bird", has_extra2="1", size=1)
check("已判生态美学", r["total"] > 0, "%d 张" % r["total"])

print("\n=== F. 新排序 ===")
for od in ("aes", "bgclean"):
    r = j("/api/list", status="bird", order=od, size=3)
    check("排序 %s" % od, len(r["items"]) == 3, "%d 条" % len(r["items"]))
r = j("/api/list", status="bird", order="aes", size=5)
vals = [x["ai_aesthetic"] for x in r["items"] if x["ai_aesthetic"] is not None]
check("aes 降序", vals == sorted(vals, reverse=True), vals[:5])

print("\n=== G. 物种相册 API ===")
a = j("/api/species")
check("相册可用", a.get("ok") is True)
check("有物种数", a.get("n_species", 0) > 0, "%d 物种" % a.get("n_species", 0))
check("有封面图", any(x.get("cover_id") for x in a.get("items", [])),
      "首个 %s" % (a["items"][0].get("cover_id") if a.get("items") else "-"))
check("含美学均值", "aes" in (a["items"][0] if a.get("items") else {}))

print("\n=== H. 统计报表 API ===")
r = j("/api/report")
for k in ("summary", "age", "sex", "pose", "habitat", "quality",
          "resident", "protect", "rarity", "light", "comp", "env",
          "species", "score_hist", "aesthetic_hist"):
    check("报表含 %s" % k, k in r and (isinstance(r[k], (list, dict))),
          (len(r[k]) if isinstance(r[k], (list, dict)) else ""))
s = r.get("summary") or {}
check("summary 有物种数", s.get("species", 0) > 0, s.get("species"))
check("summary 有美学覆盖", s.get("n_extra2", 0) > 0, s.get("n_extra2"))

print("\n=== I. 详情含新字段 ===")
r = j("/api/list", status="bird", has_extra2="1", size=1)
if r["items"]:
    d = j("/api/detail/%d" % r["items"][0]["id"])
    p = d["photo"]
    for k in ("ai_resident", "ai_protect", "ai_rarity", "ai_aesthetic",
              "ai_comp", "ai_light", "ai_eye_contact", "ai_env",
              "ai_bg_clean", "ai_plumage_cat"):
        check("详情含 %s" % k, k in p, str(p.get(k))[:24])

print("\n=== J. 首页 ===")
with urllib.request.urlopen(B + "/", timeout=30) as rr:
    h = rr.read().decode("utf-8")
check("含 v2.1.0", "v2.1.0" in h)
check("含物种相册按钮", 'id="btn_album"' in h)
check("含报表按钮", 'id="btn_report"' in h)
check("含相册弹窗", 'id="album"' in h)
check("含报表弹窗", 'id="report"' in h)
for sid in ("f_ai_resident", "f_ai_protect", "f_ai_rarity", "f_ai_light", "f_ai_comp", "f_ai_env"):
    check("含筛选 %s" % sid, ('id="%s"' % sid) in h)
check("详情含生态属性", "生态属性" in h)
check("详情含美学评分", "美学评分" in h)

print("\n" + "=" * 66)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

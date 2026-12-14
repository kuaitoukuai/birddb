# -*- coding: utf-8 -*-
"""v2.0.0 接口验证：AI 额外判断 + birder + 多图"""
import sys, json, urllib.parse, urllib.request
sys.stdout.reconfigure(encoding='utf-8')
B = "http://127.0.0.1:8765"
ok = fail = 0


def j(path, **kw):
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
    with urllib.request.urlopen(B + path + ("?" + q if q else ""), timeout=90) as r:
        return json.loads(r.read().decode("utf-8"))


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("  [OK]   %-46s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-46s %s" % (name, detail))


print("=== A. 元数据 ===")
m = j("/api/meta")
check("version 2.0.0", m.get("version") == "2.0.0", m.get("version"))
check("有 AI 额外判断覆盖", m.get("n_extra", 0) > 0, "%d 张" % m.get("n_extra", 0))
check("有 birder 覆盖", m.get("n_bd", 0) > 0, "%d 张" % m.get("n_bd", 0))
ex = m.get("extra") or {}
check("extra 含五个维度", set(ex) >= {"ai_age", "ai_sex", "ai_pose", "ai_habitat", "ai_quality"},
      sorted(ex))
check("年龄有多个取值", len(ex.get("ai_age", {})) >= 2, dict(list(ex.get("ai_age", {}).items())[:4]))

print("\n=== B. AI 额外判断筛选 ===")
for key, val, label in (("ai_age", "成鸟", "年龄=成鸟"),
                        ("ai_age", "幼鸟", "年龄=幼鸟"),
                        ("ai_sex", "雄", "性别=雄"),
                        ("ai_sex", "雌", "性别=雌"),
                        ("ai_pose", "侧面", "姿态=侧面"),
                        ("ai_pose", "鸣叫", "姿态=鸣叫"),
                        ("ai_habitat", "水面", "生境=水面"),
                        ("ai_habitat", "芦苇丛", "生境=芦苇丛"),
                        ("ai_quality", "优", "可辨识度=优"),
                        ("ai_quality", "差", "可辨识度=差")):
    r = j("/api/list", status="bird", size=1, **{key: val})
    check(label, "total" in r, "%d 张" % r.get("total", -1))

print("\n=== C. 已判断/未判断 ===")
r = j("/api/list", status="bird", has_extra="1", size=1)
check("已判断", r["total"] > 0, "%d 张" % r["total"])
r = j("/api/list", status="bird", has_extra="0", size=1)
check("未判断", r["total"] >= 0, "%d 张" % r["total"])
r = j("/api/list", status="bird", has_bd="1", size=1)
check("有 birder 结果", r["total"] > 0, "%d 张" % r["total"])

print("\n=== D. 组合筛选 ===")
r = j("/api/list", status="bird", ai_age="成鸟", ai_quality="优", size=1)
check("成鸟+优", "total" in r, "%d 张" % r["total"])
r = j("/api/list", status="bird", ai_pose="侧面", ai_habitat="水面", size=1)
check("侧面+水面", "total" in r, "%d 张" % r["total"])
r = j("/api/list", status="bird", ai_quality="差", score_min=70, size=1)
check("差+高分（值得复核）", "total" in r, "%d 张" % r["total"])

print("\n=== E. 详情含新字段 ===")
r = j("/api/list", status="bird", has_extra="1", size=1)
if r["items"]:
    pid = r["items"][0]["id"]
    d = j("/api/detail/%d" % pid)
    p = d["photo"]
    for k in ("ai_age", "ai_sex", "ai_pose", "ai_habitat", "ai_quality",
              "ai_plumage", "ai_behavior", "ai_extra_imgs", "ai_age_sex_reason"):
        check("详情含 %s" % k, k in p, str(p.get(k))[:26])
    check("送图数 >=1", (p.get("ai_extra_imgs") or 0) >= 1, p.get("ai_extra_imgs"))

print("\n=== F. birder 详情 ===")
r = j("/api/list", status="bird", has_bd="1", size=1)
if r["items"]:
    d = j("/api/detail/%d" % r["items"][0]["id"])
    p = d["photo"]
    check("含 species_bd", bool(p.get("species_bd")), p.get("species_bd"))
    check("含 species_bd_src", bool(p.get("species_bd_src")), p.get("species_bd_src"))
    check("含 species_bd_zh", "species_bd_zh" in p, p.get("species_bd_zh"))

print("\n=== G. 排序 ===")
for od in ("bdconf", "arbconf", "arbstab"):
    r = j("/api/list", status="bird", order=od, size=3)
    check("排序 %s" % od, len(r["items"]) == 3, "%d 条" % len(r["items"]))

print("\n=== H. 首页 ===")
with urllib.request.urlopen(B + "/", timeout=30) as rr:
    h = rr.read().decode("utf-8")
check("含 v2.0.0", "v2.0.0" in h)
for sid in ("f_ai_age", "f_ai_sex", "f_ai_pose", "f_ai_habitat", "f_ai_quality"):
    check("含筛选 %s" % sid, ('id="%s"' % sid) in h)
check("详情含 AI 额外判断", "AI 额外判断" in h)
check("详情含 birder", "birder" in h)

print("\n=== I. 导出 ===")
with urllib.request.urlopen(B + "/api/export?status=bird&has_extra=1", timeout=90) as rr:
    txt = rr.read().decode("utf-8-sig")
check("导出成功", len(txt) > 100, "%d 字节" % len(txt))

print("\n" + "=" * 64)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

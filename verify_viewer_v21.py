# -*- coding: utf-8 -*-
"""v2.1 接口验证：主题 / 新筛选 / 新详情"""
import sys, json, urllib.parse, urllib.request
sys.stdout.reconfigure(encoding='utf-8')
B = "http://127.0.0.1:8765"
ok = fail = 0


def j(path, **kw):
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
    with urllib.request.urlopen(B + path + ("?" + q if q else ""), timeout=60) as r:
        return json.loads(r.read().decode("utf-8"))


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("  [OK]   %-44s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-44s %s" % (name, detail))


print("=== A. 元数据（新列覆盖）===")
m = j("/api/meta")
check("version", m.get("version") == "1.7.1", m.get("version"))
check("六个物种模型表", set(m["species"]) == {"ens", "bt", "alt", "ai", "l14", "final"},
      sorted(m["species"]))
check("有 BirdTrace 覆盖数", m["n_bt"] > 0, "%d 张" % m["n_bt"])
check("actions 字段存在", "actions" in m, m.get("actions"))

print("\n=== B. 融合模型筛选 ===")
r = j("/api/list", status="bird", model="ens", size=1)
check("model=ens 有结果", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", model="bt", size=1)
check("model=bt 有结果", r["total"] > 0, r["total"])

print("\n=== C. 新筛选维度 ===")
r = j("/api/list", status="bird", has="bt", size=1)
check("has=bt", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", agree="agree", size=1)
check("agree=agree（两模型一致）", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", agree="disagree", size=1)
check("agree=disagree", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", has_pose="1", size=1)
check("has_pose=1", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", has_pose="0", size=1)
check("has_pose=0", r["total"] >= 0, r["total"])

print("\n=== D. 排序新增 ===")
for od in ("conf", "btconf", "head"):
    r = j("/api/list", status="bird", order=od, size=3)
    check("排序 %s" % od, "items" in r, "%d 条" % len(r["items"]))

print("\n=== E. 详情含新字段 ===")
# 找一张有 birdpose 的
r = j("/api/list", status="bird", has_pose="1", size=1)
if r["items"]:
    pid = r["items"][0]["id"]
    d = j("/api/detail/%d" % pid)
    p = d["photo"]
    for k in ("species_bt", "species_ens", "q_head", "action", "eye_l_vis", "flight_p", "roi_px"):
        check("详情含 %s" % k, k in p, str(p.get(k))[:30])
else:
    print("  （还没有 birdpose 数据，跳过）")

print("\n=== F. 首页含主题切换 ===")
with urllib.request.urlopen(B + "/", timeout=30) as rr:
    h = rr.read().decode("utf-8")
check("含 theme_box", 'id="theme_box"' in h)
check("含 dark/light/gray", all(('data-theme="%s"' % t) in h for t in ("dark", "light", "gray")))
check("含 v1.7.1", "v1.7.1" in h)
check("含动作筛选", 'id="f_action"' in h)
check("含鸟眼筛选", 'id="f_eye"' in h)
check("含头部锐度筛选", 'id="f_head_min"' in h)
check("模型下拉含融合", 'value="ens"' in h)

print("\n=== G. 导出 CSV 新列 ===")
with urllib.request.urlopen(B + "/api/export?status=bird&size=5", timeout=60) as rr:
    txt = rr.read().decode("utf-8-sig")
head = txt.split("\n")[0]
for col in ("融合物种", "BirdTrace物种", "动作", "头部锐度", "左眼可见"):
    check("导出含 %s" % col, col in head)

print("\n" + "=" * 60)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

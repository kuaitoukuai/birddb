# -*- coding: utf-8 -*-
"""v1.9.0 接口验证：AI 裁决 + 知识库 + 清空标注后状态"""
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
        ok += 1; print("  [OK]   %-44s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-44s %s" % (name, detail))


print("=== A. 元数据 ===")
m = j("/api/meta")
check("version 1.9.0", m.get("version") == "1.9.0", m.get("version"))
check("七个物种模型表", set(m["species"]) == {"arb", "ens", "bt", "alt", "ai", "l14", "final"},
      sorted(m["species"]))
check("AI 已裁决组数 >0", m.get("n_arb_grp", 0) > 0, "%d 组" % m.get("n_arb_grp", 0))
check("AI 已回填张数 >0", m.get("n_arb", 0) > 0, "%d 张" % m.get("n_arb", 0))

print("\n=== B. 标注已清空 ===")
r = j("/api/list", status="bird", verdict="pick", size=1)
check("已入选 = 0", r["total"] == 0, r["total"])
r = j("/api/list", status="bird", verdict="reject", size=1)
check("已剔除 = 0", r["total"] == 0, r["total"])
r = j("/api/list", status="bird", verdict="none", size=1)
check("全部未标注", r["total"] == m["total_bird"], r["total"])

print("\n=== C. AI 裁决筛选 ===")
r = j("/api/list", status="bird", model="arb", size=1)
check("model=arb", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", arb_vote="correct", size=1)
check("只看 AI 纠正", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", arb_vote="confirm", size=1)
check("只看 AI 确认", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", arb_vote="unsure", size=1)
check("只看 AI 存疑", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", has_arb="1", size=1)
check("已裁决", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", has_arb="0", size=1)
check("未裁决", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", arb_stab_min=0.9, size=1)
check("自洽率>=0.9", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", arb_conf_min=0.8, size=1)
check("AI 置信>=0.8", r["total"] > 0, r["total"])

print("\n=== D. AI 排序 ===")
for od in ("arbconf", "arbstab"):
    r = j("/api/list", status="bird", order=od, size=3)
    check("排序 %s" % od, len(r["items"]) == 3, "%d 条" % len(r["items"]))
r = j("/api/list", status="bird", order="arbconf", size=3)
vals = [x["species_ai2_p"] for x in r["items"] if x["species_ai2_p"] is not None]
check("arbconf 降序", vals == sorted(vals, reverse=True), vals)

print("\n=== E. 详情含 AI 知识与依据 ===")
r = j("/api/list", status="bird", has_arb="1", arb_conf_min=0.7, size=1)
if r["items"]:
    pid = r["items"][0]["id"]
    d = j("/api/detail/%d" % pid)
    p = d["photo"]
    check("详情有 species_ai2", bool(p.get("species_ai2")), p.get("species_ai2"))
    check("详情有学名", bool(p.get("species_ai2_sci")), p.get("species_ai2_sci"))
    check("详情有自洽率", p.get("species_ai2_stab") is not None, p.get("species_ai2_stab"))
    a = d.get("arb")
    check("arb 记录存在", a is not None)
    if a:
        check("arb 有判断依据", bool(a.get("reason")), (a.get("reason") or "")[:40])
        check("arb 有特征列表", isinstance(a.get("features"), list) and len(a["features"]) > 0,
              "%d 条" % len(a.get("features") or []))
        check("arb 有备选物种", isinstance(a.get("alternatives"), list),
              "%d 条" % len(a.get("alternatives") or []))
        check("arb 有采样明细", isinstance(a.get("samples"), list), "%d 次" % len(a.get("samples") or []))
        check("arb 有模型名", bool(a.get("model")), a.get("model"))

print("\n=== F. 知识库 ===")
k = j("/api/knowledge")
check("知识库可用", k.get("ok") is True)
check("物种数 >0", k.get("n_species", 0) > 0, "%d 物种" % k.get("n_species", 0))
check("案例数 >0", k.get("n_cases", 0) > 0, "%d 案例" % k.get("n_cases", 0))
top = k["items"][0]
check("列表含鉴别要点", isinstance(top.get("top_features"), list), top.get("species_zh"))
check("列表含易混种", "confusable" in top)

sp = top["species_zh"]
kd = j("/api/knowledge", species=sp)
check("单物种详情", kd.get("ok") is True, sp)
if kd.get("ok"):
    it = kd["item"]
    check("有鉴别要点", len(kd.get("features") or []) > 0, "%d 条特征" % len(kd.get("features") or []))
    check("有案例", len(kd.get("cases") or []) > 0, "%d 条案例" % len(kd.get("cases") or []))
    check("案例含依据", bool((kd["cases"][0] or {}).get("reason")),
          (kd["cases"][0].get("reason") or "")[:40])
    check("统计字段齐全",
          all(k in it for k in ("n_cases", "n_groups", "avg_conf", "avg_stab")))

print("\n=== G. 首页 ===")
with urllib.request.urlopen(B + "/", timeout=30) as rr:
    h = rr.read().decode("utf-8")
check("含 v1.9.0", "v1.9.0" in h)
check("含知识库按钮", 'id="btn_know"' in h)
check("含知识库弹窗", 'id="know"' in h)
check("模型下拉含 arb", 'value="arb"' in h)
check("含 AI 裁决筛选", 'id="f_has_arb"' in h)

print("\n" + "=" * 62)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

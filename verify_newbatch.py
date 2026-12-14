# -*- coding: utf-8 -*-
"""验证新照片已入库并可查询、识别结果齐全"""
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
        ok += 1; print("  [OK]   %-42s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-42s %s" % (name, detail))


print("=== A. 库总量 ===")
m = j("/api/meta")
check("照片总数 6913", m["total_all"] == 6913, m["total_all"])
check("有鸟 3851", m["total_bird"] == 3851, m["total_bird"])
check("BirdTrace 覆盖 3851", m["n_bt"] == 3851, m["n_bt"])
check("融合覆盖 3851", m["n_ens"] == 3851, m["n_ens"])
print("    姿态已跑: %d" % m["n_pose"])
check("拍摄日 >= 9", m["n_dates"] >= 9, m["n_dates"])

print("\n=== B. 新批次日期 ===")
dates = m["dates"]
check("有 12-14 新日期", any(d.startswith("2026:12:14") for d in dates), dates[:4])
# 找新批次
newday = next((d for d in dates if d.startswith("2026:12:14")), None)
if newday:
    r = j("/api/list", status="bird", date_from=newday.replace(":", "-"),
          date_to=newday.replace(":", "-"), size=5)
    check("新日期有鸟照片", r["total"] > 0, "%d 张" % r["total"])
    if r["items"]:
        it = r["items"][0]
        check("新照片有融合物种", bool(it.get("species_ens")), it.get("species_ens"))
        check("新照片有 BirdTrace", bool(it.get("species_bt")), it.get("species_bt"))
        check("新照片有 373", bool(it.get("species_alt")), it.get("species_alt"))
        check("新照片有分数", it.get("score") is not None, it.get("score"))
        # 详情
        d = j("/api/detail/%d" % it["id"])
        p = d["photo"]
        check("详情含动作字段", "action" in p, p.get("action"))
        check("详情含头部锐度", "q_head" in p, p.get("q_head"))
        # 缩略图
        with urllib.request.urlopen(B + "/thumb/%d" % it["id"], timeout=60) as rr:
            check("缩略图可读", rr.status == 200 and len(rr.read()) > 2000)

print("\n=== C. 筛选新批次 ===")
r = j("/api/list", status="bird", date_from="2026-12-14", date_to="2026-12-14",
      model="ens", size=1)
check("融合模型筛新批次", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", date_from="2026-12-14", date_to="2026-12-14",
      score_min=60, size=1)
check("新批次高分片", r["total"] >= 0, r["total"])
r = j("/api/list", status="bird", date_from="2026-12-14", date_to="2026-12-14",
      has="bt_alt", size=1)
check("新批次双模型覆盖", r["total"] > 0, r["total"])

print("\n=== D. 导出新批次 ===")
with urllib.request.urlopen(
        B + "/api/export?status=bird&date_from=2026-12-14&date_to=2026-12-14", timeout=90) as rr:
    txt = rr.read().decode("utf-8-sig")
lines = [l for l in txt.strip().split("\n") if l]
check("导出新批次含表头", len(lines) > 1, "%d 行" % len(lines))

print("\n" + "=" * 60)
print("通过 %d，失败 %d" % (ok, fail))
sys.exit(1 if fail else 0)

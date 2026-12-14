# -*- coding: utf-8 -*-
"""对 viewer v2.0 的每个筛选维度做一次 HTTP 端到端校验"""
import sys, json, urllib.parse, urllib.request

sys.stdout.reconfigure(encoding='utf-8')
B = "http://127.0.0.1:8765"


def get(path, **kw):
    q = urllib.parse.urlencode({k: v for k, v in kw.items() if v not in (None, "")})
    url = B + path + ("?" + q if q else "")
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.status, r.read()


def j(path, **kw):
    s, b = get(path, **kw)
    return json.loads(b.decode("utf-8"))


ok = fail = 0


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [OK]   %-42s %s" % (name, detail))
    else:
        fail += 1
        print("  [FAIL] %-42s %s" % (name, detail))


print("=== A. 元数据 ===")
m = j("/api/meta")
check("meta 有 version", m.get("version") == "1.6.0", m.get("version"))
check("meta total_all=6258", m["total_all"] == 6258, m["total_all"])
check("meta 四个模型物种表", set(m["species"]) == {"ai", "l14", "alt", "final"})

print("\n=== B. 日期筛选 ===")
for d, exp in (("2026-12-13", 395), ("2026-12-12", 0), ("2026-12-11", 1169)):
    r = j("/api/list", status="bird", date_from=d, date_to=d, size=1)
    check("date=%s 有鸟 %d" % (d, exp), r["total"] == exp, "实际 %d" % r["total"])
r = j("/api/list", status="bird", date_from="2026-12-12", date_to="2026-12-13", size=1)
check("日期区间 12-12~12-13 = 395", r["total"] == 395, r["total"])
r = j("/api/list", status="", date_from="2026-12-12", date_to="2026-12-13", size=1)
check("区间含无鸟 = 1628", r["total"] == 1628, r["total"])

print("\n=== C. 分数筛选 ===")
r = j("/api/list", status="bird", score_min=80, size=1)
check("score>=80 = 227", r["total"] == 227, r["total"])
r = j("/api/list", status="bird", score_min=60, score_max=70, size=1)
check("60<=score<=70 = 530", r["total"] == 530, r["total"])

print("\n=== D. 物种筛选（按模型）===")
for mk, sp in (("final", "白鹭"), ("ai", "白头鹎"), ("l14", "红耳鹎"), ("alt", "灰头鹀")):
    r = j("/api/list", status="bird", model=mk, species=sp, size=1)
    check("model=%s species=%s" % (mk, sp), r["total"] > 0, "total=%d" % r["total"])
r = j("/api/list", status="bird", model="final", species="白头鹎", size=1)
check("新批次 白头鹎 出现在 final 里", r["total"] == 196, r["total"])

print("\n=== E. 模型覆盖 / 一致性 ===")
r = j("/api/list", status="bird", has="l14", size=1)
check("has=l14 = 25", r["total"] == 25, r["total"])
r = j("/api/list", status="bird", has="alt", size=1)
check("has=alt = 111", r["total"] == 111, r["total"])
r = j("/api/list", status="bird", has="l14,alt", size=1)
check("has=l14+alt = 0（无交集）", r["total"] == 0, r["total"])
r = j("/api/list", status="bird", has="any2", size=1)
check("has=any2 = 136", r["total"] == 136, r["total"])
r = j("/api/list", status="bird", agree="disagree", size=1)
check("b32 与 l14 不一致 = 23", r["total"] == 23, r["total"])
r = j("/api/list", status="bird", agree="agree", size=1)
check("b32 与 l14 一致 = 2", r["total"] == 2, r["total"])

print("\n=== F. 置信度筛选 ===")
r = j("/api/list", status="bird", model="ai", conf_min=0.8, size=1)
check("b32 置信>=0.8", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", model="ai", conf_min=0.95, size=1)
check("b32 置信>=0.95 = 141", r["total"] == 141, r["total"])

print("\n=== G. 标注筛选 ===")
r = j("/api/list", status="bird", verdict="pick", size=1)
check("已入选", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", verdict="reject", size=1)
check("已剔除", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", verdict="none", size=1)
check("未标注", r["total"] > 0, r["total"])

print("\n=== H. 鸟框 / ISO / 快门 / 组号 ===")
r = j("/api/list", status="bird", box_min=600, size=1)
check("鸟框>=600px", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", iso_min=6400, size=1)
check("ISO>=6400", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", shutter_max=0.001, size=1)
check("快门<=1/1000", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", group=330, size=10)
check("组号 330 有结果", r["total"] > 0, r["total"])

print("\n=== I. 关键词 / 在线 ===")
r = j("/api/list", status="bird", q="白头鹎", size=1)
check("关键词 白头鹎", r["total"] > 0, r["total"])
r = j("/api/list", status="bird", q="9L5A5647", size=1)
check("关键词 文件名", r["total"] == 1, r["total"])
r = j("/api/list", status="", online="0", size=1)
check("仅失效记录 = 51", r["total"] == 51, r["total"])

print("\n=== J. 排序 ===")
r = j("/api/list", status="bird", order="score", size=3)
sc = [x["score"] for x in r["items"]]
check("score 降序", sc == sorted(sc, reverse=True), sc)
r = j("/api/list", status="bird", order="time_asc", size=3)
t = [x["shot_at"] for x in r["items"]]
check("time 升序", t == sorted(t), t)
r = j("/api/list", status="bird", order="box", size=3)
bx = [x["box_long"] or 0 for x in r["items"]]
check("box 降序", bx == sorted(bx, reverse=True), [round(v) for v in bx])

print("\n=== K. 详情接口 ===")
d = j("/api/detail/6110")
check("detail ok", d["ok"] is True)
check("detail 含 photo 全字段", "species_l14" in d["photo"] and "q_eye" in d["photo"])
check("detail 含 detections", isinstance(d["detections"], list), len(d["detections"]))
d2 = j("/api/detail/79")
check("detail 含 labels", len(d2["labels"]) > 0, d2["labels"])
d3 = j("/api/detail/2808")
check("detail 含 tools", len(d3["tools"]) > 0, [x["tool"] for x in d3["tools"]])
d4 = j("/api/detail/999999")
check("不存在的 id 优雅失败", d4["ok"] is False, d4.get("msg"))

print("\n=== L. 图片 / 缩略图 ===")
for path, name in (("/thumb/6110", "缩略图 新批次"),
                   ("/image/6110?kind=crop&pad=0.35&max=2400", "大图 裁切"),
                   ("/image/6110?kind=full&pad=0&max=2400", "大图 全幅"),
                   ("/image/6110?kind=full&max=4000", "大图 4000px"),
                   ("/thumb/1", "缩略图 老批次")):
    s, b = get(path)
    check(name, s == 200 and len(b) > 2000, "%d bytes" % len(b))
s, b = get("/image/1?kind=crop")  # 无框记录
check("无框记录裁切退化正常", s == 200, "%d bytes" % len(b))

print("\n=== M. 导出 CSV ===")
s, b = get("/api/export", status="bird", date_from="2026-12-13", date_to="2026-12-13")
txt = b.decode("utf-8-sig")
lines = txt.strip().split("\n")
check("导出 12-13 = 396 行(含表头)", len(lines) == 396, len(lines))
check("导出表头含三模型列", "l14物种" in lines[0] and "373物种" in lines[0])

print("\n=== N. 首页 ===")
s, b = get("/")
h = b.decode("utf-8")
check("首页 200", s == 200)
check("首页含 v1.6.0", "v1.6.0" in h)
check("首页含缩放按钮", 'data-zoom="in"' in h)
check("首页含上一张/下一张", 'id="lbPrev"' in h and 'id="lbNext"' in h)
check("首页含模型选择", 'id="f_model"' in h)
check("首页含日期区间", 'id="f_date_from"' in h)

print("\n=== O. 分页 ===")
r = j("/api/list", status="bird", size=48, page=1)
p1 = [x["id"] for x in r["items"]]
r2 = j("/api/list", status="bird", size=48, page=2)
p2 = [y["id"] for y in r2["items"]]
check("分页不重复", not (set(p1) & set(p2)), "%d/%d" % (len(p1), len(p2)))
r3 = j("/api/list", status="bird", size=48, page=999)
check("越界页返回空", r3["items"] == [], len(r3["items"]))

print("\n" + "=" * 60)
print("通过 %d 项，失败 %d 项" % (ok, fail))
sys.exit(1 if fail else 0)

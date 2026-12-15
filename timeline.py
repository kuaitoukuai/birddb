# -*- coding: utf-8 -*-
"""timeline.py —— 拍摄时间线与出片率分析（P4-5）

拍鸟有个强规律：**晨昏最活跃**（日出后 1 小时内、日落前 1 小时）。
如果知道自己哪个时段出片率高，下次就知道该几点出发。

分析维度：
    1. 按天：拍了多少 / 有鸟多少 / 平均分 / 出片率（有鸟占比）
    2. 按小时：晨昏规律、哪个时段可辨识度最高
    3. 按物种 × 时间段：某物种什么时候最容易拍到
    4. 按 ISO/快门：光线条件与画质的取舍

用法：
    python timeline.py                # 全部分析
    python timeline.py --days 20      # 只看最近 20 天
    python timeline.py --hourly       # 只看小时分布
    python timeline.py --species 池鹭
    python timeline.py --html         # 生成图表 HTML
"""
import os
import sys
import html
import sqlite3
import argparse
from collections import defaultdict, Counter

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")


def fetch(con, days=None, species=None):
    where = ["online=1"]
    args = []
    if species:
        where.append("species_ai2=?")
        args.append(species)
    sql = """SELECT id, shot_at, shot_date, status, score, species_ai2,
                    ai_quality, ai_aesthetic, ai_light, iso, shutter_s, focal
             FROM photos WHERE %s AND shot_at IS NOT NULL
             ORDER BY shot_at""" % " AND ".join(where)
    rows = [dict(r) for r in con.execute(sql, args)]
    if days:
        dates = sorted({r["shot_date"] for r in rows if r["shot_date"]})
        keep = set(dates[-days:])
        rows = [r for r in rows if r["shot_date"] in keep]
    return rows


def by_day(rows):
    d = defaultdict(lambda: {"n": 0, "bird": 0, "score": [], "aes": [],
                             "sp": Counter(), "q_you": 0, "q_cha": 0})
    for r in rows:
        k = r["shot_date"]
        if not k:
            continue
        x = d[k]
        x["n"] += 1
        if r["status"] == "bird":
            x["bird"] += 1
            if r["score"] is not None:
                x["score"].append(r["score"])
            if r["ai_aesthetic"] is not None:
                x["aes"].append(r["ai_aesthetic"])
            if r["species_ai2"] and r["species_ai2"] != "无法判断":
                x["sp"][r["species_ai2"]] += 1
            if r["ai_quality"] == "优":
                x["q_you"] += 1
            if r["ai_quality"] == "差":
                x["q_cha"] += 1
    return d


def by_hour(rows):
    d = defaultdict(lambda: {"n": 0, "bird": 0, "aes": [], "score": [],
                             "q_you": 0, "q_cha": 0, "light": Counter()})
    for r in rows:
        t = r["shot_at"] or ""
        # 格式 2026:12:13 07:42:11
        try:
            hh = int(t[11:13])
        except (ValueError, IndexError):
            continue
        x = d[hh]
        x["n"] += 1
        if r["status"] == "bird":
            x["bird"] += 1
            if r["ai_aesthetic"] is not None:
                x["aes"].append(r["ai_aesthetic"])
            if r["score"] is not None:
                x["score"].append(r["score"])
            if r["ai_quality"] == "优":
                x["q_you"] += 1
            if r["ai_quality"] == "差":
                x["q_cha"] += 1
            if r["ai_light"]:
                x["light"][r["ai_light"]] += 1
    return d


def avg(lst):
    return sum(lst) / len(lst) if lst else None


def bar(v, mx, width=28, ch="█"):
    if not mx or not v:
        return ""
    n = int(round(v / mx * width))
    return ch * max(0, n)


def print_days(d, limit=30):
    keys = sorted(d.keys(), reverse=True)[:limit]
    if not keys:
        print("没有按天数据")
        return
    allavg = [avg(d[k]["score"]) or 0 for k in keys]
    mx = max(allavg) if allavg else 0
    print("=== 按天（最近 %d 天）===" % len(keys))
    print("%-12s %6s %6s %8s %7s %7s %7s  %s"
          % ("日期", "总数", "有鸟", "出片率", "平均分", "美学", "优/差", ""))
    print("-" * 88)
    for k in keys:
        x = d[k]
        rate = 100.0 * x["bird"] / max(1, x["n"])
        sc = avg(x["score"])
        ae = avg(x["aes"])
        print("%-12s %6d %6d %7.1f%% %7s %7s %3d/%d  %s"
              % (k, x["n"], x["bird"], rate,
                 ("%.1f" % sc) if sc else "-",
                 ("%.0f" % ae) if ae else "-",
                 x["q_you"], x["q_cha"],
                 bar(sc or 0, mx, 18)))


def print_hours(d):
    if not d:
        print("没有按小时数据")
        return
    mx = max(x["bird"] for x in d.values()) or 1
    print("\n=== 按小时（晨昏规律）===")
    print("%-6s %6s %6s %9s %8s %6s  %s"
          % ("时刻", "总数", "有鸟", "平均美学", "平均分", "优片", ""))
    print("-" * 74)
    best_h = None
    for h in sorted(d):
        x = d[h]
        ae = avg(x["aes"])
        sc = avg(x["score"])
        if x["bird"]:
            if best_h is None or (ae or 0) > (avg(d[best_h]["aes"]) or 0):
                best_h = h
        print("%02d:00  %6d %6d %9s %8s %6d  %s"
              % (h, x["n"], x["bird"],
                 ("%.0f" % ae) if ae else "-",
                 ("%.1f" % sc) if sc else "-",
                 x["q_you"], bar(x["bird"], mx, 26)))
    if best_h is not None:
        print("\n→ 出片最多的时段：%02d:00（美学均值 %.0f）"
              % (best_h, avg(d[best_h]["aes"]) or 0))

    # 光线分布
    lt = Counter()
    for x in d.values():
        lt.update(x["light"])
    if lt:
        print("\n=== 光线条件分布 ===")
        mx2 = max(lt.values())
        for k, v in lt.most_common():
            print("  %-8s %5d  %s" % (k, v, bar(v, mx2, 24)))


def print_species_time(rows):
    """物种 × 时间段：某物种什么时候最容易拍"""
    d = defaultdict(lambda: Counter())
    for r in rows:
        if r["status"] != "bird":
            continue
        sp = r["species_ai2"]
        if not sp or sp == "无法判断":
            continue
        t = r["shot_at"] or ""
        try:
            hh = int(t[11:13])
        except (ValueError, IndexError):
            continue
        seg = "清晨(5-9)" if 5 <= hh < 9 else \
              "上午(9-12)" if 9 <= hh < 12 else \
              "午后(12-16)" if 12 <= hh < 16 else \
              "黄昏(16-19)" if 16 <= hh < 19 else "夜间"
        d[sp][seg] += 1

    print("\n=== 物种 × 时段（前 15 物种）===")
    segs = ["清晨(5-9)", "上午(9-12)", "午后(12-16)", "黄昏(16-19)", "夜间"]
    print("%-14s %8s %8s %8s %8s %6s  %s"
          % ("物种", segs[0].split("(")[0], segs[1].split("(")[0],
             segs[2].split("(")[0], segs[3].split("(")[0], "夜间", "主要时段"))
    total = Counter()
    for sp, c in d.items():
        total[sp] = sum(c.values())
    for sp, n in total.most_common(15):
        c = d[sp]
        peak = c.most_common(1)[0][0] if c else "-"
        print("%-14s %8d %8d %8d %8d %6d  %s"
              % (sp, c.get(segs[0], 0), c.get(segs[1], 0),
                 c.get(segs[2], 0), c.get(segs[3], 0),
                 c.get("夜间", 0), peak))


def make_html(day_d, hour_d, out):
    """生成一个简单的时间线图表页（纯 CSS 柱状图，无外部依赖）"""
    keys = sorted(day_d.keys())
    if not keys:
        print("无数据，跳过 HTML")
        return
    # 每日柱
    mx_bird = max(day_d[k]["bird"] for k in keys) or 1
    daybars = []
    for k in keys:
        x = day_d[k]
        hgt = int(x["bird"] / mx_bird * 160)
        ae = avg(x["aes"])
        tip = "%s\\n有鸟 %d / 总 %d\\n美学 %.0f" % (k, x["bird"], x["n"], ae or 0)
        daybars.append(
            '<div class="col" title="%s"><i style="height:%dpx"></i>'
            '<span>%s</span></div>' % (html.escape(tip), max(2, hgt), k[5:]))

    # 24 小时柱
    mx_h = max((hour_d[h]["bird"] for h in hour_d), default=1) or 1
    hourbars = []
    for h in range(24):
        x = hour_d.get(h) or {"bird": 0, "aes": [], "q_you": 0}
        hgt = int(x["bird"] / mx_h * 140)
        ae = avg(x["aes"])
        tip = "%02d:00\\n有鸟 %d\\n美学 %.0f" % (h, x["bird"], ae or 0)
        cls = "peak" if ae and ae >= 45 else ""
        hourbars.append(
            '<div class="hcol %s" title="%s"><i style="height:%dpx"></i>'
            '<span>%d</span></div>' % (cls, html.escape(tip), max(2, hgt), h))

    doc = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>拍摄时间线</title><style>
body{margin:0;background:#0e1014;color:#e6e8ec;
     font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:26px 20px 50px}
h1{font-size:24px;margin:0 0 4px}
.sub{color:#8b93a1;font-size:13px;margin-bottom:26px}
h2{font-size:15px;color:#b8c0cd;margin:26px 0 12px;font-weight:600}
.chart{display:flex;align-items:flex-end;gap:4px;height:190px;
       background:#161a21;border:1px solid #232833;border-radius:10px;padding:14px 12px 26px}
.col{flex:1;display:flex;flex-direction:column;justify-content:flex-end;
     align-items:center;height:100%;position:relative}
.col i{display:block;width:100%;background:linear-gradient(#4a8fe8,#2a5fa8);
       border-radius:3px 3px 0 0;min-height:2px}
.col span{position:absolute;bottom:-20px;font-size:10px;color:#6b7484;white-space:nowrap}
.hcol{flex:1;display:flex;flex-direction:column;justify-content:flex-end;
      align-items:center;height:100%;position:relative}
.hcol i{display:block;width:70%;background:linear-gradient(#5aa9ff,#2a5fa8);
        border-radius:3px 3px 0 0;min-height:2px}
.hcol.peak i{background:linear-gradient(#ffd07a,#c98a1e)}
.hcol span{position:absolute;bottom:-20px;font-size:10px;color:#6b7484}
</style></head><body><div class="wrap">
<h1>拍摄时间线</h1>
<div class="sub">每日有鸟数 · 24 小时出片规律（金色 = 美学均值 ≥45 的高质量时段）</div>
<h2>按天（有鸟数量）</h2>
<div class="chart">@@DAY@@</div>
<h2>按小时（晨昏规律）</h2>
<div class="chart">@@HOUR@@</div>
</div></body></html>"""
    doc = doc.replace("@@DAY@@", "".join(daybars)).replace("@@HOUR@@", "".join(hourbars))

    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(doc)
    print("\n已生成图表：%s" % out)


def main():
    ap = argparse.ArgumentParser(description="拍摄时间线与出片率分析")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--days", type=int, default=0, help="只看最近 N 天")
    ap.add_argument("--species", default="")
    ap.add_argument("--hourly", action="store_true", help="只看小时分布")
    ap.add_argument("--html", action="store_true", help="生成图表 HTML")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    # 老库可能没有 shot_date
    if "shot_date" not in cols:
        con.execute("ALTER TABLE photos ADD COLUMN shot_date TEXT")
        con.execute("UPDATE photos SET shot_date=substr(shot_at,1,10) WHERE shot_at IS NOT NULL")
        con.commit()

    rows = fetch(con, a.days, a.species or None)
    con.close()
    if not rows:
        print("没有数据")
        return

    n_bird = sum(1 for r in rows if r["status"] == "bird")
    print("=== 概览 ===")
    print("  样本 %d 张（有鸟 %d，%.1f%%）" % (len(rows), n_bird,
                                            100.0 * n_bird / len(rows)))
    if a.species:
        print("  物种筛选：%s" % a.species)
    d = by_day(rows)
    h = by_hour(rows)
    print("  覆盖 %d 个拍摄日" % len(d))

    if not a.hourly:
        print()
        print_days(d, limit=30 if not a.days else a.days)
    print_hours(h)
    if not a.hourly and not a.species:
        print_species_time(rows)
    if a.html:
        out = os.path.join(HERE, "时间线_%s.html"
                           % __import__("datetime").datetime.now().strftime("%Y%m%d"))
        make_html(d, h, out)


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
import sqlite3, statistics as st

c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
SEG = [("A 12:15-12:36:56", "12:15:00", "12:36:56"),
       ("B 12:38-13:07", "12:38:00", "13:07:59"),
       ("C 13:34-13:49", "13:34:00", "13:49:59")]

Q = ("select iso,shutter,shutter_s,under,over,box_long,q_focus,group_id from photos "
     "where shot_at like '2026:12:11%' and substr(shot_at,12)>=? and substr(shot_at,12)<=?")

print("焦段三段曝光对比")
print(f"{'段':18}{'张数':>5}{'ISO中位':>8}{'ISO范围':>14}{'快门众数':>9}{'曝光量中位':>10}{'欠曝>5%':>9}{'过曝>5%':>8}")
for nm, a, b in SEG:
    rs = [dict(r) for r in c.execute(Q, (a, b))]
    isos = [r["iso"] for r in rs if r["iso"]]
    expo = [(r["iso"] or 0) * (r["shutter_s"] or 0) for r in rs]
    sh = {}
    for r in rs:
        sh[r["shutter"]] = sh.get(r["shutter"], 0) + 1
    mode = max(sh.items(), key=lambda x: x[1])[0]
    un = sum(1 for r in rs if (r["under"] or 0) > 0.05)
    ov = sum(1 for r in rs if (r["over"] or 0) > 0.05)
    print(f"{nm:18}{len(rs):>5}{st.median(isos):>8.0f}"
          f"{f'{min(isos):.0f}-{max(isos):.0f}':>14}{mode:>9}"
          f"{st.median(expo):>10.3f}{un:>9}{ov:>8}")

print("\n组内 q_focus 稳定性（同组连续帧；变异系数越大 = 抖动/对焦越不稳）")
for nm, a, b in SEG:
    rs = [dict(r) for r in c.execute(Q, (a, b))]
    g = {}
    for r in rs:
        if r["group_id"] and r["q_focus"]:
            g.setdefault(r["group_id"], []).append(r["q_focus"])
    cvs = [st.pstdev(v) / st.mean(v) for v in g.values() if len(v) >= 3 and st.mean(v) > 0.05]
    if cvs:
        cv = sorted(cvs)
        print(f"  {nm:18} 组数={len(cv):3d} 变异系数中位={st.median(cv):.3f} "
              f"p25={cv[len(cv)//4]:.3f} p75={cv[3*len(cv)//4]:.3f}")

print("\n同尺寸鸟框的 q_focus 对比（排除'鸟大所以锐'的偏置）")
for nm, a, b in SEG:
    rs = [dict(r) for r in c.execute(Q, (a, b))]
    band = [r for r in rs if 480 <= (r["box_long"] or 0) <= 560 and r["q_focus"]]
    if band:
        v = [r["q_focus"] for r in band]
        print(f"  {nm:18} n={len(v):3d} box480-560  q_focus 中位={st.median(v):.2f} "
              f"范围 {min(v):.2f}-{max(v):.2f}")

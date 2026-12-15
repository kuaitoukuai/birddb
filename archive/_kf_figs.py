# -*- coding: utf-8 -*-
"""三段焦段史 + 曝光量 + 画质的可视化"""
import sqlite3, os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import matplotlib.dates as mdates
from datetime import datetime

OUT = "_kf_out"
os.makedirs(OUT, exist_ok=True)
for f in ["Microsoft YaHei", "SimHei", "DengXian"]:
    try:
        font_manager.findfont(f, fallback_to_default=False)
        plt.rcParams["font.sans-serif"] = [f]; break
    except Exception:
        continue
plt.rcParams["axes.unicode_minus"] = False

c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
rs = [dict(r) for r in c.execute(
    "select shot_at,iso,shutter_s,under,over,box_long,q_focus,species_final "
    "from photos where shot_at like '2026:12:11%' order by shot_at")]

def T(s):
    return datetime.strptime("2026:12:11 " + s[11:], "%Y:%m:%d %H:%M:%S")

t = [T(r["shot_at"]) for r in rs]
expo = np.array([(r["iso"] or 1) * (r["shutter_s"] or 1e-4) for r in rs], float)
under = np.array([(r["under"] or 0) for r in rs], float)
box = np.array([(r["box_long"] or np.nan) for r in rs], float)
qf = np.array([(r["q_focus"] or np.nan) for r in rs], float)
iso = np.array([(r["iso"] or np.nan) for r in rs], float)

SPLIT1 = T("2026:12:11 12:36:56")
SPLIT2 = T("2026:12:11 13:07:44")
SPLIT3 = T("2026:12:11 13:34:27")

fig, ax = plt.subplots(3, 1, figsize=(13, 9.6), dpi=130, sharex=True,
                       gridspec_kw=dict(height_ratios=[1, 1, 1], hspace=0.12))

# 1) 曝光量
ax[0].scatter(t, expo, s=7, c=np.where(under > 0.05, "#d62728", "#1f77b4"), alpha=.75)
ax[0].set_yscale("log")
ax[0].set_ylabel("曝光量 ISO×快门 (相对)", fontsize=9)
ax[0].grid(alpha=.3, which="both")
ax[0].axhline(2.0, color="gray", ls=":", lw=1)
ax[0].text(t[3], 2.15, "参考 2.0（ISO1250@1/800）", fontsize=7, color="gray")
ax[0].set_title("① 画面明暗＝曝光量，与焦段无关：红点＝欠曝>5% 的帧", fontsize=10, loc="left")

# 2) 鸟框像素
ax[1].scatter(t, box, s=7, c="#2ca02c", alpha=.55)
ax[1].set_ylabel("鸟框长边 px", fontsize=9)
ax[1].set_yscale("log")
ax[1].grid(alpha=.3, which="both")
ax[1].set_title("② 鸟的像素尺寸（反映距离×焦段），并非一直变大", fontsize=10, loc="left")

# 3) 画质
ax[2].scatter(t, qf, s=7, c="#9467bd", alpha=.6)
ax[2].set_ylabel("q_focus（框内锐度）", fontsize=9)
ax[2].grid(alpha=.3)
ax[2].set_title("③ 锐度随「鸟的像素数」上升 —— 这是偏置，不是镜头变好", fontsize=10, loc="left")

# 焦段分区
segs = [(t[0], SPLIT1, "A 段  420mm  f/8.3", "#e8f0fe"),
        (SPLIT1, SPLIT2, "B 段  ≈700mm  f/14", "#fff4e0"),
        (SPLIT2, SPLIT3, "拍视频 27 分钟（无照片）", "#eeeeee"),
        (SPLIT3, t[-1], "C 段  ≈800mm  f/16", "#e8f7ec")]
for a0, a1, lab, col in segs:
    for x in ax:
        x.axvspan(a0, a1, color=col, zorder=0)
    ax[0].text(a0, ax[0].get_ylim()[1] * .55, lab, fontsize=8.5, color="#333",
               ha="left", va="top", fontweight="bold")

for s in (SPLIT1, SPLIT2, SPLIT3):
    for x in ax:
        x.axvline(s, color="#ff7f0e", ls="--", lw=1.2)

ax[2].xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
ax[2].xaxis.set_major_locator(mdates.MinuteLocator(interval=10))
ax[2].set_xlabel("时间（2026-12-11 中午）")
plt.setp(ax[2].get_xticklabels(), rotation=45, ha="right")
plt.suptitle("翠鸟一役：焦段只变了 1.63 倍，明暗变了 12.8 倍", fontsize=13, y=.965)
plt.tight_layout(rect=[0, 0, 1, .95])
plt.savefig(os.path.join(OUT, "F_timeline.png"))
print("SAVED F_timeline.png")

# 图2：同尺寸框的 q_focus
SEG = [("A 420mm\n12:15-12:36", 2.63, 47), ("B ≈700mm\n12:38-13:07", 2.17, 158),
       ("C ≈800mm\n13:34-13:49", 2.95, 9)]
fig2, a2 = plt.subplots(figsize=(7.2, 4.2), dpi=130)
names = [s[0] for s in SEG]; vals = [s[1] for s in SEG]; ns = [s[2] for s in SEG]
cols = ["#2ca02c" if i == 0 else ("#ff7f0e" if i == 1 else "#8c8c8c") for i in range(3)]
bars = a2.bar(names, vals, color=cols, width=.55)
for b, v, n in zip(bars, vals, ns):
    a2.text(b.get_x() + b.get_width() / 2, v + .05, f"{v:.2f}\nn={n}", ha="center", fontsize=9)
a2.set_ylim(0, 3.6)
a2.set_ylabel("q_focus 中位（仅取鸟框 480–560px 的帧）")
a2.set_title("同一像素尺寸下：700mm 段反而比 420mm 段低 17%", fontsize=11)
a2.grid(axis="y", alpha=.3)
plt.tight_layout()
plt.savefig(os.path.join(OUT, "G_qfocus.png"))
print("SAVED G_qfocus.png")

# 图3：理论——采样率 vs 光圈进光
F = np.linspace(420, 800, 200)
N = 8.3 + (16 - 8.3) * (F - 420) / 380          # 光圈随焦距线性变
ang_px = 6.25e-3 / F                              # 角像素 rad
nyq = 2 * ang_px                                  # 奈奎斯特角周期 rad
diff = 1.22 * 0.55e-3 / 50.6                      # 衍射极限 rad（口径 50.6mm 固定）
rate = diff / nyq * 100                           # 光学被利用比例
light = (8.3 / N) ** 2 * 100
fig3, a3 = plt.subplots(figsize=(7.6, 4.2), dpi=130)
a3.plot(F, rate, lw=2.2, color="#1f77b4", label="光学分辨率利用率 %（衍射极限÷奈奎斯特）")
a3.plot(F, light, lw=2.2, color="#d62728", label="进光量 %（相对 420mm f/8.3）")
for f_, txt in [(420, "420"), (685, "≈700"), (800, "800")]:
    i = np.argmin(abs(F - f_))
    a3.axvline(f_, color="gray", ls=":", lw=1)
    a3.annotate(f"{txt}\n{rate[i]:.0f}% / {light[i]:.0f}%", (f_, rate[i]),
                textcoords="offset points", xytext=(4, -18), fontsize=8)
a3.set_xlabel("焦距 mm"); a3.set_ylabel("百分比 %")
a3.set_title("变焦的两笔账：采样变好，进光变差", fontsize=11)
a3.grid(alpha=.3); a3.legend(fontsize=8, loc="center left")
a3.set_ylim(0, 105)
plt.tight_layout()
plt.savefig(os.path.join(OUT, "H_theory.png"))
print("SAVED H_theory.png")
print("口径 D =", round(420 / 8.3, 1), "mm ; 800/16 =", 800 / 16, "mm")

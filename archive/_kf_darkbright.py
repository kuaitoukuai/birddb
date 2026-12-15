# -*- coding: utf-8 -*-
"""暗 vs 亮：同样是翠鸟，A 段 vs B 段的实际观感差 + 亮度直方图"""
import os, sqlite3, json
import numpy as np, cv2, rawpy
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"
for f in ["Microsoft YaHei", "SimHei"]:
    try:
        font_manager.findfont(f, fallback_to_default=False)
        plt.rcParams["font.sans-serif"] = [f]; break
    except Exception:
        continue
plt.rcParams["axes.unicode_minus"] = False

c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
def get(n):
    r = dict(c.execute("select * from photos where name=?", (n,)).fetchone())
    r["box"] = json.loads(r["box"]); return r

def load(name, half=True):
    with rawpy.imread(os.path.join(SRC, name)) as raw:
        return raw.postprocess(use_camera_wb=True, half_size=half, no_auto_bright=True,
                               output_bps=8, gamma=(2.2, 4.5))

PICK = [("9L5A2789.CR2", "A 段 420mm  ISO1000 1/1600  ←「很暗」"),
        ("9L5A3065.CR2", "B 段 ≈700mm  ISO8000 1/800  ←「亮很多」")]

fig = plt.figure(figsize=(13, 7.4), dpi=130)
gs = fig.add_gridspec(2, 3, height_ratios=[2.05, 1], hspace=.28, wspace=.18)

for i, (nm, lab) in enumerate(PICK):
    r = get(nm)
    img = load(nm, half=True)
    ax = fig.add_subplot(gs[0, i])
    ax.imshow(img)
    ax.set_title(f"{lab}\n{nm[4:12]}  box {int(r['box_long'])}px  欠曝 {(r['under'] or 0)*100:.0f}%",
                 fontsize=9.5)
    ax.axis("off")
    # 直方图
    axh = fig.add_subplot(gs[1, i])
    g = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY).ravel()
    axh.hist(g, bins=64, range=(0, 255), color="#1f77b4" if i == 0 else "#ff7f0e", alpha=.85)
    axh.set_xlim(0, 255); axh.set_xlabel("亮度 0-255", fontsize=8)
    axh.set_ylabel("像素数", fontsize=8)
    axh.tick_params(labelsize=7)
    axh.axvline(g.mean(), color="k", ls="--", lw=1)
    axh.text(g.mean() + 4, axh.get_ylim()[1] * .82, f"均值 {g.mean():.0f}", fontsize=8)
    axh.set_title("亮度分布", fontsize=9, loc="left")
    if i == 1:
        break

# 第三栏：色阶曲线说明
ax3 = fig.add_subplot(gs[0, 2])
ax3.axis("off")
txt = ("同一天、同一支镜头、两个机位\n\n"
       "A 段：ISO 1000 + 1/1600\n"
       "B 段：ISO 8000 + 1/800\n"
       "曝光量相差 6.4 倍\n\n"
       "而 700mm 端光圈从 f/8.3 收到 f/14，\n"
       "本该让画面再暗 2.8 倍。\n\n"
       "→ 你看到的「亮 6.4 倍」，实际是曝光\n"
       "   参数提亮了 18 倍，才抵掉焦段的\n"
       "   2.8 倍变暗。焦段只会往暗里走。")
ax3.text(.02, .5, txt, fontsize=10.5, va="center", linespacing=1.7)
plt.suptitle("「420 很暗、700 很亮」到底是谁干的？", fontsize=13)
plt.tight_layout(rect=[0, 0, 1, .94])
plt.savefig(os.path.join(OUT, "I_dark_bright.png"))
print("SAVED I_dark_bright.png")

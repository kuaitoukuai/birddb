# -*- coding: utf-8 -*-
"""
空放大判定：径向功率谱（MTF 代理）
同一群扇尾沙锥、同一位置，低倍 vs 高倍。
高倍谱的横轴除以变焦比（1.63），换算到"以低倍为基准的角频率"再比较。
若换算后高倍谱不延伸更远 -> 空放大（没有新增细节）。
"""
import os, json, sqlite3
import numpy as np, cv2, rawpy
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager

SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"
R = 1.63  # 变焦比（SIFT 1.632 / 框长比 1.625）

# 中文字体
for f in ["Microsoft YaHei", "SimHei", "DengXian"]:
    try:
        font_manager.findfont(f, fallback_to_default=False)
        plt.rcParams["font.sans-serif"] = [f]; break
    except Exception:
        continue
plt.rcParams["axes.unicode_minus"] = False


def load(name):
    with rawpy.imread(os.path.join(SRC, name)) as raw:
        return raw.postprocess(use_camera_wb=True, half_size=True, no_auto_bright=True,
                               output_bps=8, gamma=(2.2, 4.5))


c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
def get(n):
    r = dict(c.execute("select * from photos where name=?", (n,)).fetchone())
    r["box"] = json.loads(r["box"]); return r


def roi(name, pad=1.9):
    r = get(name); img = load(name); s = 0.5
    x1, y1, x2, y2 = [v * s for v in r["box"]]
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    h = max(x2 - x1, y2 - y1) * pad / 2
    H, W = img.shape[:2]
    a = img[int(max(0, cy - h)):int(min(H, cy + h)), int(max(0, cx - h)):int(min(W, cx + h))]
    return cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), r


def rad_spec(g, n=512):
    g = cv2.resize(g, (n, n), interpolation=cv2.INTER_AREA)
    g = g.astype(np.float32)
    g = (g - g.mean()) / (g.std() + 1e-6)
    win = np.outer(np.hanning(n), np.hanning(n)).astype(np.float32)
    F = np.fft.fftshift(np.abs(np.fft.fft2(g * win)))
    y, x = np.mgrid[-n // 2:n // 2, -n // 2:n // 2]
    rad = np.sqrt(x ** 2 + y ** 2).astype(int)
    tot = np.bincount(rad.ravel(), F.ravel())
    cnt = np.bincount(rad.ravel())
    prof = tot / np.maximum(cnt, 1)
    f = np.arange(len(prof)) / n  # cycles/px
    return f, prof / prof[0]


PAIRS = [("9L5A2935.CR2", "9L5A3009.CR2"),
         ("9L5A2937.CR2", "9L5A3010.CR2"),
         ("9L5A2941.CR2", "9L5A3011.CR2")]

fig, axes = plt.subplots(1, 2, figsize=(13, 4.6), dpi=130)
res = []
for i, (lo, hi) in enumerate(PAIRS):
    gA, rA = roi(lo)
    gB, rB = roi(hi)
    fA, pA = rad_spec(gA)
    fB, pB = rad_spec(gB)
    # 高倍：像素频率 -> 以低倍为基准的角频率（除以变焦比）
    fB_ang = fB / R
    # 低倍：按鸟像素尺寸比归一（框长比）
    k = (max(rB["box"][2]-rB["box"][0], rB["box"][3]-rB["box"][1])) / \
        (max(rA["box"][2]-rA["box"][0], rA["box"][3]-rA["box"][1]))
    fB_ang = (fB / R) * (R / k)  # 修正实际框比与 1.63 的偏差

    axes[0].plot(fA, pA, lw=1.6, label=f"LOW {lo[4:12]} (n={i})")
    axes[0].plot(fB, pB, lw=1.6, ls="--", label=f"HIGH {hi[4:12]} (n={i})")
    axes[1].plot(fA, pA, lw=1.6, label=f"LOW {lo[4:12]}")
    axes[1].plot(fB_ang, pB, lw=1.6, ls="--", label=f"HIGH→角频率 {hi[4:12]}")

    def f50(f, p, lo_f=0.02):
        m = f >= lo_f
        ff, pp = f[m], p[m]
        idx = np.where(pp < 0.5)[0]
        return float(ff[idx[0]]) if len(idx) else float("nan")

    res.append(dict(lo=lo, hi=hi, box_ratio=round(k, 3),
                    f50_low=round(f50(fA, pA), 4), f50_high=round(f50(fB, pB), 4),
                    f50_high_ang=round(f50(fB_ang, pB), 4),
                    hf_low=round(float(pA[(fA >= 0.15) & (fA < 0.4)].mean()), 4),
                    hf_hi_ang=round(float(pB[(fB_ang >= 0.15) & (fB_ang < 0.4)].mean()), 4)))

for ax, t in zip(axes, ["像素频率域（原样）", "高倍换算到低倍角频率轴"]):
    ax.set_xlim(0, 0.5); ax.set_ylim(0, 1.05)
    ax.set_xlabel("频率 (cycles/px)"); ax.set_ylabel("归一化幅度")
    ax.set_title(t); ax.grid(alpha=.3); ax.legend(fontsize=7)
plt.suptitle("空放大判定：同一群扇尾沙锥，低倍 vs 高倍（1.63x）", fontsize=11)
plt.tight_layout()
plt.savefig(os.path.join(OUT, "E_mtf.png"))

print(f"{'pair':26}{'boxrat':>7}{'f50_low':>9}{'f50_high':>9}{'f50_hi_ang':>11}{'hf_low':>8}{'hf_hi_ang':>10}")
for r in res:
    print(f"{r['lo'][4:12]+'/'+r['hi'][4:12]:26}{r['box_ratio']:>7.3f}{r['f50_low']:>9.4f}"
          f"{r['f50_high']:>9.4f}{r['f50_high_ang']:>11.4f}{r['hf_low']:>8.4f}{r['hf_hi_ang']:>10.4f}")
json.dump(res, open(os.path.join(OUT, "mtf.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("\n解释：f50_hi_ang 若 ≈ f50_low，则高倍换算回角频率后分辨率不变 = 空放大")

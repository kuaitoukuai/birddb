# -*- coding: utf-8 -*-
"""
核心对照实验：同一群扇尾沙锥、同一位置、两个焦段（12:35 vs 12:38）。
把高倍帧缩回低倍尺度后比锐度 —— 若缩回后不优于低倍帧，则高倍是空放大。
"""
import sqlite3, json, os
import numpy as np, cv2, rawpy

SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"
os.makedirs(OUT, exist_ok=True)
CROP = 512


def raw_full(name, half=True):
    with rawpy.imread(os.path.join(SRC, name)) as raw:
        img = raw.postprocess(use_camera_wb=True, half_size=half,
                              no_auto_bright=True, output_bps=8,
                              gamma=(2.2, 4.5))
    return img  # RGB


def get(name):
    c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
    r = dict(c.execute("select * from photos where name=?", (name,)).fetchone())
    r["box"] = json.loads(r["box"])
    return r


def crop_pad(img, box, scale):
    x1, y1, x2, y2 = [int(v * scale) for v in box]
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    h = max(x2 - x1, y2 - y1) // 2 + 24
    hh, ww = img.shape[:2]
    x1, y1 = max(0, cx - h), max(0, cy - h)
    x2, y2 = min(ww, cx + h), min(hh, cy + h)
    return img[y1:y2, x1:x2]


def tenengrad(g):
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    return float(np.sqrt(gx ** 2 + gy ** 2).mean())


def sharp_norm(g):
    """归一化清晰度：对亮度做标准差归一后取 Tenengrad，减弱曝光差影响"""
    g = g.astype(np.float32)
    g = (g - g.mean()) / (g.std() + 1e-6)
    return tenengrad(g)


PAIRS = [
    # (低倍帧, 高倍帧, 说明)
    ("9L5A2935.CR2", "9L5A3009.CR2", "扇尾沙锥 12:35:40 vs 12:38:30"),
    ("9L5A2937.CR2", "9L5A3010.CR2", "扇尾沙锥 12:35:40 vs 12:38:30 B"),
    ("9L5A2941.CR2", "9L5A3011.CR2", "扇尾沙锥 12:35:44 vs 12:38:30 C"),
]

rows = []
tiles_lo, tiles_hi, tiles_hi_down = [], [], []

for lo_n, hi_n, label in PAIRS:
    lo, hi = get(lo_n), get(hi_n)
    im_lo = raw_full(lo_n, half=True)
    im_hi = raw_full(hi_n, half=True)
    s = 0.5  # half_size
    a = crop_pad(im_lo, lo["box"], s)
    b = crop_pad(im_hi, hi["box"], s)
    bl = max(lo["box"][2] - lo["box"][0], lo["box"][3] - lo["box"][1])
    bh = max(hi["box"][2] - hi["box"][0], hi["box"][3] - hi["box"][1])
    ratio = bh / bl
    # 归一化到同一输出尺寸
    A = cv2.resize(a, (CROP, CROP), interpolation=cv2.INTER_CUBIC)
    B = cv2.resize(b, (CROP, CROP), interpolation=cv2.INTER_AREA)
    # 高倍帧：先按真实比例缩回低倍尺度，再升到 CROP（模拟"把高倍图当低倍用"）
    Bd = cv2.resize(b, (int(CROP / ratio), int(CROP / ratio)), interpolation=cv2.INTER_AREA)
    Bd = cv2.resize(Bd, (CROP, CROP), interpolation=cv2.INTER_CUBIC)

    gA, gB, gBd = [cv2.cvtColor(x, cv2.COLOR_RGB2GRAY) for x in (A, B, Bd)]
    rows.append(dict(label=label, lo=lo_n, hi=hi_n, box_lo=int(bl), box_hi=int(bh),
                     ratio=round(ratio, 3),
                     lo_ten=round(tenengrad(gA), 2), hi_ten=round(tenengrad(gB), 2),
                     hid_ten=round(tenengrad(gBd), 2),
                     lo_nrm=round(sharp_norm(gA), 2), hi_nrm=round(sharp_norm(gB), 2),
                     hid_nrm=round(sharp_norm(gBd), 2),
                     lo_iso=lo["iso"], hi_iso=hi["iso"],
                     lo_sh=lo["shutter"], hi_sh=hi["shutter"]))
    tiles_lo.append(A); tiles_hi.append(B); tiles_hi_down.append(Bd)

print(f"{'label':32}{'box':>14}{'ratio':>7}{'Ten lo/hi/hid':>22}{'Nrm lo/hi/hid':>22}")
for r in rows:
    print(f"{r['label']:32}{r['box_lo']:>6}->{r['box_hi']:<7}{r['ratio']:>7.3f}"
          f"{r['lo_ten']:>7.0f}/{r['hi_ten']:<6.0f}/{r['hid_ten']:<7.0f}"
          f"{r['lo_nrm']:>7.1f}/{r['hi_nrm']:<6.1f}/{r['hid_nrm']:<7.1f}")

def stack(tiles, title):
    bars = []
    for t, (lo_n, hi_n, _) in zip(tiles, PAIRS):
        b = np.zeros((28, CROP, 3), np.uint8)
        cv2.putText(b, title, (6, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        bars.append(b)
    imgs = [np.vstack([b, t]) for b, t in zip(bars, tiles)]
    return np.hstack(imgs)


cv2.imwrite(os.path.join(OUT, "D_low_420ish.jpg"), stack(tiles_lo, "LOW zoom"), [cv2.IMWRITE_JPEG_QUALITY, 95])
cv2.imwrite(os.path.join(OUT, "D_high_700ish.jpg"), stack(tiles_hi, "HIGH zoom"), [cv2.IMWRITE_JPEG_QUALITY, 95])
cv2.imwrite(os.path.join(OUT, "D_high_scaled_to_low.jpg"), stack(tiles_hi_down, "HIGH rescaled to LOW"), [cv2.IMWRITE_JPEG_QUALITY, 95])
json.dump(rows, open(os.path.join(OUT, "crop_compare.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("SAVED D_low / D_high / D_high_scaled_to_low")

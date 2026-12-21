# -*- coding: utf-8 -*-
"""
portfolio_skin.py —— 给封面页、物种主图预烘焙暗角渐变

为什么：原来暗角是 CSS 的 linear-gradient 叠在白字下面。Chromium 导出 PDF 时
会把带透明度的文字块整块塞进 /Transparency 透明组（XObject），部分阅读器
在 100% 缩放时对透明组的栅格化分辨率偏低，文字发糊，放大到 200% 才清楚。

改成：把同样的渐变直接烤进 JPEG（图片变暗，文字就是实色白字，不再有透明组）。
数学上等价：黑色按 alpha 叠在图上 = 像素乘以 (1 - alpha)。

生成：
  _portfolio/hero/<id>.jpg     210:165 主图（含底部暗角）
  _portfolio/cover_txt.jpg     210:297 封面（含上下暗角）
"""
import os
import sys
import json

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "_portfolio")
HERO = os.path.join(OUT, "hero")
os.makedirs(HERO, exist_ok=True)

HERO_AR = 210.0 / 165.0
COVER_AR = 210.0 / 297.0


def stops(parts, n):
    """parts: [(pos, alpha), ...] → n 个 alpha 值（线性插值）"""
    out = []
    for i in range(n):
        t = i / float(max(1, n - 1))
        a = parts[0][1]
        for k in range(len(parts) - 1):
            p0, a0 = parts[k]
            p1, a1 = parts[k + 1]
            if p0 <= t <= p1:
                a = a0 + (a1 - a0) * ((t - p0) / (p1 - p0) if p1 > p0 else 0)
                break
        out.append(a)
    return out


def bake(src_path, dst_path, target_ar, parts, out_w):
    import numpy as np
    from PIL import Image
    im = Image.open(src_path).convert("RGB")
    w, h = im.size
    ar = w / float(h)
    if ar > target_ar:                      # 太宽 → 裁左右
        nw = int(round(h * target_ar))
        x0 = (w - nw) // 2
        im = im.crop((x0, 0, x0 + nw, h))
    elif ar < target_ar:                    # 太窄 → 裁上下
        nh = int(round(w / target_ar))
        y0 = (h - nh) // 2
        im = im.crop((0, y0, w, y0 + nh))
    if im.width > out_w:
        im = im.resize((out_w, int(round(out_w / target_ar))), Image.LANCZOS)
    a = np.asarray(im).astype(np.float32)
    alpha = np.asarray(stops(parts, a.shape[0]), dtype=np.float32)[:, None, None]
    a = a * (1.0 - alpha)
    Image.fromarray(a.clip(0, 255).astype(np.uint8)).save(dst_path, quality=92)
    return dst_path


def main():
    d = json.load(open(os.path.join(OUT, "data.json"), encoding="utf-8"))
    # 封面：rgba(0,0,0,.42) 0% → 0 到 26% → 0 到 50% → .78 100%
    cp = bake(os.path.join(OUT, "cover", "%d.jpg" % d["cover_id"]),
              os.path.join(OUT, "cover_txt.jpg"), COVER_AR,
              [(0.0, 0.42), (0.26, 0.0), (0.50, 0.0), (1.0, 0.78)], 1500)
    print("封面 →", cp)
    # 主图：.30 0% → 0 到 22% → 0 到 50% → .76 100%
    for s in d["species"]:
        p = s["photos"][0]
        dst = os.path.join(HERO, "%d.jpg" % p["id"])
        bake(os.path.join(OUT, "img", "%d.jpg" % p["id"]), dst, HERO_AR,
             [(0.0, 0.30), (0.22, 0.0), (0.50, 0.0), (1.0, 0.76)], 1600)
        print("主图 →", dst, s["sp"])


if __name__ == "__main__":
    main()

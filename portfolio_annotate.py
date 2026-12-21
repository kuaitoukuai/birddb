# -*- coding: utf-8 -*-
"""
portfolio_annotate.py —— 在主图上用箭头和文字标出「识别位置」与「判别关键特征」

图版结构（像图鉴的注解图版）：
  · 中间是 3:2 的鸟图（从源文件重新裁切，统一 2400 px 宽）
  · 左右两侧各留一条纸色空白栏，标签全部排在栏里，箭头从标签指向图内
    —— 标签永远不会盖住鸟
  · 图内只画：鸟框四角折线、眼 / 喙圆环、箭头落点

标注内容：
  1. 鸟框四角折线   识别位置（YOLO 检测框）
  2. 眼 / 喙 圆环     识别位置（CUB-200 关键点模型，可见度 ≥0.5 才画）
  3. 引线 + 标签       判别关键特征（AI 裁决给出的 species_ai2_feat）

特征 → 身体部位：关键词映射。部位 → 图上坐标两步走：
  a) 几何推算：以眼喙连线定头部朝向，沿「头→尾」轴按比例取点
  b) 颜色吸附：特征里带颜色词时，在推算点附近找**真正符合该颜色**的最大连通块，
     把落点吸附到它的重心——箭头落在看得见的特征上，而不是凭比例硬猜

颜色与箭头全部实色（无透明度），避免 PDF 透明组在 100% 缩放时发糊。

自检（我看不到图，只能看数字）：
  · 颜色命中：落点在**原图**上取色，与特征描述的颜色是否一致
  · 标签压鸟：按构造应为 0
  · 标签互相重叠、标签出图、引线长度

输出：
  _portfolio/anno/<id>.jpg   注解图版
  _portfolio/anno.json       引线清单 + 自检结果
"""
import os
import sys
import json
import math
import sqlite3
import collections

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = os.path.join(HERE, "_portfolio")
ANNO = os.path.join(OUT, "anno")
os.makedirs(ANNO, exist_ok=True)

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
import birddb

PAD = 0.25
CARD_AR = 3.0 / 2.0
OUT_W = 2400
FONT = r"C:\Windows\Fonts\msyhbd.ttc"
PAPER = (247, 244, 238)
INK = (31, 35, 40)
ACC = (255, 207, 64)

# 部位关键词（长的在前，先匹配）
PART_KW = [
    ("beak", ["喙", "嘴"]),
    ("eye", ["虹膜", "眼先", "眼圈", "眼周", "眼"]),
    ("frontal", ["额甲", "额板", "额"]),
    ("crest", ["冠羽", "羽冠", "尖冠", "饰羽", "头顶", "枕部"]),
    ("ear", ["耳斑", "耳后", "耳羽", "颊"]),
    ("throat", ["喉", "颏"]),
    ("tail", ["尾下覆羽", "尾上覆羽", "尾羽", "尾"]),
    ("wing", ["翅", "翼", "飞羽", "蓑羽"]),
    ("flank", ["胁", "体侧"]),
    ("leg", ["腿", "脚", "趾", "跗蹠", "瓣蹼"]),
    ("chest", ["胸"]),
    ("neck", ["颈"]),
    ("back", ["背", "上体", "肩"]),
    ("belly", ["腹", "下体"]),
    ("rump", ["腰"]),
    ("head", ["头"]),
    ("body", ["体型", "体羽", "通体", "全身", "体色", "羽色", "身体", "整体", "轮廓", "锈"]),
]
PART_ZH = {"beak": "喙", "eye": "眼", "frontal": "额甲", "crest": "头顶 / 冠羽", "ear": "耳羽 / 颊",
           "throat": "喉", "head": "头部", "neck": "颈部", "chest": "胸部", "back": "背部",
           "wing": "翅", "belly": "腹部", "flank": "胁部", "rump": "腰部", "tail": "尾部",
           "leg": "腿脚", "body": "身体"}
# 行为 / 生境 / 体型类：不画箭头
SKIP_KW = ["站", "栖", "停", "游", "飞", "展翅", "水面", "芦苇", "荷", "枝", "石沿", "浅水",
           "姿态", "生境", "体形", "体型", "体大", "蓬松", "尾极短", "无尾",
           "短尾", "长尾", "尾短", "尾长", "上翘", "绒", "缩颈", "弓背", "走", "觅食",
           "游泳", "浮", "潜水", "背景", "光线", "逆光", "圆胖", "圆", "颈短", "颈细长",
           "纤细", "修长", "粗短", "细长", "尖", "直", "小而", "小巧"]

COLOR_KW = ["红", "黄", "白", "黑", "蓝", "绿", "橙", "褐", "栗", "灰", "粉", "紫"]
EXPECT = {
    "红": {"红", "栗", "橙"}, "黄": {"黄", "橙", "褐"}, "白": {"白", "灰"},
    "黑": {"黑", "灰", "褐"}, "蓝": {"蓝", "绿"}, "绿": {"绿", "黄"},
    "橙": {"橙", "黄", "栗", "褐"}, "褐": {"褐", "橙", "栗", "灰"},
    "栗": {"栗", "褐", "红", "橙"}, "灰": {"灰", "白", "黑"},
    "粉": {"红", "橙", "白"}, "紫": {"蓝", "红"},
}


def part_of(feat):
    for part, kws in PART_KW:
        if any(k in feat for k in kws):
            return part
    return None


def part_kw_pos(feat, part):
    for p, kws in PART_KW:
        if p == part:
            for k in kws:
                if k in feat:
                    return feat.index(k)
    return -1


def is_skip(feat):
    return any(k in feat for k in SKIP_KW)


def color_kw_of(feat, part):
    pos = part_kw_pos(feat, part)
    best, bd = None, 1e9
    for k in COLOR_KW:
        i = feat.find(k)
        if i >= 0 and abs(i - pos) < bd:
            best, bd = k, abs(i - pos)
    return best


def aspect_rect(W, H, box, ar=CARD_AR, pad=PAD):
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    X1, X2 = max(0.0, x1 - bw * pad), min(float(W), x2 + bw * pad)
    Y1, Y2 = max(0.0, y1 - bh * pad), min(float(H), y2 + bh * pad)
    cw, ch = X2 - X1, Y2 - Y1
    if cw / ch < ar:
        ex = ch * ar - cw
        X1 -= ex / 2
        X2 += ex / 2
        if X1 < 0:
            X2 -= X1
            X1 = 0.0
        if X2 > W:
            X1 -= X2 - W
            X2 = float(W)
    else:
        ex = cw / ar - ch
        Y1 -= ex / 2
        Y2 += ex / 2
        if Y1 < 0:
            Y2 -= Y1
            Y1 = 0.0
        if Y2 > H:
            Y1 -= Y2 - H
            Y2 = float(H)
    return X1, Y1, X2, Y2


def color_name(rgb):
    import colorsys
    r, g, b = [v / 255.0 for v in rgb]
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    H, S, V = h * 360, s * 255, v * 255
    if V < 70:
        return "黑"
    if S < 50:
        return "白" if V > 170 else "灰"
    if H < 12 or H > 340:
        return "红" if V > 140 else "栗"
    if H < 40:
        return "橙" if V > 150 else "褐"
    if H < 70:
        return "黄"
    if H < 170:
        return "绿"
    if H < 260:
        return "蓝"
    return "紫"


def color_mask(arr, kw):
    r = arr[:, :, 0].astype(np.float32) / 255.0
    g = arr[:, :, 1].astype(np.float32) / 255.0
    b = arr[:, :, 2].astype(np.float32) / 255.0
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    d = mx - mn
    s = np.where(mx > 0, d / np.maximum(mx, 1e-6), 0) * 255
    v = mx * 255
    gray = s < 50
    m = d > 1e-6
    rc = np.where(m, (mx - r) / np.maximum(d, 1e-6), 0)
    gc = np.where(m, (mx - g) / np.maximum(d, 1e-6), 0)
    bc = np.where(m, (mx - b) / np.maximum(d, 1e-6), 0)
    hue = np.where(mx == r, bc - gc, np.where(mx == g, 2 + rc - bc, 4 + gc - rc))
    hue = (hue * 60) % 360

    def hr(a, b_):
        return (hue >= a) & (hue < b_)

    dark = v < 70
    light = gray & (v > 170)
    mid = gray & (v <= 170) & ~dark
    warm = hr(340, 360) | hr(0, 12)
    masks = {
        "红": warm & ~gray,
        "栗": (warm | hr(12, 40)) & (v < 150) & ~gray,
        "橙": hr(12, 40) & (v >= 150) & ~gray,
        "褐": hr(12, 40) & (v < 150) & ~gray,
        "黄": hr(40, 70) & ~gray,
        "绿": hr(70, 170) & ~gray,
        "蓝": hr(170, 260) & ~gray,
        "紫": hr(260, 340) & ~gray,
        "黑": dark | (gray & (v < 100)),
        "灰": mid,
        "白": light,
    }
    if kw == "粉":
        return (warm | hr(12, 20)) & ~gray & (v > 150)
    return masks.get(kw, np.zeros(arr.shape[:2], bool))


def snap_to_color(arr, pt, kw, radius, box=None, min_area=80):
    """在 pt 周围找符合颜色 kw 的连通块。

    选块不能只看「最大」——鸟框里常常有同色的背景（例如白鹭站在白背景前），
    最大块可能是背景。所以按「面积大且离推算点近」打分：
        score = area / (1 + dist / scale)
    先在推算点附近找，找不到再放宽到整个鸟框。

    块不一定是实心的（羽色有纹理），重心可能落在一块别的颜色上。
    所以落点取「块内该颜色最密的地方」：先用均值滤波算出每个像素周围
    「符合该颜色的比例」，再在选中的块里取比例最高的点。
    """
    h, w = arr.shape[:2]
    for rad, region in ((radius, None), (None, box)):
        if rad is not None:
            x0, x1 = max(0, int(pt[0] - rad)), min(w, int(pt[0] + rad))
            y0, y1 = max(0, int(pt[1] - rad)), min(h, int(pt[1] + rad))
            scale = max(40.0, rad * 0.35)
        else:
            if region is None:
                return None, 0, 0.0
            x0, x1 = max(0, int(region[0])), min(w, int(region[2]))
            y0, y1 = max(0, int(region[1])), min(h, int(region[3]))
            scale = max(60.0, 0.18 * max(x1 - x0, y1 - y0))
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        sub = arr[y0:y1, x0:x1]
        mk = color_mask(sub, kw)
        m = cv2.morphologyEx(mk.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, lab, st, cen = cv2.connectedComponentsWithStats(m, 8)
        best = None
        for k in range(1, n):
            area = int(st[k, cv2.CC_STAT_AREA])
            if area < min_area:
                continue
            cx, cy = cen[k]
            dist = math.hypot(x0 + cx - pt[0], y0 + cy - pt[1])
            score = area / (1.0 + dist / scale)
            if best is None or score > best[0]:
                best = (score, k, area)
        if best is None:
            continue
        _, k, area = best
        ys, xs = np.nonzero(lab == k)
        if len(xs) == 0:
            continue
        # 块内该颜色最密的位置。窗口跟着块的大小走：
        # 小色块（耳斑、腿）用小窗口，否则窗口会把周围的背景一起算进来
        rr = int(np.clip(np.sqrt(area) * 0.25, 3, max(6, int(min(x1 - x0, y1 - y0) * 0.03))))
        dens = cv2.blur(mk.astype(np.float32), (2 * rr + 1, 2 * rr + 1))
        dval = dens[ys, xs]
        gx, gy = x0 + xs.astype(np.float32), y0 + ys.astype(np.float32)
        close = -np.hypot(gx - pt[0], gy - pt[1]) / max(1.0, scale * 4)
        pick = int(np.argmax(dval + close * 0.15))
        px, py = float(gx[pick]), float(gy[pick])
        return (px, py), area, math.hypot(px - pt[0], py - pt[1])
    return None, 0, 0.0


def load_card(r, box, W, H):
    """从源文件重新裁 3:2（2400 宽）；源文件读不到就退回已导出的缓存图"""
    X1, Y1, X2, Y2 = aspect_rect(W, H, box)
    img = None
    try:
        src = birddb.load_preview(r["path"], r["ext"])
        if src is not None and src.size:
            h, w = src.shape[:2]
            sx, sy = w / float(W), h / float(H)
            a, b = int(round(X1 * sx)), int(round(Y1 * sy))
            c, d = int(round(X2 * sx)), int(round(Y2 * sy))
            if c - a > 40 and d - b > 40:
                img = Image.fromarray(cv2.cvtColor(src[b:d, a:c], cv2.COLOR_BGR2RGB))
    except Exception:
        img = None
    if img is None:
        img = Image.open(os.path.join(OUT, "img", "%d.jpg" % r["id"])).convert("RGB")
    if img.width != OUT_W:
        img = img.resize((OUT_W, int(round(OUT_W / CARD_AR))), Image.LANCZOS)
    return img, (X1, Y1, X2, Y2)


def main():
    data = json.load(open(os.path.join(OUT, "data.json"), encoding="utf-8"))
    con = sqlite3.connect("file:%s?mode=ro" % os.path.join(HERE, "鸟片库.db").replace("\\", "/"),
                          uri=True)
    con.row_factory = sqlite3.Row

    result, checks = {}, []
    snap_stat = collections.Counter()
    for s in data["species"]:
        p = s["photos"][0]
        r = con.execute("SELECT id,path,ext,box,W,H,pose_kp,species_ai2_feat FROM photos WHERE id=?",
                        (p["id"],)).fetchone()
        box = json.loads(r["box"])
        W, H = r["W"], r["H"]
        try:
            kp = json.loads(r["pose_kp"] or "{}")
        except Exception:
            kp = {}
        try:
            feats = json.loads(r["species_ai2_feat"] or "[]")
        except Exception:
            feats = []

        img, (X1, Y1, X2, Y2) = load_card(r, box, W, H)
        IW, IH = img.size
        arr = np.asarray(img).copy()
        sx, sy = IW / (X2 - X1), IH / (Y2 - Y1)

        def to_card(x, y):
            return (x - X1) * sx, (y - Y1) * sy

        bx1, by1 = to_card(box[0], box[1])
        bx2, by2 = to_card(box[2], box[3])
        bw, bh = bx2 - bx1, by2 - by1
        C = ((bx1 + bx2) / 2.0, (by1 + by2) / 2.0)
        m = min(bw, bh)

        d = 0.10 * max(box[2] - box[0], box[3] - box[1])
        PX1, PY1 = max(0, int(box[0] - d)), max(0, int(box[1] - d))
        PX2, PY2 = min(W, int(box[2] + d)), min(H, int(box[3] + d))
        vis = kp.get("vis", {})

        def kp_pt(name, key):
            if vis.get(key, 0) < 0.5 or name not in kp:
                return None
            nx, ny = kp[name]
            return to_card(PX1 + nx * (PX2 - PX1), PY1 + ny * (PY2 - PY1))

        eye = kp_pt("left_eye", "l") or kp_pt("right_eye", "r")
        beak = kp_pt("beak", "beak")
        if eye is None:
            eye = (C[0], by1 + bh * 0.28)
        if beak is not None:
            rh = math.hypot(beak[0] - eye[0], beak[1] - eye[1])
            ux, uy = (beak[0] - eye[0]) / max(rh, 1e-6), (beak[1] - eye[1]) / max(rh, 1e-6)
        else:
            rh, ux, uy = 0.12 * max(bw, bh), 1.0, 0.0
        n1, n2 = (uy, -ux), (-uy, ux)
        nx, ny = n1 if n1[1] < n2[1] else n2
        dx, dy = C[0] - eye[0], C[1] - eye[1]
        dl = math.hypot(dx, dy)
        if dl < 1e-6:
            dx, dy, dl = -ux, -uy, 1.0
        dx, dy = dx / dl, dy / dl
        ts = [t for t in (0.2, 0.4, 0.6, 0.8, 0.95)
              if bx1 <= eye[0] + dx * dl * 2 * t <= bx2 and by1 <= eye[1] + dy * dl * 2 * t <= by2]
        L = (max(ts) if ts else 0.6) * dl * 2

        def on_axis(t, off=0.0):
            return (eye[0] + dx * L * t + nx * m * off, eye[1] + dy * L * t + ny * m * off)

        A = {
            "eye": eye, "beak": beak or (eye[0] + ux * rh, eye[1] + uy * rh),
            "frontal": (eye[0] + ux * rh * 0.55 + nx * rh * 0.30, eye[1] + uy * rh * 0.55 + ny * rh * 0.30),
            "crest": (eye[0] - ux * rh * 0.45 + nx * rh * 0.75, eye[1] - uy * rh * 0.45 + ny * rh * 0.75),
            "ear": (eye[0] - ux * rh * 0.55 - nx * rh * 0.05, eye[1] - uy * rh * 0.55 - ny * rh * 0.05),
            "throat": (eye[0] + ux * rh * 0.15 - nx * rh * 0.75, eye[1] + uy * rh * 0.15 - ny * rh * 0.75),
            "head": (eye[0] + nx * rh * 0.25, eye[1] + ny * rh * 0.25),
            "neck": on_axis(0.28), "chest": on_axis(0.42, -0.15), "back": on_axis(0.45, 0.15),
            "wing": on_axis(0.55), "belly": on_axis(0.55, -0.20), "flank": on_axis(0.60, -0.12),
            "rump": on_axis(0.78, 0.08), "tail": on_axis(0.95), "leg": on_axis(0.60, -0.38),
            "body": C,
        }
        for k in A:
            x, y = A[k]
            A[k] = (min(max(x, bx1 + bw * 0.04), bx2 - bw * 0.04),
                    min(max(y, by1 + bh * 0.04), by2 - bh * 0.04))

        # 眼 / 喙这类「点」特征：直接用关键点坐标，颜色吸附只会把它带偏
        POINT_PARTS = {"eye", "beak"}
        calls, seen, skipped = [], set(), []
        for f in feats:
            part = part_of(f)
            if part is None or is_skip(f) or part in seen:
                skipped.append(f)
                continue
            seen.add(part)
            kw = color_kw_of(f, part)
            pred = A[part]
            c = {"text": f, "part": part, "part_zh": PART_ZH[part], "color": kw,
                 "pred": [round(pred[0], 1), round(pred[1], 1)]}
            if kw and part not in POINT_PARTS:
                sp_, area, moved = snap_to_color(arr, pred, kw, max(60.0, 0.22 * m),
                                                 box=(bx1, by1, bx2, by2))
                if sp_ is not None:
                    c["x"], c["y"] = round(sp_[0], 1), round(sp_[1], 1)
                    c["snap"] = {"area": area, "moved": round(moved, 1)}
                    snap_stat["吸附"] += 1
                else:
                    c["x"], c["y"] = round(pred[0], 1), round(pred[1], 1)
                    c["snap"] = None
                    snap_stat["未吸附"] += 1
            else:
                c["x"], c["y"] = round(pred[0], 1), round(pred[1], 1)
                c["snap"] = None
                snap_stat["关键点"] += 1
            calls.append(c)

        # ---------- 颜色自检（原图取色，画之前） ----------
        # 细窄特征（腿、眼圈、耳斑）落点周围必然混着背景，取中位数会误判。
        # 所以改为：落点周围小块里，「符合期望颜色」的像素占比 ≥ 15% 即算指对了地方。
        for c in calls:
            if not c["color"]:
                continue
            rr = max(8, int(m * 0.035))
            x, y = int(c["x"]), int(c["y"])
            blk = arr[max(0, y - rr):min(IH, y + rr + 1), max(0, x - rr):min(IW, x + rr + 1)]
            if blk.size == 0:
                continue
            names = np.array([color_name(tuple(int(v) for v in px)) for px in
                              blk.reshape(-1, 3)[::7]])
            want = EXPECT[c["color"]]
            frac = float(np.mean([n in want for n in names]))
            med = np.median(blk.reshape(-1, 3), axis=0)
            got = color_name(tuple(int(v) for v in med))
            ok = frac >= 0.15
            c["color_check"] = {"expect": c["color"], "got": got,
                                "frac": round(frac, 2), "ok": ok}
            checks.append((s["sp"], c["text"], c["color"], got, ok, bool(c["snap"]), frac))

        # ---------- 图版：标签排在图的上下两栏 ----------
        # 标签不压鸟，所以放在图外。A4 竖页宽度有限，标签放左右两侧会把图挤小，
        # 放上下两栏则图能占满页宽。
        fs = 40
        font = ImageFont.truetype(FONT, fs)
        probe = ImageDraw.Draw(img)
        lh = fs + 26
        gap = 18
        padx = 34

        top = sorted([c for c in calls if c["y"] < C[1]], key=lambda c: c["y"])
        bot = sorted([c for c in calls if c["y"] >= C[1]], key=lambda c: c["y"])
        while len(top) > len(bot) + 1:
            bot.insert(0, top.pop())
        while len(bot) > len(top) + 1:
            top.append(bot.pop(0))

        def rows_height(n):
            return n * lh + max(0, n - 1) * gap + 44 if n else 0

        band_t, band_b = rows_height(len(top)), rows_height(len(bot))
        CW, CH = IW, IH + band_t + band_b
        canvas = Image.new("RGB", (CW, CH), PAPER)
        canvas.paste(img, (0, band_t))
        dr = ImageDraw.Draw(canvas)
        oy = band_t                     # 图在画布上的 y 偏移

        # 每一栏内按行排，行内标签左对齐 / 右对齐
        placed = []
        for band, col, align in ((band_t, top, "L"), (band_b, bot, "R")):
            if not col:
                continue
            for i, c in enumerate(col):
                tw = int(dr.textlength(c["text"], font=font))
                lw = tw + 40
                if align == "L":
                    x = padx
                else:
                    x = CW - padx - lw
                y = (22 + i * (lh + gap)) if band is band_t else (oy + IH + 22 + i * (lh + gap))
                c["lx"], c["ly"], c["lw"], c["lh"], c["side"] = x, y, lw, lh, align
                c["ly_edge"] = y + lh if band is band_t else y
                placed.append(c)

        # 鸟框四角
        cl = max(44, int(m * 0.16))
        for (cx, cy, sxn, syn) in ((bx1, by1, 1, 1), (bx2, by1, -1, 1),
                                   (bx1, by2, 1, -1), (bx2, by2, -1, -1)):
            for w, col in ((12, INK), (6, (255, 255, 255))):
                dr.line([(cx, oy + cy), (cx + sxn * cl, oy + cy)], fill=col, width=w)
                dr.line([(cx, oy + cy), (cx, oy + cy + syn * cl)], fill=col, width=w)
        # 眼 / 喙
        for pt, col in ((eye, ACC), (beak, (127, 212, 255))):
            if pt is None:
                continue
            rr = max(22, int(m * 0.045))
            dr.ellipse([pt[0] - rr - 4, oy + pt[1] - rr - 4, pt[0] + rr + 4, oy + pt[1] + rr + 4],
                       outline=INK, width=8)
            dr.ellipse([pt[0] - rr, oy + pt[1] - rr, pt[0] + rr, oy + pt[1] + rr],
                       outline=col, width=5)
        # 引线 + 落点
        for c in placed:
            ax, ay = c["x"], oy + c["y"]
            sx_ = c["lx"] + (c["lw"] / 2.0 if c["side"] == "L" else 0)
            if c["side"] == "R":
                sx_ = c["lx"] + c["lw"]
            sy_ = c["ly_edge"]
            c["arrow_len"] = round(math.hypot(ax - sx_, ay - sy_), 1)
            for w, col in ((14, INK), (6, ACC)):
                dr.line([(sx_, sy_), (ax, ay)], fill=col, width=w)
            dr.ellipse([ax - 18, ay - 18, ax + 18, ay + 18], fill=INK)
            dr.ellipse([ax - 13, ay - 13, ax + 13, ay + 13], fill=ACC)
        # 标签
        for c in placed:
            dr.rounded_rectangle([c["lx"], c["ly"], c["lx"] + c["lw"], c["ly"] + c["lh"]],
                                 radius=12, fill=INK)
            dr.text((c["lx"] + 20, c["ly"] + 9), c["text"], font=font, fill=(255, 255, 255))
        canvas.save(os.path.join(ANNO, "%d.jpg" % p["id"]), quality=92)

        result[str(p["id"])] = {"sp": s["sp"], "calls": calls, "skipped": skipped,
                                "eye": [round(v, 1) for v in eye],
                                "beak": beak and [round(v, 1) for v in beak],
                                "box": [round(v, 1) for v in (bx1, by1, bx2, by2)],
                                "canvas": [CW, CH], "band_top": band_t, "band_bot": band_b,
                                "img": [IW, IH]}
        print("%-8s #%-5d 画布 %dx%d 引线 %d：%s" %
              (s["sp"], p["id"], CW, CH, len(calls),
               " / ".join("%s→%s%s" % (c["text"], c["part_zh"], "✓" if c.get("snap") else "")
                          for c in calls) or "（无）"))

    with open(os.path.join(OUT, "anno.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    ok = sum(1 for c in checks if c[4])
    print("\n颜色命中 %d / %d（%.0f%%）  吸附 %s" %
          (ok, len(checks), 100.0 * ok / max(1, len(checks)), dict(snap_stat)))
    for sp, txt, kw, got, good, snapped, frac in checks:
        if not good:
            print("   ✗ %-8s %-22s 期望「%s」中位「%s」占比 %.0f%%%s" %
                  (sp, txt, kw, got, frac * 100, "（已吸附）" if snapped else "（未吸附）"))
    clash, oob, long_arrow, cover_bird = 0, 0, [], 0
    for v in result.values():
        cs = v["calls"]
        bt, bb = v["band_top"], v["band_bot"]
        for i in range(len(cs)):
            a = cs[i]
            if a["lx"] < 0 or a["ly"] < 0 or a["lx"] + a["lw"] > v["canvas"][0] \
                    or a["ly"] + a["lh"] > v["canvas"][1]:
                oob += 1
            # 标签是否落进了图片区域
            if not (a["ly"] + a["lh"] <= bt or a["ly"] >= bt + v["img"][1]):
                cover_bird += 1
            for j in range(i + 1, len(cs)):
                b = cs[j]
                if (a["lx"] < b["lx"] + b["lw"] and b["lx"] < a["lx"] + a["lw"]
                        and a["ly"] < b["ly"] + b["lh"] and b["ly"] < a["ly"] + a["lh"]):
                    clash += 1
        long_arrow += [(v["sp"], c["text"], c["arrow_len"]) for c in cs if c["arrow_len"] > 1400]
    print("标签互相重叠 %d 对；出图 %d 个；压进图片区域 %d 个；引线 >1400px 的 %d 条 %s" %
          (clash, oob, cover_bird, len(long_arrow), long_arrow[:5]))


if __name__ == "__main__":
    main()

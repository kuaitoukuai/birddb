# -*- coding: utf-8 -*-
"""
portfolio_export.py —— 按 shortlist.json 导出裁切图 + 每种一张核对用对照表

输出：
  _portfolio/img/<id>.jpg        裁切图（框外扩 25%，长边 <= 1800）
  _portfolio/full/<id>.jpg       全幅小图（长边 1200，页面「全幅」用）
  _portfolio/sheets/<物种>.jpg    核对对照表（带 id / 姿态 / 生境 / 分数）
"""
import os
import sys
import json
import sqlite3

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont
import birddb

OUT = os.path.join(HERE, "_portfolio")
IMG = os.path.join(OUT, "img")
FULL = os.path.join(OUT, "full")
SHEET = os.path.join(OUT, "sheets")
for d in (IMG, FULL, SHEET):
    os.makedirs(d, exist_ok=True)

PAD = 0.25
MAXSIDE = 1800
FONT = r"C:\Windows\Fonts\msyh.ttc"


def load_img(r):
    img = birddb.load_preview(r["path"], r["ext"])
    if img is None or not img.size:
        return None
    return img


def crop_of(img, r, pad=PAD):
    h, w = img.shape[:2]
    box = json.loads(r["box"]) if r["box"] else None
    if not box:
        return img
    sx, sy = w / float(r["W"] or w), h / float(r["H"] or h)
    x1, y1, x2, y2 = box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy
    px, py = (x2 - x1) * pad, (y2 - y1) * pad
    X1, Y1 = max(0, int(x1 - px)), max(0, int(y1 - py))
    X2, Y2 = min(w, int(x2 + px)), min(h, int(y2 + py))
    if X2 - X1 < 40 or Y2 - Y1 < 40:
        return img
    return img[Y1:Y2, X1:X2]


def shrink(img, maxside):
    h, w = img.shape[:2]
    if max(w, h) <= maxside:
        return img
    s = maxside / float(max(w, h))
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))),
                      interpolation=cv2.INTER_AREA)


def save(img, path, q=90):
    cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(path)


def main():
    sel = json.load(open(os.path.join(OUT, "shortlist.json"), encoding="utf-8"))
    rows = json.load(open(os.path.join(OUT, "rows.json"), encoding="utf-8"))
    font = ImageFont.truetype(FONT, 20)
    ok, fail = 0, []
    for sp, items in sel.items():
        tiles = []
        for it in items:
            r = rows[str(it["id"])]
            cp = os.path.join(IMG, "%d.jpg" % r["id"])
            fp = os.path.join(FULL, "%d.jpg" % r["id"])
            if not (os.path.exists(cp) and os.path.exists(fp)):
                img = load_img(r)
                if img is None:
                    fail.append(r["id"])
                    continue
                save(shrink(crop_of(img, r), MAXSIDE), cp)
                save(shrink(img, 1200), fp, 85)
            ok += 1
            im = Image.open(cp).convert("RGB")
            im.thumbnail((430, 430))
            tiles.append((r, im))
        if not tiles:
            continue
        cols = 4
        cw, ch = 440, 480
        rowsn = (len(tiles) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cw, rowsn * ch), (24, 24, 28))
        d = ImageDraw.Draw(sheet)
        for i, (r, im) in enumerate(tiles):
            x, y = (i % cols) * cw, (i // cols) * ch
            sheet.paste(im, (x + (cw - im.width) // 2, y + 6))
            txt = "#%d  %s  %s\n分 %.1f  %s" % (
                r["id"], r["ai_pose"] or "-", r["ai_habitat"] or "-",
                r["score"] or 0, r["name"])
            d.multiline_text((x + 8, y + 440), txt, font=font, fill=(235, 235, 235))
        sheet.save(os.path.join(SHEET, "%s.jpg" % sp), quality=88)
        print("%-10s %d 张" % (sp, len(tiles)))
    print("导出 %d 张，失败 %d %s" % (ok, len(fail), fail))


if __name__ == "__main__":
    main()

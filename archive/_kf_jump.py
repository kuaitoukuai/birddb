# -*- coding: utf-8 -*-
"""把疑似换焦点的前后帧并排，肉眼核对背景尺度是否真的变了"""
import os
import numpy as np, cv2, rawpy, sqlite3, json

SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"


def pic(name, cw=760):
    with rawpy.imread(os.path.join(SRC, name)) as raw:
        t = raw.extract_thumb()
    img = cv2.imdecode(np.frombuffer(t.data, np.uint8), cv2.IMREAD_COLOR) \
        if t.format == rawpy.ThumbFormat.JPEG else cv2.cvtColor(t.data, cv2.COLOR_RGB2BGR)
    h, w = img.shape[:2]
    s = cw / w
    return cv2.resize(img, (cw, int(h * s)), interpolation=cv2.INTER_AREA)


c = sqlite3.connect("鸟片库.db"); c.row_factory = sqlite3.Row
info = {r["name"]: dict(r) for r in c.execute(
    "select name,shot_at,iso,shutter,box_long,species_final from photos where shot_at like '2026:12:11%'")}

GROUPS = [
    ("C1_换焦候选_1236到1238", ["9L5A2913.CR2", "9L5A2938.CR2", "9L5A3049.CR2"]),
    ("C2_换焦候选_1304到1305", ["9L5A3701.CR2", "9L5A3720.CR2"]),
    ("C3_跨视频_1307到1334", ["9L5A3773.CR2", "9L5A3884.CR2"]),
]


def find_name(hms):
    for n, r in info.items():
        if r["shot_at"][11:19] == hms:
            return n
    return None


for label, names in GROUPS:
    tiles = []
    for nm in names:
        if not nm or not os.path.exists(os.path.join(SRC, nm)):
            continue
        im = pic(nm)
        r = info.get(nm, {})
        bar = np.zeros((44, im.shape[1], 3), np.uint8)
        cv2.putText(bar, f"{r.get('shot_at','')[11:]}  {nm[4:12]}", (6, 17),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(bar, f"ISO{int(r.get('iso',0))} 1/{int(round(1/r.get('shutter_s') or 1e-9))} box{int(r.get('box_long') or 0)}", (6, 37),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.46, (120, 255, 120), 1, cv2.LINE_AA)
        tiles.append(np.vstack([bar, im]))
    if not tiles:
        print(label, "无可比帧")
        continue
    h = max(t.shape[0] for t in tiles)
    tiles = [cv2.copyMakeBorder(t, 0, h - t.shape[0], 0, 0, cv2.BORDER_CONSTANT, value=(0, 0, 0)) for t in tiles]
    cv2.imwrite(os.path.join(OUT, label + ".jpg"), np.hstack(tiles), [cv2.IMWRITE_JPEG_QUALITY, 92])
    print("SAVED", label, len(tiles), "帧")

# 列出这几个时间点附近的候选文件名，便于修正
print("\n12:36:40-12:38:20 帧:")
for n, r in sorted(info.items(), key=lambda x: x[1]["shot_at"]):
    if "12:36:40" <= r["shot_at"][11:] <= "12:38:20":
        print(" ", r["shot_at"][11:], n, "box", int(r["box_long"] or 0))

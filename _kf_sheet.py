# -*- coding: utf-8 -*-
"""接触表：把关键帧拼成网格，画检测框并标注时间/曝光/框长，供目视判断场景与尺度"""
import sqlite3, os, json
import numpy as np, cv2, rawpy

DB = "鸟片库.db"
SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"
os.makedirs(OUT, exist_ok=True)


def pic(name, box, cw=480):
    p = os.path.join(SRC, name)
    with rawpy.imread(p) as raw:
        t = raw.extract_thumb()
    img = cv2.imdecode(np.frombuffer(t.data, np.uint8), cv2.IMREAD_COLOR) \
        if t.format == rawpy.ThumbFormat.JPEG else cv2.cvtColor(t.data, cv2.COLOR_RGB2BGR)
    H, W = img.shape[:2]
    s = cw / W
    img = cv2.resize(img, (cw, int(H * s)), interpolation=cv2.INTER_AREA)
    if box:
        x1, y1, x2, y2 = [v * s for v in box]
        cv2.rectangle(img, (int(x1), int(y1)), (int(x2), int(y2)), (0, 0, 255), 2)
    return img


def sheet(picks, path, cols=3, cw=460):
    tiles = []
    for r in picks:
        im = pic(r["name"], r["box"], cw)
        bar = np.zeros((46, im.shape[1], 3), np.uint8)
        t = r["shot_at"][11:]
        txt1 = f"{t}  {r['name'][4:12]}"
        txt2 = f"ISO{int(r['iso'])}  1/{int(round(1/r['shutter_s']))}  box{int(r['box_long'])}px"
        cv2.putText(bar, txt1, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(bar, txt2, (6, 38), cv2.FONT_HERSHEY_SIMPLEX, 0.46, (120, 255, 120), 1, cv2.LINE_AA)
        tiles.append(np.vstack([bar, im]))
    hmax = max(t.shape[0] for t in tiles)
    tiles = [cv2.copyMakeBorder(t, 0, hmax - t.shape[0], 0, 0,
                                cv2.BORDER_CONSTANT, value=(0, 0, 0)) for t in tiles]
    rows = []
    for i in range(0, len(tiles), cols):
        chunk = tiles[i:i + cols]
        while len(chunk) < cols:
            chunk.append(np.zeros_like(tiles[0]))
        rows.append(np.hstack(chunk))
    cv2.imwrite(path, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 92])
    print("SAVED", path, os.path.getsize(path) // 1024, "KB")


c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
rows = [dict(r) for r in c.execute(
    "select name,shot_at,iso,shutter,shutter_s,box,box_long,n_bird,species_final "
    "from photos where shot_at like '2026:12:11%' and box_long is not null order by shot_at")]
for r in rows:
    r["box"] = json.loads(r["box"]) if isinstance(r["box"], str) else r["box"]

# A) 全景：按时间分 12 段，每段取框最大的那张
n = len(rows)
step = max(1, n // 12)
picks = []
for i in range(0, n, step):
    seg = rows[i:i + step]
    picks.append(max(seg, key=lambda x: x["box_long"]))
    if len(picks) >= 12:
        break
sheet(picks, os.path.join(OUT, "A_timeline.jpg"), cols=3, cw=440)

# B) 四个关键对比时刻（每段取该段框最大）
def pick_at(hhmm, tol=60):
    cand = [r for r in rows if r["shot_at"][11:16] == hhmm]
    return max(cand, key=lambda x: x["box_long"]) if cand else None


for label, hmss in [("B1", ["12:32", "12:36", "12:39", "13:44"]),
                    ("B2", ["12:55", "13:00", "13:05", "13:35"])]:
    ps = [p for p in (pick_at(h) for h in hmss) if p]
    if ps:
        sheet(ps, os.path.join(OUT, f"{label}_compare.jpg"), cols=2, cw=600)

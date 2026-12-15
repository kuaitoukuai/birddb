# -*- coding: utf-8 -*-
"""对指定组抽多帧放大，人工核验是否真鸟"""
import os, sys, json, sqlite3
import numpy as np, cv2, rawpy

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")


def load(path, box, ext, W, H, size=440):
    if ext == ".cr2":
        with rawpy.imread(path) as rw:
            th = rw.extract_thumb()
        img = cv2.imdecode(np.frombuffer(th.data, np.uint8), cv2.IMREAD_COLOR) \
            if th.format == rawpy.ThumbFormat.JPEG else cv2.cvtColor(th.data, cv2.COLOR_RGB2BGR)
    else:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError
    h, w = img.shape[:2]
    sx, sy = w / float(W or w), h / float(H or h)
    x1, y1, x2, y2 = [float(v) for v in box]
    x1, x2, y1, y2 = x1 * sx, x2 * sx, y1 * sy, y2 * sy
    pad = int(0.25 * max(x2 - x1, y2 - y1))
    x1, y1 = max(0, int(x1) - pad), max(0, int(y1) - pad)
    x2, y2 = min(w, int(x2) + pad), min(h, int(y2) + pad)
    c = img[y1:y2, x1:x2]
    if c.size == 0:
        raise ValueError
    s = size / max(c.shape[:2])
    c = cv2.resize(c, (max(1, int(c.shape[1] * s)), max(1, int(c.shape[0] * s))), interpolation=cv2.INTER_AREA)
    cv_ = np.full((size, size, 3), 25, np.uint8)
    oy, ox = (size - c.shape[0]) // 2, (size - c.shape[1]) // 2
    cv_[oy:oy + c.shape[0], ox:ox + c.shape[1]] = c
    return cv_


def put(img, t, xy, col=(0, 255, 255), sc=0.62):
    cv2.putText(img, t, xy, cv2.FONT_HERSHEY_SIMPLEX, sc, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(img, t, xy, cv2.FONT_HERSHEY_SIMPLEX, sc, col, 1, cv2.LINE_AA)


def main():
    gids = [int(x) for x in sys.argv[1:]]
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    tiles = []
    for gid in gids:
        rows = [dict(r) for r in con.execute("""
            SELECT id,path,name,ext,box,W,H,score,species_ai,species_p
            FROM photos WHERE group_id=? AND online=1 AND box IS NOT NULL
            ORDER BY score DESC LIMIT 4""", (gid,))]
        if not rows:
            continue
        for r in rows:
            try:
                t = load(r["path"], json.loads(r["box"]), r["ext"], r["W"], r["H"])
            except Exception:
                t = np.full((440, 440, 3), 25, np.uint8)
            put(t, "G%03d %s" % (gid, r["name"][:12]), (6, 24), (0, 255, 255), 0.6)
            put(t, "%s %.2f" % (r["species_ai"][:8], r["species_p"] or 0), (6, 46), (100, 255, 100), 0.58)
            put(t, "s%.0f" % (r["score"] or 0), (6, 436), (200, 200, 200), 0.55)
            tiles.append(t)
    while len(tiles) % 4:
        tiles.append(np.full((440, 440, 3), 25, np.uint8))
    grid = np.vstack([np.hstack(tiles[i:i + 4]) for i in range(0, len(tiles), 4)])
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sp", "_chk_%s.jpg"
                       % "_".join(str(g) for g in gids[:6]))
    cv2.imencode(".jpg", grid, [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tofile(out)
    print(out, grid.shape)
    con.close()


if __name__ == "__main__":
    main()

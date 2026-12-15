# -*- coding: utf-8 -*-
"""生成按组的物种核对联系表：每组取总分最高的一张裁切，标注组号+CLIP结果"""
import os, sys, json, sqlite3, argparse
import numpy as np, cv2, rawpy

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sp")


def load_crop(path, box, ext, W, H, out_size=420):
    if ext == ".cr2":
        with rawpy.imread(path) as rw:
            th = rw.extract_thumb()
        if th.format == rawpy.ThumbFormat.JPEG:
            img = cv2.imdecode(np.frombuffer(th.data, np.uint8), cv2.IMREAD_COLOR)
        else:
            img = cv2.cvtColor(th.data, cv2.COLOR_RGB2BGR)
    else:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("decode")
    h, w = img.shape[:2]
    sx, sy = w / float(W or w), h / float(H or h)
    x1, y1, x2, y2 = [float(v) for v in box]
    x1, x2, y1, y2 = x1 * sx, x2 * sx, y1 * sy, y2 * sy
    bw, bh = x2 - x1, y2 - y1
    pad = int(0.15 * max(bw, bh))
    x1, y1 = max(0, int(x1) - pad), max(0, int(y1) - pad)
    x2, y2 = min(w, int(x2) + pad), min(h, int(y2) + pad)
    c = img[y1:y2, x1:x2]
    if c.size == 0:
        raise ValueError("empty")
    ch, cw = c.shape[:2]
    s = out_size / max(ch, cw)
    c = cv2.resize(c, (max(1, int(cw * s)), max(1, int(ch * s))), interpolation=cv2.INTER_AREA)
    canvas = np.full((out_size, out_size, 3), 25, np.uint8)
    oy, ox = (out_size - c.shape[0]) // 2, (out_size - c.shape[1]) // 2
    canvas[oy:oy + c.shape[0], ox:ox + c.shape[1]] = c
    return canvas


def put(img, text, xy, color=(0, 255, 255), scale=0.62, th=1):
    cv2.putText(img, text, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), th + 3, cv2.LINE_AA)
    cv2.putText(img, text, xy, cv2.FONT_HERSHEY_SIMPLEX, scale, color, th, cv2.LINE_AA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-sheet", type=int, default=32)
    ap.add_argument("--cols", type=int, default=8)
    ap.add_argument("--size", type=int, default=420)
    ap.add_argument("--min-score", type=float, default=0.0)
    ap.add_argument("--outdir", default=OUT)
    args = ap.parse_args()

    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("""
        SELECT group_id, id, path, name, ext, box, W, H, score, species_ai, species_p, species_src
        FROM photos
        WHERE online=1 AND status='bird' AND box IS NOT NULL AND group_id IS NOT NULL
          AND score >= ?
        ORDER BY group_id, score DESC
    """, (args.min_score,))]
    # 每组取分数最高的
    best, seen = [], set()
    for r in rows:
        if r["group_id"] in seen:
            continue
        seen.add(r["group_id"])
        best.append(r)
    print("组代表 %d 张" % len(best))

    os.makedirs(args.outdir, exist_ok=True)
    cols = args.cols
    size = args.size
    per = args.per_sheet
    for si in range(0, len(best), per):
        chunk = best[si:si + per]
        tiles = []
        for r in chunk:
            try:
                t = load_crop(r["path"], json.loads(r["box"]), r["ext"], r["W"], r["H"], size)
            except Exception as e:
                t = np.full((size, size, 3), 25, np.uint8)
                put(t, "ERR", (8, 30), (0, 0, 255))
            put(t, "G%03d" % r["group_id"], (6, 26), (0, 255, 255), 0.7)
            put(t, "%s %.2f" % (r["species_ai"][:6], r["species_p"] or 0), (6, size - 12),
                (80, 255, 80) if r["species_src"] == "group" else (0, 200, 255), 0.6)
            put(t, "s%.0f" % (r["score"] or 0), (size - 62, 26), (200, 200, 200), 0.55)
            tiles.append(t)
        while len(tiles) % cols:
            tiles.append(np.full((size, size, 3), 25, np.uint8))
        grid = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
        fn = os.path.join(args.outdir, "sp_%02d.jpg" % (si // per))
        cv2.imencode(".jpg", grid, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tofile(fn)
        print("  ", fn, grid.shape)
    con.close()


if __name__ == "__main__":
    main()

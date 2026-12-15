# -*- coding: utf-8 -*-
"""批量核验：从库里挑出低置信/可疑组，每组抽 2 帧，一次拼 24 组，便于目视判定真鸟/非鸟"""
import os, sys, json, sqlite3, argparse
import numpy as np, cv2, rawpy

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_sp")


def load(path, box, ext, W, H, size=300):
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
    pad = int(0.35 * max(x2 - x1, y2 - y1))
    x1, y1 = max(0, int(x1) - pad), max(0, int(y1) - pad)
    x2, y2 = min(w, int(x2) + pad), min(h, int(y2) + pad)
    c = img[y1:y2, x1:x2]
    if c.size == 0:
        raise ValueError
    s = size / max(c.shape[:2])
    c = cv2.resize(c, (max(1, int(c.shape[1] * s)), max(1, int(c.shape[0] * s))), interpolation=cv2.INTER_AREA)
    cv_ = np.full((size, size, 3), 20, np.uint8)
    oy, ox = (size - c.shape[0]) // 2, (size - c.shape[1]) // 2
    cv_[oy:oy + c.shape[0], ox:ox + c.shape[1]] = c
    return cv_


def put(img, t, xy, col=(0, 255, 255), sc=0.5):
    cv2.putText(img, t, xy, cv2.FONT_HERSHEY_SIMPLEX, sc, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, t, xy, cv2.FONT_HERSHEY_SIMPLEX, sc, col, 1, cv2.LINE_AA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-p", type=float, default=0.45, help="只取组均置信度低于此值的")
    ap.add_argument("--per-group", type=int, default=2)
    ap.add_argument("--per-sheet", type=int, default=24)
    ap.add_argument("--size", type=int, default=300)
    ap.add_argument("--outdir", default=OUT)
    args = ap.parse_args()

    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    grp = [dict(r) for r in con.execute("""
        SELECT group_id, species_ai, AVG(species_p) p, COUNT(*) n, MAX(score) ms
        FROM photos WHERE online=1 AND status='bird' AND group_id IS NOT NULL
        GROUP BY group_id HAVING p < ? ORDER BY group_id""", (args.max_p,))]
    print("待核验组 %d" % len(grp))

    os.makedirs(args.outdir, exist_ok=True)
    cols = 8
    for si in range(0, len(grp), args.per_sheet):
        chunk = grp[si:si + args.per_sheet]
        tiles = []
        for g in chunk:
            frames = [dict(r) for r in con.execute("""
                SELECT path,ext,box,W,H,score,species_ai,species_p FROM photos
                WHERE group_id=? AND online=1 AND box IS NOT NULL
                ORDER BY score DESC LIMIT ?""", (g["group_id"], args.per_group))]
            for k, r in enumerate(frames):
                try:
                    t = load(r["path"], json.loads(r["box"]), r["ext"], r["W"], r["H"], args.size)
                except Exception:
                    t = np.full((args.size, args.size, 3), 20, np.uint8)
                put(t, "G%03d%s" % (g["group_id"], "" if k == 0 else "'"), (4, 18), (0, 255, 255), 0.52)
                put(t, "%s %.2f" % (g["species_ai"][:5], r["species_p"] or 0), (4, args.size - 6), (100, 255, 120), 0.48)
                tiles.append(t)
        while len(tiles) % cols:
            tiles.append(np.full((args.size, args.size, 3), 20, np.uint8))
        grid = np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)])
        fn = os.path.join(args.outdir, "chk_%02d.jpg" % (si // args.per_sheet))
        cv2.imencode(".jpg", grid, [cv2.IMWRITE_JPEG_QUALITY, 86])[1].tofile(fn)
        print("  ", fn, grid.shape)
    con.close()


if __name__ == "__main__":
    main()

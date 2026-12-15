# -*- coding: utf-8 -*-
"""专攻时间空档：对间隔>20s 的相邻帧做 SIFT 配准，检出被漏掉的换焦段"""
import sqlite3, os, json
import numpy as np, cv2, rawpy

DB = "鸟片库.db"
SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"


def thumb(name, maxw=1400):
    p = os.path.join(SRC, name)
    if not os.path.exists(p):
        return None
    try:
        with rawpy.imread(p) as raw:
            t = raw.extract_thumb()
        img = cv2.imdecode(np.frombuffer(t.data, np.uint8), cv2.IMREAD_COLOR) \
            if t.format == rawpy.ThumbFormat.JPEG else cv2.cvtColor(t.data, cv2.COLOR_RGB2BGR)
    except Exception:
        return None
    h, w = img.shape[:2]
    s = maxw / max(w, h)
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return img


sift = cv2.SIFT_create(nfeatures=6000)


def est(a, b):
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    ka, da = sift.detectAndCompute(ga, None)
    kb, db = sift.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 12 or len(kb) < 12:
        return None
    # FLANN
    fl = cv2.FlannBasedMatcher(dict(algorithm=1, trees=5), dict(checks=80))
    raw = fl.knnMatch(da, db, k=2)
    good = [m for m, n in raw if m.distance < 0.75 * n.distance]
    if len(good) < 20:
        return None
    pa = np.float32([ka[m.queryIdx].pt for m in good])
    pb = np.float32([kb[m.trainIdx].pt for m in good])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC,
                                         ransacReprojThreshold=3.0, maxIters=8000,
                                         confidence=0.999)
    if M is None:
        return None
    sc = float(np.hypot(M[0, 0], M[1, 0]))
    n = int(inl.sum()) if inl is not None else 0
    return sc, n, n / len(good), len(good), float(M[0, 2]), float(M[1, 2])


c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
rows = [dict(r) for r in c.execute(
    "select name,shot_at,iso,shutter,box_long,species_final from photos "
    "where shot_at like '2026:12:11%' and box_long is not null order by shot_at")]


def secs(t):
    h, m, s = t[11:].split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


gaps = []
for i in range(1, len(rows)):
    g = secs(rows[i]["shot_at"]) - secs(rows[i - 1]["shot_at"])
    if g >= 20:
        gaps.append((rows[i - 1], rows[i], g))
print("空档(>=20s):", len(gaps))

res = []
for a, b, g in gaps:
    ia, ib = thumb(a["name"]), thumb(b["name"])
    if ia is None or ib is None:
        continue
    e = est(ia, ib)
    if e is None:
        print(f"{a['shot_at'][11:]} -{g:4d}s-> {b['shot_at'][11:]}  匹配失败")
        continue
    sc, n, ratio, ng, tx, ty = e
    res.append(dict(t0=a["shot_at"], t1=b["shot_at"], gap=g, scale=round(sc, 4),
                    inl=n, ratio=round(ratio, 3), ngood=ng, tx=round(tx, 1), ty=round(ty, 1),
                    b0=a["box_long"], b1=b["box_long"]))
    flag = "  <<< 跳变" if abs(sc - 1) > 0.12 else ""
    print(f"{a['shot_at'][11:]} -{g:4d}s-> {b['shot_at'][11:]} scale={sc:.3f} inl={n:4d} "
          f"ratio={ratio:.2f} tx={tx:7.1f} ty={ty:7.1f} box {int(a['box_long'])}->{int(b['box_long'])}{flag}")

json.dump(res, open("_kf_out/gap_scale.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)

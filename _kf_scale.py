# -*- coding: utf-8 -*-
"""
用「机位基本不动、只改变焦」这一物理前提，从画面上反推焦段。
方法：相邻帧 ORB 特征匹配 -> 相似变换 -> scale 即焦距比。
同时输出接触表（contact sheet）供目视核对。
"""
import sqlite3, os, json, itertools
import numpy as np
import rawpy
import cv2

DB = "鸟片库.db"
SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"
OUT = "_kf_out"
os.makedirs(OUT, exist_ok=True)


def thumb(name, maxw=1200):
    """CR2 内嵌 JPEG 预览，rawpy 快取（OpenCV 不能直接解 CR2）"""
    p = os.path.join(SRC, name)
    if not os.path.exists(p):
        return None
    try:
        with rawpy.imread(p) as raw:
            t = raw.extract_thumb()
        if t.format == rawpy.ThumbFormat.JPEG:
            buf = np.frombuffer(t.data, dtype=np.uint8)
            img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        else:
            img = cv2.cvtColor(t.data, cv2.COLOR_RGB2BGR)
    except Exception:
        return None
    if img is None:
        return None
    h, w = img.shape[:2]
    s = maxw / max(w, h)
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    return img


def est_scale(a, b, min_match=30):
    """估计 b 相对 a 的尺度/旋转/平移（partial affine）。返回 (scale, inliers, ratio)"""
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(4000)
    ka, da = orb.detectAndCompute(ga, None)
    kb, db = orb.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 10 or len(kb) < 10:
        return None
    bf = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True)
    ms = bf.match(da, db)
    if len(ms) < min_match:
        return None
    ms = sorted(ms, key=lambda m: m.distance)[:600]
    pa = np.float32([ka[m.queryIdx].pt for m in ms])
    pb = np.float32([kb[m.trainIdx].pt for m in ms])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC,
                                         ransacReprojThreshold=2.0,
                                         maxIters=5000, confidence=0.995)
    if M is None:
        return None
    sc = float(np.sqrt(M[0, 0] ** 2 + M[1, 0] ** 2))
    nin = int(inl.sum()) if inl is not None else 0
    return sc, nin, nin / len(ms)


def main():
    c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute(
        "select name,shot_at,iso,shutter,box_long,box_frac,q_focus,q_lap,species_final,group_id "
        "from photos where shot_at like '2026:12:11%' and species_final='普通翠鸟' "
        "and box_long is not null order by shot_at")]
    print("翠鸟帧:", len(rows))

    # 1) 相邻帧尺度比
    res = []
    prev = None
    for r in rows:
        cur = thumb(r["name"])
        if cur is None:
            prev = None
            continue
        if prev is not None:
            out = est_scale(prev[1], cur)
            if out:
                sc, nin, ratio = out
                res.append((prev[0]["shot_at"], r["shot_at"], r["name"], sc, nin, ratio,
                            prev[0]["box_long"], r["box_long"]))
        prev = (r, cur)
    with open(os.path.join(OUT, "scale_pairs.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print("可用帧对:", len(res))
    for t0, t1, nm, sc, nin, ratio, b0, b1 in res[:40]:
        print(f"{t0[11:]}->{t1[11:]} scale={sc:.3f} inl={nin:4d} ratio={ratio:.2f} "
              f"box {b0}->{b1}  bratio={b1/b0:.2f}")


if __name__ == "__main__":
    main()

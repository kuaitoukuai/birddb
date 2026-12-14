# -*- coding: utf-8 -*-
"""全批次相邻帧尺度扫描：找出真正发生换焦段的时间点"""
import sqlite3, os, json
import numpy as np, cv2, rawpy

DB = "鸟片库.db"
SRC = r"Z:/罗-97.3 GB/照片/DCIM/101EOS5D"


def thumb(name, maxw=1100):
    p = os.path.join(SRC, name)
    if not os.path.exists(p):
        return None
    try:
        with rawpy.imread(p) as raw:
            t = raw.extract_thumb()
        if t.format == rawpy.ThumbFormat.JPEG:
            img = cv2.imdecode(np.frombuffer(t.data, np.uint8), cv2.IMREAD_COLOR)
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


def est(a, b):
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY)
    orb = cv2.ORB_create(5000)
    ka, da = orb.detectAndCompute(ga, None)
    kb, db = orb.detectAndCompute(gb, None)
    if da is None or db is None or len(ka) < 12 or len(kb) < 12:
        return None
    ms = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(da, db)
    if len(ms) < 25:
        return None
    ms = sorted(ms, key=lambda m: m.distance)[:800]
    pa = np.float32([ka[m.queryIdx].pt for m in ms])
    pb = np.float32([kb[m.trainIdx].pt for m in ms])
    M, inl = cv2.estimateAffinePartial2D(pa, pb, method=cv2.RANSAC,
                                         ransacReprojThreshold=2.0, maxIters=5000,
                                         confidence=0.995)
    if M is None:
        return None
    sc = float(np.hypot(M[0, 0], M[1, 0]))
    n = int(inl.sum()) if inl is not None else 0
    return sc, n, n / len(ms), float(M[0, 2]), float(M[1, 2])


c = sqlite3.connect(DB); c.row_factory = sqlite3.Row
rows = [dict(r) for r in c.execute(
    "select name,shot_at,iso,shutter,box_long,species_final,group_id,n_bird "
    "from photos where shot_at like '2026:12:11%' order by shot_at")]
print("总帧:", len(rows))

out = []
prev_r = prev_i = None
for r in rows:
    cur = thumb(r["name"])
    if cur is None:
        prev_r = prev_i = None
        continue
    if prev_i is not None:
        e = est(prev_i, cur)
        if e:
            sc, n, ratio, tx, ty = e
            out.append(dict(t0=prev_r["shot_at"], t1=r["shot_at"], name=r["name"],
                            scale=round(sc, 4), inl=n, ratio=round(ratio, 3),
                            tx=round(tx, 1), ty=round(ty, 1),
                            sp0=prev_r["species_final"], sp1=r["species_final"],
                            b0=prev_r["box_long"], b1=r["box_long"],
                            iso0=prev_r["iso"], iso1=r["iso"]))
    prev_r, prev_i = r, cur

json.dump(out, open("_kf_out/scale_all.json", "w", encoding="utf-8"), ensure_ascii=False)
good = [o for o in out if o["inl"] >= 60 and o["ratio"] >= 0.35]
print("总帧对:", len(out), " 可信帧对:", len(good))

import collections
buckets = collections.Counter()
for o in good:
    buckets[round(o["scale"], 1)] += 1
print("尺度分布(可信):", sorted(buckets.items()))

print("\n=== 尺度明显跳变 (scale<0.85 或 >1.18, 可信) ===")
for o in good:
    if o["scale"] < 0.85 or o["scale"] > 1.18:
        print(f"{o['t0'][11:]}->{o['t1'][11:]} scale={o['scale']:.3f} inl={o['inl']:4d} "
              f"tx={o['tx']:7.1f} ty={o['ty']:7.1f} {o['sp0']}->{o['sp1']} "
              f"iso {o['iso0']}->{o['iso1']}")

print("\n=== 逐分钟中位尺度 ===")
by = collections.defaultdict(list)
for o in good:
    by[o["t1"][11:16]].append(o["scale"])
for k in sorted(by):
    v = sorted(by[k]); med = v[len(v)//2]
    print(f"{k}  n={len(v):3d} median={med:.3f} min={v[0]:.3f} max={v[-1]:.3f}")

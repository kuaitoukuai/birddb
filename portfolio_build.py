# -*- coding: utf-8 -*-
"""
portfolio_build.py —— 生成作品集：最终选片 + 导出图片 + 页面数据

图片统一裁成 3:2（与相机原画幅一致），所以任何时候都能在原图内取到：
  · _portfolio/img/<id>.jpg     3:2 主体图（页面主图与卡片共用）
  · _portfolio/cover/<id>.jpg   A4 竖幅满版图（封面用，鸟放在下 2/3）

裁切规则：先按鸟框外扩 25%，再向不足的方向用**真实背景**补到目标宽高比，
鸟不会被切到，最坏情况退化为整幅原图。
"""
import os
import sys
import json
import argparse
import collections

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = os.path.join(HERE, "_portfolio")
IMG = os.path.join(OUT, "img")
COVER = os.path.join(OUT, "cover")
for d in (IMG, COVER):
    os.makedirs(d, exist_ok=True)

import numpy as np
import cv2
import birddb
import portfolio_knowledge as K

MIN_PER = 5
MAX_PER = 8
PAD = 0.25
CARD_AR = 3.0 / 2.0
COVER_AR = 210.0 / 297.0


# ----------------------------- 选片 -----------------------------

def frame_pos(r):
    x1, y1, x2, y2 = json.loads(r["box"])
    cx, cy = (x1 + x2) / 2.0 / float(r["W"] or 1), (y1 + y2) / 2.0 / float(r["H"] or 1)
    return (("左", "中", "右")[min(2, int(cx * 3))], ("上", "中", "下")[min(2, int(cy * 3))])


def facets(r):
    return {"pose": r["ai_pose"] or "其他", "hab": r["ai_habitat"] or "其他",
            "comp": r["ai_comp"] or "其他", "pos": frame_pos(r),
            "plum": r["ai_plumage_cat"] or "其他"}


def rank_key(r):
    return (round(r["score"] or 0, 1), round(r["ai_aes_norm"] or 0, 1), r["q_head"] or 0)


def greedy(rs, n):
    """去重（同一文件 + 相似帧簇）+ 多样性贪心；同组最多 2 张，不够再放宽"""
    # 第一遍：同一个文件（同名，库内 md5 一致）只留最好的那张
    by_name = collections.defaultdict(list)
    for r in rs:
        by_name[r["name"]].append(r)
    rs = [max(v, key=rank_key) for v in by_name.values()]
    # 第二遍：相似帧簇只留 1 张
    cl = collections.defaultdict(list)
    for r in rs:
        k = r["dup_cluster"] if r["dup_cluster"] is not None else ("g%d" % r["group_id"])
        cl[k].append(r)
    pool = sorted([max(v, key=rank_key) for v in cl.values()], key=rank_key, reverse=True)
    top = rank_key(pool[0])[0] or 1.0 if pool else 1.0
    chosen, used, taken, seen = [], collections.Counter(), set(), []
    w = {"pose": 4.0, "hab": 3.0, "comp": 1.0, "pos": 1.0, "plum": 1.5}
    for cap in (2, 3, 5, 10 ** 6):
        while len(chosen) < n:
            best, bv = None, None
            for r in pool:
                if r["id"] in taken or used[r["group_id"]] >= cap:
                    continue
                f = facets(r)
                novel = sum(wk for k, wk in w.items() if all(f[k] != s[k] for s in seen))
                k = rank_key(r)
                v = (novel, k[0] / top, k[1], k[2])
                if bv is None or v > bv:
                    best, bv = r, v
            if best is None:
                break
            chosen.append(best)
            taken.add(best["id"])
            used[best["group_id"]] += 1
            seen.append(facets(best))
        if len(chosen) >= n:
            break
    return chosen


# ----------------------------- 图片 -----------------------------

def shrink(img, maxside):
    h, w = img.shape[:2]
    if max(w, h) <= maxside:
        return img
    s = maxside / float(max(w, h))
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))),
                      interpolation=cv2.INTER_AREA)


def aspect_rect(img, r, target_ar, pad=PAD, focus_y=0.5):
    """返回 (X1, Y1, X2, Y2)：鸟框外扩 pad 后，再用真实背景补到目标宽高比"""
    h, w = img.shape[:2]
    x1, y1, x2, y2 = json.loads(r["box"])
    sx, sy = w / float(r["W"] or w), h / float(r["H"] or h)
    x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
    bw, bh = x2 - x1, y2 - y1
    X1, X2 = max(0.0, x1 - bw * pad), min(float(w), x2 + bw * pad)
    Y1, Y2 = max(0.0, y1 - bh * pad), min(float(h), y2 + bh * pad)
    cw, ch = X2 - X1, Y2 - Y1
    if cw / ch < target_ar:                      # 太窄 → 加宽
        extra = ch * target_ar - cw
        X1 -= extra / 2.0
        X2 += extra / 2.0
        if X1 < 0:
            X2 -= X1
            X1 = 0.0
        if X2 > w:
            X1 -= X2 - w
            X2 = float(w)
    else:                                        # 太矮 → 加高，鸟的重心放在 focus_y
        extra = cw / target_ar - ch
        Y1 -= extra * focus_y
        Y2 += extra * (1.0 - focus_y)
        if Y1 < 0:
            Y2 -= Y1
            Y1 = 0.0
        if Y2 > h:
            Y1 -= Y2 - h
            Y2 = float(h)
    X1, Y1 = max(0, int(round(X1))), max(0, int(round(Y1)))
    X2, Y2 = min(w, int(round(X2))), min(h, int(round(Y2)))
    return X1, Y1, X2, Y2


def save(img, path, q=92):
    cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(path)


def export_one(r, force=False):
    """导出图片；本地已有就不再读源文件（源文件在网络盘，掉线时不能卡住）"""
    cp = os.path.join(IMG, "%d.jpg" % r["id"])
    kp = os.path.join(COVER, "%d.jpg" % r["id"])
    if os.path.exists(cp) and os.path.exists(kp) and not force:
        return True
    if force and os.path.exists(cp) and os.path.exists(kp):
        return True          # 已按新比例导出过；--force 也只在缺图时才读盘
    try:
        img = birddb.load_preview(r["path"], r["ext"])
    except Exception as ex:
        print("    ! 读不到源文件 #%d：%s" % (r["id"], type(ex).__name__))
        return False
    if img is None or not img.size:
        return False
    X1, Y1, X2, Y2 = aspect_rect(img, r, CARD_AR)
    save(shrink(img[Y1:Y2, X1:X2], 2400), cp)
    X1, Y1, X2, Y2 = aspect_rect(img, r, COVER_AR, focus_y=0.62)
    save(shrink(img[Y1:Y2, X1:X2], 2400), kp)
    return True


# ----------------------------- 数据 -----------------------------

def shot_date(s):
    return (s or "").replace(":", "-")[:10]


def photo_data(r):
    try:
        feats = json.loads(r["species_ai2_feat"] or "[]")
    except Exception:
        feats = []
    f = facets(r)
    bits = [f["pose"], f["hab"]]
    if r["ai_light"] and r["ai_light"] != "阴天":
        bits.append(r["ai_light"])
    if r["ai_sex"] in ("雄", "雌"):
        bits.append(r["ai_sex"] + "鸟")
    if r["ai_age"] and r["ai_age"] not in ("成鸟", "不确定"):
        bits.append(r["ai_age"])
    reason = (r["species_ai2_reason"] or "").strip()
    return {
        "id": r["id"],
        "cap": " · ".join(b for b in bits if b),
        "comp": f["comp"], "pos": "%s%s" % f["pos"],
        "score": round(r["score"] or 0, 1),
        "quality": r["ai_quality"],
        "date": shot_date(r["shot_at"]),
        "time": (r["shot_at"] or "")[11:16],
        "shutter": r["shutter"], "iso": int(r["iso"]) if r["iso"] else None,
        "size": int(r["box_long"] or 0),
        "see": feats[:5],
        "reason": reason,
        "reason_short": reason if len(reason) <= 46 else reason[:45] + "…",
        "stable": r.get("_stable", []),
    }


def have_local(r):
    """本地是否已导出过这张图（源文件在网络盘，掉线时只能用本地缓存）"""
    return (os.path.exists(os.path.join(IMG, "%d.jpg" % r["id"]))
            and os.path.exists(os.path.join(COVER, "%d.jpg" % r["id"])))


def build(force=False):
    cand = json.load(open(os.path.join(OUT, "candidates.json"), encoding="utf-8"))
    ver = json.load(open(os.path.join(OUT, "verify.json"), encoding="utf-8"))
    rows = json.load(open(os.path.join(OUT, "rows.json"), encoding="utf-8"))
    drop = json.load(open(os.path.join(OUT, "drop.json"), encoding="utf-8"))

    species, skipped = [], []
    for sp in K.ORDER:
        if sp not in cand:
            continue
        rs = [rows[str(i)] for i in cand[sp] if str(i) in ver and ver[str(i)].get("pass")]
        if len(rs) < MIN_PER:
            skipped.append((sp, len(rs)))
            continue
        local = [r for r in rs if have_local(r)]
        if len(local) < MIN_PER:
            print("  ! %s 本地只有 %d 张图（源盘不可用），跳过" % (sp, len(local)))
            skipped.append((sp, len(local)))
            continue
        picked = greedy(local, MAX_PER)
        if len(picked) < MIN_PER:
            skipped.append((sp, len(picked)))
            continue
        photos = []
        for r in picked:
            if not export_one(r, force):
                continue
            r["_stable"] = ver[str(r["id"])]["stable_fams"]
            photos.append(photo_data(r))
        if len(photos) < MIN_PER:
            skipped.append((sp, len(photos)))
            continue
        kn = dict(K.SPECIES[sp])
        kn["zh"] = sp
        kn["py"] = K.PY.get(sp, "")
        species.append({"sp": sp, "k": kn, "photos": photos,
                        "pool": len(rs), "groups": len({r["group_id"] for r in rs}),
                        "dates": sorted({shot_date(r["shot_at"]) for r in rs})})
        print("%-8s 复核通过 %-4d → 入选 %d 张  分数 %s" %
              (sp, len(rs), len(photos), [p["score"] for p in photos]))
    for sp, n in skipped:
        print("  跳过 %s（复核通过仅 %d 张，不足 %d）" % (sp, n, MIN_PER))

    # 封面：综合分最高、且鸟够大的一张
    allp = [p for s in species for p in s["photos"]]
    cover = max(allp, key=lambda p: (p["score"], p["size"]))

    data = {"species": species, "sources": K.SOURCES,
            "cover_id": cover["id"], "cover_sp": next(
                s["sp"] for s in species if any(p["id"] == cover["id"] for p in s["photos"])),
            "stats": {"initial": drop["initial"], "kept": drop["kept"],
                      "dropped": drop["dropped"],
                      "verified": len(ver),
                      "verified_pass": sum(1 for d in ver.values() if d.get("pass"))},
            "min_per": MIN_PER, "max_per": max(len(s["photos"]) for s in species)}
    with open(os.path.join(OUT, "data.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--html", action="store_true")
    ap.add_argument("--force", action="store_true", help="重新导出全部图片")
    args = ap.parse_args()
    d = build(args.force)
    print("共 %d 种 %d 张；封面 #%d %s" %
          (len(d["species"]), sum(len(s["photos"]) for s in d["species"]),
           d["cover_id"], d["cover_sp"]))
    if args.html:
        import portfolio_page
        portfolio_page.render(d)

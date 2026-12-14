# -*- coding: utf-8 -*-
"""species_birder.py —— 接入开源框架 birder（github.com/birder-project/birder）

为什么加这一路：
    birder 是专门做野生动物 CV 的开源框架（Apache-2.0），模型库覆盖
    欧洲/以色列/阿拉伯半岛等区域，跟中国鸟种有相当重叠（实测 eu-common
    707 类里 395 类属于中国鸟种，占 55.9%）。它和现有模型互补：
    BirdTrace 是全球 10480 类但对中国近缘种区分弱，birder 是区域特化模型。

    实测：库内 Top20 物种中，birder 能覆盖 52.1% 的照片张数。

模型（已下载到 _external/birder/，不走网络）：
    convnext_v2_tiny_eu-common.pt   707 类  108 MB  欧洲常见种
    davit_tiny_il-all.pt            550 类  107 MB  以色列全部（含亚洲迁徙种）

写库：
    photos.species_bd / _p / _zh / _top3 / _src / _at
    **绝不覆盖** species_ai2 / ens / bt / alt / ai / final

用法：
    python species_birder.py                # 两个模型都跑
    python species_birder.py --model eu-common
    python species_birder.py --redo
    python species_birder.py --limit 20     # 测速
"""
import os
import sys
import json
import time
import sqlite3
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
BD_DIR = os.path.join(HERE, "_external", "birder")
SP = os.path.join(HERE, "_external", "SuperPicky-master")
REF = os.path.join(SP, "birdid", "data", "bird_reference.sqlite")

MODELS = {
    "eu-common": {
        "file": "convnext_v2_tiny_eu-common.pt",
        "net": "convnext_v2_tiny",
        "size": 384,
        "desc": "欧洲常见鸟 707 类",
    },
    "il-all": {
        "file": "davit_tiny_il-all.pt",
        "net": "davit_tiny",
        "size": 384,
        "desc": "以色列全部鸟种 550 类",
    },
}

IMG_PAD = 0.25


def load_en2zh():
    """英文名 -> 中文名（用 SuperPicky 的鸟种库）"""
    out = {}
    if not os.path.isfile(REF):
        return out
    c = sqlite3.connect(REF)
    for en, zh in c.execute("SELECT english_name, chinese_simplified FROM BirdCountInfo"):
        if en and zh:
            out[en.strip().lower()] = zh
    c.close()
    return out


def load_model(key):
    """按 checkpoint 里的 signature 手动建网 + 加载权重（不走 birder 的下载器）"""
    import torch
    from birder.model_registry import registry
    m = MODELS[key]
    p = os.path.join(BD_DIR, m["file"])
    if not os.path.isfile(p):
        raise SystemExit("缺少权重：%s\n（用 hf-mirror 下载 birder-project/%s 后放到 _external/birder/）"
                         % (p, os.path.basename(m["file"])))
    ck = torch.load(p, map_location="cpu", weights_only=False)
    n_cls = len(ck["class_to_idx"])
    net = registry.net_factory(m["net"], num_classes=n_cls)
    net.load_state_dict(ck["state"])
    net.eval()
    idx_to_class = {v: k for k, v in ck["class_to_idx"].items()}
    stats = ck.get("rgb_stats") or {}
    return {
        "net": net,
        "idx": idx_to_class,
        "mean": stats.get("mean", (0.485, 0.456, 0.406)),
        "std": stats.get("std", (0.229, 0.224, 0.225)),
        "size": m["size"],
        "n": n_cls,
    }


def make_frame(row, size, pad, load_preview):
    import numpy as np
    import cv2
    img = load_preview(row["path"], row["ext"] or "")
    if img is None:
        return None
    h, w = img.shape[:2]
    try:
        x1, y1, x2, y2 = [float(v) for v in json.loads(row["box"])]
    except Exception:
        return None
    sx, sy = w / float(row["W"] or w), h / float(row["H"] or h)
    x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), 64)
    X1 = max(0, min(int(cx - side / 2), w - side)) if w > side else 0
    Y1 = max(0, min(int(cy - side / 2), h - side)) if h > side else 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None
    sub = cv2.resize(sub, (size, size), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(sub, cv2.COLOR_BGR2RGB)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--model", default="both", choices=["both"] + list(MODELS))
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--only-new", default="", metavar="DATE")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--pad", type=float, default=IMG_PAD)
    ap.add_argument("--topk", type=int, default=3)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import numpy as np
    import torch
    sys.path.insert(0, HERE)
    import birddb

    keys = list(MODELS) if args.model == "both" else [args.model]
    en2zh = load_en2zh()
    print("英文名→中文名映射 %d 条" % len(en2zh))

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in (("species_bd", "TEXT"), ("species_bd_p", "REAL"), ("species_bd_zh", "TEXT"),
                 ("species_bd_top3", "TEXT"), ("species_bd_src", "TEXT"), ("species_bd_at", "TEXT")):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    q = """SELECT id,path,name,ext,box,W,H FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if args.min_score is not None:
        q += " AND score >= %f" % args.min_score
    if args.only_new:
        q += " AND processed_at > '%s'" % args.only_new.replace("'", "")
    if not args.redo:
        q += " AND IFNULL(species_bd,'')=''"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if args.limit:
        rows = rows[:args.limit]
    print("待推理 %d 张（模型 %s）" % (len(rows), " + ".join(keys)))
    if not rows or args.dry_run:
        con.close()
        return

    torch.set_num_threads(args.threads)

    # 逐个模型跑，同一张取置信度最高的那个模型的结果
    best = {}   # pid -> (prob, dict)
    for key in keys:
        t0 = time.time()
        M = load_model(key)
        print("模型 %s 就绪 %.1fs（%d 类）" % (key, time.time() - t0, M["n"]))
        mean = np.array(M["mean"], dtype=np.float32).reshape(1, 3, 1, 1)
        std = np.array(M["std"], dtype=np.float32).reshape(1, 3, 1, 1)
        size = M["size"]

        def fetch(r, _size=size):
            try:
                return r["id"], make_frame(r, _size, args.pad, birddb.load_preview), None
            except Exception as e:
                return r["id"], None, "%s: %s" % (type(e).__name__, e)

        done = err = 0
        t1 = time.time()
        with ThreadPoolExecutor(max_workers=4) as ex:
            for i in range(0, len(rows), args.batch):
                chunk = rows[i:i + args.batch]
                out = list(ex.map(fetch, chunk))
                frames, keep = [], []
                for pid, im, e in out:
                    if im is None:
                        err += 1
                        continue
                    frames.append(im)
                    keep.append(pid)
                if frames:
                    x = np.stack(frames).astype(np.float32) / 255.0
                    t = (torch.from_numpy(np.ascontiguousarray(x.transpose(0, 3, 1, 2))) - mean) / std
                    with torch.no_grad():
                        prob = torch.softmax(M["net"](t), 1).cpu().numpy()
                    for pid, pv in zip(keep, prob):
                        idx = np.argsort(-pv)[:args.topk]
                        top = [{"en": M["idx"].get(int(j), "?"),
                                "zh": en2zh.get(M["idx"].get(int(j), "").strip().lower()),
                                "p": round(float(pv[j]), 4)} for j in idx]
                        p0 = float(pv[idx[0]])
                        if pid not in best or p0 > best[pid][0]:
                            best[pid] = (p0, {"top": top, "src": key})
                    done += len(frames)
                if (i // args.batch) % 20 == 0:
                    el = time.time() - t1
                    rate = done / el if el else 0
                    eta = (len(rows) - i - len(chunk)) / rate / 60 if rate else 0
                    print("  [%s] %d/%d  完成 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                          % (key, i + len(chunk), len(rows), done, err, rate, eta), flush=True)
        print("  [%s] 完成 %d，失败 %d，用时 %.1f 分钟" % (key, done, err, (time.time() - t1) / 60))

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    upd = []
    for pid, (p0, d) in best.items():
        t = d["top"][0]
        upd.append((t["en"], t["p"], t.get("zh"), json.dumps(d["top"], ensure_ascii=False),
                    d["src"], now, pid))
    con.executemany("""UPDATE photos SET species_bd=?,species_bd_p=?,species_bd_zh=?,
                       species_bd_top3=?,species_bd_src=?,species_bd_at=? WHERE id=?""", upd)
    con.commit()
    print("\n写回 %d 条（取两模型中置信度更高的）" % len(upd))

    print("\n=== birder 物种分布（前 20）===")
    for r in con.execute("""SELECT species_bd en, species_bd_zh zh, COUNT(*) n
                            FROM photos WHERE IFNULL(species_bd,'')<>''
                            GROUP BY en ORDER BY n DESC LIMIT 20"""):
        print("  %-32s %-10s %4d" % ((r["en"] or "")[:32], (r["zh"] or "-")[:10], r["n"]))

    # 与 AI 裁决的一致性（用中文名比，能对上的才算）
    n_cmp = n_same = 0
    for r in con.execute("""SELECT species_bd_zh zh, species_ai2 ai FROM photos
                            WHERE IFNULL(species_bd_zh,'')<>'' AND IFNULL(species_ai2,'')<>''"""):
        n_cmp += 1
        if r["zh"] == r["ai"]:
            n_same += 1
    if n_cmp:
        print("\n与 AI 裁决可比 %d 张，一致 %d = %.1f%%" % (n_cmp, n_same, 100.0 * n_same / n_cmp))
    con.close()


if __name__ == "__main__":
    main()

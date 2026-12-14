# -*- coding: utf-8 -*-
"""species_373.py —— firefly373（373 类中国鸟 ConvNeXt）全量识别

为什么重写 tool_firefly373.py：
    老脚本有三个限制，导致库里只有 111 张有结果，融合时大部分退化成单模型：
      1. 默认 --score-min 80，只跑高分片（195 张）
      2. 要求 species_final IS NOT NULL，新批次全被跳过
      3. 用 PIL 直接开 CR2（5760×3840 全尺寸解码），单张慢且没批处理
    本脚本改为：birddb.load_preview（读内嵌 JPEG，快 7 倍）+ 批处理 + 全量覆盖。

权重（复用已有，不重新下载）：
    _external/firefly373/model_v1base.pth   （47 MB，BirdNet 结构）
    _external/firefly373/species_list.csv   （373 类中文名）

写库：
    photos.species_alt / species_alt_p / species_alt_src = 'firefly373'
    同时写 tool_measurements（保留完整 top3）
    **绝不覆盖 species_bt / species_ai / species_l14 / species_final / species_ens**

用法：
    python species_373.py                  # 所有在线有鸟片，跳过已有结果
    python species_373.py --redo           # 全部重跑
    python species_373.py --only-new 2026-12-14
    python species_373.py --limit 20       # 测速
"""
import os
import sys
import json
import time
import csv
import sqlite3
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
FD = os.path.join(HERE, "_external", "firefly373")
W = os.path.join(FD, "model_v1base.pth")
CSV = os.path.join(FD, "species_list.csv")
sys.path.insert(0, HERE)
sys.path.insert(0, FD)

IMG = 224
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


def make_frame(row, pad, load_preview):
    """鸟框外扩成正方形，真实背景填满（与 species_bt 一致，实测优于黑边）"""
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
    sub = cv2.resize(sub, (IMG, IMG), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(sub, cv2.COLOR_BGR2RGB)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--only-new", default="", metavar="DATE")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--pad", type=float, default=0.30)
    ap.add_argument("--topk", type=int, default=3)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--batch", type=int, default=24)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import numpy as np
    import torch
    import cv2
    import birddb
    from _BirdNet import BirdNet
    from torchvision import transforms
    from PIL import Image
    globals()["np"] = np
    globals()["cv2"] = cv2

    for p in (W, CSV):
        if not os.path.isfile(p):
            raise SystemExit("缺少文件：%s" % p)
    species = list(csv.DictReader(open(CSV, encoding="utf-8")))
    print("物种表 %d 类" % len(species))

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in (("species_alt", "TEXT"), ("species_alt_p", "REAL"),
                 ("species_alt_src", "TEXT"), ("species_alt_top3", "TEXT")):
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
        q += " AND IFNULL(species_alt,'')=''"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if args.limit:
        rows = rows[:args.limit]
    print("待识别 %d 张（firefly373 / 373 类）" % len(rows))
    if not rows or args.dry_run:
        con.close()
        return

    torch.set_num_threads(args.threads)
    t0 = time.time()
    net = BirdNet(dims=(64, 128, 256, 512), layers=(3, 4, 6, 3))
    net.load_state_dict(torch.load(W, map_location="cpu", weights_only=True))
    net.eval()
    print("模型就绪 %.1fs" % (time.time() - t0))

    mean = torch.tensor(MEAN).view(1, 3, 1, 1)
    std = torch.tensor(STD).view(1, 3, 1, 1)

    def fetch(r):
        try:
            return r["id"], make_frame(r, args.pad, birddb.load_preview), None
        except Exception as e:
            return r["id"], None, "%s: %s" % (type(e).__name__, e)

    done = err = 0
    t1 = time.time()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    cur = con.execute("""INSERT INTO tool_runs(tool,version,started,params,note)
                         VALUES('firefly373','v1base 373类',?,?,?)""",
                      (now, json.dumps({"pad": args.pad}, ensure_ascii=False),
                       "全量鸟体裁切推理，真实背景方形"))
    run_id = cur.lastrowid
    con.commit()

    with ThreadPoolExecutor(max_workers=4) as ex:
        for i in range(0, len(rows), args.batch):
            chunk = rows[i:i + args.batch]
            out = list(ex.map(fetch, chunk))
            frames, keep = [], []
            for pid, im, e in out:
                if im is None:
                    err += 1
                    if err <= 5:
                        print("  ! %s" % e, flush=True)
                    continue
                frames.append(im)
                keep.append(pid)
            if frames:
                x = np.stack(frames).astype(np.float32) / 255.0
                t = (torch.from_numpy(np.ascontiguousarray(x.transpose(0, 3, 1, 2))) - mean) / std
                with torch.no_grad():
                    prob = torch.softmax(net(t), 1).cpu().numpy()
                ups, tms = [], []
                for pid, pv in zip(keep, prob):
                    idx = np.argsort(-pv)[:args.topk]
                    top = [{"zh": species[j]["common_name"],
                            "sci": species[j].get("scientific_name", ""),
                            "p": round(float(pv[j]), 4)} for j in idx]
                    ups.append((top[0]["zh"], top[0]["p"],
                                json.dumps(top, ensure_ascii=False), "firefly373", pid))
                    tms.append((pid, run_id, top[0]["zh"], top[0]["p"],
                                json.dumps(top, ensure_ascii=False), now))
                con.executemany("""UPDATE photos SET species_alt=?,species_alt_p=?,
                                   species_alt_top3=?,species_alt_src=? WHERE id=?""", ups)
                con.executemany("""INSERT OR REPLACE INTO tool_measurements
                    (photo_id,run_id,tool,species,species_p,species_top3,created_at)
                    VALUES(?,?,'firefly373',?,?,?,?)""", tms)
                done += len(ups)
            con.commit()
            if (i // args.batch) % 20 == 0:
                el = time.time() - t1
                rate = done / el if el else 0
                eta = (len(rows) - done - err) / rate / 60 if rate else 0
                print("  %d/%d  完成 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                      % (i + len(chunk), len(rows), done, err, rate, eta), flush=True)

    con.execute("UPDATE tool_runs SET finished=?,n_images=?,n_ok=?,note=? WHERE id=?",
                (time.strftime("%Y-%m-%d %H:%M:%S"), len(rows), done,
                 "firefly373 全量 %d 张，失败 %d" % (done, err), run_id))
    con.commit()
    print("完成：识别 %d，失败 %d，用时 %.1f 分钟" % (done, err, (time.time() - t1) / 60))

    print("\n=== firefly373 物种分布（前 20）===")
    for r in con.execute("""SELECT species_alt sp, COUNT(*) n FROM photos
                            WHERE IFNULL(species_alt,'')<>'' GROUP BY sp ORDER BY n DESC LIMIT 20"""):
        print("  %-16s %4d" % (r["sp"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

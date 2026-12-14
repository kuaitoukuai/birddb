# -*- coding: utf-8 -*-
"""Firefly-ZJ 373 类中国鸟种卷积模型实测：只喂鸟体裁切，结果写入 tool_measurements。
权重：_external/firefly373/model_v1base.pth（Git LFS，47MB）
模型定义：_external/firefly373/model.py（来自 _BirdNet.py）
物种表：_external/firefly373/species_list.csv（373 行，中文名）
"""
import os, sys, json, csv, time, sqlite3, argparse, io
import numpy as np
from PIL import Image

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
sys.path.insert(0, os.path.join(BASE, "_external", "firefly373"))
import birddb
import torch
import torch.nn.functional as F
from torchvision import transforms
from _BirdNet import BirdNet

W = os.path.join(BASE, "_external", "firefly373", "model_v1base.pth")
SPECIES_CSV = os.path.join(BASE, "_external", "firefly373", "species_list.csv")
DB = os.path.join(BASE, "鸟片库.db")


def load_species():
    rows = list(csv.DictReader(open(SPECIES_CSV, encoding="utf-8")))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=60)
    ap.add_argument("--run-id", type=int, default=0)
    ap.add_argument("--min-box", type=int, default=180)
    ap.add_argument("--score-min", type=float, default=80)
    ap.add_argument("--batch", type=int, default=16)
    args = ap.parse_args()

    species = load_species()
    print("物种表 %d 类" % len(species))
    net = BirdNet(dims=(64, 128, 256, 512), layers=(3, 4, 6, 3))
    net.load_state_dict(torch.load(W, map_location="cpu", weights_only=True))
    net.eval()
    torch.set_num_threads(6)
    print("模型加载完成（CPU，%d 线程）" % torch.get_num_threads())

    tf = transforms.Compose([
        transforms.Resize(256), transforms.CenterCrop(224),
        transforms.ToTensor(),
        transforms.Normalize(mean=[0.485, 0.456, 0.406],
                             std=[0.229, 0.224, 0.225])])

    c = birddb.connect(DB)
    if not args.run_id:
        cur = c.execute("""INSERT INTO tool_runs(tool,version,started,params,note)
                           VALUES('firefly373','v1base 373类',datetime('now'),?,?)""",
                        (json.dumps({"min_box": args.min_box, "score_min": args.score_min}, ensure_ascii=False),
                         "鸟体裁切推理，CPU"))
        c.commit()
        run_id = cur.lastrowid
        print("新建 run_id=%d" % run_id)
    else:
        run_id = args.run_id

    rows = list(c.execute("""SELECT id,name,path,box,species_final,score,status,online
                             FROM photos
                             WHERE online=1 AND status='bird' AND score>=?
                               AND box IS NOT NULL AND species_final IS NOT NULL
                             ORDER BY score DESC LIMIT ?""", (args.score_min, args.limit)))
    print("待推理 %d 张" % len(rows))

    now = time.time()
    buf, n = [], 0
    for r in rows:
        try:
            box = json.loads(r["box"])
            x1, y1, x2, y2 = [int(v) for v in box]
            # 框外扩 12%，和精华裁切一致
            dx, dy = int((x2 - x1) * 0.12), int((y2 - y1) * 0.12)
            with Image.open(r["path"]) as im:
                im = im.convert("RGB")
                W0, H0 = im.size
                crop = im.crop((max(0, x1 - dx), max(0, y1 - dy),
                                min(W0, x2 + dx), min(H0, y2 + dy)))
            x = tf(crop).unsqueeze(0)
        except Exception as e:
            continue
        with torch.no_grad():
            out = net(x)
            p = F.softmax(out, dim=1)[0]
        top3 = torch.topk(p, 3)
        top = []
        for pv, pi in zip(top3.values, top3.indices):
            s = species[pi.item()]
            top.append({"sp": s["common_name"], "p": round(pv.item(), 4),
                        "sci": s["scientific_name"]})
        buf.append((r["id"], r["name"], r["species_final"], top, r["path"]))
        n += 1
        if len(buf) >= args.batch:
            _flush(c, run_id, buf)
            buf = []
        if n % 20 == 0:
            print("  %d/%d  %.0fs" % (n, len(rows), time.time() - now), flush=True)
    if buf:
        _flush(c, run_id, buf)

    c.execute("UPDATE tool_runs SET finished=datetime('now'), n_images=?, n_ok=?, note=? WHERE id=?",
              (len(rows), n, "373类鸟体裁切 top3，用时 %.0fs" % (time.time() - now), run_id))
    c.commit()

    # 一致率统计
    st = list(c.execute("""SELECT species, COUNT(*) n FROM tool_measurements
                           WHERE run_id=? GROUP BY species ORDER BY n DESC""", (run_id,)))
    agree = 0
    for x in c.execute("""SELECT m.species, p.species_final FROM tool_measurements m
                          JOIN photos p ON p.id=m.photo_id WHERE m.run_id=?""", (run_id,)):
        if x["species"] == x["species_final"]:
            agree += 1
    print("\n完成 %d 张，用时 %.0fs" % (n, time.time() - now))
    print("与库内物种一致 %d/%d = %.1f%%" % (agree, n, 100.0 * agree / max(1, n)))
    print("\nTop 物种分布:")
    for x in st[:15]:
        print("  %-14s %d" % (x["species"], x["n"]))
    c.close()


def _flush(c, run_id, buf):
    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    for pid, name, old_sp, top, path in buf:
        raw = {"name": name, "old_species": old_sp, "top3": top}
        c.execute("""INSERT OR REPLACE INTO tool_measurements
            (photo_id,run_id,tool,species,species_p,species_top3,raw,created_at)
            VALUES(?,?,'firefly373',?,?,?,?,?)""",
                  (pid, run_id, top[0]["sp"], top[0]["p"],
                   json.dumps(top, ensure_ascii=False),
                   json.dumps(raw, ensure_ascii=False), now))
    c.commit()


if __name__ == "__main__":
    main()

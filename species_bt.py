# -*- coding: utf-8 -*-
"""species_bt.py —— BirdTrace FastViT-MA36（10480 类）物种识别

为什么加这一路：
    现有 CLIP-b32/l14 只有 60 个候选种（华南常见鸟手写清单），池鹭/白头鹎/白鹭
    这类近缘种极易互认。BirdTrace 是 iNaturalist 数据自训的 10480 类模型，
    类别覆盖面大两个数量级，实测在人工核验样本上比 CLIP-b32 高 7 个百分点。

模型来源（不重新下载，直接用 SuperPicky 里已有的权重）：
    _external/SuperPicky-master/models/birdtrace_fastvit_ma36_10k.safetensors
    _external/SuperPicky-master/birdid/data/birdtrace_class_map.json   （10480→10964 映射）
    _external/SuperPicky-master/birdid/data/bird_reference.sqlite      （中文名/学名/保护等级）
    作者 Warden，CC BY-NC 4.0，https://huggingface.co/warden123/BirdTrace-FastViT-MA36-10K

写库：
    photos.species_bt / species_bt_p / species_bt_top3 / species_bt_at
    **绝不覆盖 species_ai / species_l14 / species_alt / species_final**

两个关键提准手段（均在 156 张人工核验样本上实测）：
    1) 地理先验：只在中国鸟种（eBird CN 区 1412 种）里取最大
       全 10480 类 55.8% → 限中国 1412 类 75.6%   ★ 提升 20 个百分点
    2) 裁切外扩 0.40 且用真实背景填满（不黑边）
       pad 0.25→0.4 再 +0.7 个百分点；黑边填充比真实背景差 2.6 个百分点

用法：
    python species_bt.py                     # 所有在线有鸟片，跳过已识别的
    python species_bt.py --redo              # 全部重跑
    python species_bt.py --only-new 2026-12-14   # 只跑新批次（processed_at > 该日）
    python species_bt.py --limit 20          # 测速
    python species_bt.py --pad 0.40          # 裁切外扩比例（默认 0.40，实测最优）
    python species_bt.py --region CN         # 地理先验区域（默认 CN，空串=不做先验）
"""
import os
import sys
import json
import time
import sqlite3
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
SP = os.path.join(HERE, "_external", "SuperPicky-master")
W = os.path.join(SP, "models", "birdtrace_fastvit_ma36_10k.safetensors")
CM = os.path.join(SP, "birdid", "data", "birdtrace_class_map.json")
REF = os.path.join(SP, "birdid", "data", "bird_reference.sqlite")
REG = os.path.join(SP, "birdid", "data", "ebird_regions.db")

IMG_SIZE = 384
NUM_CLASSES = 10964        # 鸟种库类别号上限（BirdCountInfo.model_class_id）
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)

OUT_COL, P_COL, T3_COL, AT_COL = "species_bt", "species_bt_p", "species_bt_top3", "species_bt_at"


def load_ref():
    """model_class_id -> (中文名, 英文名, 学名, 保护等级)"""
    out = {}
    if not os.path.isfile(REF):
        return out
    c = sqlite3.connect(REF)
    c.row_factory = sqlite3.Row
    prot = {}
    try:
        for r in c.execute("SELECT name, level FROM china_protection"):
            prot[r["name"]] = r["level"]
    except sqlite3.Error:
        pass
    for r in c.execute("""SELECT model_class_id, chinese_simplified, english_name,
                                 scientific_name FROM BirdCountInfo"""):
        out[r["model_class_id"]] = (r["chinese_simplified"] or r["english_name"] or "?",
                                    r["english_name"], r["scientific_name"],
                                    prot.get(r["scientific_name"]))
    c.close()
    return out


def load_region_mask(region):
    """区域鸟种掩码；region='' 时全 1（不做地理先验）"""
    import numpy as np
    mask = np.ones(NUM_CLASSES, dtype=np.float32)
    if not region:
        return mask, 0
    if not os.path.isfile(REG):
        print("! 缺少 eBird 区域库，跳过地理先验：%s" % REG)
        return mask, 0
    d = sqlite3.connect(REG)
    ids = [r[0] for r in d.execute(
        "SELECT class_id FROM region_species WHERE region=?", (region,))]
    d.close()
    if not ids:
        print("! 区域 %s 无鸟种清单，跳过地理先验" % region)
        return mask, 0
    mask[:] = 0.0
    for k in ids:
        if 0 <= k < NUM_CLASSES:
            mask[k] = 1.0
    return mask, int(mask.sum())


def load_model():
    import timm
    import torch
    from safetensors.torch import load_file
    from timm.models.fastvit import checkpoint_filter_fn
    from timm.utils.model import reparameterize_model

    for p in (W, CM):
        if not os.path.isfile(p):
            raise SystemExit("缺少模型文件：%s\n请确认 _external/SuperPicky-master 完整" % p)
    cm = json.load(open(CM, encoding="utf-8"))["class_map"]
    state = load_file(W, device="cpu")
    state = {k[len("backbone."):] if k.startswith("backbone.") else k: v for k, v in state.items()}
    model = timm.create_model("fastvit_ma36", pretrained=False, num_classes=len(cm))
    model.load_state_dict(checkpoint_filter_fn(state, model), strict=True)
    model = reparameterize_model(model.eval())
    return model, cm


def make_frame(row, pad, load_preview):
    """鸟框外扩成正方形，用**真实背景**填满（不黑边）。

    实测对比（156 张人工核验样本）：
        黑边填充方形  53.2%
        真实背景方形  55.8%   ← 采用
        原图中心方形  54.5%
    BirdTrace 训练裁法未公开，真实背景填满明显更好。
    """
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
    if w > side:
        X1 = max(0, min(int(cx - side / 2), w - side))
    else:
        X1 = 0
    if h > side:
        Y1 = max(0, min(int(cy - side / 2), h - side))
    else:
        Y1 = 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None
    sub = cv2.resize(sub, (IMG_SIZE, IMG_SIZE), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(sub, cv2.COLOR_BGR2RGB)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true", help="重跑已识别的")
    ap.add_argument("--only-new", default="", metavar="DATE", help="只处理 processed_at > DATE")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--pad", type=float, default=0.40, help="鸟框外扩比例（实测 0.40 最优）")
    ap.add_argument("--region", default="CN", help="地理先验区域代码（CN=中国鸟种，空串=不做先验）")
    ap.add_argument("--topk", type=int, default=3)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--onnx", nargs="?", const="", default=None, metavar="MODEL",
                    help="用 ONNX Runtime 后端推理（可选给 .onnx 路径；默认 "
                         "_external/onnx/birdtrace_fastvit_ma36_10k.onnx）；不给则走原 PyTorch")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import numpy as np
    import torch
    sys.path.insert(0, HERE)
    import birddb

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in ((OUT_COL, "TEXT"), (P_COL, "REAL"), (T3_COL, "TEXT"), (AT_COL, "TEXT")):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    q = """SELECT id,path,name,dir,ext,box,W,H FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if args.min_score is not None:
        q += " AND score >= %f" % args.min_score
    if args.only_new:
        q += " AND processed_at > '%s'" % args.only_new.replace("'", "")
    if not args.redo:
        q += " AND IFNULL(%s,'')=''" % OUT_COL
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if args.limit:
        rows = rows[:args.limit]
    print("待识别 %d 张（模型 BirdTrace FastViT-MA36 / 10480 类）" % len(rows))
    if not rows or args.dry_run:
        con.close()
        return

    ref = load_ref()
    print("鸟种库 %d 类，中文名 %d 条" % (len(ref), sum(1 for v in ref.values() if v[0] != "?")))
    rmask, rn = load_region_mask(args.region)
    if rn:
        print("地理先验 %s：%d 个候选种（实测可提准约 20 个百分点）" % (args.region, rn))
    else:
        print("地理先验：未启用（全 10480 类）")

    torch.set_num_threads(args.threads)
    t0 = time.time()
    use_onnx = args.onnx is not None
    if use_onnx:
        sys.path.insert(0, HERE)
        import onnx_models
        model = onnx_models.BirdTraceOnnx(args.onnx or None, threads=args.threads)
        cm = json.load(open(CM, encoding="utf-8"))["class_map"]
        print("模型就绪 %.1fs（ONNX Runtime: %s, intra_op=%d）"
              % (time.time() - t0, os.path.basename(model.path), args.threads))
    else:
        model, cm = load_model()
        print("模型就绪 %.1fs" % (time.time() - t0))

    mean = torch.tensor(MEAN).view(1, 3, 1, 1)
    std = torch.tensor(STD).view(1, 3, 1, 1)
    cmarr = np.asarray(cm)
    csrc = np.flatnonzero(cmarr >= 0)
    print("类别映射 %d/%d 可用" % (len(csrc), len(cmarr)))

    # RAW+JPG 同名时优先读 JPG（快）
    bystem = {}
    for r in rows:
        bystem.setdefault(os.path.splitext(r["name"])[0], []).append(r)
    jpgmap = {}
    for stem, grp in bystem.items():
        jp = [x for x in grp if x["ext"] in (".jpg", ".jpeg")]
        if jp:
            for x in grp:
                jpgmap[x["id"]] = jp[0]["path"]

    def fetch(r):
        rr = dict(r)
        if r["id"] in jpgmap:
            rr["path"] = jpgmap[r["id"]]
            rr["ext"] = os.path.splitext(rr["path"])[1].lower()
        try:
            return r["id"], make_frame(rr, args.pad, birddb.load_preview), None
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
                    if err <= 5:
                        print("  ! %s" % e, flush=True)
                    continue
                frames.append(im)
                keep.append(pid)
            if frames:
                x = np.stack(frames).astype(np.float32) / 255.0
                t = (torch.from_numpy(np.ascontiguousarray(x.transpose(0, 3, 1, 2))) - mean) / std
                if use_onnx:
                    logits = model.logits(t.numpy())
                else:
                    with torch.no_grad():
                        logits = model(t).float().cpu().numpy()
                upd = []
                now = time.strftime("%Y-%m-%d %H:%M:%S")
                for pid, o in zip(keep, logits):
                    e = np.exp(o - o.max())
                    p = e / e.sum()
                    agg = np.zeros(NUM_CLASSES)
                    np.add.at(agg, cmarr[csrc], p[csrc])
                    agg = agg * rmask
                    s = agg.sum()
                    if s > 0:
                        agg = agg / s
                    idx = np.argsort(-agg)[:args.topk]
                    top = []
                    for j in idx:
                        z = ref.get(int(j))
                        if not z:
                            continue
                        top.append({"zh": z[0], "en": z[1], "sci": z[2],
                                    "prot": z[3], "p": round(float(agg[j]), 4)})
                    if not top:
                        continue
                    upd.append((top[0]["zh"], top[0]["p"],
                                json.dumps(top, ensure_ascii=False), now, pid))
                con.executemany("""UPDATE photos SET %s=?,%s=?,%s=?,%s=? WHERE id=?"""
                                % (OUT_COL, P_COL, T3_COL, AT_COL), upd)
                done += len(upd)
            con.commit()
            if (i // args.batch) % 20 == 0:
                el = time.time() - t1
                rate = done / el if el else 0
                eta = (len(rows) - done - err) / rate / 60 if rate else 0
                print("  %d/%d  完成 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                      % (i + len(chunk), len(rows), done, err, rate, eta), flush=True)

    print("完成：识别 %d，失败 %d，用时 %.1f 分钟" % (done, err, (time.time() - t1) / 60))

    print("\n=== BirdTrace 物种分布（前 20）===")
    for r in con.execute("""SELECT %s sp, COUNT(*) n FROM photos
                            WHERE IFNULL(%s,'')<>'' GROUP BY sp ORDER BY n DESC LIMIT 20"""
                         % (OUT_COL, OUT_COL)):
        print("  %-16s %4d" % (r["sp"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

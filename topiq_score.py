# -*- coding: utf-8 -*-
"""topiq_score.py —— TOPIQ 本地美学/画质评分（v3.4.0）

为什么加这个：
    AI 美学分（ai_aesthetic）是 Agent 看图打的主观分，优点是可解释（带理由），
    缺点是：慢（每批要读图）、主观、不可复现。
    TOPIQ 是 IQA-PyTorch 的客观无参考画质评估模型（IEEE TIP 2024），
    SuperPicky 已经内置了它的独立实现 + 权重（ResNet50 骨干，1-10 分）。

    两者互补：
      · ai_aesthetic  主观、带理由、可解释
      · topiq_score   客观、可复现、可批量、与训练集对齐
    加上原有的 q_head（头部锐度，物理量）和 q_focus（对焦），形成
    「物理锐度 + 客观画质 + 主观美学」三层评价。

    用途：
      · 交叉校验：AI 打分和 TOPIQ 差异大的照片 → 值得复核
      · 客观排序：按 TOPIQ 排序挑片，不受 Agent 主观影响
      · 低分筛选：TOPIQ 低分 + AI 可辨识度差 → 废片候选

模型：
    _external/SuperPicky-master/models/cfanet_iaa_ava_res50_fp16.pth  (140 MB)
    输入 384×384 RGB，输出 1-10 的 MOS（mean opinion score）
    实现：_external/SuperPicky-master/topiq_model.py（CFANet + TOPIQScorer）

用法：
    python topiq_score.py --dry-run 5      # 试跑 5 张
    python topiq_score.py                  # 全量（有鸟照片）
    python topiq_score.py --limit 100
    python topiq_score.py --redo
    python topiq_score.py --report         # 分布 + 与 AI 分的相关性
"""
import os
import sys
import json
import time
import sqlite3
import argparse

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
SP_DIR = os.path.join(HERE, "_external", "SuperPicky-master")
WEIGHT = os.path.join(SP_DIR, "models", "cfanet_iaa_ava_res50_fp16.pth")
IMG_SIZE = 384


def ensure_cols(con):
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in (("topiq", "REAL"), ("topiq_at", "TEXT")):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()


def load_model():
    """加载 TOPIQ 模型（CPU）"""
    import torch
    sys.path.insert(0, SP_DIR)
    os.environ.setdefault("SUPERPICKY_DEVICE", "cpu")
    import topiq_model
    if not os.path.isfile(WEIGHT):
        raise SystemExit("缺少 TOPIQ 权重：%s" % WEIGHT)
    # 借用它的 CFANet 类与权重加载
    model = topiq_model.CFANet()
    dev = torch.device("cpu")
    topiq_model.load_topiq_weights(model, WEIGHT, dev)
    model.to(dev)
    model.eval()
    return model, torch


def _viewer_thumb(row):
    """viewer 的缩略图缓存：直接复用 viewer.thumb_of 的 key 逻辑。"""
    try:
        import viewer
        return viewer.thumb_of(row)
    except Exception:
        return None


def crop_for_topiq(row, pad=0.3):
    """取鸟框附近裁剪图（RGB PIL）

    输入优先级（v3.4.0 优化：尽量不读 Z 盘）：
      1. viewer 的 480px 缩略图缓存（本机磁盘，最快）
      2. ai_common 的 448px 裁剪缓存（_thumbs/ai/）
      3. 回退实时解 RAW
    """
    import cv2
    import numpy as np
    from PIL import Image

    # 1) viewer 缩略图
    try:
        tp = _viewer_thumb(row)
        if tp:
            img = cv2.imdecode(np.fromfile(tp, dtype=np.uint8), cv2.IMREAD_COLOR)
            if img is not None and img.size:
                rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                return Image.fromarray(rgb).resize((IMG_SIZE, IMG_SIZE), Image.LANCZOS), None
    except Exception:
        pass

    # 2) ai_common 缓存（448px 裁剪）
    try:
        import ai_common as AC
        raw, _err = AC.bbox_jpeg_bytes(row, size=448, pad=pad, use_cache=True)
        if raw:
            img = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
                return Image.fromarray(rgb).resize((IMG_SIZE, IMG_SIZE), Image.LANCZOS), None
    except Exception:
        pass

    # 3) 回退：实时解码
    import birddb
    img = birddb.load_preview(row["path"], row["ext"] or "")
    if img is None:
        return None, "load_preview_failed"
    h, w = img.shape[:2]
    try:
        b = json.loads(row["box"])
    except Exception:
        return None, "no_box"
    sx, sy = w / float(row["W"] or w), h / float(row["H"] or h)
    x1, y1, x2, y2 = b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), 64)
    X1 = max(0, min(int(cx - side / 2), w - side)) if w > side else 0
    Y1 = max(0, min(int(cy - side / 2), h - side)) if h > side else 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None, "empty_crop"
    rgb = cv2.cvtColor(sub, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb).resize((IMG_SIZE, IMG_SIZE), Image.LANCZOS), None


def score_one(model, torch, pil):
    import numpy as np
    t = torch.from_numpy(np.asarray(pil).astype(np.float32) / 255.0).permute(2, 0, 1)[None]
    with torch.no_grad():
        mos = model(t, return_mos=True)
    if hasattr(mos, "item"):
        return float(mos.item())
    return float(mos)


def cmd_run(a):
    import torch
    torch.set_num_threads(a.threads)
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    ensure_cols(con)

    q = """SELECT id,name,path,ext,box,W,H,score,ai_aesthetic,mtime FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if not a.redo:
        q += " AND topiq IS NULL"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]

    if a.cached_only:
        # 只处理有本地缓存的（viewer 480px 缩略图 或 ai 448px 裁剪），不碰 Z 盘
        keep = []
        for r in rows:
            if _viewer_thumb(r):
                keep.append(r)
                continue
            try:
                import ai_common as AC
                key = AC._cache_key(r, 448, 0.3)
                import os as _os
                if _os.path.isfile(AC._cache_path(key)):
                    keep.append(r)
            except Exception:
                pass
        print("（cached-only）%d / %d 张有本地缓存" % (len(keep), len(rows)))
        rows = keep

    print("待评分 %d 张（有鸟、有框）" % len(rows))
    if not rows:
        con.close()
        return

    onnx_path = getattr(a, "onnx", None)
    use_onnx = onnx_path is not None
    if use_onnx:
        import onnx_models
        onnx_model = onnx_models.TopiqOnnx(onnx_path or None, threads=a.threads)
        model = None
        print("使用 ONNX Runtime 后端：%s（intra_op=%d）"
              % (os.path.basename(onnx_model.path), a.threads), flush=True)
    else:
        model, torch = load_model()
    t0 = time.time()
    done = fail = 0
    BATCH = 50
    for i in range(0, len(rows), BATCH):
        chunk = rows[i:i + BATCH]
        vals = []
        for r in chunk:
            try:
                pil, err = crop_for_topiq(r)
                if pil is None:
                    fail += 1
                    continue
                if use_onnx:
                    sc = onnx_model.score_pil(pil)
                else:
                    sc = score_one(model, torch, pil)
                vals.append((round(sc, 3), time.strftime("%Y-%m-%d %H:%M:%S"), r["id"]))
                done += 1
                if a.dry_run and done >= a.dry_run:
                    print("  %-14s TOPIQ=%.2f  (AI美学 %s)" % (r["name"], sc, r["ai_aesthetic"]))
            except Exception as e:
                fail += 1
        if a.dry_run:
            break
        con.executemany("UPDATE photos SET topiq=?, topiq_at=? WHERE id=?", vals)
        con.commit()
        if (i // BATCH) % 5 == 0 or i + BATCH >= len(rows):
            el = time.time() - t0
            print("  %d/%d  成功 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                  % (i + len(chunk), len(rows), done, fail, done / max(1, el),
                     (len(rows) - i - len(chunk)) / max(1, done / max(1, el)) / 60), flush=True)
    con.close()
    print("\n完成：成功 %d，失败 %d，用时 %.1f 分钟" % (done, fail, (time.time() - t0) / 60))


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    n = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'").fetchone()[0]
    k = con.execute("SELECT COUNT(*) FROM photos WHERE topiq IS NOT NULL").fetchone()[0]
    print("=== TOPIQ 覆盖 ===")
    print("  %d / %d = %.1f%%" % (k, n, 100.0 * k / n))
    if not k:
        con.close()
        return
    print("\n=== TOPIQ 分布（1-10）===")
    for r in con.execute("""SELECT CAST(topiq*10 AS INT)*1 v, COUNT(*) c
                            FROM photos WHERE topiq IS NOT NULL GROUP BY v ORDER BY v"""):
        print("  %.1f-%.1f  %5d" % (r[0] / 10.0, r[0] / 10.0 + 0.1, r[1]))
    print("\n=== 分位 ===")
    vals = [r[0] for r in con.execute("SELECT topiq FROM photos WHERE topiq IS NOT NULL ORDER BY topiq")]
    if vals:
        for q in (5, 25, 50, 75, 90, 95, 99):
            idx = min(len(vals) - 1, int(len(vals) * q / 100))
            print("  P%-2d  %.2f" % (q, vals[idx]))
        print("  均值 %.2f  最高 %.2f  最低 %.2f" % (sum(vals) / len(vals), vals[-1], vals[0]))

    print("\n=== TOPIQ vs AI 美学分（相关性）===")
    pairs = [(r[0], r[1]) for r in con.execute("""SELECT topiq, ai_aesthetic FROM photos
        WHERE topiq IS NOT NULL AND ai_aesthetic IS NOT NULL""")]
    if len(pairs) > 10:
        import math
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        num = sum((x - mx) * (y - my) for x, y in pairs)
        den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
        r_p = num / den if den else 0
        print("  Pearson r = %.3f  （n=%d）" % (r_p, len(pairs)))
        if r_p < 0.5:
            print("  → 相关性偏低：两者评价的维度不同（AI=主观审美偏好，TOPIQ=客观画质）")
        else:
            print("  → 两者一致性较好，可互为校验")
    con.close()


def main():
    ap = argparse.ArgumentParser(description="TOPIQ 本地美学评分")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--dry-run", type=int, default=0)
    p.add_argument("--threads", type=int, default=6)
    p.add_argument("--onnx", nargs="?", const="", default=None, metavar="MODEL",
                   help="用 ONNX Runtime 后端推理（可选给 .onnx 路径；默认 "
                        "_external/onnx/topiq_cfanet_iaa_ava_res50.onnx）；不给则走原 PyTorch")
    p.add_argument("--cached-only", action="store_true",
                   help="只算有本地缓存的（不读 Z 盘，快）")
    p.set_defaults(func=cmd_run)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

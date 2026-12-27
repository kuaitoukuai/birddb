# -*- coding: utf-8 -*-
"""onnx_benchmark.py —— P1：ONNX Runtime vs PyTorch 精度对拍 + CPU 延迟基准

用法（结果路径可用 --out 指向 ops 报告目录）：
    python onnx_benchmark.py --section all    --out E:\\...\\ops_p1234_1227\\p1_onnx_benchmark.json
    python onnx_benchmark.py --section parity --out ...
    python onnx_benchmark.py --section latency --out ...

--section parity :
    * 在随机抽样的真实鸟片（online=1 & status='bird' & box 非空，seed=20261227）上，
      逐个跑 PT / ORT 并比较：
        YOLO    框/IoU/置信度/选中框一致率（imgsz=1280 主，640 附）
        BirdTrace raw top1/top5 一致率、logits 误差、softmax 后映射+CN 先验的 top1/top5 一致率
        TOPIQ   输出最大/平均误差、Pearson/Spearman 秩相关、round(3) 一致率
      同时记录逐张真实样本的 PT/ORT 调用耗时（线程=6），作为端到端估算素材。
--section latency :
    * 纯模型前向：YOLO 输入尺寸 1280/640 × 线程 1/3/6；BirdTrace/TOPIQ batch 1/4/8 ×
      线程 1/3/6（6 个组合）。PT: torch.set_num_threads(T)；ORT: intra_op=T / inter_op=1。
    * YOLO 另测 stage call（ultralytics predict vs YoloOnnx.detect，含 letterbox/NMS）。
    * 每配置：1 次探针计时 → 自适应 warmup → 多次计时，中位数/均值/p90/min 全记录。

不写任何数据库字段、不修改任何生产数据；只读 DB 与图片/缓存。
"""
import os
import sys
import gc
import json
import time
import random
import sqlite3
import argparse
import platform
import subprocess

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
DB = os.path.join(HERE, "鸟片库.db")
PARITY_SEED = 20261227
PARITY_N = 40
BENCH_THREADS = (1, 3, 6)
BT_BATCHES = {1: [1], 3: [1, 4], 6: [1, 4, 8]}


# --------------------------------------------------------------------------- #
# 小工具
# --------------------------------------------------------------------------- #

def _perf(fn):
    t0 = time.perf_counter()
    out = fn()
    return (time.perf_counter() - t0) * 1000.0, out


def _r(v, d=6):
    try:
        return round(float(v), d)
    except Exception:
        return None


def _stats_ms(vals, digits=3):
    import numpy as np
    a = np.asarray(vals, dtype=float)
    if a.size == 0:
        return {"n": 0}
    return {"n": int(a.size), "median_ms": _r(np.median(a), digits),
            "mean_ms": _r(a.mean(), digits), "min_ms": _r(a.min(), digits),
            "max_ms": _r(a.max(), digits), "p90_ms": _r(np.percentile(a, 90), digits),
            "std_ms": _r(a.std(ddof=0), digits)}


def _stats_num(vals, digits=6):
    import numpy as np
    a = np.asarray(vals, dtype=float)
    if a.size == 0:
        return {"n": 0}
    return {"n": int(a.size), "min": _r(a.min(), digits), "max": _r(a.max(), digits),
            "mean": _r(a.mean(), digits), "median": _r(np.median(a), digits),
            "p95": _r(np.percentile(a, 95), digits)}


def reading_db():
    from pathlib import Path
    # as_uri() percent-encodes '#'/'%'/'空格' 等；直接拼 "file:" + 路径会让 # 被当成 fragment。
    uri = Path(DB).resolve().as_uri() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    return con


def environment():
    import torch
    import onnxruntime as ort
    import numpy as np
    import onnx
    import cv2
    import timm
    import ultralytics
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu": platform.processor(),
        "cpu_count": os.cpu_count(),
        "packages": {
            "torch": torch.__version__, "onnxruntime": ort.__version__,
            "onnx": onnx.__version__, "onnxscript": getattr(__import__("onnxscript"), "__version__", None),
            "ultralytics": ultralytics.__version__, "timm": timm.__version__,
            "opencv": cv2.__version__, "numpy": np.__version__,
        },
        "onnxruntime_providers": ort.get_available_providers(),
        "torch_default_num_threads": torch.get_num_threads(),
    }


def git_info():
    out = {}
    try:
        out["head"] = subprocess.run(["git", "rev-parse", "HEAD"], cwd=HERE, capture_output=True, text=True).stdout.strip()
        out["describe"] = subprocess.run(["git", "describe", "--tags", "--always"], cwd=HERE,
                                         capture_output=True, text=True).stdout.strip()
        st = subprocess.run(["git", "status", "--short"], cwd=HERE, capture_output=True, text=True).stdout
        out["status_short"] = [l for l in st.splitlines() if l.strip()]
    except Exception as e:  # pragma: no cover
        out["error"] = str(e)
    return out


def artifact_info():
    import onnx_models
    out = {}
    for name in ("yolo11n_1280.onnx", "yolo11n_640.onnx",
                 "birdtrace_fastvit_ma36_10k.onnx", "topiq_cfanet_iaa_ava_res50.onnx"):
        p = os.path.join(onnx_models.ONNX_DIR, name)
        if os.path.isfile(p):
            try:
                d = onnx_models.describe(p)
                meta = p[:-5] + ".export.json"
                if os.path.isfile(meta):
                    m = json.load(open(meta, encoding="utf-8"))
                    d["export_method"] = m.get("method")
                    d["export_attempts"] = [{"method": a.get("method"), "ok": a.get("ok")}
                                            for a in m.get("attempts", [])]
                out[name] = d
            except Exception as e:
                out[name] = {"error": "%s: %s" % (type(e).__name__, e)}
        else:
            out[name] = {"missing": True}
    return out


# --------------------------------------------------------------------------- #
# 框匹配
# --------------------------------------------------------------------------- #

def _iou(a, b):
    x1 = max(a[0], b[0]); y1 = max(a[1], b[1])
    x2 = min(a[2], b[2]); y2 = min(a[3], b[3])
    iw = max(0.0, x2 - x1); ih = max(0.0, y2 - y1)
    inter = iw * ih
    ua = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1]) + \
        max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) - inter
    return inter / ua if ua > 0 else 0.0


def _match(pt, on, thr=0.5):
    pairs = []
    for i, p in enumerate(pt):
        for j, q in enumerate(on):
            v = _iou(p["box"], q["box"])
            if v >= thr:
                pairs.append((v, i, j))
    pairs.sort(key=lambda t: (-t[0], t[1], t[2]))
    ui, uj, out = set(), set(), []
    for v, i, j in pairs:
        if i in ui or j in uj:
            continue
        ui.add(i); uj.add(j); out.append((v, i, j))
    return out


def _pt_yolo(yolo, img, imgsz, conf=0.30):
    """ultralytics PyTorch predict（保持默认 rect=True），只留 bird 类。"""
    res = yolo.predict(img, imgsz=imgsz, conf=conf, verbose=False, device="cpu")[0]
    out = []
    if res.boxes is not None and len(res.boxes):
        for b in res.boxes:
            cls = int(b.cls[0])
            nm = str(res.names.get(cls, cls)).lower()
            if "bird" in nm:
                out.append({"conf": float(b.conf[0]),
                            "box": [float(v) for v in b.xyxy[0].tolist()]})
    return out


def _new_yolo_acc():
    return {"n_images": 0, "pt_boxes": 0, "onnx_boxes": 0,
            "matched_0.5": 0, "pt_only": 0, "onnx_only": 0,
            "matched_0.95": 0, "iou_ge_0.99": 0,
            "iou": [], "box_max": [], "box_mean": [], "conf_abs": [],
            "n_images_same_count": 0, "n_images_same_best_status": 0,
            "both_have_best": 0, "best_iou": [], "best_box_max": [], "best_conf_abs": [],
            "best_box_equal_0.01px": 0, "n_bird_agree": 0}


def _yolo_acc_add(acc, pt, on, img_shape, plausible):
    h, w = img_shape[:2]
    acc["n_images"] += 1
    acc["pt_boxes"] += len(pt); acc["onnx_boxes"] += len(on)
    acc["n_images_same_count"] += int(len(pt) == len(on))
    m = _match(pt, on, 0.5)
    acc["matched_0.5"] += len(m); acc["pt_only"] += len(pt) - len(m)
    acc["onnx_only"] += len(on) - len(m)
    acc["matched_0.95"] += len(_match(pt, on, 0.95))
    for v, i, j in m:
        acc["iou"].append(v); acc["iou_ge_0.99"] += int(v >= 0.99)
        pm, qm = pt[i], on[j]
        acc["box_max"].append(max(abs(a - b) for a, b in zip(pm["box"], qm["box"])))
        acc["box_mean"].append(sum(abs(a - b) for a, b in zip(pm["box"], qm["box"])) / 4.0)
        acc["conf_abs"].append(abs(pm["conf"] - qm["conf"]))
    pgood = [b for b in pt if plausible(b["box"], w, h)]
    ogood = [b for b in on if plausible(b["box"], w, h)]
    acc["n_bird_agree"] += int(len(pgood) == len(ogood))
    acc["n_images_same_best_status"] += int(bool(pgood) == bool(ogood))
    if pgood and ogood:
        pb = max(pgood, key=lambda b: b["conf"]); ob = max(ogood, key=lambda b: b["conf"])
        acc["both_have_best"] += 1
        v = _iou(pb["box"], ob["box"])
        acc["best_iou"].append(v)
        acc["best_box_max"].append(max(abs(a - b) for a, b in zip(pb["box"], ob["box"])))
        acc["best_conf_abs"].append(abs(pb["conf"] - ob["conf"]))
        acc["best_box_equal_0.01px"] += int(v >= 0.999999 or
                                           max(abs(a - b) for a, b in zip(pb["box"], ob["box"])) <= 0.01)


def _yolo_acc_final(acc):
    import numpy as np
    out = {k: acc[k] for k in ("n_images", "pt_boxes", "onnx_boxes", "matched_0.5",
                               "pt_only", "onnx_only", "matched_0.95", "iou_ge_0.99",
                               "n_images_same_count", "n_images_same_best_status",
                               "both_have_best", "n_bird_agree", "best_box_equal_0.01px")}
    out["iou"] = _stats_num(acc["iou"], 6)
    out["matched_box_max_abs_err_px"] = _stats_num(acc["box_max"], 4)
    out["matched_box_mean_abs_err_px"] = _stats_num(acc["box_mean"], 4)
    out["matched_conf_abs_err"] = _stats_num(acc["conf_abs"], 8)
    out["best_box_iou"] = _stats_num(acc["best_iou"], 6)
    out["best_box_max_abs_err_px"] = _stats_num(acc["best_box_max"], 4)
    out["best_conf_abs_err"] = _stats_num(acc["best_conf_abs"], 8)
    n = max(1, acc["n_images"])
    out["rates"] = {
        "status_agreement": _r(acc["n_images_same_best_status"] / n, 4),
        "same_box_count": _r(acc["n_images_same_count"] / n, 4),
        "same_n_bird": _r(acc["n_bird_agree"] / n, 4),
        "mean_detection_recall_at_iou0.5": _r(acc["matched_0.5"] / max(1, acc["pt_boxes"]), 6),
        "mean_detection_precision_at_iou0.5": _r(acc["matched_0.5"] / max(1, acc["onnx_boxes"]), 6),
    }
    return out


# --------------------------------------------------------------------------- #
# BirdTrace / TOPIQ 数值对拍
# --------------------------------------------------------------------------- #

def _softmax_np(x):
    import numpy as np
    x = np.asarray(x, dtype=np.float32)
    m = x.max(axis=1, keepdims=True)
    e = np.exp(x - m)
    return e / e.sum(axis=1, keepdims=True)


def _bt_topk_stats(pt, on, k=5):
    import numpy as np
    pt = np.asarray(pt); on = np.asarray(on)
    n = pt.shape[0]
    diff = np.abs(pt - on)
    top1 = pt.argmax(1) == on.argmax(1)
    pt_idx = np.argsort(-pt, axis=1)[:, :k]
    on_idx = np.argsort(-on, axis=1)[:, :k]
    set_eq, ord_eq, overlap = [], [], []
    for i in range(n):
        a, b = set(pt_idx[i].tolist()), set(on_idx[i].tolist())
        set_eq.append(a == b)
        ord_eq.append(bool(np.array_equal(pt_idx[i], on_idx[i])))
        overlap.append(len(a & b) / float(k))
    p_pt = _softmax_np(pt); p_on = _softmax_np(on)
    top1p_diff = [abs(float(p_pt[i, pt_idx[i, 0]]) - float(p_on[i, on_idx[i, 0]])) for i in range(n)]
    cosine = (np.sum(pt * on, axis=1) /
              np.maximum(np.linalg.norm(pt, axis=1) * np.linalg.norm(on, axis=1), 1e-30))
    return {
        "n": int(n),
        "logit_max_abs_err": _r(diff.max(), 6),
        "logit_mean_abs_err": _r(diff.mean(), 8),
        "logit_p99_abs_err": _r(np.percentile(diff, 99), 6),
        "logit_rel_max_abs_err": _r((diff / np.maximum(np.abs(pt), 1e-6)).max(), 6),
        "cosine_min": _r(cosine.min(), 8),
        "cosine_mean": _r(cosine.mean(), 8),
        "top1_agree": int(top1.sum()), "top1_agree_rate": _r(top1.mean(), 4),
        "top5_set_agree": int(sum(set_eq)), "top5_set_agree_rate": _r(sum(set_eq) / n, 4),
        "top5_order_agree": int(sum(ord_eq)), "top5_order_agree_rate": _r(sum(ord_eq) / n, 4),
        "top5_overlap_mean": _r(sum(overlap) / n, 4),
        "top1_prob_abs_diff": _stats_num(top1p_diff, 8),
    }


def _bt_aggregate_topk(logits, cmarr, csrc, rmask, n_classes, k=5):
    """复刻 species_bt 的 softmax → 10480→10964 映射聚合 → 地理先验 → topk。"""
    import numpy as np
    p = _softmax_np(logits)
    n = p.shape[0]
    out = np.zeros((n, k), dtype=np.int64)
    for i in range(n):
        agg = np.zeros(n_classes, dtype=np.float64)
        np.add.at(agg, cmarr[csrc], p[i][csrc])
        agg = agg * rmask
        s = agg.sum()
        if s > 0:
            agg = agg / s
        out[i] = np.argsort(-agg)[:k]
    return out


def _corr(a, b):
    import numpy as np
    a = np.asarray(a, float); b = np.asarray(b, float)
    if a.size < 2 or a.std() == 0 or b.std() == 0:
        return None
    return float(np.corrcoef(a, b)[0, 1])


def _rankdata(a):
    import numpy as np
    a = np.asarray(a, float)
    order = np.argsort(a, kind="mergesort")
    ranks = np.empty(a.size, float)
    sa = a[order]
    i = 0
    while i < a.size:
        j = i
        while j + 1 < a.size and sa[j + 1] == sa[i]:
            j += 1
        ranks[order[i:j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return ranks


# --------------------------------------------------------------------------- #
# Parity 采集
# --------------------------------------------------------------------------- #

def collect_parity(n=PARITY_N, seed=PARITY_SEED, threads=6, keep_preview=False):
    import numpy as np
    import torch
    import birddb
    import species_bt
    import topiq_score
    import onnx_models
    from ultralytics import YOLO

    torch.set_num_threads(threads)
    con = reading_db()
    ids = [int(r[0]) for r in con.execute(
        "SELECT id FROM photos WHERE online=1 AND status='bird' AND box IS NOT NULL ORDER BY id")]
    rng = random.Random(seed)
    rng.shuffle(ids)

    def getrow(pid):
        return dict(con.execute(
            "SELECT id,path,name,ext,box,W,H,mtime FROM photos WHERE id=?", (pid,)).fetchone())

    print("[parity] 加载 PT 模型（YOLO / BirdTrace / TOPIQ）...", flush=True)
    t_load = time.time()
    y1280 = YOLO(birddb.MODEL)
    y640 = YOLO(birddb.MODEL)
    bt_model, cm = species_bt.load_model(); bt_model.eval()
    tq_model, _ = topiq_score.load_model(); tq_model.eval()
    print("[parity] 加载 ORT 会话...", flush=True)
    o_y1280 = onnx_models.YoloOnnx(onnx_models.YOLO_ONNX_1280, threads=threads)
    o_y640 = onnx_models.YoloOnnx(onnx_models.YOLO_ONNX_640, threads=threads)
    o_bt = onnx_models.BirdTraceOnnx(threads=threads)
    o_tq = onnx_models.TopiqOnnx(threads=threads)
    print("[parity] 模型加载 %.1fs" % (time.time() - t_load), flush=True)

    mean = torch.tensor(species_bt.MEAN).view(1, 3, 1, 1)
    std = torch.tensor(species_bt.STD).view(1, 3, 1, 1)
    cmarr = np.asarray(cm)
    csrc = np.flatnonzero(cmarr >= 0)
    rmask, rn = species_bt.load_region_mask("CN")
    print("[parity] class_map 可用 %d / %d，CN 区域候选 %d" % (len(csrc), len(cmarr), rn), flush=True)

    # ---- warmup（不进计时）----
    zimg = np.zeros((384, 384, 3), np.uint8)
    for y, o, sz in ((y1280, o_y1280, 1280), (y640, o_y640, 640)):
        y.predict(zimg, imgsz=sz, conf=0.30, verbose=False, device="cpu")
        o.detect(zimg, imgsz=sz, conf=0.30)
    z1 = torch.rand(1, 3, 384, 384)
    with torch.no_grad():
        bt_model(z1); tq_model(z1, return_mos=True)
    o_bt.logits(z1.numpy()); o_tq.score_nchw(z1.numpy())
    print("[parity] warmup done", flush=True)

    accs = {"yolo_1280": _new_yolo_acc(), "yolo_640": _new_yolo_acc()}
    frames_u8 = []
    tq_pil_u8 = []
    bt_pt_single, bt_on_single = [], []
    tq_pt, tq_on = [], []
    sample_ids, sample_names = [], []
    tm = {k: [] for k in ("load_preview_ms", "make_frame_ms", "topiq_crop_ms",
                          "yolo1280_pt_ms", "yolo1280_onnx_ms",
                          "yolo640_pt_ms", "yolo640_onnx_ms",
                          "bt_pt_single_ms", "bt_onnx_single_ms",
                          "topiq_pt_ms", "topiq_onnx_ms")}
    tries = 0
    for pid in ids:
        if len(sample_ids) >= n:
            break
        tries += 1
        r = getrow(pid)
        dt, img = _perf(lambda r=r: birddb.load_preview(r["path"], r["ext"]))
        if img is None or not getattr(img, "size", 0):
            continue
        # frame for BirdTrace（复用刚解码的 img，不再读盘；make_frame 接受 load_preview 回调）
        df, frame = _perf(lambda r=r, img=img: species_bt.make_frame(
            r, 0.40, lambda _p, _e, _img=img: _img))
        if frame is None:
            continue
        dc, (pil, _err) = _perf(lambda r=r: topiq_score.crop_for_topiq(r))
        if pil is None:
            continue

        # ---- YOLO 1280 (计时用) + 640（不进入端到端计时）----
        tp, pt1280 = _perf(lambda img=img: _pt_yolo(y1280, img, 1280, 0.30))
        to, on1280 = _perf(lambda img=img: o_y1280.detect(img, imgsz=1280, conf=0.30))
        tp640_ms, pt640 = _perf(lambda img=img: _pt_yolo(y640, img, 640, 0.30))
        to640_ms, on640 = _perf(lambda img=img: o_y640.detect(img, imgsz=640, conf=0.30))
        _yolo_acc_add(accs["yolo_1280"], pt1280, on1280, img.shape, birddb.plausible)
        _yolo_acc_add(accs["yolo_640"], pt640, on640, img.shape, birddb.plausible)

        # ---- BirdTrace 单张 ----
        arr = np.asarray(frame)
        x = arr.astype(np.float32) / 255.0
        t1 = (torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1)))[None] - mean) / std
        tbp, lpt = _perf(lambda t1=t1: bt_model(t1))
        tbo, lon = _perf(lambda t1=t1: o_bt.logits(t1.numpy()))
        lpt = lpt.detach().float().cpu().numpy()
        lon = np.asarray(lon, dtype=np.float32)
        bt_pt_single.append(lpt[0]); bt_on_single.append(lon[0])

        # ---- TOPIQ 单张 ----
        ttp, spt = _perf(lambda pil=pil: topiq_score.score_one(tq_model, torch, pil))
        tto, son = _perf(lambda pil=pil: o_tq.score_pil(pil))
        tq_pt.append(float(spt)); tq_on.append(float(son))

        frames_u8.append(arr); tq_pil_u8.append(np.asarray(pil))
        sample_ids.append(pid); sample_names.append(r["name"])
        for k, v in (("load_preview_ms", dt), ("make_frame_ms", df), ("topiq_crop_ms", dc),
                     ("yolo1280_pt_ms", tp), ("yolo1280_onnx_ms", to),
                     ("yolo640_pt_ms", tp640_ms), ("yolo640_onnx_ms", to640_ms),
                     ("bt_pt_single_ms", tbp), ("bt_onnx_single_ms", tbo),
                     ("topiq_pt_ms", ttp), ("topiq_onnx_ms", tto)):
            tm[k].append(v)
        print("[parity] %2d/%d id=%d %s  yolo(pt/onnx)=%.0f/%.0fms  bt=%.0f/%.0fms  topiq=%.0f/%.0fms"
              % (len(sample_ids), n, pid, r["name"], tp, to, tbp, tbo, ttp, tto), flush=True)

    if len(sample_ids) < n:
        print("[parity] 只收集到 %d/%d 张有效样本" % (len(sample_ids), n), flush=True)
    print("[parity] 采样尝试 %d 张，有效 %d 张" % (tries, len(sample_ids)), flush=True)

    out = {"sample_ids": sample_ids, "sample_names": sample_names, "n": len(sample_ids),
           "selection": {"seed": seed, "order": "photos.id 经 Random(seed).shuffle",
                         "filter": "online=1 AND status='bird' AND box IS NOT NULL；"
                                   "load_preview/make_frame/crop_for_topiq 任一失败则跳过",
                         "attempts": tries},
           "yolo": {}, "birdtrace": {}, "topiq": {}}
    for key, acc in accs.items():
        out["yolo"][key.replace("yolo_", "")] = _yolo_acc_final(acc)
        print("[parity] %s: images=%d pt_boxes=%d onnx_boxes=%d matched@0.5=%d only(pt/onnx)=%d/%d"
              % (key, acc["n_images"], acc["pt_boxes"], acc["onnx_boxes"], acc["matched_0.5"],
                 acc["pt_only"], acc["onnx_only"]), flush=True)

    # ---- BirdTrace 汇总（单张） ----
    if sample_ids:
        pt_single = np.stack(bt_pt_single); on_single = np.stack(bt_on_single)
        out["birdtrace"]["single"] = _bt_topk_stats(pt_single, on_single)
        mapped_pt = _bt_aggregate_topk(pt_single, cmarr, csrc, rmask, species_bt.NUM_CLASSES)
        mapped_on = _bt_aggregate_topk(on_single, cmarr, csrc, rmask, species_bt.NUM_CLASSES)
        n = len(sample_ids)
        set_eq = sum(set(a.tolist()) == set(b.tolist()) for a, b in zip(mapped_pt, mapped_on))
        ord_eq = sum(np.array_equal(a, b) for a, b in zip(mapped_pt, mapped_on))
        out["birdtrace"]["mapped_cn_topk"] = {
            "region": "CN", "region_species": int(rn),
            "top1_agree": int(np.sum(mapped_pt[:, 0] == mapped_on[:, 0])),
            "top1_agree_rate": _r(np.mean(mapped_pt[:, 0] == mapped_on[:, 0]), 4),
            "top5_set_agree": int(set_eq), "top5_set_agree_rate": _r(set_eq / n, 4),
            "top5_order_agree": int(ord_eq), "top5_order_agree_rate": _r(ord_eq / n, 4),
            "pt_top1_ids": [int(v) for v in mapped_pt[:, 0]],
            "onnx_top1_ids": [int(v) for v in mapped_on[:, 0]],
        }

        # ---- BirdTrace 批（batch=16，真实帧） ----
        B = 16
        pt_batch_logits = []; on_batch_logits = []
        all_x = np.stack(frames_u8).astype(np.float32) / 255.0
        t_all = (torch.from_numpy(np.ascontiguousarray(all_x.transpose(0, 3, 1, 2))) - mean) / std
        for i in range(0, len(sample_ids), B):
            tc = t_all[i:i + B]
            with torch.no_grad():
                pt_batch_logits.append(bt_model(tc).float().numpy())
            on_batch_logits.append(o_bt.logits(tc.numpy()))
        pt_batch = np.concatenate(pt_batch_logits, 0); on_batch = np.concatenate(on_batch_logits, 0)
        out["birdtrace"]["batch"] = {"batch_size": B,
                                     **_bt_topk_stats(pt_batch, on_batch)}
        # 批量计时（真实帧，线程 threads）：每次 16 张；warmup 1 + 计时 3
        b_times = {}
        if len(sample_ids) >= B:
            tc = t_all[:B].contiguous(); tn = tc.numpy()
            with torch.no_grad():
                bt_model(tc); o_bt.logits(tn)
            pts, ons = [], []
            for _ in range(3):
                pts.append(_perf(lambda: bt_model(tc))[0])
                ons.append(_perf(lambda: o_bt.logits(tn))[0])
            b_times = {"batch_size": B, "warmup_rounds": 2, "timed_rounds": 3,
                       "pt_median_batch_ms": _r(np.median(pts), 3),
                       "onnx_median_batch_ms": _r(np.median(ons), 3),
                       "pt_per_image_ms": _r(np.median(pts) / B, 3),
                       "onnx_per_image_ms": _r(np.median(ons) / B, 3),
                       "pt_samples_ms": [_r(v, 3) for v in pts],
                       "onnx_samples_ms": [_r(v, 3) for v in ons]}
            out["birdtrace"]["e2e_batch16"] = b_times

        # ---- TOPIQ 批（batch=8） ----
        Bt = 8
        x_tq = np.stack(tq_pil_u8).astype(np.float32) / 255.0
        x_tq = np.ascontiguousarray(x_tq.transpose(0, 3, 1, 2))
        tq_parts_pt, tq_parts_on = [], []
        for i in range(0, len(sample_ids), Bt):
            xc = x_tq[i:i + Bt]
            with torch.no_grad():
                tq_parts_pt.append(tq_model(torch.from_numpy(xc), return_mos=True).float().numpy().reshape(-1))
            tq_parts_on.append(o_tq.score_nchw(xc))
        p_all = np.concatenate(tq_parts_pt); o_all = np.concatenate(tq_parts_on)
        out["topiq"]["batch"] = {"batch_size": Bt, "n": len(sample_ids),
                                 "max_abs_err": _r(np.abs(p_all - o_all).max(), 8),
                                 "mean_abs_err": _r(np.abs(p_all - o_all).mean(), 8),
                                 "top1_same_image": bool(p_all.argmax() == o_all.argmax())}
        out["topiq"]["single"] = _topiq_stats(tq_pt, tq_on)

    # ---- e2e timing from real samples (threads) ----
    e2e = {"threads": threads, "n": len(sample_ids)}
    e2e["timing_ms"] = {k: _stats_ms(v) for k, v in tm.items()}
    if sample_ids:
        med = {k: float(np.median(v)) for k, v in tm.items() if v}
        est = {}
        if "yolo1280_pt_ms" in med and "yolo1280_onnx_ms" in med:
            est["yolo_stage_pt_ms"] = _r(med["yolo1280_pt_ms"], 3)
            est["yolo_stage_onnx_ms"] = _r(med["yolo1280_onnx_ms"], 3)
            est["yolo_stage_saving_ms"] = _r(med["yolo1280_pt_ms"] - med["yolo1280_onnx_ms"], 3)
        if "topiq_pt_ms" in med and "topiq_onnx_ms" in med:
            est["topiq_crop_ms"] = _r(med.get("topiq_crop_ms", 0), 3)
            est["topiq_stage_pt_ms"] = _r(med.get("topiq_crop_ms", 0) + med["topiq_pt_ms"], 3)
            est["topiq_stage_onnx_ms"] = _r(med.get("topiq_crop_ms", 0) + med["topiq_onnx_ms"], 3)
            est["topiq_stage_saving_ms"] = _r(med["topiq_pt_ms"] - med["topiq_onnx_ms"], 3)
        if sample_ids and out["birdtrace"].get("e2e_batch16"):
            bb = out["birdtrace"]["e2e_batch16"]
            est["birdtrace_batch16_pt_per_image_ms"] = bb["pt_per_image_ms"]
            est["birdtrace_batch16_onnx_per_image_ms"] = bb["onnx_per_image_ms"]
            est["birdtrace_per_image_saving_ms"] = _r(bb["pt_per_image_ms"] - bb["onnx_per_image_ms"], 3)
        if all(k in est for k in ("yolo_stage_saving_ms", "topiq_stage_saving_ms",
                                  "birdtrace_per_image_saving_ms")):
            pt_total = est["yolo_stage_pt_ms"] + est["topiq_stage_pt_ms"] + \
                est["birdtrace_batch16_pt_per_image_ms"]
            on_total = est["yolo_stage_onnx_ms"] + est["topiq_stage_onnx_ms"] + \
                est["birdtrace_batch16_onnx_per_image_ms"]
            est["combined_model_stage_pt_ms"] = _r(pt_total, 3)
            est["combined_model_stage_onnx_ms"] = _r(on_total, 3)
            est["combined_model_stage_saving_ms"] = _r(pt_total - on_total, 3)
            est["combined_model_stage_speedup"] = _r(pt_total / on_total, 3) if on_total else None
            est["assumptions"] = ("每张照片：YOLO 一次(preview 已解码，2560? 以 5760x3840 真实 3:2 预览/rect 模式为准) "
                                 "+ TOPIQ 一次(crop 已缓存、crop 耗时两边相同故仅计一次) + BirdTrace 按 batch16 每张均摊；"
                                 "不含图像解码/质量指标/数据库写入/模型加载；不含多进程并行的影响")
        e2e["estimate"] = est
    return out, e2e, (y1280 if keep_preview else None)


def _topiq_stats(tq_pt, tq_on):
    import numpy as np
    p = np.asarray(tq_pt, float); o = np.asarray(tq_on, float)
    if p.size == 0:
        return {"n": 0}
    d = np.abs(p - o)
    rp = np.round(p, 3); ro = np.round(o, 3)
    return {"n": int(p.size),
            "max_abs_err": _r(d.max(), 8), "mean_abs_err": _r(d.mean(), 8),
            "median_abs_err": _r(np.median(d), 8), "p95_abs_err": _r(np.percentile(d, 95), 8),
            "pearson": _r(_corr(p, o), 6),
            "spearman": _r(_corr(_rankdata(p), _rankdata(o)), 6),
            "round3_equal": int(np.sum(rp == ro)),
            "round3_equal_rate": _r(np.mean(rp == ro), 4),
            "max_abs_err_after_round3": _r(np.abs(rp - ro).max(), 8),
            "pt_min": _r(p.min(), 4), "pt_max": _r(p.max(), 4),
            "onnx_min": _r(o.min(), 4), "onnx_max": _r(o.max(), 4),
            "pt_mean": _r(p.mean(), 4), "onnx_mean": _r(o.mean(), 4),
            "scores_pt": [_r(v, 6) for v in p.tolist()],
            "scores_onnx": [_r(v, 6) for v in o.tolist()]}


# --------------------------------------------------------------------------- #
# 延迟基准
# --------------------------------------------------------------------------- #

def _bench(fn):
    """1 次探针计时 → 自适应 warmup（不含探针）→ N 次计时；返回统计。"""
    import numpy as np
    pm, _ = _perf(fn)
    if pm > 600:
        warmup, reps = 1, 5
    elif pm > 250:
        warmup, reps = 2, 7
    else:
        warmup, reps = 3, 9
    for _ in range(warmup):
        fn()
    ts = []
    for _ in range(reps):
        t, _ = _perf(fn)
        ts.append(t)
    return {"warmup_rounds": warmup + 1, "timed_rounds": reps,
            "probe_ms": _r(pm, 3), "samples_ms": [_r(v, 3) for v in ts],
            "median_ms": _r(np.median(ts), 3), "mean_ms": _r(np.mean(ts), 3),
            "min_ms": _r(np.min(ts), 3), "p90_ms": _r(np.percentile(ts, 90), 3),
            "max_ms": _r(np.max(ts), 3), "std_ms": _r(np.std(ts), 3)}


def collect_e2e(n=16, seed=PARITY_SEED, threads=6):
    """专门的干净端到端计时 pass（与精度对拍分开，线程=threads，机器空闲时跑）。

    每张真实样品记录：load_preview / make_frame / crop_for_topiq / YOLO1280 stage(PT,ORT) /
    BirdTrace 单张 / TOPIQ 单张；结束后用 batch=16 真实帧测 BirdTrace 批量（warmup 1 + 3 次）。
    不计算任何 accuracy 指标，避免干扰 thoughput；返回结构与 latency.end_to_end 相同。
    """
    import numpy as np
    import torch
    import birddb
    import species_bt
    import topiq_score
    import onnx_models
    from ultralytics import YOLO
    torch.set_num_threads(threads)
    con = reading_db()
    ids = [int(r[0]) for r in con.execute(
        "SELECT id FROM photos WHERE online=1 AND status='bird' AND box IS NOT NULL ORDER BY id")]
    rng = random.Random(seed); rng.shuffle(ids)

    def getrow(pid):
        return dict(con.execute("SELECT id,path,name,ext,box,W,H,mtime FROM photos WHERE id=?",
                                (pid,)).fetchone())

    print("[e2e] load models ...", flush=True)
    y_pt = YOLO(birddb.MODEL)
    bt_model, _cm = species_bt.load_model(); bt_model.eval()
    tq_model, _ = topiq_score.load_model(); tq_model.eval()
    oy = onnx_models.YoloOnnx(threads=threads)
    ob = onnx_models.BirdTraceOnnx(threads=threads)
    ot = onnx_models.TopiqOnnx(threads=threads)
    mean = torch.tensor(species_bt.MEAN).view(1, 3, 1, 1)
    std = torch.tensor(species_bt.STD).view(1, 3, 1, 1)

    # warmups（不进计时）：YOLO predictor 初始化 + 各模型各跑一次
    zimg = np.zeros((384, 384, 3), np.uint8)
    y_pt.predict(zimg, imgsz=1280, conf=0.30, verbose=False, device="cpu")
    oy.detect(zimg, imgsz=1280, conf=0.30)
    z1 = torch.rand(1, 3, 384, 384)
    with torch.no_grad():
        bt_model(z1); tq_model(z1, return_mos=True)
    ob.logits(z1.numpy()); ot.score_nchw(z1.numpy())
    print("[e2e] warmup done", flush=True)

    tm = {k: [] for k in ("load_preview_ms", "make_frame_ms", "topiq_crop_ms",
                          "yolo1280_pt_ms", "yolo1280_onnx_ms",
                          "bt_pt_single_ms", "bt_onnx_single_ms",
                          "topiq_pt_ms", "topiq_onnx_ms")}
    frames, used = [], []
    for pid in ids:
        if len(used) >= n:
            break
        r = getrow(pid)
        dl, img = _perf(lambda r=r: birddb.load_preview(r["path"], r["ext"]))
        if img is None or not getattr(img, "size", 0):
            continue
        df, frame = _perf(lambda r=r, img=img: species_bt.make_frame(
            r, 0.40, lambda _p, _e, _i=img: _i))
        if frame is None:
            continue
        dc, (pil, _err) = _perf(lambda r=r: topiq_score.crop_for_topiq(r))
        if pil is None:
            continue
        tpy, _ = _perf(lambda img=img: _pt_yolo(y_pt, img, 1280, 0.30))
        toy, _ = _perf(lambda img=img: oy.detect(img, imgsz=1280, conf=0.30))
        arr = np.asarray(frame)
        xx = arr.astype(np.float32) / 255.0
        t1 = (torch.from_numpy(np.ascontiguousarray(xx.transpose(2, 0, 1)))[None] - mean) / std
        tbp, _ = _perf(lambda t1=t1: bt_model(t1))
        tbo, _ = _perf(lambda t1=t1: ob.logits(t1.numpy()))
        ttp, _ = _perf(lambda pil=pil: topiq_score.score_one(tq_model, torch, pil))
        tto, _ = _perf(lambda pil=pil: ot.score_pil(pil))
        for k, v in (("load_preview_ms", dl), ("make_frame_ms", df), ("topiq_crop_ms", dc),
                     ("yolo1280_pt_ms", tpy), ("yolo1280_onnx_ms", toy),
                     ("bt_pt_single_ms", tbp), ("bt_onnx_single_ms", tbo),
                     ("topiq_pt_ms", ttp), ("topiq_onnx_ms", tto)):
            tm[k].append(v)
        frames.append(arr); used.append(pid)
        print("[e2e] %2d/%d id=%d yolo=%.0f/%.0f bt=%.0f/%.0f tq=%.0f/%.0f ms"
              % (len(used), n, pid, tpy, toy, tbp, tbo, ttp, tto), flush=True)

    out = {"threads": threads, "n": len(used), "sample_ids": used,
           "note": "dedicated clean e2e pass (no accuracy interleaved); PT predictor warmed; "
                   "times are single-call perf_counter on real photos; threads=6",
           "timing_ms": {k: _stats_ms(v) for k, v in tm.items() if v}}
    med = {k: float(np.median(v)) for k, v in tm.items() if v}

    Bn = 16
    b16 = None
    if len(frames) >= Bn:
        x = np.stack(frames[:Bn]).astype(np.float32) / 255.0
        tc = (torch.from_numpy(np.ascontiguousarray(x.transpose(0, 3, 1, 2))) - mean) / std
        tn = tc.numpy()
        with torch.no_grad():
            bt_model(tc)
        ob.logits(tn)
        pts, ots = [], []
        for _ in range(3):
            pts.append(_perf(lambda: bt_model(tc))[0])
            ots.append(_perf(lambda: ob.logits(tn))[0])
        b16 = {"batch_size": Bn, "warmup_rounds": 2, "timed_rounds": 3,
               "pt_median_batch_ms": _r(np.median(pts), 3),
               "onnx_median_batch_ms": _r(np.median(ots), 3),
               "pt_per_image_ms": _r(np.median(pts) / Bn, 3),
               "onnx_per_image_ms": _r(np.median(ots) / Bn, 3),
               "pt_samples_ms": [_r(v, 3) for v in pts],
               "onnx_samples_ms": [_r(v, 3) for v in ots]}
        out["birdtrace_batch16"] = b16

    est = {}
    if "yolo1280_pt_ms" in med and "yolo1280_onnx_ms" in med:
        est["yolo_stage_pt_ms"] = _r(med["yolo1280_pt_ms"], 3)
        est["yolo_stage_onnx_ms"] = _r(med["yolo1280_onnx_ms"], 3)
        est["yolo_stage_saving_ms"] = _r(med["yolo1280_pt_ms"] - med["yolo1280_onnx_ms"], 3)
    if "topiq_pt_ms" in med and "topiq_onnx_ms" in med:
        est["topiq_crop_ms"] = _r(med.get("topiq_crop_ms", 0), 3)
        est["topiq_stage_pt_ms"] = _r(med.get("topiq_crop_ms", 0) + med["topiq_pt_ms"], 3)
        est["topiq_stage_onnx_ms"] = _r(med.get("topiq_crop_ms", 0) + med["topiq_onnx_ms"], 3)
        est["topiq_stage_saving_ms"] = _r(med["topiq_pt_ms"] - med["topiq_onnx_ms"], 3)
    if b16:
        est["birdtrace_batch16_pt_per_image_ms"] = b16["pt_per_image_ms"]
        est["birdtrace_batch16_onnx_per_image_ms"] = b16["onnx_per_image_ms"]
        est["birdtrace_per_image_saving_ms"] = _r(b16["pt_per_image_ms"] - b16["onnx_per_image_ms"], 3)
    if all(k in est for k in ("yolo_stage_saving_ms", "topiq_stage_saving_ms",
                              "birdtrace_per_image_saving_ms")):
        pt_total = est["yolo_stage_pt_ms"] + est["topiq_stage_pt_ms"] + est["birdtrace_batch16_pt_per_image_ms"]
        on_total = est["yolo_stage_onnx_ms"] + est["topiq_stage_onnx_ms"] + est["birdtrace_batch16_onnx_per_image_ms"]
        est["combined_model_stage_pt_ms"] = _r(pt_total, 3)
        est["combined_model_stage_onnx_ms"] = _r(on_total, 3)
        est["combined_model_stage_saving_ms"] = _r(pt_total - on_total, 3)
        est["combined_model_stage_speedup"] = _r(pt_total / on_total, 3) if on_total else None
        est["assumptions"] = ("每张照片：YOLO 1280(rect, 预览已解码，stage=preproc+infer+NMS) + TOPIQ(crop 已缓存，"
                             "耗时两边相同只计一次) + BirdTrace 按 batch16 每张均摊；不含图像解码/质量指标/DB 写入/"
                             "模型加载；单进程线程=6；不含多进程并行影响")
    out["estimate"] = est
    out["prep_medians_ms"] = {k: _r(med.get(k), 3) for k in
                              ("load_preview_ms", "make_frame_ms", "topiq_crop_ms")}
    return out


def run_latency(threads_list=BENCH_THREADS, quick=False):
    import numpy as np
    import torch
    import birddb
    import species_bt
    import topiq_score
    import onnx_models
    from ultralytics import YOLO

    if quick:
        # --quick：只跑 6 线程、YOLO 只跑 1280、BT/TOPIQ 只跑 batch=1（仍是同一套计时规则）。
        threads_list = (6,)

    print("[latency] 选取一张真实预览图做 YOLO 基准...", flush=True)
    con = reading_db()
    ids = [int(r[0]) for r in con.execute(
        "SELECT id FROM photos WHERE online=1 AND status='bird' AND box IS NOT NULL ORDER BY id")]
    rng = random.Random(PARITY_SEED); rng.shuffle(ids)
    for pid in ids:
        row = dict(con.execute("SELECT id,path,ext FROM photos WHERE id=?", (pid,)).fetchone())
        img = birddb.load_preview(row["path"], row["ext"])
        if img is not None and getattr(img, "size", 0):
            break
    print("[latency] 预览图 %s shape=%s (id=%d)" % (row["path"][-40:], img.shape, pid), flush=True)
    con.close()

    out = {"protocol": {
        "description": "同机 CPU，PT 与 ORT 使用同一份输入张量；线程数由 torch.set_num_threads / "
                       "ORT intra_op_num_threads 显式设置；inter_op=1, ExecutionMode=ORT_SEQUENTIAL, "
                       "GraphOptimizationLevel=ORT_ENABLE_ALL, CPUExecutionProvider",
        "timer": "time.perf_counter",
        "warmup_rule": "先跑 1 次计时代探针；探针>600ms→再 warmup 1 次 / 计时 5 次；"
                       ">250ms→warmup 2 / 计时 7 次；否则 warmup 3 / 计时 9 次。"
                       "warmup_rounds 含探针。",
        "order": "逐配置顺序执行（先 PT 后 ORT，同类中先 forward 后 stage），机器空闲，"
                 "不并行其它重任务；每配置重新设置线程",
        "yolo_input": "真实 RAW 预览（birddb.load_preview，%dx%d 宽x高），rect=True 自动 letterbox "
                      "（imgsz=1280→输入 %dx%d，imgsz=640→%dx%d）" % (
                          img.shape[1], img.shape[0],
                          onnx_models.letterbox(img, (1280, 1280), auto=True)[0].shape[0],
                          1280, onnx_models.letterbox(img, (640, 640), auto=True)[0].shape[0], 640),
        "yolo_forward": "PT: yolo.predictor.model(blob) —— ultralytics AutoBackend，已 fuse + channels_last，"
                        "与 predict 内部同一模型；ORT: session.run(blob)；不含预处理/后处理。"
                        "注意不能直接测 yolo.model：它是另一份未 fuse/未 channels_last 的 torch 副本，实测慢 ~1.7x",
        "yolo_stage": "PT: yolo.predict(img, imgsz, conf=0.30, device='cpu')（ultralytics 的 "
                      "letterbox+推理+NMS+scale）；ORT: YoloOnnx.detect(img, imgsz, conf=0.30)"
                      "（同样语义，自实现 preprocess + NMS）",
        "yolo_warmup": "bench 前先对两张真实预览各调用一次 predict(1280/640)，让 AutoBackend 完成 "
                       "fuse/channels_last 初始化后再测 forward，避免第一轮 PT forward 偏慢的假象",
        "birdtrace_topiq": "batch 1/4/8 × threads 1/3/6 的 6 个组合；随机张量 (fixed seed) "
                           "float32；BT 输入已归一化 (B,3,384,384)，TOPIQ 输入 (B,3,384,384) [0,1]；"
                           "只计模型 forward（PT torch.no_grad / ORT session.run），不含 numpy 转换与预处理；"
                           "同一 batch 的输入跨线程复用（同一份张量）",
        "quick": bool(quick),
    }, "yolo": {"imgsz": {}, "threads": list(threads_list)},
       "birdtrace": {"threads": list(threads_list), "batches_by_threads": {str(k): v for k, v in BT_BATCHES.items()},
                     "input": [None, 3, 384, 384], "configs": []},
       "topiq": {"threads": list(threads_list), "batches_by_threads": {str(k): v for k, v in BT_BATCHES.items()},
                 "input": [None, 3, 384, 384], "configs": []}}

    y_pt = YOLO(birddb.MODEL)
    # 先初始化 predictor：ultralytics 的 AutoBackend 会加载一份 fuse+channels_last 的 torch 模型
    # （yolo.predictor.model 与 yolo.model 不是同一对象）；不预热就测 yolo.model 会偏慢 ~1.7x。
    y_pt.predict(img, imgsz=1280, conf=0.30, verbose=False, device="cpu")
    y_pt.predict(img, imgsz=640, conf=0.30, verbose=False, device="cpu")
    print("[latency] 加载 BirdTrace / TOPIQ PT 模型...", flush=True)
    bt_model, _ = species_bt.load_model(); bt_model.eval()
    tq_model, _ = topiq_score.load_model(); tq_model.eval()

    # ---- YOLO ----
    for T in threads_list:
        torch.set_num_threads(T)
        print("[latency] YOLO threads=%d" % T, flush=True)
        oy = onnx_models.YoloOnnx(threads=T)
        for imgsz in ((1280,) if quick else (1280, 640)):
            boxed, _r0, _p0 = onnx_models.letterbox(img, (imgsz, imgsz), auto=True, stride=32)
            blob = np.ascontiguousarray(boxed[:, :, ::-1].transpose(2, 0, 1)[None]).astype(np.float32) / 255.0
            bt_t = torch.from_numpy(blob)

            def pt_fwd(bt_t=bt_t):
                # 用 predictor 的 AutoBackend（fused + channels_last，与 predict 同一份模型）；
                # y_pt.model 是另一份未转换的 torch 副本，会慢 ~1.7x（实测见 P1 报告）
                with torch.inference_mode():
                    return y_pt.predictor.model(bt_t)

            def pt_stage(img=img, imgsz=imgsz):
                return y_pt.predict(img, imgsz=imgsz, conf=0.30, verbose=False, device="cpu")

            def ort_fwd(oy=oy, blob=blob):
                return oy.session.run([oy.output_name], {oy.input_name: blob})[0]

            def ort_stage(oy=oy, img=img, imgsz=imgsz):
                return oy.detect(img, imgsz=imgsz, conf=0.30)

            shape = [1, 3, int(blob.shape[2]), int(blob.shape[3])]
            re = _bench(pt_fwd); ro = _bench(ort_fwd)
            se = _bench(pt_stage); so = _bench(ort_stage)
            out["yolo"]["imgsz"][str(imgsz)] = out["yolo"]["imgsz"].get(str(imgsz), {})
            out["yolo"]["imgsz"][str(imgsz)]["input_shape_rect"] = shape
            out["yolo"]["imgsz"][str(imgsz)]["threads_%d" % T] = {
                "threads": T, "input_shape": shape,
                "forward": {"pt": re, "onnx": ro,
                            "speedup_pt_over_onnx": _r(re["median_ms"] / ro["median_ms"], 3) if ro["median_ms"] else None},
                "stage": {"pt": se, "onnx": so,
                          "speedup_pt_over_onnx": _r(se["median_ms"] / so["median_ms"], 3) if so["median_ms"] else None},
            }
            print("  imgsz=%d T=%d shape=%s fwd PT/ORT=%.1f/%.1fms  stage=%.1f/%.1fms"
                  % (imgsz, T, shape, re["median_ms"], ro["median_ms"], se["median_ms"], so["median_ms"]),
                  flush=True)
        del oy
        gc.collect()

    # ---- BirdTrace / TOPIQ ----
    # 同一 batch 的输入在 T 循环外生成并复用（旧实现每个线程档重新抽随机数，
    # 线程对比其实跑的是不同张量）；--quick 只跑 batch=1。
    def _batches(T):
        bs = list(BT_BATCHES.get(T, [1]))
        return bs[:1] if quick else bs

    torch.manual_seed(1234)
    _all_bs = sorted({B for T in threads_list for B in _batches(T)})
    bt_inputs = {B: torch.randn(B, 3, 384, 384) for B in _all_bs}
    tq_inputs = {B: torch.rand(B, 3, 384, 384) for B in _all_bs}
    for T in threads_list:
        torch.set_num_threads(T)
        print("[latency] BirdTrace threads=%d" % T, flush=True)
        ob = onnx_models.BirdTraceOnnx(threads=T)
        for B in _batches(T):
            x = bt_inputs[B]
            xn = x.contiguous().numpy()

            def bt_pt(x=x):
                with torch.no_grad():
                    return bt_model(x)

            def bt_ort(ob=ob, xn=xn):
                return ob.session.run([ob.output_name], {ob.input_name: xn})[0]

            a = _bench(bt_pt); b = _bench(bt_ort)
            cfg = {"threads": T, "batch": B, "input_shape": [B, 3, 384, 384],
                   "pt": a, "onnx": b,
                   "pt_per_item_ms": _r(a["median_ms"] / B, 3),
                   "onnx_per_item_ms": _r(b["median_ms"] / B, 3),
                   "speedup_pt_over_onnx": _r(a["median_ms"] / b["median_ms"], 3) if b["median_ms"] else None}
            out["birdtrace"]["configs"].append(cfg)
            print("  B=%d fwd PT/ORT=%.1f/%.1fms  per-item=%.1f/%.1fms"
                  % (B, a["median_ms"], b["median_ms"], cfg["pt_per_item_ms"], cfg["onnx_per_item_ms"]),
                  flush=True)
        del ob; gc.collect()

        print("[latency] TOPIQ threads=%d" % T, flush=True)
        ot = onnx_models.TopiqOnnx(threads=T)
        for B in _batches(T):
            # TOPIQ 输入是 [0,1]，与 topiq_score.score_one 一致
            x = tq_inputs[B]
            xn = x.contiguous().numpy()

            def tq_pt(x=x):
                with torch.no_grad():
                    return tq_model(x, return_mos=True)

            def tq_ort(ot=ot, xn=xn):
                return ot.session.run([ot.output_name], {ot.input_name: xn})[0]

            a = _bench(tq_pt); b = _bench(tq_ort)
            cfg = {"threads": T, "batch": B, "input_shape": [B, 3, 384, 384],
                   "pt": a, "onnx": b,
                   "pt_per_item_ms": _r(a["median_ms"] / B, 3),
                   "onnx_per_item_ms": _r(b["median_ms"] / B, 3),
                   "speedup_pt_over_onnx": _r(a["median_ms"] / b["median_ms"], 3) if b["median_ms"] else None}
            out["topiq"]["configs"].append(cfg)
            print("  B=%d fwd PT/ORT=%.1f/%.1fms  per-item=%.1f/%.1fms"
                  % (B, a["median_ms"], b["median_ms"], cfg["pt_per_item_ms"], cfg["onnx_per_item_ms"]),
                  flush=True)
        del ot; gc.collect()

    torch.set_num_threads(6)
    return out


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main():
    ap = argparse.ArgumentParser(description="P1 ONNX parity + latency benchmark")
    ap.add_argument("--section", default="all", choices=["all", "parity", "latency", "e2e"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--n", type=int, default=PARITY_N)
    ap.add_argument("--seed", type=int, default=PARITY_SEED)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--quick", action="store_true",
                    help="latency 快跑：只跑 threads=6、YOLO 1280、BT/TOPIQ batch=1")
    a = ap.parse_args()

    data = {}
    if os.path.isfile(a.out):
        try:
            data = json.load(open(a.out, encoding="utf-8"))
        except Exception:
            data = {}
    data.setdefault("meta", {})
    data["meta"].update({
        "task": "P1 ONNX Runtime acceleration for YOLO11n / BirdTrace / TOPIQ",
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "project_root": HERE, "db": DB,
        "environment": environment(), "git": git_info(),
    })
    data["artifacts"] = artifact_info()
    data.setdefault("parity", None)
    data.setdefault("latency", None)
    data.setdefault("openvino", None)

    rc = 0
    try:
        if a.section in ("all", "parity"):
            print("[main] ===== parity section =====", flush=True)
            p, e2e, _ = collect_parity(n=a.n, seed=a.seed, threads=a.threads)
            # 精度段的交替计时只作参考，另存到 parity.e2e_inline；不能覆盖 --section e2e
            # 产出的专用干净结果（旧实现每次补跑 parity 都会悄悄把它替换掉）。
            if isinstance(p, dict):
                p["e2e_inline"] = e2e
            data["parity"] = p
            if not isinstance(data.get("latency"), dict):
                data["latency"] = {}
            if data["latency"].get("end_to_end") is None:
                data["latency"]["end_to_end"] = e2e
            _save(a.out, data)
            print("[main] parity saved -> %s" % a.out, flush=True)
            del p, e2e
            gc.collect()
        if a.section in ("all", "latency"):
            print("[main] ===== latency section =====", flush=True)
            lat = run_latency(quick=a.quick)
            old_lat = data.get("latency") if isinstance(data.get("latency"), dict) else {}
            old_e2e = old_lat.get("end_to_end")
            if old_e2e is not None:
                lat["end_to_end"] = old_e2e
            data["latency"] = lat
            _save(a.out, data)
            print("[main] latency saved -> %s" % a.out, flush=True)
        if a.section == "e2e":
            print("[main] ===== dedicated e2e timing pass =====", flush=True)
            if not isinstance(data.get("latency"), dict):
                data["latency"] = {}
            data["latency"]["end_to_end"] = collect_e2e(n=min(16, a.n), seed=a.seed, threads=a.threads)
            _save(a.out, data)
            print("[main] e2e saved -> %s" % a.out, flush=True)
    except Exception:
        import traceback
        traceback.print_exc()
        _save(a.out, data)
        rc = 1
    print("[main] done rc=%d -> %s" % (rc, a.out), flush=True)
    if rc:
        sys.exit(rc)


def _save(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    main()

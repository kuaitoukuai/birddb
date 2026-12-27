# -*- coding: utf-8 -*-
"""openvino_benchmark.py —— P1 可选实验：OpenVINO 2026.5.1 CPU 上的 IR 导出/精度/延迟

OpenVINO 是 ONNX Runtime 之外的可选第三后端（本任务只要求"若做了也报告"）。
本脚本不接入生产 CLI，只做：
  1) 把 _external/onnx/*.onnx 用 openvino.Core().read_model() 读入并 save_model 成 IR
     （_external/onnx/openvino/<name>.xml + .bin，fp32，无量化）；
  2) 在同一批 40 张真实鸟片 / 同一批预处理输入上，对拍 OV CPU 与 PyTorch（以及 ORT）；
  3) CPU 延迟：线程 1/3/6；YOLO imgsz 1280/640；BirdTrace/TOPIQ batch 1/4/8 的 6 个组合。

用法：
    python openvino_benchmark.py --out <ops>/p1_onnx_benchmark.json [--section all|parity|latency]
"""
import os
import sys
import gc
import json
import time
import random
import argparse
import sqlite3

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IR_DIR = os.path.join(HERE, "_external", "onnx", "openvino")
ART = {
    "yolo11n_1280": os.path.join(HERE, "_external", "onnx", "yolo11n_1280.onnx"),
    "birdtrace": os.path.join(HERE, "_external", "onnx", "birdtrace_fastvit_ma36_10k.onnx"),
    "topiq": os.path.join(HERE, "_external", "onnx", "topiq_cfanet_iaa_ava_res50.onnx"),
}
IR_XML = {k: os.path.join(IR_DIR, k + ".xml") for k in ART}
OV_COMPILE_CFG = {"PERFORMANCE_HINT": "LATENCY", "PERFORMANCE_HINT_NUM_REQUESTS": "1"}


def _ov():
    import openvino as ov
    return ov


def _ir_source_sig(onnx):
    """IR 缓存签名：源 ONNX 的 mtime/size（重新导出/换权重后必须失效）。"""
    st = os.stat(onnx)
    return {"source": os.path.basename(onnx), "mtime_ns": int(st.st_mtime_ns),
            "size": int(st.st_size)}


def _ir_cache_valid(onnx, xml):
    """xml/.bin 与 <xml>.src.json 都在，且 sidecar 的 mtime/size 与当前 ONNX 一致。"""
    binp = xml[:-4] + ".bin"
    sidecar = xml + ".src.json"
    if not (os.path.isfile(xml) and os.path.isfile(binp) and os.path.isfile(sidecar)):
        return False
    try:
        with open(sidecar, "r", encoding="utf-8") as f:
            old = json.load(f)
        sig = _ir_source_sig(onnx)
    except (OSError, ValueError):
        return False
    return old.get("mtime_ns") == sig["mtime_ns"] and old.get("size") == sig["size"]


def build_ir(force=False):
    """读取 ONNX 并写 IR（fp32）。返回元数据。

    缓存以 <xml>.src.json 记录源 ONNX 的 mtime/size；ONNX 重新导出后自动重建 IR
    （旧版只看 .xml/.bin 是否存在，会静默用旧模型跑 parity/latency）。
    """
    ov = _ov()
    core = ov.Core()
    os.makedirs(IR_DIR, exist_ok=True)
    meta = {}
    for key, onnx in ART.items():
        xml = IR_XML[key]
        sig = _ir_source_sig(onnx)
        if not force and _ir_cache_valid(onnx, xml):
            meta[key] = {"xml": xml, "cached": True, "source": sig}
        else:
            t0 = time.time()
            model = core.read_model(onnx)
            ov.save_model(model, xml, compress_to_fp16=False)
            sidecar = xml + ".src.json"
            with open(sidecar + ".tmp", "w", encoding="utf-8") as f:
                json.dump(sig, f)
            os.replace(sidecar + ".tmp", sidecar)
            meta[key] = {"xml": xml, "cached": False,
                         "seconds": round(time.time() - t0, 2),
                         "inputs": [[i.get_any_name(), [str(d) for d in i.get_partial_shape()]]
                                    for i in model.inputs],
                         "outputs": [[o.get_any_name(), [str(d) for d in o.get_partial_shape()]]
                                     for o in model.outputs],
                         "source": sig}
        meta[key]["xml_bytes"] = os.path.getsize(xml)
        b = xml[:-4] + ".bin"
        meta[key]["bin_bytes"] = os.path.getsize(b) if os.path.isfile(b) else 0
    return meta


def compile_cpu(core, xml, threads):
    return core.compile_model(xml, "CPU", dict(OV_COMPILE_CFG,
                                               INFERENCE_NUM_THREADS=int(threads)))


def ov_run(compiled, x):
    """compiled({input_name: x}) → numpy 输出（第一个 output port）。"""
    return compiled({compiled.inputs[0].get_any_name(): x})[compiled.outputs[0]]


def ov_device_info():
    ov = _ov()
    core = ov.Core()
    info = {"version": ov.__version__, "available_devices": list(core.available_devices),
            "device_used": "CPU", "compile_config": dict(OV_COMPILE_CFG)}
    try:
        info["cpu_device_name"] = core.get_property("CPU", "FULL_DEVICE_NAME")
    except Exception:
        pass
    return info


def collect_ov_parity(n=40, seed=20261227, threads=6):
    import numpy as np
    import torch
    import birddb
    import species_bt
    import topiq_score
    import onnx_models
    import onnx_benchmark as B
    from ultralytics import YOLO

    ov = _ov()
    core = ov.Core()
    torch.set_num_threads(threads)
    con = B.reading_db()
    ids = [int(r[0]) for r in con.execute(
        "SELECT id FROM photos WHERE online=1 AND status='bird' AND box IS NOT NULL ORDER BY id")]
    rng = random.Random(seed); rng.shuffle(ids)

    def getrow(pid):
        return dict(con.execute("SELECT id,path,name,ext,box,W,H,mtime FROM photos WHERE id=?",
                                (pid,)).fetchone())

    print("[ov parity] loading PT + OV ...", flush=True)
    y1280 = YOLO(birddb.MODEL); y640 = YOLO(birddb.MODEL)
    bt_model, cm = species_bt.load_model(); bt_model.eval()
    tq_model, _ = topiq_score.load_model(); tq_model.eval()
    y_comp = compile_cpu(core, IR_XML["yolo11n_1280"], threads)
    bt_comp = compile_cpu(core, IR_XML["birdtrace"], threads)
    tq_comp = compile_cpu(core, IR_XML["topiq"], threads)
    mean = torch.tensor(species_bt.MEAN).view(1, 3, 1, 1)
    std = torch.tensor(species_bt.STD).view(1, 3, 1, 1)
    cmarr = np.asarray(cm); csrc = np.flatnonzero(cmarr >= 0)
    rmask, rn = species_bt.load_region_mask("CN")

    zimg = np.zeros((384, 384, 3), np.uint8)
    for y, sz in ((y1280, 1280), (y640, 640)):
        y.predict(zimg, imgsz=sz, conf=0.30, verbose=False, device="cpu")
        for _sz in (sz,):
            blob, _lb = onnx_models.preprocess_yolo(zimg, _sz, rect=True)
            ov_run(y_comp, blob)
    z1 = torch.rand(1, 3, 384, 384)
    with torch.no_grad():
        bt_model(z1); tq_model(z1, return_mos=True)
    ov_run(bt_comp, z1.numpy()); ov_run(tq_comp, z1.numpy())
    print("[ov parity] warmup done", flush=True)

    accs = {"yolo_1280": B._new_yolo_acc(), "yolo_640": B._new_yolo_acc()}
    frames_u8, tq_pil_u8 = [], []
    bt_pt_single, bt_ov_single = [], []
    tq_pt, tq_ov = [], []
    sample_ids = []
    tm = {k: [] for k in ("load_preview_ms", "make_frame_ms", "topiq_crop_ms",
                          "yolo1280_pt_ms", "yolo1280_ov_ms",
                          "bt_pt_single_ms", "bt_ov_single_ms",
                          "topiq_pt_ms", "topiq_ov_ms")}
    for pid in ids:
        if len(sample_ids) >= n:
            break
        r = getrow(pid)
        dl, img = B._perf(lambda r=r: birddb.load_preview(r["path"], r["ext"]))
        if img is None or not getattr(img, "size", 0):
            continue
        df, frame = B._perf(lambda r=r, img=img: species_bt.make_frame(
            r, 0.40, lambda _p, _e, _i=img: _i))
        if frame is None:
            continue
        dc, (pil, _e) = B._perf(lambda r=r: topiq_score.crop_for_topiq(r))
        if pil is None:
            continue

        tp, pt1280 = B._perf(lambda img=img: B._pt_yolo(y1280, img, 1280, 0.30))

        def ov_yolo(img_, imgsz_):
            blob_, lb_ = onnx_models.preprocess_yolo(img_, imgsz_, rect=True)
            raw_ = ov_run(y_comp, blob_)
            return onnx_models.decode_yolo_output(raw_, lb_, img_.shape[:2], conf=0.30)

        to, ov1280 = B._perf(lambda img=img: ov_yolo(img, 1280))
        _, pt640 = B._perf(lambda img=img: B._pt_yolo(y640, img, 640, 0.30))
        _, ov640 = B._perf(lambda img=img: ov_yolo(img, 640))
        B._yolo_acc_add(accs["yolo_1280"], pt1280, ov1280, img.shape, birddb.plausible)
        B._yolo_acc_add(accs["yolo_640"], pt640, ov640, img.shape, birddb.plausible)

        arr = np.asarray(frame)
        x = arr.astype(np.float32) / 255.0
        t1 = (torch.from_numpy(np.ascontiguousarray(x.transpose(2, 0, 1)))[None] - mean) / std
        tbp, lpt = B._perf(lambda t1=t1: bt_model(t1))
        tbo, lov = B._perf(lambda t1=t1: ov_run(bt_comp, t1.numpy()))
        lpt = lpt.detach().float().cpu().numpy()[0]
        lov = np.asarray(lov, dtype=np.float32)[0]
        bt_pt_single.append(lpt); bt_ov_single.append(lov)

        ttp, spt = B._perf(lambda pil=pil: topiq_score.score_one(tq_model, torch, pil))

        def ov_topiq(pil_):
            a = np.asarray(pil_).astype(np.float32) / 255.0
            return float(np.asarray(ov_run(
                tq_comp, np.ascontiguousarray(a.transpose(2, 0, 1)[None]))).reshape(-1)[0])

        tto, sov = B._perf(lambda pil=pil: ov_topiq(pil))
        tq_pt.append(float(spt)); tq_ov.append(float(sov))
        frames_u8.append(arr); tq_pil_u8.append(np.asarray(pil)); sample_ids.append(pid)
        for k, v in (("load_preview_ms", dl), ("make_frame_ms", df), ("topiq_crop_ms", dc),
                     ("yolo1280_pt_ms", tp), ("yolo1280_ov_ms", to),
                     ("bt_pt_single_ms", tbp), ("bt_ov_single_ms", tbo),
                     ("topiq_pt_ms", ttp), ("topiq_ov_ms", tto)):
            tm[k].append(v)
        print("[ov parity] %2d/%d id=%d yolo(PT/OV)=%.0f/%.0fms bt=%.0f/%.0fms tq=%.0f/%.0fms"
              % (len(sample_ids), n, pid, tp, to, tbp, tbo, ttp, tto), flush=True)

    out = {"n": len(sample_ids), "sample_ids": sample_ids,
           "selection": "与 onnx_benchmark parity 相同：seed=%d 的 Random.shuffle + 同样的过滤条件" % seed,
           "yolo": {}, "birdtrace": {}, "topiq": {}}
    for key, acc in accs.items():
        out["yolo"][key.replace("yolo_", "")] = B._yolo_acc_final(acc)
        print("[ov parity] %s images=%d matched@0.5=%d pt_only=%d ov_only=%d"
              % (key, acc["n_images"], acc["matched_0.5"], acc["pt_only"], acc["onnx_only"]), flush=True)
    if sample_ids:
        p_s = np.stack(bt_pt_single); o_s = np.stack(bt_ov_single)
        out["birdtrace"]["single"] = B._bt_topk_stats(p_s, o_s)
        mp_pt = B._bt_aggregate_topk(p_s, cmarr, csrc, rmask, species_bt.NUM_CLASSES)
        mp_ov = B._bt_aggregate_topk(o_s, cmarr, csrc, rmask, species_bt.NUM_CLASSES)
        n0 = len(sample_ids)
        out["birdtrace"]["mapped_cn_topk"] = {
            "region": "CN", "region_species": int(rn),
            "top1_agree": int(np.sum(mp_pt[:, 0] == mp_ov[:, 0])),
            "top1_agree_rate": B._r(np.mean(mp_pt[:, 0] == mp_ov[:, 0]), 4),
            "top5_set_agree": int(sum(set(a.tolist()) == set(b.tolist()) for a, b in zip(mp_pt, mp_ov))),
            "top5_order_agree": int(sum(np.array_equal(a, b) for a, b in zip(mp_pt, mp_ov))),
        }
        # batch=16
        Bt = 16
        all_x = np.stack(frames_u8).astype(np.float32) / 255.0
        t_all = (torch.from_numpy(np.ascontiguousarray(all_x.transpose(0, 3, 1, 2))) - mean) / std
        ptb, ovb = [], []
        for i in range(0, n0, Bt):
            tc = t_all[i:i + Bt]
            with torch.no_grad():
                ptb.append(bt_model(tc).float().numpy())
            ovb.append(np.asarray(ov_run(bt_comp, tc.numpy()), dtype=np.float32))
        out["birdtrace"]["batch"] = {"batch_size": Bt,
                                     **B._bt_topk_stats(np.concatenate(ptb), np.concatenate(ovb))}
        st = B._topiq_stats(tq_pt, tq_ov)
        st2 = {("ov_" + k[5:] if k.startswith("onnx_") else k): v for k, v in st.items()}
        if "scores_onnx" in st:
            st2["scores_ov"] = st["scores_onnx"]
            st2.pop("scores_onnx", None)
        out["topiq"]["single"] = st2
    out["timing_ms"] = {k: B._stats_ms(v) for k, v in tm.items() if v}
    return out


def run_ov_latency(threads_list=(1, 3, 6)):
    import numpy as np
    import torch
    import birddb
    import species_bt
    import topiq_score
    import onnx_models
    import onnx_benchmark as B

    ov = _ov()
    core = ov.Core()
    con = B.reading_db()
    ids = [int(r[0]) for r in con.execute(
        "SELECT id FROM photos WHERE online=1 AND status='bird' AND box IS NOT NULL ORDER BY id")]
    rng = random.Random(B.PARITY_SEED); rng.shuffle(ids)
    for pid in ids:
        row = dict(con.execute("SELECT id,path,ext FROM photos WHERE id=?", (pid,)).fetchone())
        img = birddb.load_preview(row["path"], row["ext"])
        if img is not None and getattr(img, "size", 0):
            break
    con.close()
    out = {"protocol": {
        "device": "CPU", "config": dict(OV_COMPILE_CFG),
        "threads": "INFERENCE_NUM_THREADS=T（core.compile_model(..., 'CPU', config)）",
        "repeats": "与 onnx_benchmark._bench 相同：1 次探针 → 自适应 warmup → 5/7/9 次计时；中位数",
        "yolo": "preview 为真实 RAW 预览 %dx%d；rect=True auto letterbox；stage 含 preprocess+OV infer+decode，"
                "forward 只含 compiled({input: blob})" % (img.shape[1], img.shape[0]),
        "bt_topiq": "纯 forward（BT 已归一化随机输入；TOPIQ 为 [0,1] 随机输入）",
        "note": "OV 编译耗时不算在延迟内；每线程配置单独 compile_model",
    }, "yolo": {"imgsz": {}}, "birdtrace": {"configs": []}, "topiq": {"configs": []}}

    for T in threads_list:
        print("[ov latency] YOLO threads=%d" % T, flush=True)
        t0 = time.time()
        comp = compile_cpu(core, IR_XML["yolo11n_1280"], T)
        out.setdefault("compile_seconds", {})["yolo_threads_%d" % T] = round(time.time() - t0, 2)
        for imgsz in (1280, 640):
            blob, lb = onnx_models.preprocess_yolo(img, imgsz, rect=True)

            def fwd(comp=comp, blob=blob):
                return ov_run(comp, blob)

            def stage(comp=comp, img=img, imgsz=imgsz):
                b, l = onnx_models.preprocess_yolo(img, imgsz, rect=True)
                raw = ov_run(comp, b)
                return onnx_models.decode_yolo_output(raw, l, img.shape[:2], conf=0.30)

            rf = B._bench(fwd); rs = B._bench(stage)
            shape = [1, 3, int(blob.shape[2]), int(blob.shape[3])]
            out["yolo"]["imgsz"].setdefault(str(imgsz), {})["threads_%d" % T] = {
                "threads": T, "input_shape": shape, "forward": rf, "stage": rs}
            print("  imgsz=%d T=%d fwd=%.1fms stage=%.1fms" % (imgsz, T, rf["median_ms"], rs["median_ms"]), flush=True)
        del comp; gc.collect()

    for T in threads_list:
        torch.manual_seed(1234)  # 每个线程档从同一随机序列开始 → 同一 batch 输入一致
        print("[ov latency] BirdTrace/TOPIQ threads=%d" % T, flush=True)
        t0 = time.time(); cb = compile_cpu(core, IR_XML["birdtrace"], T)
        out.setdefault("compile_seconds", {})["birdtrace_threads_%d" % T] = round(time.time() - t0, 2)
        for Bs in B.BT_BATCHES[T]:
            x = torch.randn(Bs, 3, 384, 384); xn = x.contiguous().numpy()
            rf = B._bench(lambda cb=cb, xn=xn: ov_run(cb, xn))
            out["birdtrace"]["configs"].append({
                "threads": T, "batch": Bs, "input_shape": [Bs, 3, 384, 384], "ov": rf,
                "median_ms": rf["median_ms"], "per_item_ms": B._r(rf["median_ms"] / Bs, 3)})
            print("  BT B=%d %.1fms per-item %.1f" % (Bs, rf["median_ms"], rf["median_ms"] / Bs), flush=True)
        del cb; gc.collect()

        t0 = time.time(); ct = compile_cpu(core, IR_XML["topiq"], T)
        out.setdefault("compile_seconds", {})["topiq_threads_%d" % T] = round(time.time() - t0, 2)
        for Bs in B.BT_BATCHES[T]:
            x = torch.rand(Bs, 3, 384, 384); xn = x.contiguous().numpy()
            rf = B._bench(lambda ct=ct, xn=xn: ov_run(ct, xn))
            out["topiq"]["configs"].append({
                "threads": T, "batch": Bs, "input_shape": [Bs, 3, 384, 384], "ov": rf,
                "median_ms": rf["median_ms"], "per_item_ms": B._r(rf["median_ms"] / Bs, 3)})
            print("  TQ B=%d %.1fms per-item %.1f" % (Bs, rf["median_ms"], rf["median_ms"] / Bs), flush=True)
        del ct; gc.collect()

    torch.set_num_threads(6)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--section", default="all", choices=["all", "parity", "latency", "ir"])
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--force-ir", action="store_true")
    a = ap.parse_args()

    data = {}
    if os.path.isfile(a.out):
        try:
            data = json.load(open(a.out, encoding="utf-8"))
        except Exception:
            data = {}
    if not isinstance(data.get("openvino"), dict):
        data["openvino"] = {}
    ovsec = data["openvino"]
    ovsec.update(ov_device_info())
    ovsec["ir"] = build_ir(force=a.force_ir)
    _save(a.out, data)
    try:
        if a.section in ("all", "parity"):
            ovsec["parity"] = collect_ov_parity(n=a.n, threads=a.threads)
            _save(a.out, data)
            print("[ov] parity saved", flush=True)
            gc.collect()
        if a.section in ("all", "latency"):
            ovsec["latency"] = run_ov_latency()
            _save(a.out, data)
            print("[ov] latency saved", flush=True)
    except Exception:
        import traceback; traceback.print_exc()
        _save(a.out, data)
        sys.exit(1)
    print("[ov] done ->", a.out)


def _save(path, data):
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    main()

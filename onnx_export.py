# -*- coding: utf-8 -*-
"""onnx_export.py —— 导出 YOLO11n / BirdTrace / TOPIQ 到 ONNX（opset 17）

产物（_external/onnx/ 已被 .gitignore 忽略，不进版本库）：
    yolo11n_1280.onnx             YOLO11n, input images[1,3,1280,1280] → output0[1,84,8400]
    yolo11n_640.onnx              YOLO11n, input images[1,3,640,640]   → output0[1,84,8400]
    birdtrace_fastvit_ma36_10k.onnx   x[动态batch,3,384,384] → logits[动态batch,10480]
    topiq_cfanet_iaa_ava_res50.onnx   x[动态batch,3,384,384] → mos[动态batch,1]

做法：
  * YOLO：调用 ultralytics 自己的导出器（ultralytics 8.4 内部用 torch.onnx.export(dynamo=False)，
    opset 17），simplify=False（不强依赖 onnxslim），dynamic=False。
  * BirdTrace / TOPIQ：torch.onnx.export(dynamo=False, opset_version=17, do_constant_folding=True)，
    dynamic_axes 只放开 batch 维。若 tracing 失败则逐个尝试静态导出 / dynamo=True 并记录证据。
  * 每个产物旁会写 <name>.export.json：导出方式、耗时、opset、输入输出形状、校验结果。

用法：
    python onnx_export.py                      # 全部（默认 yolo 1280+640）
    python onnx_export.py --only yolo --yolo-imgsz 1280
    python onnx_export.py --only birdtrace
    python onnx_export.py --only topiq
    python onnx_export.py --only birdtrace,topiq --force
"""
import os
import sys
import json
import time
import argparse

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
ONNX_DIR = os.path.join(HERE, "_external", "onnx")
sys.path.insert(0, HERE)


def _meta_path(out):
    return os.path.splitext(out)[0] + ".export.json"


def _save_meta(out, meta):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(_meta_path(out), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)


def _validate_onnx(out):
    """onnx.checker + ORT session 读取，返回输入输出形状（失败抛异常）。"""
    import onnx
    model = onnx.load(out, load_external_data=False)
    onnx.checker.check_model(model, full_check=False)
    info = {
        "opset": [(o.domain or "ai.onnx", o.version) for o in model.opset_import],
        "ir_version": model.ir_version,
        "producer": [model.producer_name, model.producer_version],
        "inputs": [[d.dim_value or d.dim_param for d in i.type.tensor_type.shape.dim]
                   for i in model.graph.input],
        "outputs": [[d.dim_value or d.dim_param for d in o.type.tensor_type.shape.dim]
                    for o in model.graph.output],
        "nodes": len(model.graph.node),
        "bytes": os.path.getsize(out),
    }
    try:
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = 2
        so.log_severity_level = 3
        sess = ort.InferenceSession(out, sess_options=so, providers=["CPUExecutionProvider"])
        info["ort_load_ok"] = True
        info["ort_inputs"] = [[i.name] + list(i.shape) for i in sess.get_inputs()]
        info["ort_outputs"] = [[o.name] + list(o.shape) for o in sess.get_outputs()]
    except Exception as e:  # pragma: no cover
        info["ort_load_ok"] = False
        info["ort_load_error"] = "%s: %s" % (type(e).__name__, e)
    return info


# --------------------------------------------------------------------------- #
# YOLO11n：用 ultralytics 导出器
# --------------------------------------------------------------------------- #

def export_yolo(out, imgsz=1280, opset=17, force=False):
    """导出 YOLO11n。返回 meta dict。"""
    import shutil
    if os.path.isfile(out) and not force:
        meta = _load_meta_quiet(out) or {"status": "exists", "note": "skip (use --force)"}
        print("[yolo %s] 已存在，跳过（--force 重导）" % os.path.basename(out))
        return meta
    import birddb
    pt_src = birddb.MODEL
    if not os.path.isfile(pt_src):
        raise FileNotFoundError("YOLO 权重不存在: %s" % pt_src)
    from ultralytics import YOLO

    os.makedirs(ONNX_DIR, exist_ok=True)
    # ultralytics 把 onnx 写在 pt 文件旁边；拷贝一份到 ONNX_DIR 下再导出，避免污染权重缓存
    src_copy = os.path.join(ONNX_DIR, "_yolo11n_export_src.pt")
    shutil.copy2(pt_src, src_copy)
    t0 = time.time()
    meta = {"status": "ok", "method": "ultralytics.export(format='onnx')", "imgsz": imgsz,
            "opset": opset, "pt": pt_src, "torch_version": __import__("torch").__version__,
            "ultralytics_version": __import__("ultralytics").__version__,
            "dynamic": True,
            "note": "dynamic=True 放开 batch/height/width；birddb 默认 predict(rect=True) 会对 3:2 "
                    "原图做 stride 对齐的最小矩形 letterbox（如 864x1280），动态空间维才能逐框对拍"}
    try:
        y = YOLO(src_copy)
        # 关键：必须 dynamic=True。ultralytics.predict 默认 rect=True，单张图会走
        # LetterBox(auto=True) 得到非正方形输入（5760x3840 → 1280x864），静态 1280 方图会漏框。
        res = y.export(format="onnx", imgsz=imgsz, batch=1, opset=opset, simplify=False,
                       dynamic=True, device="cpu", verbose=False)
        meta["export_seconds"] = round(time.time() - t0, 2)
        meta["raw_returned"] = str(res)
        os.replace(str(res), out)
        if os.path.isfile(str(res)):
            os.remove(str(res))
    finally:
        if os.path.isfile(src_copy):
            os.remove(src_copy)
    meta.update(_validate_onnx(out))
    _inp = meta.get("inputs", [[]])[0]
    meta["dynamic_batch"] = bool(_inp) and isinstance(_inp[0], str)
    meta["dynamic_spatial"] = any(isinstance(d, str) for d in _inp[2:])
    meta["out"] = out
    meta["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save_meta(out, meta)
    print("[yolo %d] 导出完成 %.1fs, %.1f MB, %d nodes"
          % (imgsz, meta.get("export_seconds", 0), os.path.getsize(out) / 1e6, meta.get("nodes", 0)))
    return meta


# --------------------------------------------------------------------------- #
# BirdTrace / TOPIQ：torch.onnx.export(dynamo=False)
# --------------------------------------------------------------------------- #

class _TensorWrapper:
    """把 model 包成返回单个 tensor 的 nn.Module（TOPIQ 的 forward 有 return_mos 分支）。"""

    def __init__(self, model):
        self.model = model

    def __call__(self, x):
        out = self.model(x)
        return out[0] if isinstance(out, (tuple, list)) else out


def _torch_export_attempt(wrapper, example, out, *, input_names, output_names,
                          dynamic_axes=None, dynamic_shapes=None, opset=17, dynamo=False,
                          eval_mode=True):
    import torch
    import torch.nn as nn

    class W(nn.Module):
        def __init__(self, inner):
            super().__init__()
            self.inner = inner

        def forward(self, x):
            return self.inner(x)

    w = W(wrapper)
    w.eval()
    kwargs = dict(opset_version=opset, input_names=list(input_names),
                  output_names=list(output_names), do_constant_folding=True,
                  dynamo=dynamo)
    if dynamo:
        kwargs["external_data"] = False
        if dynamic_shapes is not None:
            kwargs["dynamic_shapes"] = dynamic_shapes
    else:
        kwargs["dynamic_axes"] = dynamic_axes
        # 注意：必须显式 EVAL！torch.onnx.TrainingMode.TRAINING 会让 BatchNorm 用 batch 统计量，
        # 导出的 BirdTrace ONNX 与 PT 的 logits 最大差可达 60+（已实测并重导）。
        kwargs["training"] = (torch.onnx.TrainingMode.EVAL if eval_mode
                              else torch.onnx.TrainingMode.TRAINING)
    try:
        torch.onnx.export(w, (example,), out, **kwargs)
    finally:
        pass
    return out


def _try_export_variants(wrapper, example, out, input_name, output_name, dynamic_batch, opset):
    """依次尝试: 1) trace+动态batch  2) trace+静态  3) dynamo+动态batch（失败记录原因）。"""
    import torch
    attempts = []
    tmp = out + ".tmp"
    variants = []
    if dynamic_batch:
        variants.append(("trace_dynamic", dict(dynamic_axes={input_name: {0: "batch"},
                                                             output_name: {0: "batch"}}, dynamo=False)))
    variants.append(("trace_static", dict(dynamic_axes=None, dynamo=False)))
    if dynamic_batch:
        try:
            from torch.export import Dim
            dim = Dim("batch", min=1, max=64)
            variants.append(("dynamo_dynamic", dict(dynamic_shapes={"x": {0: dim}}, dynamo=True)))
        except Exception as e:  # pragma: no cover
            attempts.append({"method": "dynamo_dynamic", "prep_error": "%s: %s" % (type(e).__name__, e)})
    for method, kw in variants:
        if os.path.isfile(tmp):
            os.remove(tmp)
        t0 = time.time()
        try:
            with torch.no_grad():
                _torch_export_attempt(wrapper, example, tmp, input_names=[input_name],
                                      output_names=[output_name], opset=opset,
                                      eval_mode=True, **kw)
            if not os.path.isfile(tmp) or os.path.getsize(tmp) < 1024:
                raise RuntimeError("导出文件不存在或过小")
            attempts.append({"method": method, "ok": True, "seconds": round(time.time() - t0, 2)})
            os.replace(tmp, out)
            return method, attempts
        except Exception as e:
            attempts.append({"method": method, "ok": False, "seconds": round(time.time() - t0, 2),
                             "error": "%s: %s" % (type(e).__name__, str(e)[:1500])})
            print("  [retry] %s 失败：%s: %s" % (method, type(e).__name__, str(e)[:300]))
    if os.path.isfile(tmp):
        os.remove(tmp)
    raise RuntimeError("所有导出方式均失败: %s" % json.dumps(attempts, ensure_ascii=False)[:2000])


def export_birdtrace(out, opset=17, force=False):
    if os.path.isfile(out) and not force:
        print("[birdtrace] 已存在，跳过（--force 重导）")
        return _load_meta_quiet(out) or {"status": "exists"}
    import torch
    import species_bt
    t0 = time.time()
    print("[birdtrace] 加载 PyTorch 权重（timm fastvit_ma36 + reparameterize）...")
    model, cm = species_bt.load_model()
    model.eval()
    load_s = time.time() - t0
    example = torch.randn(1, 3, 384, 384)
    wrapper = model  # timm model(x) 直接返回 logits tensor
    method, attempts = _try_export_variants(wrapper, example, out, "x", "logits", True, opset)
    meta = {"status": "ok", "method": method, "attempts": attempts, "opset": opset,
            "load_seconds": round(load_s, 2), "num_classes": len(cm),
            "torch_version": torch.__version__, "timm_version": __import__("timm").__version__,
            "dynamic_batch": method != "trace_static",
            "example_input": [1, 3, 384, 384]}
    meta.update(_validate_onnx(out))
    meta["dynamic_batch"] = any(isinstance(d, str) for d in meta.get("inputs", [[]])[0])
    meta["out"] = out
    meta["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save_meta(out, meta)
    print("[birdtrace] 导出完成 method=%s %.1fs, %.1f MB" % (method, time.time() - t0, os.path.getsize(out) / 1e6))
    return meta


class _TopiqTraceWrapper:
    """TOPIQ 的 trace 友好前向（只在导出时用）。

    直接 torch.onnx.export(dynamo=False) 原模型会在
        F.adaptive_avg_pool2d(tmp_feat, (th, tw))  # th,tw 来自 dist_feat_list[-1].shape
    处失败：SymbolicValueError: Unsupported: ONNX export of operator adaptive pooling,
    since output_size is not constant。原因：tracing 把 shape 读取变成动态 tensor。

    本 wrapper 复刻 CFANet.forward_cross_attention 的每一步，但：
      * 目标特征尺寸在导出时用一次 dummy forward 静态算出来（384 输入时是 12x12）；
      * adaptive_avg_pool2d / F.interpolate 的 size 都传 Python int 元组 → 常量；
      * 其余子模块原样复用（weight_pool / dim_reduce / sa_attn_blks / attn_blks / attn_pool /
        score_linear），所以权重完全一致。
    只放开 batch 维的 dynamic_axes。导出后在 tests / benchmark 里与原 forward 对拍。
    """

    def __init__(self, model, target_hw):
        self.model = model
        self.th, self.tw = int(target_hw[0]), int(target_hw[1])

    def __call__(self, x):
        import torch
        import torch.nn.functional as F
        inner = self.model
        x = (x - inner.default_mean) / inner.default_std
        dist_feat_list = inner.semantic_model(x)
        target = (self.th, self.tw)
        pos_emb = torch.cat(
            (inner.h_emb.repeat(1, 1, 1, inner.w_emb.shape[3]),
             inner.w_emb.repeat(1, 1, inner.h_emb.shape[2], 1)), dim=1)
        token_feat_list = []
        for i in reversed(range(len(dist_feat_list))):
            tmp_feat = inner.weight_pool[i](dist_feat_list[i])
            if tmp_feat.shape[2] > self.th and tmp_feat.shape[3] > self.tw:
                tmp_feat = F.adaptive_avg_pool2d(tmp_feat, target)
            tmp_pos_emb = F.interpolate(pos_emb, size=target, mode="bicubic", align_corners=False)
            tmp_pos_emb = tmp_pos_emb.flatten(2).permute(2, 0, 1)
            tmp_feat = inner.dim_reduce[i](tmp_feat)
            tmp_feat = tmp_feat.flatten(2).permute(2, 0, 1)
            tmp_feat = tmp_feat + tmp_pos_emb
            tmp_feat = inner.sa_attn_blks[i](tmp_feat)
            token_feat_list.append(tmp_feat)
        query = token_feat_list[0]
        for i in range(len(token_feat_list) - 1):
            query = inner.attn_blks[i](query, token_feat_list[i + 1])
        final_feat = inner.attn_pool(query)
        score = inner.score_linear(final_feat.mean(dim=0))
        # 与 TOPIQ 的 dist_to_mos 完全一致：期望分布 → 1..10 的 MOS
        num_classes = score.shape[-1]
        w = torch.arange(1, num_classes + 1, dtype=score.dtype)
        return (score * w).sum(dim=-1, keepdim=True)


def export_topiq(out, opset=17, force=False):
    if os.path.isfile(out) and not force:
        print("[topiq] 已存在，跳过（--force 重导）")
        return _load_meta_quiet(out) or {"status": "exists"}
    import torch
    t0 = time.time()
    old_meta = _load_meta_quiet(out) if os.path.isfile(out) else None
    state = {"mha_fastpath": torch.backends.mha.get_fastpath_enabled()}
    # MultiheadAttention 的 native fast path 在 opset17 trace 下容易出问题；先关掉（通用路径数值等价）
    torch.backends.mha.set_fastpath_enabled(False)
    try:
        import topiq_score
        print("[topiq] 加载 PyTorch 权重（CFANet / ResNet50）...")
        model, _ = topiq_score.load_model()
        model.eval()
        model.requires_grad_(False)
        load_s = time.time() - t0
        example = torch.rand(1, 3, 384, 384)
        with torch.no_grad():
            feats = model.semantic_model(example)
        target_hw = tuple(int(v) for v in feats[-1].shape[2:])
        print("[topiq] 特征层数 %d，末级 %s → trace wrapper target_hw=%s"
              % (len(feats), tuple(feats[-1].shape), target_hw))
        wrapper = _TopiqTraceWrapper(model, target_hw)
        method, attempts = _try_export_variants(wrapper, example, out, "x", "mos", True, opset)
        if old_meta and old_meta.get("attempts"):
            # 保留先前失败尝试的证据（例如原模型 trace 的 adaptive_avg_pool2d 报错）
            attempts = [dict(a, note="previous_attempt_on_unwrapped_model")
                        for a in old_meta["attempts"]] + attempts
    finally:
        torch.backends.mha.set_fastpath_enabled(state["mha_fastpath"])
    meta = {"status": "ok", "method": method, "attempts": attempts, "opset": opset,
            "load_seconds": round(load_s, 2), "torch_version": torch.__version__,
            "mha_fastpath_disabled": True, "trace_wrapper_target_hw": list(target_hw),
            "dynamic_batch": method != "trace_static",
            "example_input": [1, 3, 384, 384]}
    meta.update(_validate_onnx(out))
    meta["dynamic_batch"] = any(isinstance(d, str) for d in meta.get("inputs", [[]])[0])
    meta["out"] = out
    meta["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    _save_meta(out, meta)
    print("[topiq] 导出完成 method=%s %.1fs, %.1f MB" % (method, time.time() - t0, os.path.getsize(out) / 1e6))
    return meta


def _load_meta_quiet(out):
    p = _meta_path(out)
    if os.path.isfile(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return None
    return None


def main():
    global ONNX_DIR
    ap = argparse.ArgumentParser(description="导出三个模型到 ONNX")
    ap.add_argument("--only", default="all",
                    help="all / 逗号分隔: yolo,birdtrace,topiq")
    ap.add_argument("--yolo-imgsz", type=int, nargs="+", default=[1280, 640])
    ap.add_argument("--opset", type=int, default=17)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--out-dir", default=ONNX_DIR)
    a = ap.parse_args()
    ONNX_DIR = a.out_dir
    os.makedirs(ONNX_DIR, exist_ok=True)

    todo = set(x.strip() for x in a.only.split(","))
    if "all" in todo:
        todo = {"yolo", "birdtrace", "topiq"}
    rc = 0
    for name in ("yolo", "birdtrace", "topiq"):
        if name not in todo:
            continue
        try:
            if name == "yolo":
                for imgsz in a.yolo_imgsz:
                    export_yolo(os.path.join(ONNX_DIR, "yolo11n_%d.onnx" % imgsz),
                                imgsz, a.opset, a.force)
            elif name == "birdtrace":
                export_birdtrace(os.path.join(ONNX_DIR, "birdtrace_fastvit_ma36_10k.onnx"),
                                 a.opset, a.force)
            elif name == "topiq":
                export_topiq(os.path.join(ONNX_DIR, "topiq_cfanet_iaa_ava_res50.onnx"),
                             a.opset, a.force)
        except Exception as e:
            rc = 1
            print("[FAILED] %s: %s: %s" % (name, type(e).__name__, e))
            import traceback
            traceback.print_exc()
    if rc:
        sys.exit(rc)


if __name__ == "__main__":
    main()

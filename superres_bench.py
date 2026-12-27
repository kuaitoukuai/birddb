#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""superres_bench.py —— Real-ESRGAN x4v3/x4plus 与 SwinIR/SPAN 的同输入 CPU 超分对照。

目的
----
给 photo_enhance.py 的重型超分（x4plus）选型/边界提供可重复的实测证据，而不是只凭宣传：
同一张真实鸟片的同一块 256x256 / 320x320 输入，同一组 CPU 线程，分别跑
  x4v3、x4plus（本项目自带结构）、SwinIR-M x4 classical（spandrel 官方权重）、
  SPAN x4（社区权重，spandrel 加载；官方 SPAN 权重本轮下载失败，见 attempts）
记录每块模型的加载/预热/推理耗时、输出（PNG，x4 同尺寸）、无参考/回缩一致性指标，
并写可读对照拼图（整图同宽 + 1:1 细节）与 JSON。

诚实边界
--------
* 没有真实 HR 真值：`psnr_consistency_db/ssim_consistency` 是把 4x 输出用 INTER_AREA 缩回输入尺寸
  后与输入比较（越高=越“忠实于输入的低频”），不是超分质量真值；sharpness 高不等于更真实。
* 只在 CPU 上实测（本机无 CUDA）。GPU 路径只有代码逻辑与单元测试覆盖，不冒充 GPU 实测数字。
* 对照模型权重不一定“官方”：SwinIR 是官方 release；SPAN 用的是社区重训的 4xNomosUni_span_multijpg
  （CC-BY-4.0，SPAN 结构，预训练自官方 spanx4_ch48.pth）。官方 SPAN checkpoint 在 Google Drive，本轮超时。

用法
----
  python superres_bench.py --out-dir <证据目录> --threads 4 --runs 2 --warmup 1
  python superres_bench.py --download            # 只下载/校验 spandrel 权重
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sqlite3
import sys
import time
from datetime import datetime

import numpy as np
import cv2

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import photo_enhance as PE

sys.stdout.reconfigure(encoding="utf-8")

SPANDREL_DIR = os.path.join(HERE, "_external", "superres")

# 只有 spandrel 用的额外权重。SHA-256 与 bytes 都是下载后实测核对过的（不是抄估计值）。
SPANDREL_MODELS = {
    "swinir_m_x4": {
        "file": "001_classicalSR_DF2K_s64w8_SwinIR-M_x4.pth",
        "short": "SwinIR-M x4",
        "label": "SwinIR-M classical SR x4 (DF2K, official)",
        "urls": [
            "https://hf-mirror.com/f5aiteam/ComfyUI/resolve/main/ESRGAN/001_classicalSR_DF2K_s64w8_SwinIR-M_x4.pth",
            "https://github.com/JingyunLiang/SwinIR/releases/download/v0.0/001_classicalSR_DF2K_s64w8_SwinIR-M_x4.pth",
            "https://gh-proxy.com/https://github.com/JingyunLiang/SwinIR/releases/download/v0.0/001_classicalSR_DF2K_s64w8_SwinIR-M_x4.pth",
        ],
        "sha256": "4e78e33f22c1aa8a773db0cf4a7381bae97c2362c717f155439ebc690cbd9215",
        "bytes": 67869037,
        "license": "Apache-2.0 (JingyunLiang/SwinIR repo + official v0.0 release asset)",
        "source": "https://github.com/JingyunLiang/SwinIR/releases/tag/v0.0",
        "official": True,
        "note": "classical SR x4, DIV2K+Flickr2K (L1), SwinIR-M, window 8; 文件来自 hf-mirror 的 f5aiteam/ComfyUI 镜像，"
                "bytes 与 GitHub release 一致、SHA-256 与镜像页一致",
    },
    "span_x4_nomosuni": {
        "file": "4xNomosUni_span_multijpg.safetensors",
        "short": "SPAN x4",
        "label": "SPAN x4 · 4xNomosUni_span_multijpg（社区权重, CC-BY-4.0）",
        "urls": [
            "https://hf-mirror.com/Phips/4xNomosUni_span_multijpg/resolve/main/4xNomosUni_span_multijpg.safetensors",
            "https://huggingface.co/Phips/4xNomosUni_span_multijpg/resolve/main/4xNomosUni_span_multijpg.safetensors",
        ],
        "sha256": "3bedff643a1ba51b12e0174ebca62649a930ae3e7b0868be9706d8659d4d32a2",
        "bytes": 4492232,
        "license": "CC-BY-4.0（作者 Philip Hofmann；SPAN 结构来自 hongyuanyu/SPAN, Apache-2.0）",
        "source": "https://huggingface.co/Phips/4xNomosUni_span_multijpg",
        "official": False,
        "note": "作者 Philip Hofmann，2023-12-09，SPAN，4x，通用照片；OTF 训练无，预训练自官方 spanx4_ch48.pth；"
                "官方 SPAN checkpoint 在 Google Drive，本机连接超时未能下载",
    },
}

# 21276 的 natural 成片裁切是 820x606；以下 ROI 坐标都相对这张裁切。
# DEFAULT_PATCHES 只对这个 photo id 的裁切尺寸/构图成立；换照片必须显式给 --patches-json。
DEFAULT_PHOTO_ID = 21276
# detail=[cx, cy] 是该 patch 内 80x80 细节窗口的中心（输入坐标，输出上对应 320x320 的 1:1 像素块）。
DEFAULT_PATCHES = [
    {"name": "head256", "x": 70, "y": 50, "size": 256, "detail": [153, 42]},   # eye at natural (223,92)
    {"name": "wing256", "x": 300, "y": 200, "size": 256, "detail": [60, 50]},   # brown coverts, natural (360,250)
    {"name": "head320", "x": 40, "y": 30, "size": 320, "detail": [183, 62]},
    {"name": "wing320", "x": 260, "y": 170, "size": 320, "detail": [100, 80]},
]


# ------------------------------ 基础工具 ------------------------------

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_array(arr):
    return hashlib.sha256(np.ascontiguousarray(arr).tobytes()).hexdigest()


def cpu_name():
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        val, _ = winreg.QueryValueEx(key, "ProcessorNameString")
        return str(val).strip()
    except Exception:
        return platform.processor()


def ensure_spandrel_weights(names=None, verbose=True):
    """下载/校验 spandrel 额外权重。返回 {name: path}。已存在且 SHA 正确则跳过。"""
    import requests
    names = list(SPANDREL_MODELS) if not names else list(names)
    os.makedirs(SPANDREL_DIR, exist_ok=True)
    out = {}
    for k in names:
        spec = SPANDREL_MODELS[k]
        p = os.path.join(SPANDREL_DIR, spec["file"])
        if os.path.isfile(p) and os.path.getsize(p) == spec["bytes"] and sha256_file(p) == spec["sha256"]:
            if verbose:
                print("✓ %s 已存在且校验通过：%s" % (k, p))
            out[k] = p
            continue
        last = None
        for url in spec["urls"]:
            try:
                if verbose:
                    print("下载 %s ← %s" % (k, url), flush=True)
                tmp = p + ".part"
                with requests.get(url, stream=True, timeout=(15, 90)) as r:
                    r.raise_for_status()
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(1024 * 1024):
                            if chunk:
                                f.write(chunk)
                got = sha256_file(tmp)
                if got != spec["sha256"] or os.path.getsize(tmp) != spec["bytes"]:
                    raise RuntimeError("SHA/bytes 不符：%s (%s bytes)" % (got, os.path.getsize(tmp)))
                os.replace(tmp, p)
                if verbose:
                    print("✓ %s 下载通过校验（%d bytes）" % (k, os.path.getsize(p)))
                last = None
                break
            except Exception as e:
                last = e
                if verbose:
                    print("  该源失败：%s: %s" % (type(e).__name__, str(e)[:160]))
        if last is not None:
            raise RuntimeError("下载 %s 失败：%s" % (k, last))
        out[k] = p
    return out


# ------------------------------ 指标 ------------------------------

def ssim_gray(a, b, sigma=1.5, ksize=11):
    """标准 SSIM（灰度 float32, 0..255, Gaussian window, C1/C2=Wang2004）。"""
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    mu1 = cv2.GaussianBlur(a, (ksize, ksize), sigma)
    mu2 = cv2.GaussianBlur(b, (ksize, ksize), sigma)
    s1 = cv2.GaussianBlur(a * a, (ksize, ksize), sigma) - mu1 * mu1
    s2 = cv2.GaussianBlur(b * b, (ksize, ksize), sigma) - mu2 * mu2
    s12 = cv2.GaussianBlur(a * b, (ksize, ksize), sigma) - mu1 * mu2
    m = ((2 * mu1 * mu2 + c1) * (2 * s12 + c2)) / ((mu1 * mu1 + mu2 * mu2 + c1) * (s1 + s2 + c2))
    return float(np.clip(m, -1, 1).mean())


def consistency_metrics(out_bgr, inp_bgr):
    """把 4x 输出用 INTER_AREA 缩回输入尺寸后与输入比较（不是有真值 HR 的质量指标）。"""
    h, w = inp_bgr.shape[:2]
    small = cv2.resize(out_bgr, (w, h), interpolation=cv2.INTER_AREA)
    mse = float(np.mean((small.astype(np.float32) - inp_bgr.astype(np.float32)) ** 2))
    psnr = (10.0 * math.log10(255.0 * 255.0 / mse)) if mse > 1e-12 else 99.0
    ga = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gb = cv2.cvtColor(inp_bgr, cv2.COLOR_BGR2GRAY)
    return {"psnr_consistency_db": round(psnr, 3), "ssim_consistency": round(ssim_gray(ga, gb), 4)}


def full_metrics(out_bgr, inp_bgr, lanczos_bgr):
    m = PE.image_metrics(out_bgr)
    m.update(consistency_metrics(out_bgr, inp_bgr))
    lm = PE.image_metrics(lanczos_bgr)
    m["sharpness_vs_lanczos"] = round(float(m["sharpness"]) / max(1e-9, float(lm["sharpness"])), 3)
    m["mae_vs_lanczos"] = round(float(np.mean(np.abs(out_bgr.astype(np.float32) - lanczos_bgr.astype(np.float32)))), 3)
    return m


# ------------------------------ 推理封装 ------------------------------

def load_spandrel_model(name, verbose=True):
    """返回 (descriptor, load_ms, path)。descriptor 是 spandrel.ImageModelDescriptor。"""
    import torch
    from spandrel import ModelLoader, ImageModelDescriptor
    spec = SPANDREL_MODELS[name]
    p = os.path.join(SPANDREL_DIR, spec["file"])
    if not os.path.isfile(p):
        raise FileNotFoundError("缺少权重 %s；先运行 python superres_bench.py --download" % p)
    if os.path.getsize(p) != spec["bytes"] or sha256_file(p) != spec["sha256"]:
        raise RuntimeError("权重校验失败：%s" % p)
    t = time.perf_counter()
    m = ModelLoader().load_from_file(p)
    load_ms = (time.perf_counter() - t) * 1000.0
    if not isinstance(m, ImageModelDescriptor):
        raise RuntimeError("spandrel 加载的不是单图模型：%s (%s)" % (name, type(m).__name__))
    if int(m.scale) != PE.SR_SCALE:
        raise RuntimeError("期望 x4，实际 scale=%s：%s" % (m.scale, name))
    m.eval()
    m.to(torch.device("cpu"))
    if verbose:
        print("  ✓ %s  spandrel=%s  scale=%s  load=%.0f ms  %s" % (
            name, getattr(m.architecture, "id", "?"), m.scale, load_ms, os.path.basename(p)))
    return m, load_ms, p


def spandrel_runner(m):
    import torch

    def fn(patch_bgr):
        rgb = cv2.cvtColor(patch_bgr, cv2.COLOR_BGR2RGB)
        ten = torch.from_numpy(np.ascontiguousarray(rgb)).permute(2, 0, 1).float().div_(255.0).unsqueeze(0)
        with torch.inference_mode():
            y = m(ten)
            # 与 PE.super_resolve 相同的 0..1 → uint8 舍入；转换必须在 inference_mode 内完成
            arr = y[0].clamp(0.0, 1.0).permute(1, 2, 0).mul(255.0).add(0.5).byte().cpu().numpy()
        return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)

    return fn


def realesrgan_runner(kind, model, threads):
    def fn(patch_bgr):
        h, w = patch_bgr.shape[:2]
        return PE.super_resolve(patch_bgr, kind=kind, threads=threads, tile=max(h, w),
                                tile_pad=16, model=model, device="cpu")

    return fn


def timed(fn, warmup=1, runs=2):
    """先 warmup 次不计时，再 runs 次计时（ms）。返回 (最后一次输出, warmup_ms, times_ms)。"""
    warm = 0.0
    for i in range(max(0, int(warmup))):
        t = time.perf_counter()
        out = fn()
        dt = (time.perf_counter() - t) * 1000.0
        if i == 0:
            warm = dt
    times = []
    for _ in range(max(1, int(runs))):
        t = time.perf_counter()
        out = fn()
        times.append((time.perf_counter() - t) * 1000.0)
    return out, warm, times


# ------------------------------ 主流程 ------------------------------

def build_natural_crop(db, photo_id, pad=0.15, profile="natural"):
    """不写库，复算 photo_enhance 的 natural 裁切（= 送入 SR 的输入来源）。"""
    con = sqlite3.connect(db, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM photos WHERE id=?", (int(photo_id),)).fetchone()
    finally:
        con.close()
    if row is None:
        raise ValueError("photo id 不存在：%s" % photo_id)
    photo = {k: row[k] for k in row.keys()}
    img, decode_ms = PE.decode_photo(row)
    crop, roi = PE.prepared_crop(img, photo, kind="crop", pad=pad)
    finished, finfo = PE.finish_image(crop, iso=photo.get("iso") or 0, profile=profile,
                                      denoise="auto", target=108.0, exposure_ev=0.0)
    return finished, photo, roi, finfo, decode_ms


def make_sheet(out_dir, prefix, patch, panels, detail_xy, detail_size=80, panel_w=320,
               photo_id=DEFAULT_PHOTO_ID):
    path = os.path.join(out_dir, "%scompare_%s.jpg" % (prefix, patch["name"]))
    title = "photo %s natural crop - patch %s (%dx%d @ %d,%d) - CPU threads fixed" % (
        photo_id, patch["name"], patch["size"], patch["size"], patch["x"], patch["y"])
    PE._write_showcase_sheet(path, title, panels, detail_xy, detail_size=detail_size, panel_w=panel_w)
    return path


def run_bench(args):
    import torch
    out_dir = os.path.abspath(args.out_dir)
    os.makedirs(out_dir, exist_ok=True)
    if not args.patches_json and int(args.photo_id) != DEFAULT_PHOTO_ID:
        raise ValueError("DEFAULT_PATCHES 只适用于 photo %d 的 natural 裁切；--photo-id=%s "
                         "必须同时给 --patches-json（否则会裁错 ROI/覆盖别人的证据）"
                         % (DEFAULT_PHOTO_ID, args.photo_id))
    # prefix 只做文件名：清洗分隔符/上跳，并把 photo id 编进去，换照片不会覆盖旧产物。
    prefix = "%s%s_" % (PE._safe_prefix(args.prefix, default="p4_"), int(args.photo_id))
    t_start = time.time()

    # 环境
    try:
        import spandrel
        spandrel_ver = getattr(spandrel, "__version__", "?")
    except Exception:
        spandrel_ver = None
    env = {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_name": cpu_name(),
        "cpu_count": os.cpu_count(),
        "torch": torch.__version__,
        "torch_cuda_build": torch.version.cuda,
        "cuda_available": bool(torch.cuda.is_available()),
        "gpu_name": (torch.cuda.get_device_name(0) if torch.cuda.is_available() else None),
        "spandrel": spandrel_ver,
        "numpy": np.__version__,
        "cv2": cv2.__version__,
        "threads": int(args.threads),
    }
    torch.set_num_threads(int(args.threads))
    env["torch_num_threads_effective"] = int(torch.get_num_threads())

    # 设备逻辑自检（不是 GPU 实测）
    cuda_err = None
    try:
        cuda_res = PE.resolve_device("cuda")
    except Exception as e:
        cuda_res = None
        cuda_err = "%s: %s" % (type(e).__name__, str(e)[:240])
    device_checks = {
        "resolve_device_auto": PE.resolve_device("auto"),
        "resolve_device_cpu": PE.resolve_device("cpu"),
        "resolve_device_cuda": cuda_res,
        "resolve_device_cuda_error": cuda_err,
        "note": "cuda_available=false → auto 走 CPU；--device cuda 明确报 RuntimeError；GPU 推理/显存未在本机实测",
    }
    print("env:", env)
    print("device:", device_checks)

    # 权重（若 --download 则先下载/校验）
    if args.download:
        ensure_spandrel_weights(verbose=True)

    # 输入
    natural, photo, roi, finfo, decode_ms = build_natural_crop(args.db, args.photo_id)
    h, w = natural.shape[:2]
    print("natural crop %dx%d (roi=%s)" % (w, h, roi))
    patches = DEFAULT_PATCHES
    if args.patches_json:
        with open(args.patches_json, "r", encoding="utf-8-sig") as f:
            patches = json.load(f)
    elif int(args.photo_id) != DEFAULT_PHOTO_ID:
        raise ValueError("DEFAULT_PATCHES 只适用于 photo %d；--photo-id=%s 必须同时给 --patches-json"
                         % (DEFAULT_PHOTO_ID, args.photo_id))
    patch_meta = []
    patch_inputs = {}
    for spec in patches:
        name, x, y, s = spec["name"], int(spec["x"]), int(spec["y"]), int(spec["size"])
        if x < 0 or y < 0 or x + s > w or y + s > h:
            raise ValueError("patch %s 越界：x=%d y=%d size=%d, crop=%dx%d" % (name, x, y, s, w, h))
        patch = np.ascontiguousarray(natural[y:y + s, x:x + s])
        png = os.path.join(out_dir, "%spatch_%s.png" % (prefix, name))
        ok, buf = cv2.imencode(".png", patch)
        buf.tofile(png)
        patch_inputs[name] = patch
        patch_meta.append({"name": name, "x": x, "y": y, "size": s, "detail_center": spec.get("detail"),
                           "input_png": png, "input_sha256": sha256_array(patch), "input_metrics": PE.image_metrics(patch)})
        print("  patch %s %dx%d @ (%d,%d)" % (name, s, s, x, y))

    # 模型加载
    models = {}  # key -> dict(runner, meta)
    model_order = ["x4v3", "x4plus"]
    for kind in ("x4v3", "x4plus"):
        p = PE._model_file(kind)
        if not os.path.isfile(p):
            print("  ! 缺少 %s 权重，跳过 %s" % (p, kind))
            continue
        t = time.perf_counter()
        m, dev = PE.load_sr_model(kind, threads=args.threads, device="cpu")
        load_ms = (time.perf_counter() - t) * 1000.0
        models[kind] = {"runner": realesrgan_runner(kind, m, args.threads), "load_ms": load_ms,
                        "weight_path": p, "weight_sha256": sha256_file(p), "weight_bytes": os.path.getsize(p),
                        "short": kind, "label": "Real-ESRGAN %s（photo_enhance 内置结构）" % kind,
                        "license": "BSD-3-Clause code（权重未单独声明许可，再分发前核实）",
                        "source": PE.WEIGHTS[kind]["urls"][0], "official": True, "device": dev}
        print("  ✓ %s load=%.0f ms" % (kind, load_ms))
    if args.only:
        wanted = set(args.only.split(","))
        model_order = [k for k in model_order if k in wanted]
    if args.skip:
        sk = set(args.skip.split(","))
        model_order = [k for k in model_order if k not in sk]

    span_models = {}
    for key in SPANDREL_MODELS:
        if args.only and key not in args.only.split(","):
            continue
        if args.skip and key in args.skip.split(","):
            continue
        try:
            m, load_ms, p = load_spandrel_model(key, verbose=True)
        except Exception as e:
            print("  ! %s 加载失败：%s: %s" % (key, type(e).__name__, str(e)[:240]))
            env.setdefault("model_load_errors", {})[key] = "%s: %s" % (type(e).__name__, str(e)[:240])
            continue
        span_models[key] = {"runner": spandrel_runner(m), "load_ms": load_ms, "weight_path": p,
                            "weight_sha256": sha256_file(p), "weight_bytes": os.path.getsize(p),
                            "short": SPANDREL_MODELS[key]["short"], "label": SPANDREL_MODELS[key]["label"],
                            "license": SPANDREL_MODELS[key]["license"], "source": SPANDREL_MODELS[key]["source"],
                            "official": SPANDREL_MODELS[key]["official"], "architecture": getattr(m.architecture, "id", None),
                            "scale": int(m.scale), "device": "cpu"}
        model_order.append(key)

    # 自定义 spandrel 权重（可选）：--extra-model name=/path/to/file.pth
    extra = {}
    for spec_str in (args.extra_model or []):
        try:
            name, path = spec_str.split("=", 1)
            from spandrel import ModelLoader, ImageModelDescriptor
            t = time.perf_counter()
            m = ModelLoader().load_from_file(path)
            lm = (time.perf_counter() - t) * 1000.0
            if not isinstance(m, ImageModelDescriptor) or int(m.scale) != 4:
                raise RuntimeError("不是 x4 单图模型")
            m.eval()
            extra[name] = {"runner": spandrel_runner(m), "load_ms": lm, "weight_path": os.path.abspath(path),
                           "weight_sha256": sha256_file(path), "weight_bytes": os.path.getsize(path),
                           "short": name, "label": "extra spandrel %s (%s)" % (name, getattr(m.architecture, "id", "?")),
                           "license": "见用户权重许可", "source": os.path.abspath(path), "official": None,
                           "architecture": getattr(m.architecture, "id", None), "scale": 4, "device": "cpu"}
            model_order.append(name)
        except Exception as e:
            print("  ! extra model 加载失败 %s: %s: %s" % (spec_str, type(e).__name__, str(e)[:200]))

    all_models = {}
    all_models.update(models); all_models.update(span_models); all_models.update(extra)

    results = []
    outputs = {}  # (patch, model_key) -> BGR array (including 'nearest','lanczos')
    parity = None

    for spec in patches:
        name = spec["name"]
        patch = patch_inputs[name]
        s = int(spec["size"])
        near = cv2.resize(patch, (s * 4, s * 4), interpolation=cv2.INTER_NEAREST)
        lanc = cv2.resize(patch, (s * 4, s * 4), interpolation=cv2.INTER_LANCZOS4)
        outputs[(name, "nearest")] = near
        outputs[(name, "lanczos")] = lanc
        for base_key, base_img, base_label in (("nearest", near, "Original pixels nearest x4"),
                                               ("lanczos", lanc, "Lanczos x4")):
            results.append({"patch": name, "model": base_key, "baseline": True, "runs_ms": None,
                            "median_ms": None, "warmup_ms": None, "output_png": None,
                            "output_sha256": sha256_array(base_img),
                            "width": int(base_img.shape[1]), "height": int(base_img.shape[0]),
                            "metrics": full_metrics(base_img, patch, lanc),
                            "label": base_label})
        for key in model_order:
            info = all_models.get(key)
            if not info:
                continue
            print("  run %s × %s ..." % (name, key), flush=True)
            out, warm_ms, times_ms = timed(lambda info=info, patch=patch: info["runner"](patch),
                                          warmup=args.warmup, runs=args.runs)
            if out.shape[:2] != (s * 4, s * 4):
                raise RuntimeError("%s on %s 输出尺寸 %s != %dx%d" % (key, name, out.shape[:2], s * 4, s * 4))
            if out.dtype != np.uint8:
                raise RuntimeError("%s on %s 输出 dtype %s != uint8" % (key, name, out.dtype))
            png = os.path.join(out_dir, "%ssr_%s_%s.png" % (prefix, name, key))
            ok, buf = cv2.imencode(".png", out)
            buf.tofile(png)
            med = float(np.median(times_ms))
            mets = full_metrics(out, patch, lanc)
            row = {"patch": name, "model": key, "baseline": False, "warmup_ms": round(warm_ms, 1),
                   "runs_ms": [round(x, 1) for x in times_ms], "median_ms": round(med, 1),
                   "min_ms": round(min(times_ms), 1), "mean_ms": round(sum(times_ms) / len(times_ms), 1),
                   "output_png": png, "output_sha256": sha256_array(out),
                   "width": int(out.shape[1]), "height": int(out.shape[0]), "metrics": mets}
            results.append(row)
            outputs[(name, key)] = out
            print("      median %.0f ms (runs %s)" % (med, [round(x, 1) for x in times_ms]), flush=True)
            if key == "x4v3" and parity is None and env["cuda_available"] is False:
                auto_out = PE.super_resolve(patch, kind="x4v3", threads=args.threads, tile=max(s, 0),
                                            tile_pad=16, device="auto")
                parity = {"patch": name, "auto_equals_cpu": bool(np.array_equal(auto_out, out)),
                          "auto_sha256": sha256_array(auto_out), "cpu_sha256": sha256_array(out)}

    # 拼图
    sheets = []
    for spec in patches:
        name, s = spec["name"], int(spec["size"])
        detail_c = spec.get("detail") or [s // 2, s // 2]
        dsize = 80
        dx = max(0, min(s - dsize, int(detail_c[0]) - dsize // 2))
        dy = max(0, min(s - dsize, int(detail_c[1]) - dsize // 2))
        panels = [("Original · nearest x4", outputs[(name, "nearest")]),
                  ("Lanczos x4", outputs[(name, "lanczos")])]
        for key in model_order:
            if (name, key) not in outputs:
                continue
            info = all_models[key]
            row = next(r for r in results if r["patch"] == name and r["model"] == key and not r["baseline"])
            panels.append(("%s · %.1fs" % (info["short"], row["median_ms"] / 1000.0), outputs[(name, key)]))
        try:
            sp = make_sheet(out_dir, prefix, spec, panels, (dx, dy), detail_size=dsize, panel_w=320,
                            photo_id=args.photo_id)
            sheets.append({"patch": name, "path": sp, "detail_xy": [dx, dy], "detail_size": dsize,
                           "panels": [p[0] for p in panels]})
            print("  sheet %s" % sp)
        except Exception as e:
            print("  ! 拼图失败 %s: %s: %s" % (name, type(e).__name__, str(e)[:200]))
            sheets.append({"patch": name, "error": "%s: %s" % (type(e).__name__, str(e)[:200])})

    # attempts / 报告数据
    attempts = None
    if args.attempts_json and os.path.isfile(args.attempts_json):
        with open(args.attempts_json, "r", encoding="utf-8-sig") as f:
            attempts = json.load(f)

    model_meta = {}
    for key, info in all_models.items():
        model_meta[key] = {k: v for k, v in info.items() if k != "runner"}
    bench = {
        "schema": "p4-superres-benchmark-1",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "elapsed_sec": round(time.time() - t_start, 1),
        "environment": env,
        "device_checks": device_checks,
        "cpu_auto_parity_x4v3": parity,
        "protocol": {
            "input": "photo_enhance natural 裁切（profile=natural, pad=0.15, denoise=auto, target=108）",
            "patches": "同一输入小块分别跑各模型；x4 输出同为 4×size（nearest/lanczos 作对照）",
            "timing": "CPU，torch.set_num_threads(threads)；每个(模型, patch)先 warmup 次再 runs 次计时；"
                      "Real-ESRGAN 用 tile=patch 边长、tile_pad=16（单块，无接缝）；spandrel 模型整块不切分。"
                      "计时包含张量预处理/前向/转回 uint8 BGR，不含权重加载。",
            "metrics": "sharpness=拉普拉斯方差；noise=L 拉普拉斯残差 MAD（PE.image_metrics）；"
                       "psnr_consistency_db/ssim_consistency=4x 输出 INTER_AREA 回缩到输入尺寸后与输入比较"
                       "（无真实 HR 真值，只衡量与输入低频的一致性，不是质量分数）；"
                       "sharpness_vs_lanczos=锐度/Lanczos 锐度；mae_vs_lanczos=与 Lanczos 4x 的平均绝对差。",
            "device": "本机 torch 为 CPU 版；所有计时都是 CPU。GPU 路径仅代码+单测验证。",
        },
        "photo": {"id": int(args.photo_id), "name": photo.get("name"), "species": photo.get("species_ai2"),
                  "path": photo.get("path"), "source_wh": [photo.get("W"), photo.get("H")],
                  "crop_roi": roi, "natural_crop_wh": [w, h], "natural_decode_ms": decode_ms,
                  "natural_saved": None},
        "patches": patch_meta,
        "weights_dir": SPANDREL_DIR,
        "models": model_meta,
        "model_order": model_order,
        "results": results,
        "sheets": sheets,
        "attempts": attempts,
        "artifacts": {"json": os.path.join(out_dir, "%ssuperres_benchmark.json" % prefix),
                      "auto_table": os.path.join(out_dir, "%ssuperres_benchmark_table.md" % prefix)},
    }
    # 保存 natural 成片供复核（不是必须，但便于重算指标）
    nat_png = os.path.join(out_dir, "%snatural_crop_%s.jpg" % (prefix, args.photo_id))
    cv2.imencode(".jpg", natural, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tofile(nat_png)
    bench["photo"]["natural_saved"] = nat_png

    with open(bench["artifacts"]["json"], "w", encoding="utf-8") as f:
        json.dump(bench, f, ensure_ascii=False, indent=1)

    # 自动汇总表（便于对照，最终报告仍由人写主观观察与建议）
    lines = ["# superres_bench 自动汇总（CPU）", "",
             "- 生成时间：%s；环境：%s；torch=%s（CUDA available=%s）；spandrel=%s" % (
                 bench["generated_at"], env["cpu_name"], env["torch"], env["cuda_available"], env["spandrel"]),
             "- threads=%s（effective %s）；warmup=%s；runs=%s" % (
                 env["threads"], env["torch_num_threads_effective"], args.warmup, args.runs), "",
             "| patch | model | median ms | runs ms | PSNR↓(一致性) | SSIM | sharpness | ×Lanczos | noise | MAE vs Lanczos |",
             "|---|---|---:|---|---:|---:|---:|---:|---:|---:|"]
    for r in results:
        m = r["metrics"]
        lines.append("| %s | %s | %s | %s | %.2f | %.4f | %.1f | %.2f | %.2f | %.2f |" % (
            r["patch"], r["model"], ("-" if r["median_ms"] is None else "%.0f" % r["median_ms"]),
            ("-" if r["runs_ms"] is None else ", ".join("%.0f" % x for x in r["runs_ms"])),
            m["psnr_consistency_db"], m["ssim_consistency"], m["sharpness"], m["sharpness_vs_lanczos"],
            m["noise"], m["mae_vs_lanczos"]))
    lines += ["", "注：psnr/ssim_consistency 是把 4x 输出缩回输入尺寸后的“与输入一致度”，不是有真值 HR 的画质分数；"
                  "sharpness/noise 只是无参考信号统计，锐不等于真实。详见 JSON 的 protocol 与最终人工报告。", ""]
    with open(bench["artifacts"]["auto_table"], "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    print("JSON:", bench["artifacts"]["json"])
    print("TABLE:", bench["artifacts"]["auto_table"])
    print("elapsed %.1fs" % bench["elapsed_sec"])
    return bench


def main():
    ap = argparse.ArgumentParser(description="Real-ESRGAN vs SwinIR/SPAN 同输入 CPU 超分对照")
    ap.add_argument("--db", default=PE.DEFAULT_DB)
    ap.add_argument("--photo-id", type=int, default=DEFAULT_PHOTO_ID)
    ap.add_argument("--out-dir", required=False, default=None, help="证据输出目录（强烈建议显式指定）")
    ap.add_argument("--prefix", default="p4_", help="输出文件前缀（默认 p4_）")
    ap.add_argument("--threads", type=int, default=4, help="所有模型统一的 CPU 线程数（默认 4）")
    ap.add_argument("--runs", type=int, default=2, help="每 (模型, patch) 计时次数（默认 2）")
    ap.add_argument("--warmup", type=int, default=1)
    ap.add_argument("--only", default=None, help="只跑这些模型：x4v3,x4plus,swinir_m_x4,span_x4_nomosuni")
    ap.add_argument("--skip", default=None, help="跳过这些模型（逗号分隔）")
    ap.add_argument("--download", action="store_true", help="先下载/校验 spandrel 权重")
    ap.add_argument("--download-only", action="store_true", help="只下载/校验 spandrel 权重后退出")
    ap.add_argument("--patches-json", default=None, help="自定义 patches JSON（默认是 21276 的 4 个 ROI）")
    ap.add_argument("--attempts-json", default=None, help="把下载尝试记录 JSON 嵌入最终 benchmark JSON")
    ap.add_argument("--extra-model", action="append", default=[], help="额外 spandrel 权重：name=/path.pth（可重复）")
    a = ap.parse_args()
    if a.download_only:
        ensure_spandrel_weights()
        return
    if int(a.photo_id) != DEFAULT_PHOTO_ID and not a.patches_json:
        ap.error("DEFAULT_PATCHES 只适用于 photo %d；--photo-id=%s 需要同时给 --patches-json"
                 % (DEFAULT_PHOTO_ID, a.photo_id))
    if not a.out_dir:
        ap.error("必须显式指定 --out-dir（证据/图片输出目录）")
    run_bench(a)


if __name__ == "__main__":
    main()

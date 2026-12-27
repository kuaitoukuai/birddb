# -*- coding: utf-8 -*-
"""photo_enhance.py —— 鸟片库的非破坏性后期增强（v3.7.0）

设计原则
--------
1. **原件不动**：只读原图/RAW 内嵌预览，成片写到 enhanced/<photo_id>/，并登记到 enhancements 表。
2. **识别与后期分流**：增强成片不写回 photos 的任何评分/物种字段，不参与 AI 鉴定；
   避免生成式超分臆造出的羽纹反过来污染物种判断。
3. **默认只做保真后期**：自然曝光补偿（提暗部、保护高光）+ 高 ISO 亮度降噪 +
   温和局部对比度 + 阈值 USM。参数自动、可复现，不改变鸟种颜色。
4. **超分是可选步骤**：Real-ESRGAN 两个官方权重按需加载；默认 compact(SRVGGNet)，
   也可 x4plus(RRDBNet)。只建议用于小尺寸鸟片做展示/打印，不用于鉴定依据。

常用命令
--------
    python photo_enhance.py run --id 17879
    python photo_enhance.py run --ids 17879,17163 --profile natural
    python photo_enhance.py run --id 123 --sr x4v3 --sr-max-input 768
    python photo_enhance.py run --id 21276 --sr x4plus --device auto --sr-max-input 768
    python photo_enhance.py showcase --ids 21276,15597 --out-dir <目录>  # 重点片：x4plus 成片 + 对照拼图 + 报告
    python photo_enhance.py list --id 17879
    python photo_enhance.py stats
    python photo_enhance.py models
    python photo_enhance.py download-models

设备选择（--device auto|cpu|cuda）
----------------------------------
auto：有可用 CUDA 时用 GPU，否则 CPU；cpu 强制 CPU；cuda 强制 GPU（无 CUDA 时明确报错）。
权重总是先读到 CPU 再搬到目标设备；tensor 随模型设备搬运，结果统一回 CPU。
CUDA 显存不足时给出可操作的中文提示（降 --sr-max-input / --tile 或改 --device cpu），不静默吞错。

API（viewer 调用）
-------------------
    enhance_photo(db, photo_id, kind="crop", profile="natural", ...) -> dict
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sqlite3
import sys
import time
from datetime import datetime

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
ENH_DIR = os.path.join(HERE, "enhanced")
MODELS_DIR = os.path.join(HERE, "_external", "realesrgan")

ENGINE = "birddb-photo-enhance"
ENGINE_VERSION = "1.0.0"
PROFILES = ("natural", "detail", "none")
SR_MODELS = ("none", "x4v3", "x4plus")
SR_SCALE = 4
DEVICE_CHOICES = ("auto", "cpu", "cuda")

# 官方权重；下载镜像只用于拿不到 github release 的网络，下载后都会做 SHA-256 校验。
# 来源：https://github.com/xinntao/Real-ESRGAN/releases/tag/v0.2.5.0 与 v0.1.0
WEIGHTS = {
    "x4v3": {
        "file": "realesr-general-x4v3.pth",
        "urls": [
            "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
            "https://gh-proxy.com/https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth",
        ],
        "sha256": "8dc7edb9ac80ccdc30c3a5dca6616509367f05fbc184ad95b731f05bece96292",
        "bytes": 4885111,
        "label": "Real-ESRGAN general x4v3 (compact SRVGGNet, CPU 友好)",
    },
    "x4plus": {
        "file": "RealESRGAN_x4plus.pth",
        "urls": [
            "https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
            "https://hf-mirror.com/ai-forever/Real-ESRGAN/resolve/main/RealESRGAN_x4.pth",
        ],
        "sha256": "aa00f09ad753d88576b21ed977e97d634976377031b178acc3b5b238df463400",
        "bytes": 67040989,
        "label": "Real-ESRGAN x4plus (RRDBNet 23 blocks, 质量优先/CPU 慢)",
    },
}

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS enhancements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id      INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    engine_version TEXT NOT NULL,
    mode          TEXT NOT NULL,          -- finish | finish+sr | sr
    profile       TEXT,                   -- natural | detail | none
    kind          TEXT NOT NULL,          -- crop | full
    pad           REAL,
    sr_model      TEXT,                   -- NULL / x4v3 / x4plus
    sr_scale      INTEGER DEFAULT 1,
    sr_max_input  INTEGER,
    sr_was_downscaled INTEGER DEFAULT 0,
    src_sha256    TEXT,
    src_path      TEXT,
    width_before  INTEGER,
    height_before INTEGER,
    out_path      TEXT NOT NULL,
    width         INTEGER NOT NULL,
    height        INTEGER NOT NULL,
    bytes         INTEGER NOT NULL,
    cache_key     TEXT NOT NULL UNIQUE,
    params_json   TEXT,
    metrics_json  TEXT,
    elapsed_ms    INTEGER,
    created_by    TEXT DEFAULT 'cli',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_enh_photo ON enhancements(photo_id, id DESC);
CREATE INDEX IF NOT EXISTS ix_enh_created ON enhancements(created_at);
"""


# ============================== 基础 ==============================

def _now():
    return datetime.now().isoformat(timespec="seconds")


def ensure_schema(con):
    """幂等建表。正式启动时 birddb.connect 也会创建同一张表。"""
    con.executescript(SCHEMA_SQL)


def _json_load(s, default):
    if not s:
        return default
    try:
        return json.loads(s)
    except Exception:
        return default


def _sha256_file(path, limit_bytes=None):
    h = hashlib.sha256()
    left = limit_bytes
    with open(path, "rb") as f:
        while True:
            n = 1024 * 1024 if left is None else min(1024 * 1024, left)
            if n <= 0:
                break
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def image_metrics(img):
    """成片/原片对比用的轻量客观指标（全分辨率，不替代 TOPIQ/人工审美）。"""
    import cv2
    import numpy as np
    if img is None or getattr(img, "size", 0) == 0:
        raise ValueError("empty image")
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lap = cv2.Laplacian(g, cv2.CV_32F, ksize=3)
    mad = float(np.median(np.abs(lap - np.median(lap))) * 1.4826)
    return {
        "width": int(img.shape[1]), "height": int(img.shape[0]),
        "brightness": round(float(g.mean()), 2),
        "median": round(float(np.median(g)), 2),
        "clip_hi": round(float((g >= 250).mean()), 5),
        "clip_lo": round(float((g <= 5).mean()), 5),
        "contrast": round(float(g.std()), 2),
        "noise": round(mad, 3),
        "sharpness": round(float(lap.var()), 2),
    }


# ============================== 保真后期 ==============================

def _denoise_h(denoise, iso, median_l):
    if denoise in (None, "auto"):
        if iso and iso >= 3200:
            return 1.8 + min(3.2, math.log2(max(1.0, iso / 1600.0)) * 1.6)
        # 无 EXIF 的暗片给很轻的降噪
        if (not iso) and median_l < 80:
            return 1.2
        return 0.0
    if str(denoise).lower() in ("off", "0", "none"):
        return 0.0
    return max(0.0, min(12.0, float(denoise)))


def finish_image(img, iso=0, profile="natural", denoise="auto", target=108.0,
                 exposure_ev=0.0):
    """保真后期：返回 (BGR uint8, params dict)。不调用生成模型。

    - 曝光：只对偏暗照片按中位亮度做 gamma 提亮；高光已多或已偏亮时只轻微提亮，
      不会为了追目标亮度把原本正常的亮片压暗。
    - 白平衡：故意不做灰世界自动校色（绿背景/彩色羽毛会诱发严重偏色）。
    - 降噪：只作用于 Lab 的 L 亮度通道，尽量避免羽毛被彩噪涂抹。
    - 对比/锐化：CLAHE 混合 + 阈值 USM，强度有上限，防止白边和 HDR 味。
    """
    import cv2
    import numpy as np
    if profile not in PROFILES:
        raise ValueError("profile must be one of %s" % (PROFILES,))
    if img is None or img.size == 0:
        raise ValueError("无法解码图像")
    if profile == "none":
        return img.copy(), {"profile": "none", "gamma": 1.0, "denoise_h": 0.0}
    detail = profile == "detail"
    t0 = time.time()
    iso = float(iso or 0)
    target = max(60.0, min(170.0, float(target) * (2.0 ** (float(exposure_ev) / 2.2))))

    lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
    L = lab[:, :, 0]
    p50_raw = float(np.percentile(L, 50))
    h = _denoise_h(denoise, iso, p50_raw)
    if detail and h:
        h *= 0.8
    denoise_ms = 0
    denoise_used = 0.0
    if h > 0.05:
        t1 = time.time()
        hw = max(3, int(round(h)))
        # fastNlMeansDenoising 在 8-bit 灰度 L 上很快；随后少量双边滤波压彩色残噪。
        L = cv2.fastNlMeansDenoising(L, None, h, hw, 21)
        L = cv2.addWeighted(L, 0.82, cv2.bilateralFilter(L, 5, 12, 3), 0.18, 0)
        denoise_used = h
        denoise_ms = int((time.time() - t1) * 1000)

    p2, p50, p90, p98 = np.percentile(L, [2, 50, 90, 98])
    gamma = 1.0
    if p50 < target:
        gamma = math.log(target / 255.0) / math.log(max(float(p50), 5.0) / 255.0)
        gamma = max(0.68, min(1.0, gamma))
    if p90 > 198 or p98 > 242:
        gamma = max(gamma, 0.97)
    if p50 > 205:
        gamma = min(1.10, math.log(max(10.0, p50 - 12.0) / 255.0) / math.log(p50 / 255.0))
    lut = np.array([((i / 255.0) ** gamma) * 255.0 for i in range(256)], dtype=np.float32)
    Lg = np.clip(lut[L], 0, 255).astype(np.uint8)

    clip = 1.35 if detail else 1.20
    clahe = cv2.createCLAHE(clipLimit=clip, tileGridSize=(8, 8))
    lc = clahe.apply(Lg)
    alpha = 0.38 if detail else 0.24
    L2 = cv2.addWeighted(Lg, 1.0 - alpha, lc, alpha, 0)

    sigma = 1.25 if detail else 1.05
    amount = 0.55 if detail else 0.38
    blur = cv2.GaussianBlur(L2, (0, 0), sigma)
    diff = L2.astype(np.float32) - blur.astype(np.float32)
    diff[np.abs(diff) < 2.0] = 0
    L3 = np.clip(L2.astype(np.float32) + amount * diff, 0, 255).astype(np.uint8)
    lab[:, :, 0] = L3
    out = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
    return out, {
        "profile": profile,
        "gamma": round(gamma, 4),
        "target_luma": round(target, 1),
        "denoise_h": round(denoise_used, 2),
        "denoise_ms": denoise_ms,
        "clip_limit": clip,
        "local_contrast_alpha": alpha,
        "usm_sigma": sigma,
        "usm_amount": amount,
        "luma_p50_before": round(float(p50_raw), 1),
        "luma_p50_after_tone": round(float(np.median(L2)), 1),
        "finish_ms": int((time.time() - t0) * 1000),
    }


# ============================== 裁切 / 编解码 ==============================

def prepared_crop(img, row, kind="crop", pad=0.15):
    """按检测框在预览图上裁切；返回 (crop, roi dict)。框坐标与原图尺寸成比例。"""
    import numpy as np
    h, w = img.shape[:2]
    if kind == "full":
        return img, {"x": 0, "y": 0, "w": int(w), "h": int(h)}
    raw_box = row["box"] if isinstance(row, sqlite3.Row) else row.get("box")
    W = row["W"] if isinstance(row, sqlite3.Row) else row.get("W")
    H = row["H"] if isinstance(row, sqlite3.Row) else row.get("H")
    coords = []
    if raw_box:
        try:
            coords = [float(v) for v in json.loads(raw_box)]
        except Exception:
            coords = []
    if len(coords) == 4:
        x1, y1, x2, y2 = coords
        sx = (w / float(W)) if (W and w) else 1.0
        sy = (h / float(H)) if (H and h) else 1.0
        x1, x2, y1, y2 = x1 * sx, x2 * sx, y1 * sy, y2 * sy
        px, py = (x2 - x1) * pad, (y2 - y1) * pad
        X1, Y1 = max(0, int(math.floor(x1 - px))), max(0, int(math.floor(y1 - py)))
        X2, Y2 = min(w, int(math.ceil(x2 + px))), min(h, int(math.ceil(y2 + py)))
        if X2 - X1 >= 8 and Y2 - Y1 >= 8:
            out = np.ascontiguousarray(img[Y1:Y2, X1:X2])
            return out, {"x": int(X1), "y": int(Y1), "w": int(X2 - X1), "h": int(Y2 - Y1)}
    return img, {"x": 0, "y": 0, "w": int(w), "h": int(h)}


def decode_photo(row):
    """RAW 读内嵌 JPEG 预览（原项目已有逻辑），JPG/PNG 直接解码。"""
    import birddb
    import cv2
    import numpy as np
    ext = (row["ext"] or os.path.splitext(row["path"])[1] or "").lower()
    t = time.time()
    if ext in birddb.RAW_EXT:
        img = birddb.load_preview(row["path"], ext)
    else:
        buf = np.fromfile(row["path"], dtype=np.uint8)
        img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if img is None or img.size == 0:
        raise RuntimeError("无法解码：%s" % row["path"])
    return img, int((time.time() - t) * 1000)


# ============================== Real-ESRGAN 可选超分 ==============================

def _build_model(kind):
    import torch
    import torch.nn as nn

    class SRVGGNetCompact(nn.Module):
        """Real-ESRGAN 官方 compact general x4v3 网络（weights_only 加载，不依赖 basicsr）。"""
        def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_conv=32, upscale=4):
            super().__init__()
            self.upscale = upscale
            body = nn.ModuleList()
            body.append(nn.Conv2d(num_in_ch, num_feat, 3, 1, 1))
            body.append(nn.PReLU(num_parameters=num_feat))
            for _ in range(num_conv):
                body.append(nn.Conv2d(num_feat, num_feat, 3, 1, 1))
                body.append(nn.PReLU(num_parameters=num_feat))
            body.append(nn.Conv2d(num_feat, num_out_ch * upscale * upscale, 3, 1, 1))
            self.body = body
            self.upsampler = nn.PixelShuffle(upscale)

        def forward(self, x):
            out = x
            for layer in self.body:
                out = layer(out)
            out = self.upsampler(out)
            return out + nn.functional.interpolate(x, scale_factor=self.upscale, mode="nearest")

    if kind == "x4v3":
        return SRVGGNetCompact()

    class ResidualDenseBlock(nn.Module):
        def __init__(self, nf=64, gc=32):
            super().__init__()
            self.conv1 = nn.Conv2d(nf, gc, 3, 1, 1)
            self.conv2 = nn.Conv2d(nf + gc, gc, 3, 1, 1)
            self.conv3 = nn.Conv2d(nf + 2 * gc, gc, 3, 1, 1)
            self.conv4 = nn.Conv2d(nf + 3 * gc, gc, 3, 1, 1)
            self.conv5 = nn.Conv2d(nf + 4 * gc, nf, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

        def forward(self, x):
            x1 = self.lrelu(self.conv1(x))
            x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
            x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
            x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
            x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
            return x5 * 0.2 + x

    class RRDB(nn.Module):
        def __init__(self, nf=64, gc=32):
            super().__init__()
            self.rdb1 = ResidualDenseBlock(nf, gc)
            self.rdb2 = ResidualDenseBlock(nf, gc)
            self.rdb3 = ResidualDenseBlock(nf, gc)

        def forward(self, x):
            out = self.rdb3(self.rdb2(self.rdb1(x)))
            return out * 0.2 + x

    class RRDBNet(nn.Module):
        def __init__(self, num_in_ch=3, num_out_ch=3, num_feat=64, num_block=23, num_grow_ch=32):
            super().__init__()
            self.conv_first = nn.Conv2d(num_in_ch, num_feat, 3, 1, 1)
            self.body = nn.Sequential(*[RRDB(num_feat, num_grow_ch) for _ in range(num_block)])
            self.conv_body = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_up1 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_up2 = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_hr = nn.Conv2d(num_feat, num_feat, 3, 1, 1)
            self.conv_last = nn.Conv2d(num_feat, num_out_ch, 3, 1, 1)
            self.lrelu = nn.LeakyReLU(negative_slope=0.2, inplace=True)

        def forward(self, x):
            feat = self.conv_first(x)
            feat = feat + self.conv_body(self.body(feat))
            feat = self.lrelu(self.conv_up1(nn.functional.interpolate(feat, scale_factor=2, mode="nearest")))
            feat = self.lrelu(self.conv_up2(nn.functional.interpolate(feat, scale_factor=2, mode="nearest")))
            return self.conv_last(self.lrelu(self.conv_hr(feat)))

    return RRDBNet()


def _model_file(kind):
    if kind not in WEIGHTS:
        raise ValueError("unknown super-resolution model: %s" % kind)
    return os.path.join(MODELS_DIR, WEIGHTS[kind]["file"])


def model_status(kind=None):
    kinds = [kind] if kind else list(WEIGHTS)
    out = {}
    for k in kinds:
        p = _model_file(k)
        exists = os.path.isfile(p)
        ok = False
        if exists:
            try:
                ok = _sha256_file(p) == WEIGHTS[k]["sha256"]
            except OSError:
                ok = False
        out[k] = {"path": p, "exists": exists, "sha256_ok": ok, "bytes": os.path.getsize(p) if exists else 0,
                  "label": WEIGHTS[k]["label"], "download_url": WEIGHTS[k]["urls"][0]}
    return out


def download_models(kind=None, verbose=True):
    import requests
    kinds = [kind] if kind else list(WEIGHTS)
    os.makedirs(MODELS_DIR, exist_ok=True)
    for k in kinds:
        p = _model_file(k)
        if os.path.isfile(p) and _sha256_file(p) == WEIGHTS[k]["sha256"]:
            if verbose:
                print("✓ %s 已存在且 SHA-256 正确：%s" % (k, p))
            continue
        last_err = None
        for url in WEIGHTS[k]["urls"]:
            try:
                if verbose:
                    print("下载 %s ← %s" % (k, url), flush=True)
                tmp = p + ".part"
                with requests.get(url, stream=True, timeout=(15, 180)) as r:
                    r.raise_for_status()
                    with open(tmp, "wb") as f:
                        for chunk in r.iter_content(1024 * 1024):
                            if chunk:
                                f.write(chunk)
                got = _sha256_file(tmp)
                if got != WEIGHTS[k]["sha256"]:
                    raise RuntimeError("SHA-256 不符：%s" % got)
                os.replace(tmp, p)
                if verbose:
                    print("✓ %s 下载完成，%d bytes" % (k, os.path.getsize(p)))
                last_err = None
                break
            except Exception as e:
                last_err = e
                if verbose:
                    print("  该源失败：%s: %s" % (type(e).__name__, str(e)[:140]))
        if last_err is not None:
            raise RuntimeError("下载 %s 失败：%s" % (k, last_err))


def resolve_device(device="auto"):
    """把 auto/cpu/cuda 解析为实际使用的设备字符串（'cpu' 或 'cuda'）。

    - auto：torch.cuda.is_available() 为真用 'cuda'，否则 'cpu'；
    - cpu：总是 'cpu'；
    - cuda：强制 GPU；当前 torch 没有可用 CUDA 时抛 RuntimeError（不静默回退）。
    只决定设备，不加载权重、不分配显存。
    """
    d = "auto" if device is None else str(device).strip().lower()
    if d not in DEVICE_CHOICES:
        raise ValueError("device must be one of %s (got %r)" % (DEVICE_CHOICES, device))
    if d == "cpu":
        return "cpu"
    import torch
    if torch.cuda.is_available():
        return "cuda"
    if d == "cuda":
        raise RuntimeError(
            "请求了 --device cuda，但当前 torch 没有可用 CUDA（torch=%s, torch.version.cuda=%s）。"
            "请改用 --device cpu 或 --device auto；auto 在无 CUDA 的本机会走 CPU。"
            % (getattr(torch, "__version__", "?"), getattr(getattr(torch, "version", None), "cuda", None)))
    return "cpu"


def _is_cuda_oom(exc):
    """是否为 CUDA 显存不足（PyTorch 专用异常或带 out of memory 的 RuntimeError）。"""
    import torch
    oom_cls = getattr(getattr(torch, "cuda", None), "OutOfMemoryError", None) or getattr(torch, "OutOfMemoryError", None)
    if oom_cls is not None and isinstance(exc, oom_cls):
        return True
    return "out of memory" in str(exc).lower()


def oom_message(exc, tile=None, tile_pad=None, shape=None):
    """CUDA 显存不足时的可操作提示（CLI 会连同原始异常打印）。"""
    parts = []
    if shape is not None and len(shape) >= 2:
        parts.append("输入 %dx%d" % (int(shape[1]), int(shape[0])))
    if tile is not None:
        parts.append("tile=%s, tile_pad=%s" % (tile, tile_pad))
    ctx = "，".join(parts)
    first = (str(exc).splitlines() or [""])[0][:240]
    return ("CUDA 显存不足（%s）。建议：降低 --sr-max-input（如 512/384）、减小 --tile（如 128）、"
            "关闭其他占用 GPU 的程序，或改用 --device cpu（慢但稳）。原始错误：%s" % (ctx, first))


def load_sr_model(kind, threads=None, tile=256, tile_pad=16, device="auto"):
    """返回 (model, device)。device 为实际生效的 'cpu' 或 'cuda'。

    只加载一次由调用方复用；不依赖 basicsr/realesrgan 包。权重始终先 torch.load 到 CPU，
    再按 resolve_device(device) 搬到目标设备；不传 device 的旧调用 = auto（无 CUDA 即 CPU）。
    """
    import torch
    if tile < 32 or tile_pad < 0 or tile_pad * 2 >= tile:
        raise ValueError("tile 必须 >= 64 且 tile_pad*2 < tile")
    dev = resolve_device(device)
    p = _model_file(kind)
    if not os.path.isfile(p):
        raise FileNotFoundError("缺少超分权重 %s；先运行 python photo_enhance.py download-models" % p)
    if _sha256_file(p) != WEIGHTS[kind]["sha256"]:
        raise RuntimeError("超分权重 SHA-256 不符，请删除后重新下载：%s" % p)
    if threads is None:
        threads = min(6, max(1, os.cpu_count() or 4))
    torch.set_num_threads(int(threads))
    ck = torch.load(p, map_location="cpu", weights_only=True)
    if isinstance(ck, dict) and "params_ema" in ck:
        sd = ck["params_ema"]
    elif isinstance(ck, dict) and "params" in ck:
        sd = ck["params"]
    else:
        sd = ck
    model = _build_model(kind)
    model.load_state_dict(sd, strict=True)
    try:
        model = model.to(torch.device(dev))
    except Exception as e:
        if dev == "cuda" and _is_cuda_oom(e):
            raise RuntimeError(oom_message(e)) from e
        raise
    model.eval()
    return model, dev


def super_resolve(img, kind="x4v3", threads=None, tile=256, tile_pad=16, model=None, device="auto"):
    """把 BGR uint8 超分 4x；分块带上下文 pad，避免大图爆内存。返回 BGR uint8。

    device：auto/cpu/cuda（见 resolve_device）。传入已加载 model 时默认沿用模型所在设备，
    显式 device 与模型设备不同则先把模型搬过去。模型/tensor 都在目标设备上推理，
    裁剪后的结果统一 .cpu().numpy()；CPU 路径的数值/顺序与旧版一致。
    CUDA OOM 会转为带调参建议的 RuntimeError（不静默吞错、不自动偷偷换 CPU）。
    """
    import torch
    import cv2
    import numpy as np
    want = "auto" if device is None else str(device).strip().lower()
    if want not in DEVICE_CHOICES:
        raise ValueError("device must be one of %s (got %r)" % (DEVICE_CHOICES, device))
    if model is None:
        model, dev_type = load_sr_model(kind, threads=threads, tile=tile, tile_pad=tile_pad, device=want)
    else:
        try:
            cur = next(model.parameters()).device
        except StopIteration:
            cur = torch.device("cpu")
        if want == "auto" or want == cur.type:
            dev_type = cur.type
        else:
            dev_type = resolve_device(want)
            if dev_type != cur.type:
                try:
                    model = model.to(torch.device(dev_type))
                except Exception as e:
                    if dev_type == "cuda" and _is_cuda_oom(e):
                        raise RuntimeError(oom_message(e)) from e
                    raise
    dev = torch.device(dev_type)
    h, w = img.shape[:2]
    out = np.empty((h * SR_SCALE, w * SR_SCALE, 3), dtype=np.uint8)
    rgb_all = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    try:
        with torch.inference_mode():
            for y in range(0, h, tile):
                for x in range(0, w, tile):
                    y_end, x_end = min(h, y + tile), min(w, x + tile)
                    y0, x0 = max(0, y - tile_pad), max(0, x - tile_pad)
                    y1, x1 = min(h, y_end + tile_pad), min(w, x_end + tile_pad)
                    patch = rgb_all[y0:y1, x0:x1]
                    ten = torch.from_numpy(np.ascontiguousarray(patch)).permute(2, 0, 1).float().div_(255.0).unsqueeze(0).to(dev)
                    result = model(ten)[0].clamp_(0.0, 1.0)
                    cy, cx = (y - y0) * SR_SCALE, (x - x0) * SR_SCALE
                    ch, cw = (y_end - y) * SR_SCALE, (x_end - x) * SR_SCALE
                    core = result[:, cy:cy + ch, cx:cx + cw].permute(1, 2, 0).mul_(255.0).add_(0.5).byte().cpu().numpy()
                    out[y * SR_SCALE:y_end * SR_SCALE, x * SR_SCALE:x_end * SR_SCALE] = cv2.cvtColor(core, cv2.COLOR_RGB2BGR)
    except Exception as e:
        if dev_type == "cuda" and _is_cuda_oom(e):
            try:
                torch.cuda.empty_cache()
            except Exception:
                pass
            raise RuntimeError(oom_message(e, tile=tile, tile_pad=tile_pad, shape=img.shape)) from e
        raise
    return out


# ============================== DB 与入口 ==============================

def _row_dict(row):
    return {k: row[k] for k in row.keys()}


def _cache_key(photo, kind, pad, profile, denoise, target, exposure_ev, sr, sr_max_input, sr_device=None):
    """sr_device='cuda' 单独成键（GPU/CPU 浮点可能差 1 LSB）；'cpu' 不加字段，保持旧 CPU 缓存命中。"""
    w = WEIGHTS.get(sr, {}) if sr != "none" else {}
    base = {
        "engine": ENGINE_VERSION, "photo": int(photo["id"]),
        "src_sha256": photo["sha256"] or "", "src_mtime": photo["mtime"],
        "kind": kind, "pad": round(float(pad), 4), "profile": profile,
        "denoise": str(denoise), "target": float(target), "exposure_ev": float(exposure_ev),
        "sr": sr, "sr_scale": SR_SCALE if sr != "none" else 1,
        "sr_weight_sha256": w.get("sha256", ""), "sr_max_input": int(sr_max_input),
    }
    if sr != "none" and sr_device == "cuda":
        base["sr_device"] = "cuda"
    return hashlib.sha1(json.dumps(base, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def enhance_photo(db, photo_id, kind="crop", profile="natural", pad=0.15,
                  denoise="auto", target=108.0, exposure_ev=0.0,
                  sr="none", sr_max_input=768, tile=256, tile_pad=16,
                  threads=None, created_by="cli", force=False, verbose=False,
                  device="auto"):
    """处理一张照片并登记 enhancements；返回 dict（缓存命中时 cached=True）。

    不修改 photos、labels、任何 AI 字段；输出是独立派生文件。
    `sr_max_input>0` 且当前成片最长边大于它时，会先用 INTER_AREA 缩到该上限再 4x。
    device=auto/cpu/cuda 只影响超分步骤（见 resolve_device）；CPU 结果/缓存键与旧版一致。
    """
    import cv2
    if kind not in ("crop", "full"):
        raise ValueError("kind must be crop or full")
    if profile not in PROFILES:
        raise ValueError("profile must be one of %s" % (PROFILES,))
    if sr not in SR_MODELS:
        raise ValueError("sr must be one of %s" % (SR_MODELS,))
    pad = max(0.0, min(3.0, float(pad)))
    dev_req = "auto" if device is None else str(device).strip().lower()
    if dev_req not in DEVICE_CHOICES:
        raise ValueError("device must be one of %s (got %r)" % (DEVICE_CHOICES, device))
    sr_dev = resolve_device(dev_req) if sr != "none" else None
    con = sqlite3.connect(db, timeout=60)
    con.row_factory = sqlite3.Row
    try:
        ensure_schema(con)
        photo = con.execute("SELECT * FROM photos WHERE id=?", (int(photo_id),)).fetchone()
        if not photo:
            raise ValueError("photo id 不存在：%s" % photo_id)
        if not photo["online"]:
            raise ValueError("源文件已失效（online=0）")
        if not os.path.isfile(photo["path"]):
            raise FileNotFoundError("源文件不存在：%s" % photo["path"])
        key = _cache_key(photo, kind, pad, profile, denoise, target, exposure_ev, sr, sr_max_input, sr_dev)
        if not force:
            old = con.execute("SELECT * FROM enhancements WHERE cache_key=?", (key,)).fetchone()
            if old and os.path.isfile(old["out_path"]):
                d = _row_dict(old)
                d["cached"] = True
                return d

        t0 = time.time()
        img, decode_ms = decode_photo(photo)
        crop, roi = prepared_crop(img, photo, kind=kind, pad=pad)
        before = image_metrics(crop)
        finished, finfo = finish_image(crop, iso=photo["iso"] or 0, profile=profile,
                                       denoise=denoise, target=target, exposure_ev=exposure_ev)
        sr_ms = 0
        sr_downscaled = 0
        out = finished
        if sr != "none":
            t_sr = time.time()
            if sr_max_input and max(out.shape[:2]) > int(sr_max_input):
                h, w = out.shape[:2]
                sc = float(sr_max_input) / float(max(h, w))
                out = cv2.resize(out, (max(1, int(round(w * sc))), max(1, int(round(h * sc)))),
                                 interpolation=cv2.INTER_AREA)
                sr_downscaled = 1
            out = super_resolve(out, kind=sr, threads=threads, tile=tile, tile_pad=tile_pad, device=sr_dev)
            sr_ms = int((time.time() - t_sr) * 1000)
        after = image_metrics(out)

        mode = ("sr" if profile == "none" else "finish+sr") if sr != "none" else "finish"
        suffix = "_" + sr + "_x%d" % SR_SCALE if sr != "none" else ""
        pdir = os.path.join(ENH_DIR, str(int(photo_id)))
        os.makedirs(pdir, exist_ok=True)
        out_path = os.path.abspath(os.path.join(pdir, "%d_%s_%s%s_%s.jpg" % (int(photo_id), kind, profile, suffix, key[:10])))
        q = 95
        params = {"engine": ENGINE, "engine_version": ENGINE_VERSION, "roi": roi, "finish": finfo,
                  "sr_model": sr, "sr_scale": SR_SCALE if sr != "none" else 1,
                  "sr_device": sr_dev,
                  "sr_downscaled_input": bool(sr_downscaled), "sr_ms": sr_ms,
                  "decode_ms": decode_ms, "jpeg_quality": q}
        ok, buf = cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, q])
        if not ok:
            raise RuntimeError("JPEG 编码失败")
        buf.tofile(out_path)
        elapsed_ms = int((time.time() - t0) * 1000)
        metrics = {"before": before, "after": after, "roi": roi}
        try:
            con.execute("""INSERT INTO enhancements(
                photo_id,engine_version,mode,profile,kind,pad,sr_model,sr_scale,sr_max_input,
                sr_was_downscaled,src_sha256,src_path,width_before,height_before,
                out_path,width,height,bytes,cache_key,params_json,metrics_json,elapsed_ms,
                created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (int(photo_id), ENGINE_VERSION, mode, profile, kind, pad, None if sr == "none" else sr,
                         1 if sr == "none" else SR_SCALE, int(sr_max_input), sr_downscaled,
                         photo["sha256"], photo["path"], int(out.shape[1]), int(out.shape[0]),
                         out_path, int(out.shape[1]), int(out.shape[0]), os.path.getsize(out_path), key,
                         json.dumps(params, ensure_ascii=False), json.dumps(metrics, ensure_ascii=False),
                         elapsed_ms, created_by, _now()))
            con.commit()
        except sqlite3.IntegrityError:
            con.rollback()
            row = con.execute("SELECT * FROM enhancements WHERE cache_key=?", (key,)).fetchone()
            if row:
                d = _row_dict(row)
                d["cached"] = True
                return d
            raise
        eid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        row = con.execute("SELECT * FROM enhancements WHERE id=?", (eid,)).fetchone()
        d = _row_dict(row)
        d["cached"] = False
        if verbose:
            print("  #%s photo=%s %s → %s (%dx%d, %.0f ms)%s" % (
                d["id"], photo_id, mode, os.path.basename(out_path), d["width"], d["height"],
                elapsed_ms, " [缓存]" if d["cached"] else ""))
        return d
    finally:
        con.close()


def list_enhancements(db, photo_id=None, limit=30):
    """只读查询成片列表：不建表、不写库（/api/detail 每次都会调用它）。

    旧实现每次 sqlite3.connect(读写) + ensure_schema（DDL 写事务）约 2.5ms/次；
    这里用 mode=ro 打开（不拿写锁，不执行 ensure_schema）。老库还没有
    enhancements 表时返回 []（与旧行为一致）；sqlite3.OperationalError 均按空列表处理。
    """
    from pathlib import Path
    con = None
    try:
        con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        if photo_id:
            rows = con.execute("SELECT * FROM enhancements WHERE photo_id=? ORDER BY id DESC", (int(photo_id),)).fetchall()
        else:
            rows = con.execute("SELECT * FROM enhancements ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [_row_dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        if con is not None:
            con.close()


def stats(db):
    con = sqlite3.connect(db, timeout=30)
    con.row_factory = sqlite3.Row
    try:
        ensure_schema(con)
        total = con.execute("SELECT COUNT(*) FROM enhancements").fetchone()[0]
        photos = con.execute("SELECT COUNT(DISTINCT photo_id) FROM enhancements").fetchone()[0]
        by_mode = {r[0]: r[1] for r in con.execute("SELECT mode,COUNT(*) FROM enhancements GROUP BY mode")}
        rows = con.execute("SELECT metrics_json,elapsed_ms FROM enhancements").fetchall()
    finally:
        con.close()
    b = a = n = 0.0
    before_med = after_med = noise_b = noise_a = clip_b = clip_a = 0.0
    times = []
    for r in rows:
        m = _json_load(r["metrics_json"], {})
        x, y = m.get("before"), m.get("after")
        if x and y:
            n += 1
            before_med += x["median"]; after_med += y["median"]
            noise_b += x["noise"]; noise_a += y["noise"]
            clip_b += x["clip_hi"]; clip_a += y["clip_hi"]
        if r["elapsed_ms"] is not None:
            times.append(r["elapsed_ms"])
    return {"records": total, "photos": photos, "by_mode": by_mode,
            "measured": int(n),
            "avg_median_before": round(before_med / n, 1) if n else None,
            "avg_median_after": round(after_med / n, 1) if n else None,
            "avg_noise_before": round(noise_b / n, 2) if n else None,
            "avg_noise_after": round(noise_a / n, 2) if n else None,
            "avg_clip_hi_before": round(clip_b / n, 5) if n else None,
            "avg_clip_hi_after": round(clip_a / n, 5) if n else None,
            "avg_elapsed_ms": round(sum(times) / len(times), 1) if times else None}


# ============================== 重点片 showcase（x4plus 精选 + 对照拼图） ==============================

def _imread_bgr(path):
    import cv2
    import numpy as np
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise RuntimeError("无法解码：%s" % path)
    return img


def _label_font(size):
    from PIL import ImageFont
    windir = os.environ.get("WINDIR") or "C:\\Windows"
    for name in ("msyh.ttc", "msyhbd.ttc", "simhei.ttf", "arial.ttf"):
        p = os.path.join(windir, "Fonts", name)
        if os.path.isfile(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def _pick_detail_xy(img, size=100, stride=10):
    """在 SR 输入图里挑细节窗口（拉普拉斯方差最大的 size×size），只决定拼图下排看哪一块。"""
    import cv2
    import numpy as np
    h, w = img.shape[:2]
    size = max(1, min(int(size), w, h))
    if w == size or h == size:
        return max(0, (w - size) // 2), max(0, (h - size) // 2)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.float32)
    lap = cv2.Laplacian(g, cv2.CV_32F, ksize=3)
    integ = cv2.integral(lap * lap)
    best = (-1.0, (w - size) // 2, (h - size) // 2)
    for y in range(0, h - size + 1, stride):
        for x in range(0, w - size + 1, stride):
            s = integ[y + size, x + size] - integ[y, x + size] - integ[y + size, x] + integ[y, x]
            if s > best[0]:
                best = (s, x, y)
    return int(best[1]), int(best[2])


def _write_showcase_sheet(path, title, panels, detail_xy, detail_size=100, panel_w=400):
    """写可读对照拼图。panels=[(label, BGR 4x 图)]；上排整图（同宽），下排 1:1 细节（同尺寸）。

    所有面板来自同一 SR 输入；x4 输出同尺寸。细节窗口由 detail_xy（SR 输入坐标）指定。
    """
    import cv2
    import numpy as np
    from PIL import Image, ImageDraw
    if not panels:
        raise ValueError("panels 为空")
    margin, gap, label_h, title_h = 16, 14, 26, 42
    cols = len(panels)
    ih, iw = panels[0][1].shape[:2]
    overview_h = max(1, int(round(ih * float(panel_w) / float(iw))))
    sheet_w = margin * 2 + cols * panel_w + (cols - 1) * gap
    y_ov = margin + title_h
    y_detail = y_ov + overview_h + label_h + gap + 10
    sheet_h = y_detail + panel_w + label_h + margin
    im = Image.new("RGB", (sheet_w, sheet_h), "white")
    dr = ImageDraw.Draw(im)
    f_title = _label_font(22)
    f_label = _label_font(17)
    dr.text((margin, margin + 4), title, fill=(20, 20, 20), font=f_title)
    dx, dy = int(detail_xy[0]), int(detail_xy[1])
    ds = max(1, int(detail_size))
    for i, (label, img) in enumerate(panels):
        x = margin + i * (panel_w + gap)
        ov = cv2.resize(img, (panel_w, overview_h), interpolation=cv2.INTER_AREA)
        im.paste(Image.fromarray(cv2.cvtColor(ov, cv2.COLOR_BGR2RGB)), (x, y_ov))
        dr.text((x, y_ov + overview_h + 4), label, fill=(30, 30, 30), font=f_label)
        det = img[dy * SR_SCALE:(dy + ds) * SR_SCALE, dx * SR_SCALE:(dx + ds) * SR_SCALE]
        if det.shape[0] != panel_w or det.shape[1] != panel_w:
            det = cv2.resize(det, (panel_w, panel_w), interpolation=cv2.INTER_AREA)
        im.paste(Image.fromarray(cv2.cvtColor(det, cv2.COLOR_BGR2RGB)), (x, y_detail))
        dr.text((x, y_detail + panel_w + 4), label + "  ·  1:1 detail", fill=(30, 30, 30), font=f_label)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if path.lower().endswith((".jpg", ".jpeg")):
        im.save(path, quality=93, subsampling=0)
    else:
        im.save(path)


def _safe_prefix(prefix, default="showcase"):
    """把输出文件名前缀清洗成纯文件名片段：不允许分隔符/上跳（../）与 Windows 非法字符。"""
    import re
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(prefix or ""))
    s = s.strip(" .")
    return s or default


def showcase_photos(db, ids, out_dir=None, sr="x4plus", device="auto", kind="crop",
                    profile="natural", pad=0.15, denoise="auto", target=108.0, exposure_ev=0.0,
                    sr_max_input=768, tile=256, tile_pad=16, threads=None, force=False,
                    compare=True, detail_size=100, detail_xy=None, prefix="p4_showcase",
                    verbose=True):
    """重点片流程：对 ids 生成 sr 成片（默认 x4plus）+ 整图/1:1 对照拼图 + Markdown/JSON 报告。

    对照栏：原片 Lanczos x4 / 原像素 nearest x4 /（可选）x4v3 / 目标模型。
    只新增 enhancements 与 out_dir 文件，不改 photos 的评分/物种字段，也不改原件。
    返回 {"items": [...], "report": md, "json": json, "sheets": [...]}。
    """
    if sr not in ("x4v3", "x4plus"):
        raise ValueError("showcase 的 sr 只能是 x4v3 或 x4plus（sr=none 没有可对照的超分）")
    import cv2
    ids = [int(x) for x in ids]
    if not ids:
        raise ValueError("showcase 至少需要一个 photo id")
    if out_dir is None:
        out_dir = os.path.join(ENH_DIR, "_showcase")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    prefix = _safe_prefix(prefix, default="p4_showcase")
    src = sqlite3.connect(db, timeout=30)
    src.row_factory = sqlite3.Row
    try:
        rows = {r["id"]: {"name": r["name"], "species": r["species_ai2"] or ""}
                for r in src.execute("SELECT id,name,species_ai2 FROM photos WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)}
    finally:
        src.close()
    if detail_size:
        detail_size = int(detail_size)

    items = []
    for pid in ids:
        common = dict(kind=kind, profile=profile, pad=pad, denoise=denoise, target=target,
                      exposure_ev=exposure_ev, sr_max_input=sr_max_input, tile=tile, tile_pad=tile_pad,
                      threads=threads, force=force, created_by="showcase")
        d_main = enhance_photo(db, pid, sr=sr, device=device, verbose=verbose, **common)
        d_nat = enhance_photo(db, pid, sr="none", **common)
        d_cmp = None
        if compare and sr != "x4v3":
            d_cmp = enhance_photo(db, pid, sr="x4v3", device=device, **common)
        nat = _imread_bgr(d_nat["out_path"])
        h0, w0 = nat.shape[:2]
        sr_input = nat
        if sr_max_input and max(h0, w0) > int(sr_max_input):
            sc = float(sr_max_input) / float(max(h0, w0))
            sr_input = cv2.resize(nat, (max(1, int(round(w0 * sc))), max(1, int(round(h0 * sc)))),
                                  interpolation=cv2.INTER_AREA)
        hi, wi = sr_input.shape[:2]
        up_lanczos = cv2.resize(sr_input, (wi * SR_SCALE, hi * SR_SCALE), interpolation=cv2.INTER_LANCZOS4)
        up_nearest = cv2.resize(sr_input, (wi * SR_SCALE, hi * SR_SCALE), interpolation=cv2.INTER_NEAREST)
        main_img = _imread_bgr(d_main["out_path"])
        if main_img.shape[:2] != (hi * SR_SCALE, wi * SR_SCALE):
            raise RuntimeError("成片尺寸与 SR 输入不一致：%s" % d_main["out_path"])
        panels = [("Original · Lanczos x4", up_lanczos),
                  ("Original pixels · nearest x4", up_nearest)]
        if d_cmp is not None:
            panels.append(("Real-ESRGAN x4v3 · %.1fs" % (_json_load(d_cmp["params_json"], {}).get("sr_ms", 0) / 1000.0),
                           _imread_bgr(d_cmp["out_path"])))
        panels.append(("Real-ESRGAN %s · %.1fs" % (sr, _json_load(d_main["params_json"], {}).get("sr_ms", 0) / 1000.0),
                       main_img))
        ds = max(1, min(int(detail_size or 100), wi, hi))
        if detail_xy is None:
            dxy = _pick_detail_xy(sr_input, ds)
        else:
            dxy = (max(0, min(wi - ds, int(detail_xy[0]))), max(0, min(hi - ds, int(detail_xy[1]))))
        sheet_name = "%s_%d_%s.jpg" % (prefix, pid, sr)
        sheet_path = os.path.join(out_dir, sheet_name)
        title = "photo #%d | %s | input %dx%d -> SR input %dx%d -> x4 %dx%d | detail %dx%d @ (%d,%d)" % (
            pid, sr, w0, h0, wi, hi, wi * SR_SCALE, hi * SR_SCALE, ds, ds, dxy[0], dxy[1])
        _write_showcase_sheet(sheet_path, title, panels, dxy, detail_size=ds)
        mp = _json_load(d_main["params_json"], {})
        it = {
            "photo_id": pid, "name": rows.get(pid, {}).get("name", ""), "species": rows.get(pid, {}).get("species", ""),
            "sr": sr, "sr_device": mp.get("sr_device") or "cpu", "sr_ms": mp.get("sr_ms"),
            "elapsed_ms": d_main["elapsed_ms"], "cached": bool(d_main.get("cached")),
            "width": d_main["width"], "height": d_main["height"],
            "sr_input_w": wi, "sr_input_h": hi, "sr_was_downscaled": bool(d_main.get("sr_was_downscaled")),
            "out_path": d_main["out_path"], "natural_path": d_nat["out_path"],
            "sheet": sheet_path, "sheet_rel": sheet_name,
            "detail_xy": [dxy[0], dxy[1]], "detail_size": ds,
            "enhancement_id": d_main["id"],
            "compare_x4v3": (None if d_cmp is None else {
                "out_path": d_cmp["out_path"], "sr_ms": _json_load(d_cmp["params_json"], {}).get("sr_ms"),
                "enhancement_id": d_cmp["id"], "cached": bool(d_cmp.get("cached"))}),
        }
        items.append(it)
        if verbose:
            print("  ✓ photo %s %s → %s（%dx%d，SR %s ms，拼图 %s）" % (
                pid, it["species"], os.path.basename(d_main["out_path"]), it["width"], it["height"], it["sr_ms"], sheet_name))

    now = _now()
    report = os.path.join(out_dir, prefix + "_report.md")
    lines = ["# 重点片超分精选报告（showcase）", "",
             "- 生成时间：%s" % now,
             "- 请求设备：%s → 实际超分设备：%s（本机 torch.cuda.is_available=%s）" % (
                 device, "、".join(sorted({i["sr_device"] for i in items})), _cuda_available_text()),
             "- 模型：Real-ESRGAN %s；对照：Lanczos x4 / 原像素 nearest x4%s" % (
                 sr, " / Real-ESRGAN x4v3" if any(i["compare_x4v3"] for i in items) else ""),
             "- 输入：kind=%s，profile=%s，pad=%s，denoise=%s，sr_max_input=%s，tile=%s，tile_pad=%s，threads=%s" % (
                 kind, profile, pad, denoise, sr_max_input, tile, tile_pad, threads),
             "", "| photo | 物种 | 原文件 | 成片尺寸 | SR 输入 | SR 用时 | 总用时 | 成片 |",
             "|---:|---|---|---|---|---:|---:|---|"]
    for it in items:
        lines.append("| %s | %s | %s | %dx%d | %dx%d | %s ms | %s ms | [JPG](<%s>) |" % (
            it["photo_id"], it["species"], it["name"], it["width"], it["height"], it["sr_input_w"], it["sr_input_h"],
            it["sr_ms"], it["elapsed_ms"], os.path.abspath(it["out_path"]).replace("\\", "/")))
    lines += ["", "拼图：上排是整图等比缩小（各栏同宽），下排是同一块细节在最终 4x 分辨率下的 1:1 像素（裁自 SR 输出）。"
                  "对照栏包含原片 Lanczos 4x、原像素 nearest 4x、可选 x4v3、以及目标模型；所有栏位都来自同一 SR 输入、输出同尺寸。", ""]
    for it in items:
        lines += ["## photo %s · %s · %s" % (it["photo_id"], it["species"], it["name"]), "",
                  "![photo %s %s 对照](%s)" % (it["photo_id"], it["sr"], it["sheet_rel"]), "",
                  "- 成片：`%s`" % it["out_path"], "- 细节窗口（SR 输入坐标，%d×%d）：(%d, %d)" % (
                      it["detail_size"], it["detail_size"], it["detail_xy"][0], it["detail_xy"][1]),
                  "- 成片登记 enhancement #%s；SR 用时 %s ms；总耗时 %s ms；缓存命中=%s" % (
                      it["enhancement_id"], it["sr_ms"], it["elapsed_ms"], it["cached"]), ""]
    lines += ["## 使用边界（重要）", "",
              "- 超分只适合**展示/打印**。它不增加真实光学信息，可能把羽毛、眼、喙缘的模糊纹理“补”成看似清晰的细节（幻觉）；不能作为物种鉴定依据。",
              "- 物种判断、评分与识别仍以未增强原件/原裁切为准（enhancements 只写独立派生文件，不改 photos 的评分/物种字段）。",
              "- `--device auto` 在本机无 CUDA 时走 CPU；有 CUDA 时才会用 GPU。GPU 显存不足请降 `--sr-max-input` / `--tile` 或强制 `--device cpu`。",
              "- 本报告由 `photo_enhance.py showcase` 生成；对照拼图里的数字是本轮实测，不能当作跨机器保证。", ""]
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    jpath = os.path.join(out_dir, prefix + "_showcase.json")
    with open(jpath, "w", encoding="utf-8") as f:
        json.dump({"generated_at": now, "device_requested": device, "sr": sr, "out_dir": out_dir,
                   "items": items}, f, ensure_ascii=False, indent=1)
    return {"items": items, "report": report, "json": jpath, "sheets": [i["sheet"] for i in items]}


def _cuda_available_text():
    try:
        import torch
        return str(bool(torch.cuda.is_available()))
    except Exception as e:
        return "不可用（%s）" % type(e).__name__


def main():
    ap = argparse.ArgumentParser(description="鸟片库非破坏性后期增强（保真校色/降噪/锐化 + 可选 Real-ESRGAN 4x）")
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="对一张或多张照片生成增强成片")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--id", type=int)
    g.add_argument("--ids", help="逗号分隔的 photo id")
    p.add_argument("--kind", choices=("crop", "full"), default="crop")
    p.add_argument("--pad", type=float, default=0.15, help="裁切外扩比例（鸟框边长的倍数，默认 0.15）")
    p.add_argument("--profile", choices=PROFILES, default="natural", help="natural 自然 / detail 细节 / none 不调色调")
    p.add_argument("--denoise", default="auto", help="auto / off / 亮度 NLM 强度 0-12")
    p.add_argument("--target", type=float, default=108.0, help="自动曝光目标中位亮度（0-255）")
    p.add_argument("--exposure-ev", type=float, default=0.0, help="手动曝光偏移（EV，正=更亮，默认 0）")
    p.add_argument("--sr", choices=SR_MODELS, default="none", help="none / x4v3(快) / x4plus(慢)")
    p.add_argument("--device", choices=DEVICE_CHOICES, default="auto",
                   help="超分设备：auto（有 CUDA 用 GPU，否则 CPU）/ cpu / cuda（无 CUDA 时明确报错）")
    p.add_argument("--sr-max-input", type=int, default=768, help="超分前成片最长边上限；0=不缩小")
    p.add_argument("--tile", type=int, default=256)
    p.add_argument("--tile-pad", type=int, default=16)
    p.add_argument("--threads", type=int, default=None)
    p.add_argument("--force", action="store_true", help="忽略同参数缓存重新生成")
    p.add_argument("--json", action="store_true", help="stdout 输出 JSON")

    p = sub.add_parser("showcase", help="重点片：x4plus 成片 + 对照拼图（原片/x4v3/x4plus）+ Markdown 报告")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--id", type=int)
    g.add_argument("--ids", help="逗号分隔的 photo id")
    p.add_argument("--out-dir", default=None, help="输出目录（默认 enhanced/_showcase）")
    p.add_argument("--prefix", default="showcase", help="报告/拼图文件名前缀（默认 showcase）")
    p.add_argument("--sr", choices=("x4v3", "x4plus"), default="x4plus", help="目标模型（默认 x4plus）")
    p.add_argument("--device", choices=DEVICE_CHOICES, default="auto")
    p.add_argument("--kind", choices=("crop", "full"), default="crop")
    p.add_argument("--pad", type=float, default=0.15)
    p.add_argument("--profile", choices=PROFILES, default="natural")
    p.add_argument("--denoise", default="auto")
    p.add_argument("--target", type=float, default=108.0)
    p.add_argument("--exposure-ev", type=float, default=0.0)
    p.add_argument("--sr-max-input", type=int, default=768)
    p.add_argument("--tile", type=int, default=256)
    p.add_argument("--tile-pad", type=int, default=16)
    p.add_argument("--threads", type=int, default=None)
    p.add_argument("--force", action="store_true")
    p.add_argument("--no-compare", action="store_true", help="不额外生成 x4v3 对照/不登记 x4v3（拼图仍含原片 Lanczos/nearest）")
    p.add_argument("--detail-size", type=int, default=100, help="下排 1:1 细节窗口的输入边长（px，默认 100→4x 后 400）")
    p.add_argument("--detail-xy", default=None, help="细节窗口左上角（SR 输入坐标）x,y；默认自动挑最锐的窗口")

    p = sub.add_parser("list", help="列出增强成片")
    p.add_argument("--id", type=int, default=None)
    p.add_argument("--limit", type=int, default=30)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("stats", help="增强汇总统计")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("models", help="查看超分权重状态（不加载 torch）")

    p = sub.add_parser("download-models", help="下载并校验官方权重")
    p.add_argument("--only", choices=list(WEIGHTS), default=None)

    a = ap.parse_args()
    if a.cmd == "run":
        ids = [a.id] if a.id is not None else [int(x) for x in a.ids.split(",") if x.strip()]
        src = sqlite3.connect(a.db, timeout=30)
        src.row_factory = sqlite3.Row
        ensure_schema(src)
        names = {r["id"]: r["name"] for r in src.execute("SELECT id,name FROM photos WHERE id IN (%s)" % ",".join("?" * len(ids)), ids)}
        src.close()
        results = []
        for pid in ids:
            try:
                d = enhance_photo(a.db, pid, kind=a.kind, profile=a.profile, pad=a.pad,
                                  denoise=a.denoise, target=a.target, exposure_ev=a.exposure_ev,
                                  sr=a.sr, sr_max_input=a.sr_max_input, tile=a.tile, tile_pad=a.tile_pad,
                                  threads=a.threads, force=a.force, verbose=not a.json, device=a.device)
                d["name"] = names.get(pid, "")
                results.append(d)
            except Exception as e:
                print("✗ photo %s：%s: %s" % (pid, type(e).__name__, e), file=sys.stderr)
                if a.json:
                    print(json.dumps({"photo_id": pid, "ok": False, "error": str(e)}, ensure_ascii=False))
                sys.exit(1)
        if a.json:
            print(json.dumps(results, ensure_ascii=False, indent=1))
        else:
            print("完成 %d 张。" % len(results))
        return
    if a.cmd == "showcase":
        ids = [a.id] if a.id is not None else [int(x) for x in a.ids.split(",") if x.strip()]
        dxy = None
        if a.detail_xy:
            parts = [int(v) for v in a.detail_xy.replace("，", ",").replace(" ", ",").split(",") if v.strip()]
            if len(parts) != 2:
                ap.error("--detail-xy 需要两个整数：x,y")
            dxy = (parts[0], parts[1])
        out = showcase_photos(a.db, ids, out_dir=a.out_dir, sr=a.sr, device=a.device, kind=a.kind,
                              profile=a.profile, pad=a.pad, denoise=a.denoise, target=a.target,
                              exposure_ev=a.exposure_ev, sr_max_input=a.sr_max_input, tile=a.tile,
                              tile_pad=a.tile_pad, threads=a.threads, force=a.force,
                              compare=not a.no_compare, detail_size=a.detail_size, detail_xy=dxy,
                              prefix=a.prefix)
        print("报告：%s" % out["report"])
        print("JSON：%s" % out["json"])
        return
    if a.cmd == "list":
        rows = list_enhancements(a.db, a.id, a.limit)
        if a.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1)); return
        if not rows:
            print("还没有增强成片。运行 python photo_enhance.py run --id <ID>"); return
        print("%-6s %-7s %-13s %-8s %-9s %-11s %-8s %s" % ("#", "photo", "mode", "profile", "kind", "size", "ms", "out"))
        for d in rows:
            print("%-6s %-7s %-13s %-8s %-9s %-11s %-8s %s" % (
                d["id"], d["photo_id"], d["mode"], d["profile"] or "-", d["kind"],
                "%dx%d" % (d["width"], d["height"]), d["elapsed_ms"], d["out_path"]))
        return
    if a.cmd == "stats":
        s = stats(a.db)
        if a.json:
            print(json.dumps(s, ensure_ascii=False, indent=1)); return
        print("=== 增强成片统计 ===")
        print("成片 %d 张 / 覆盖 %d 张原片 / 按模式 %s" % (s["records"], s["photos"], s["by_mode"] or "{}"))
        if s["measured"]:
            print("中位亮度 %.1f → %.1f；亮度噪声 %.2f → %.2f；高光溢出率 %.4f%% → %.4f%%；平均耗时 %.0f ms" % (
                s["avg_median_before"], s["avg_median_after"], s["avg_noise_before"], s["avg_noise_after"],
                s["avg_clip_hi_before"] * 100, s["avg_clip_hi_after"] * 100, s["avg_elapsed_ms"]))
        return
    if a.cmd == "models":
        st = model_status()
        for k, d in st.items():
            print("%-8s %s  %s  %s" % (k, "✓" if d["sha256_ok"] else ("存在但校验失败" if d["exists"] else "未下载"),
                                        "%d bytes" % d["bytes"], d["path"]))
            if not d["sha256_ok"]:
                print("         → python photo_enhance.py download-models --only %s" % k)
        return
    if a.cmd == "download-models":
        download_models(a.only)


if __name__ == "__main__":
    main()

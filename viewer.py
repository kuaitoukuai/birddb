# -*- coding: utf-8 -*-
"""
viewer.py —— 鸟片库本地查看器 / 标注台

    python viewer.py                      # http://127.0.0.1:8765
    python viewer.py --port 9000 --db 其它.db

v2.0 能力：
  · 三模型物种并列展示：CLIP-b32(species_ai) / CLIP-l14(species_l14) / firefly373(species_alt) + 人工最终(species_final)
  · 筛选：状态 / 标注 / 日期区间 / 分数区间 / 鸟框 / ISO / 快门 / 组号 / 模型覆盖 / 模型置信度 / 物种 / 关键词
  · 详情面板：photos 全字段 + detections 全部检测框 + labels 人工标注 + tool_measurements 外部工具
  · 大图：滚轮缩放 / 拖拽平移 / 适应窗口 / 1:1 / 裁切↔全幅 / 上一张下一张
  · 键盘标注：P=入选 X=剔除 U=存疑 ←→=翻页 Space=切全幅 Esc=关闭

物种显示优先级（页面统一口径）：
  1. labels.species（人工逐张标注）
  2. species_final（人工核验后的最终结论）
  3. species_ai / species_l14 / species_alt（三个模型各自的原始结论，永远单独列示，不互相覆盖）
"""
import os
import sys
import json
import argparse
import sqlite3
import hashlib
import threading
import urllib.parse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
THUMB_DIR = os.path.join(HERE, "_thumbs")
BIG_DIR = os.path.join(THUMB_DIR, "big")
os.makedirs(THUMB_DIR, exist_ok=True)
os.makedirs(BIG_DIR, exist_ok=True)

import numpy as np
import cv2
from flask import Flask, request, jsonify, send_file, Response

import birddb
from _version import VERSION, COMPONENTS

app = Flask(__name__)
DB = DEFAULT_DB
THUMB_W = 480

# 物种模型列映射：key -> (物种列, 置信度列, 可读名)
MODEL_COLS = {
    "arb":   ("species_ai2",   "species_ai2_p",  "AI 连拍裁决"),
    "ens":   ("species_ens",   "species_ens_p",  "融合结论"),
    "bt":    ("species_bt",    "species_bt_p",   "BirdTrace"),
    "alt":   ("species_alt",   "species_alt_p",  "firefly373"),
    "ai":    ("species_ai",    "species_p",      "CLIP-b32"),
    "l14":   ("species_l14",   "species_l14_p",  "CLIP-l14"),
    "final": ("species_final", None,             "旧最终结论"),
}
MODEL_KEYS = list(MODEL_COLS)
# 默认展示 AI 裁决（有则用，没有自动回落到融合结论）
DEFAULT_MODEL = "arb"


# ============================== 基础工具 ==============================

def con():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def norm_date(s):
    """'2026-12-13' / '2026:12:13' -> '2026:12:13'（库内统一用冒号）"""
    return (s or "").strip().replace("-", ":")


DATE_EXPR = "substr(REPLACE(p.shot_at,'-',':'),1,10)"


def parse_box(box, W, H, w, h):
    """检测框从原图坐标映射到预览图坐标；返回 (x1,y1,x2,y2) 或 None"""
    if not box:
        return None
    try:
        x1, y1, x2, y2 = [float(v) for v in json.loads(box)]
    except Exception:
        return None
    sx = (w / float(W)) if (W and w) else 1.0
    sy = (h / float(H)) if (H and h) else 1.0
    x1, x2 = x1 * sx, x2 * sx
    y1, y2 = y1 * sy, y2 * sy
    x1, y1 = max(0, int(round(x1))), max(0, int(round(y1)))
    x2, y2 = min(w, int(round(x2))), min(h, int(round(y2)))
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    return x1, y1, x2, y2


def load_preview_of(row):
    """读预览图；优先同目录同名 JPG（比解 RAW 快）"""
    p, ext = row["path"], (row["ext"] or "").lower()
    try:
        if ext in birddb.RAW_EXT:
            stem = os.path.splitext(p)[0]
            for cand in (".jpg", ".JPG", ".jpeg", ".JPEG"):
                q = stem + cand
                if os.path.exists(q):
                    buf = np.fromfile(q, dtype=np.uint8)
                    img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
                    if img is not None and img.size:
                        return img
        return birddb.load_preview(p, ext)
    except Exception:
        return None


def thumb_of(row):
    """生成/取缓存缩略图；有框就裁到鸟附近"""
    key = hashlib.md5(("%s|%s|%s|%s" % (row["path"], row["mtime"], row["box"], THUMB_W)).encode()).hexdigest()[:16]
    out = os.path.join(THUMB_DIR, key + ".jpg")
    if os.path.exists(out):
        return out
    img = load_preview_of(row)
    if img is None or not img.size:
        return None
    h, w = img.shape[:2]
    b = parse_box(row["box"], row["W"], row["H"], w, h)
    if b:
        x1, y1, x2, y2 = b
        bw, bh = x2 - x1, y2 - y1
        px, py = max(bw * 1.15, 110), max(bh * 1.15, 110)
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        X1, Y1 = max(0, int(cx - px)), max(0, int(cy - py))
        X2, Y2 = min(w, int(cx + px)), min(h, int(cy + py))
        if X2 - X1 > 40 and Y2 - Y1 > 40:
            img = img[Y1:Y2, X1:X2]
    h, w = img.shape[:2]
    sc = THUMB_W / float(max(1, w))
    if sc < 1:
        img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 84])[1].tofile(out)
    return out


_big_lock = threading.Lock()


def big_image(pid, kind, pad, maxpx):
    """大图（裁切 / 全幅），按 (pid,kind,pad,maxpx,mtime) 缓存"""
    c = con()
    r = c.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
    c.close()
    if not r:
        return None, "记录不存在", 404
    if not r["online"]:
        return None, "源文件已失效（换卡或搬移）", 410
    key = hashlib.md5(("%d|%s|%.2f|%d|%s" % (pid, kind, pad, maxpx, r["mtime"])).encode()).hexdigest()[:20]
    cache = os.path.join(BIG_DIR, key + ".jpg")
    if os.path.exists(cache):
        return cache, None, 200
    img = load_preview_of(r)
    if img is None:
        return None, "无法解码（文件可能已被移动）", 500
    h, w = img.shape[:2]
    if kind == "crop":
        b = parse_box(r["box"], r["W"], r["H"], w, h)
        if b:
            x1, y1, x2, y2 = b
            px, py = (x2 - x1) * pad, (y2 - y1) * pad
            X1, Y1 = max(0, int(x1 - px)), max(0, int(y1 - py))
            X2, Y2 = min(w, int(x2 + px)), min(h, int(y2 + py))
            if X2 - X1 > 40 and Y2 - Y1 > 40:
                img = img[Y1:Y2, X1:X2]
    h, w = img.shape[:2]
    if maxpx and max(w, h) > maxpx:
        sc = maxpx / float(max(w, h))
        img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    with _big_lock:
        cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 92])[1].tofile(cache)
    return cache, None, 200


# ============================== 页面 ==============================

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>鸟片库 · 查看器</title>
<style>
*{box-sizing:border-box}
html,body{height:100%}

/* ===== 主题变量：暗（默认）/ 亮，用 data-theme 切换 ===== */
:root{
  --bg:#0e1014; --bg2:#12161d; --card:#161a22; --cardb:#222834;
  --fg:#e6e8ee; --fg2:#8b95a8; --fg3:#6b7688; --fg4:#4a5364;
  --bd:#212836; --bd2:#2a3140; --bd3:#28313f;
  --btn:#1e2532; --btnh:#28313f; --btnf:#c8cede;
  --acc:#3d7eff; --ok:#1f9d55; --bad:#c0392b; --warn:#b8860b;
  --sp:#7fd1a8; --gold:#ffd166; --stage:#0c0e12; --stage2:#0a0c10;
  --shadow:#0008; --imgbg:#08090c;
}
[data-theme="light"]{
  --bg:#f6f7f9; --bg2:#ffffff; --card:#ffffff; --cardb:#e3e6ec;
  --fg:#1a1d23; --fg2:#5a6472; --fg3:#7a8496; --fg4:#9aa3b0;
  --bd:#e3e6ec; --bd2:#d5d9e0; --bd3:#dfe3e9;
  --btn:#eef0f4; --btnh:#e2e6ec; --btnf:#2a3140;
  --acc:#2563eb; --ok:#15803d; --bad:#b91c1c; --warn:#a16207;
  --sp:#15803d; --gold:#b45309; --stage:#f0f1f4; --stage2:#e8eaee;
  --shadow:#0002; --imgbg:#eceef2;
}
/* 中性灰：看片时背景亮度居中，不干扰对曝光/色调的判断 */
[data-theme="gray"]{
  --bg:#4a4d52; --bg2:#55585e; --card:#5c6066; --cardb:#6b6f76;
  --fg:#f2f3f5; --fg2:#d3d6db; --fg3:#b9bdc4; --fg4:#9a9ea6;
  --bd:#6b6f76; --bd2:#767a82; --bd3:#7d818a;
  --btn:#63676e; --btnh:#6e727a; --btnf:#f2f3f5;
  --acc:#60a5fa; --ok:#4ade80; --bad:#f87171; --warn:#fbbf24;
  --sp:#86efac; --gold:#fcd34d; --stage:#42454a; --stage2:#3b3e43;
  --shadow:#0004; --imgbg:#42454a;
}

body{margin:0;font:13px/1.55 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;
     background:var(--bg);color:var(--fg);overflow:hidden;
     transition:background .18s,color .18s}
button{background:var(--btn);color:var(--btnf);border:1px solid var(--bd2);border-radius:6px;
       padding:4px 10px;font-size:12px;cursor:pointer;white-space:nowrap;
       transition:background .12s,color .12s,border-color .12s}
button:hover{background:var(--btnh);color:var(--fg)}
button.on{background:var(--acc);border-color:var(--acc);color:#fff}
button:disabled{opacity:.4;cursor:not-allowed}
select,input{background:var(--bg2);color:var(--fg);border:1px solid var(--bd2);border-radius:6px;
             padding:4px 7px;font-size:12px;outline:none;min-width:0}
select:focus,input:focus{border-color:var(--acc)}
input[type=number]{width:64px}

/* ---------- 布局 ---------- */
#app{display:flex;height:100vh}
#side{width:266px;flex:0 0 266px;background:var(--bg2);border-right:1px solid var(--bd);
      display:flex;flex-direction:column;height:100vh}
#side.hide{display:none}
#side .head{padding:10px 12px 8px;border-bottom:1px solid var(--bd)}
#side .head h1{font-size:14px;margin:0;font-weight:600;letter-spacing:.4px}
#side .head .sub{color:var(--fg3);font-size:11px;margin-top:2px}
#side .body{flex:1;overflow-y:auto;padding:8px 12px 24px}
#side .body::-webkit-scrollbar{width:8px}
#side .body::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:4px}
.grp{margin:12px 0 0}
.grp>label{display:block;color:var(--fg3);font-size:11px;letter-spacing:.3px;
           text-transform:uppercase;margin-bottom:4px;font-weight:600}
.grp .row{display:flex;gap:5px;align-items:center;margin-bottom:5px}
.grp .row>*{flex:1}
.grp .row .sep{flex:0 0 auto;color:var(--fg4);font-size:11px}
.grp select,.grp input{width:100%}
.chips{display:flex;flex-wrap:wrap;gap:4px}
.chips button{padding:3px 8px;font-size:11px}
#main{flex:1;display:flex;flex-direction:column;min-width:0;height:100vh}
#top{display:flex;flex-wrap:wrap;gap:7px;align-items:center;padding:8px 12px;
     background:var(--bg2);border-bottom:1px solid var(--bd)}
#top .stat{color:var(--fg3);font-size:12px;margin-left:auto;white-space:nowrap}
#top .stat b{color:var(--fg)}
#content{flex:1;overflow-y:auto;padding:12px}
#content::-webkit-scrollbar{width:9px}
#content::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:5px}

/* 主题切换按钮组 */
.themes{display:flex;gap:0;border:1px solid var(--bd2);border-radius:6px;overflow:hidden}
.themes button{border:none;border-radius:0;padding:4px 9px;font-size:12px;
               background:var(--btn);color:var(--fg3)}
.themes button+button{border-left:1px solid var(--bd2)}
.themes button.on{background:var(--acc);color:#fff}

/* ---------- 网格 ---------- */
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(196px,1fr));gap:10px}
.card{background:var(--card);border:1px solid var(--cardb);border-radius:8px;overflow:hidden;
      cursor:pointer;position:relative;transition:.1s}
.card:hover{border-color:var(--acc);transform:translateY(-2px);box-shadow:0 6px 18px var(--shadow)}
.card.sel{border-color:var(--acc);box-shadow:0 0 0 2px var(--acc)55}
.card .ph{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:var(--imgbg)}
.card .ph.miss{display:flex;align-items:center;justify-content:center;color:var(--fg4);
               font-size:11px;text-align:center;padding:8px}
.card .meta{padding:5px 7px;font-size:11px;color:var(--fg2);line-height:1.4}
.card .meta .nm{color:var(--fg);font-weight:600;font-size:11.5px;
                overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.card .meta .sp{color:var(--sp);font-size:11.5px;overflow:hidden;
                text-overflow:ellipsis;white-space:nowrap}
.card .meta .ex{color:var(--fg3)}
.tag{position:absolute;top:5px;left:5px;padding:0 5px;border-radius:4px;font-size:10.5px;
     background:#000b;color:#fff;line-height:17px}
.tag.pick{background:#1f9d55e6}.tag.reject{background:#c0392be6}.tag.unsure{background:#d39e00e6}
.badge{position:absolute;top:5px;right:5px;padding:0 5px;border-radius:4px;font-size:11px;
       background:#000c;color:#ffd166;font-weight:700;line-height:17px}
.mbadge{display:flex;gap:3px;margin-top:2px}
.mbadge i{font-style:normal;font-size:9.5px;padding:0 4px;border-radius:3px;
          background:var(--btn);color:var(--fg2);line-height:14px;border:1px solid var(--bd2)}
.empty{padding:70px;text-align:center;color:var(--fg4);font-size:13px}

/* ---------- 分页 ---------- */
#pager{display:flex;gap:8px;justify-content:center;align-items:center;padding:16px 0 30px;color:var(--fg3)}

/* ---------- 大图 ---------- */
#lb{position:fixed;inset:0;background:var(--bg);z-index:60;display:none}
#lb.show{display:flex}
#lbStage{flex:1;position:relative;overflow:hidden;cursor:grab;background:
  repeating-conic-gradient(var(--stage) 0 25%,var(--stage2) 0 50%) 0 0/22px 22px}
#lbStage.drag{cursor:grabbing}
#lbImg{position:absolute;left:50%;top:50%;transform-origin:center center;
       will-change:transform;user-select:none;-webkit-user-drag:none;max-width:none}
#lbBar{position:absolute;top:0;left:0;right:0;display:flex;gap:7px;align-items:center;
       padding:8px 12px;z-index:3;flex-wrap:wrap;
       background:linear-gradient(var(--bg)e6,var(--bg)00)}
#lbBar .nm{font-weight:600;font-size:13px}
#lbBar .dim{color:var(--fg3);font-size:11.5px}
.lbNav{position:absolute;top:50%;transform:translateY(-50%);width:46px;height:92px;
       background:var(--bg2)d9;border:1px solid var(--bd2);color:var(--fg);font-size:22px;
       border-radius:9px;display:flex;align-items:center;justify-content:center;
       cursor:pointer;z-index:4;opacity:.62;transition:.15s;padding:0;line-height:1}
.lbNav:hover{opacity:1;border-color:var(--acc)}
.lbNav:disabled{opacity:.2;cursor:not-allowed}
#lbPrev{left:10px}#lbNext{right:10px}
#lbZoom{position:absolute;bottom:12px;left:50%;transform:translateX(-50%);display:flex;
        gap:6px;background:var(--bg2)e6;border:1px solid var(--bd2);border-radius:8px;
        padding:6px 8px;z-index:3;backdrop-filter:blur(6px)}
#lbZoom button{padding:3px 9px}
#lbZoom .lv{color:var(--fg2);font-size:11.5px;min-width:46px;text-align:center;padding-top:4px}
#lbSide{width:340px;flex:0 0 340px;background:var(--bg2);border-left:1px solid var(--bd);
        overflow-y:auto;font-size:11.5px}
#lbSide::-webkit-scrollbar{width:8px}
#lbSide::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:4px}
#lbSide .sec{border-bottom:1px solid var(--bd);padding:8px 12px}
#lbSide .sec h3{margin:0 0 6px;font-size:11px;color:var(--fg3);letter-spacing:.4px;
                text-transform:uppercase;font-weight:600}
#lbSide table{width:100%;border-collapse:collapse;table-layout:fixed}
#lbSide td{padding:2px 0;vertical-align:top;word-break:break-all}
#lbSide td.k{color:var(--fg3);width:88px;flex:0 0 88px}
#lbSide td.v{color:var(--fg)}
#lbSide .spbox{background:var(--bg);border:1px solid var(--bd);border-radius:6px;
               padding:6px 8px;margin-bottom:5px}
#lbSide .spbox .t{color:var(--fg3);font-size:10.5px;letter-spacing:.3px}
#lbSide .spbox .n{font-size:14px;font-weight:600;color:var(--fg);margin:1px 0}
#lbSide .spbox .n.na{color:var(--fg4);font-size:12px;font-weight:400}
#lbSide .spbox .p{color:var(--sp);font-size:11px}
#lbSide .spbox.final{border-color:var(--acc)66}
#lbSide .spbox.human{border-color:var(--ok)66}
#lbSide .spbox.ens{border-color:var(--acc);box-shadow:0 0 0 1px var(--acc)44}
#lbSide .spbox.bt{border-color:#8b5cf666}
#lbSide .spbox.act{border-color:var(--warn)66}
#lbSide .t3{color:var(--fg3);font-size:10.5px;margin-top:2px;line-height:1.5}
#lbSide .pill{display:inline-block;padding:0 5px;border-radius:3px;font-size:10px;
              background:var(--btn);color:var(--fg2);margin:0 3px 3px 0}
#lbSide .bar{height:3px;background:var(--btn);border-radius:2px;overflow:hidden;margin-top:3px}
#lbSide .bar i{display:block;height:100%;background:var(--acc)}
#lbSide .acts{display:flex;gap:6px;flex-wrap:wrap;padding:10px 12px;position:sticky;bottom:0;
              background:var(--bg2);border-top:1px solid var(--bd)}
#lbSide .acts button{flex:1;padding:6px 8px}
#lbSide .acts button.pick{background:var(--ok);border-color:var(--ok);color:#fff}
#lbSide .acts button.reject{background:var(--bad);border-color:var(--bad);color:#fff}
#lbSide .acts button.unsure{background:var(--warn);border-color:var(--warn);color:#fff}
#toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);background:var(--ok);
       color:#fff;padding:8px 18px;border-radius:8px;font-size:12.5px;z-index:99;
       opacity:0;transition:.25s;pointer-events:none}
#toast.show{opacity:1}
.hidden{display:none!important}

/* ---------- 知识库弹窗 ---------- */
#know{position:fixed;inset:0;background:#0008;z-index:70;display:none;
      align-items:center;justify-content:center;backdrop-filter:blur(2px)}
#know.show{display:flex}
#knowBox{width:min(1180px,94vw);height:min(840px,90vh);background:var(--bg2);
         border:1px solid var(--bd);border-radius:10px;display:flex;flex-direction:column;
         overflow:hidden;box-shadow:0 20px 60px #0006}
#knowBar{display:flex;gap:8px;align-items:center;padding:10px 14px;
         border-bottom:1px solid var(--bd);background:var(--bg2)}
#knowBar .nm{font-weight:600;font-size:13.5px}
#knowBar .dim{color:var(--fg3);font-size:11.5px}
#knowBody{flex:1;display:flex;min-height:0}
#knowList{width:300px;flex:0 0 300px;overflow-y:auto;border-right:1px solid var(--bd)}
#knowList::-webkit-scrollbar{width:8px}
#knowList::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:4px}
#knowList .ki{padding:8px 12px;border-bottom:1px solid var(--bd);cursor:pointer}
#knowList .ki:hover{background:var(--btn)}
#knowList .ki.on{background:var(--acc);color:#fff}
#knowList .ki .n{font-size:13px;font-weight:600}
#knowList .ki .s{font-size:10.5px;color:var(--fg3);font-style:italic;
                 overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#knowList .ki.on .s{color:#ffffffb0}
#knowList .ki .m{font-size:10.5px;color:var(--fg3);margin-top:2px}
#knowList .ki.on .m{color:#ffffffb0}
#knowDetail{flex:1;overflow-y:auto;padding:14px 18px;font-size:12px}
#knowDetail::-webkit-scrollbar{width:9px}
#knowDetail::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:5px}
#knowDetail h2{margin:0 0 2px;font-size:19px}
#knowDetail .sci{color:var(--fg3);font-style:italic;font-size:12.5px;margin-bottom:10px}
#knowDetail h3{margin:16px 0 6px;font-size:11.5px;color:var(--fg3);
               text-transform:uppercase;letter-spacing:.4px}
#knowDetail .frow{display:flex;gap:8px;align-items:center;padding:3px 0}
#knowDetail .frow .fname{flex:1}
#knowDetail .frow .fbar{width:110px;height:5px;background:var(--btn);border-radius:3px;overflow:hidden}
#knowDetail .frow .fbar i{display:block;height:100%;background:var(--acc)}
#knowDetail .frow .fn{width:44px;text-align:right;color:var(--fg3);font-size:11px}
#knowDetail .case{background:var(--bg);border:1px solid var(--bd);border-radius:7px;
                  padding:8px 10px;margin-bottom:7px}
#knowDetail .case .ch{display:flex;gap:8px;align-items:center;margin-bottom:3px}
#knowDetail .case .csp{font-weight:600;font-size:13px}
#knowDetail .case .cbadge{font-size:10px;padding:0 5px;border-radius:3px;line-height:16px}
#knowDetail .case .cbadge.correct{background:var(--warn);color:#fff}
#knowDetail .case .cbadge.confirm{background:var(--ok);color:#fff}
#knowDetail .case .cbadge.unsure{background:var(--fg3);color:#fff}
#knowDetail .case .creason{color:var(--fg2);font-size:11.5px;margin-top:3px}
#knowDetail .case .cprev{color:var(--fg3);font-size:10.5px;margin-top:3px}
#knowDetail .empty2{color:var(--fg4);padding:40px;text-align:center}

/* ---------- 物种相册 ---------- */
#album{position:fixed;inset:0;background:#0008;z-index:72;display:none;
       align-items:center;justify-content:center;backdrop-filter:blur(2px)}
#album.show{display:flex}
#albumBox{width:min(1280px,95vw);height:min(880px,92vh);background:var(--bg2);
          border:1px solid var(--bd);border-radius:10px;display:flex;flex-direction:column;
          overflow:hidden;box-shadow:0 20px 60px #0006}
#albumBar{display:flex;gap:8px;align-items:center;padding:10px 14px;
          border-bottom:1px solid var(--bd)}
#albumBar .nm{font-weight:600;font-size:13.5px}
#albumBar .dim{color:var(--fg3);font-size:11.5px}
#albumBody{flex:1;overflow-y:auto;padding:14px}
#albumBody::-webkit-scrollbar{width:9px}
#albumBody::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:5px}
#albumGrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(178px,1fr));gap:12px}
.spcard{background:var(--card);border:1px solid var(--cardb);border-radius:9px;
        overflow:hidden;cursor:pointer;transition:.12s}
.spcard:hover{border-color:var(--acc);transform:translateY(-3px);box-shadow:0 8px 22px var(--shadow)}
.spcard img{width:100%;aspect-ratio:4/3;object-fit:cover;display:block;background:var(--imgbg)}
.spcard .info{padding:6px 8px}
.spcard .nm{font-size:13px;font-weight:600;color:var(--fg)}
.spcard .sci{font-size:10px;color:var(--fg3);font-style:italic;
             overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.spcard .st{font-size:11px;color:var(--fg2);margin-top:2px}
.spcard .en{font-size:10px;color:var(--fg3);margin-top:2px;
            overflow:hidden;text-overflow:ellipsis;white-space:nowrap}

/* ---------- 统计报表 ---------- */
#report{position:fixed;inset:0;background:#0008;z-index:73;display:none;
        align-items:center;justify-content:center;backdrop-filter:blur(2px)}
#report.show{display:flex}
#reportBox{width:min(1200px,94vw);height:min(860px,90vh);background:var(--bg2);
           border:1px solid var(--bd);border-radius:10px;display:flex;flex-direction:column;
           overflow:hidden;box-shadow:0 20px 60px #0006}
#reportBar{display:flex;gap:8px;align-items:center;padding:10px 14px;
           border-bottom:1px solid var(--bd)}
#reportBar .nm{font-weight:600;font-size:13.5px}
#reportBar .dim{color:var(--fg3);font-size:11.5px}
#reportBody{flex:1;overflow-y:auto;padding:16px 20px}
#reportBody::-webkit-scrollbar{width:9px}
#reportBody::-webkit-scrollbar-thumb{background:var(--bd3);border-radius:5px}
.rsum{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-bottom:18px}
.rsum .k{background:var(--bg);border:1px solid var(--bd);border-radius:8px;padding:10px 12px}
.rsum .k .v{font-size:22px;font-weight:700;color:var(--fg)}
.rsum .k .l{font-size:11px;color:var(--fg3);margin-top:2px}
.rgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:16px}
.rbox{background:var(--bg);border:1px solid var(--bd);border-radius:9px;padding:12px 14px}
.rbox h3{margin:0 0 9px;font-size:12px;color:var(--fg3);letter-spacing:.4px;
         text-transform:uppercase;font-weight:600}
.rbar{display:flex;align-items:center;gap:8px;margin-bottom:5px;font-size:11.5px}
.rbar .n{width:88px;color:var(--fg2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.rbar .t{flex:1;height:8px;background:var(--btn);border-radius:4px;overflow:hidden}
.rbar .t i{display:block;height:100%;background:var(--acc);border-radius:4px}
.rbar .v{width:46px;text-align:right;color:var(--fg3)}
</style></head><body>

<div id="app">
  <aside id="side">
    <div class="head">
      <h1>鸟片库 <span style="color:var(--acc)">v__VER__</span></h1>
      <div class="sub" id="dbinfo">__DB__</div>
    </div>
    <div class="body">
      <div class="grp"><label>状态</label>
        <select id="f_status">
          <option value="bird">有鸟</option>
          <option value="">全部</option>
          <option value="nobird">无鸟</option>
          <option value="pending">待处理</option>
          <option value="failed">失败</option>
        </select>
      </div>

      <div class="grp"><label>人工标注</label>
        <select id="f_verdict">
          <option value="">全部</option>
          <option value="none">未标注</option>
          <option value="pick">已入选</option>
          <option value="reject">已剔除</option>
          <option value="unsure">存疑</option>
        </select>
      </div>

      <div class="grp"><label>日期</label>
        <div class="row"><input type="date" id="f_date_from"><span class="sep">→</span><input type="date" id="f_date_to"></div>
        <div class="chips">
          <button data-days="0">今天</button>
          <button data-days="2">近3天</button>
          <button data-days="7">近7天</button>
          <button data-days="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>综合分</label>
        <div class="row"><input type="number" id="f_score_min" placeholder="最低" min="0" max="100">
          <span class="sep">→</span><input type="number" id="f_score_max" placeholder="最高" min="0" max="100"></div>
        <div class="chips">
          <button data-score="80">≥80</button><button data-score="60">≥60</button>
          <button data-score="40">≥40</button><button data-score="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>物种模型</label>
        <select id="f_model">
          <option value="arb">AI 连拍裁决（最准·推荐）</option>
          <option value="ens">融合结论</option>
          <option value="bt">BirdTrace（10480类）</option>
          <option value="alt">firefly373（373类）</option>
          <option value="ai">CLIP-b32（旧·60类）</option>
          <option value="l14">CLIP-l14（旧·60类）</option>
          <option value="final">旧最终结论</option>
        </select>
      </div>

      <div class="grp"><label>AI 裁决</label>
        <select id="f_has_arb">
          <option value="">不限</option>
          <option value="1">已裁决</option>
          <option value="0">未裁决</option>
        </select>
        <div style="margin-top:5px">
          <select id="f_arb_vote">
            <option value="">全部结论</option>
            <option value="correct">AI 纠正了原模型</option>
            <option value="confirm">AI 确认原模型</option>
            <option value="unsure">AI 存疑</option>
            <option value="new">AI 新增</option>
          </select>
        </div>
        <div class="row" style="margin-top:5px">
          <input type="number" id="f_arb_conf_min" placeholder="置信≥" step="0.05" min="0" max="1">
          <span class="sep">·</span>
          <input type="number" id="f_arb_stab_min" placeholder="自洽≥" step="0.05" min="0" max="1">
        </div>
        <div class="chips">
          <button data-arbvote="correct">只看纠正</button>
          <button data-arbstab="0.67">自洽≥0.67</button>
          <button data-arbvote="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>物种</label>
        <select id="f_species"><option value="">全部物种</option></select>
      </div>

      <div class="grp"><label>模型置信度</label>
        <div class="row"><input type="number" id="f_conf_min" placeholder="最低" step="0.05" min="0" max="1">
          <span class="sep">→</span><input type="number" id="f_conf_max" placeholder="最高" step="0.05" min="0" max="1"></div>
        <div class="chips">
          <button data-conf="0.8">≥0.8</button><button data-conf="0.5">≥0.5</button>
          <button data-conf="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>模型覆盖</label>
        <select id="f_has">
          <option value="">不限</option>
          <option value="bt_alt">BirdTrace + 373 都有</option>
          <option value="bt">有 BirdTrace 结果</option>
          <option value="alt">有 373 结果</option>
          <option value="l14">有 l14 结果</option>
          <option value="any2">≥2 个模型有结果</option>
        </select>
      </div>

      <div class="grp"><label>模型一致性</label>
        <select id="f_agree">
          <option value="">不限</option>
          <option value="arb_diff_ens">AI 与融合不一致</option>
          <option value="arb_same_ens">AI 与融合一致</option>
          <option value="agree">BirdTrace 与 373 一致</option>
          <option value="disagree">BirdTrace 与 373 不一致</option>
          <option value="bt_vs_b32_same">BirdTrace 与 b32 一致</option>
          <option value="bt_vs_b32_diff">BirdTrace 与 b32 不一致</option>
          <option value="diff_final">与旧最终结论不一致</option>
        </select>
      </div>

      <div class="grp"><label>AI 额外判断</label>
        <select id="f_ai_age">
          <option value="">年龄·不限</option>
          <option value="成鸟">成鸟</option>
          <option value="亚成鸟">亚成鸟</option>
          <option value="幼鸟">幼鸟</option>
          <option value="雏鸟">雏鸟</option>
        </select>
        <div style="margin-top:5px">
          <select id="f_ai_sex">
            <option value="">性别·不限</option>
            <option value="雄">雄</option>
            <option value="雌">雌</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_pose">
            <option value="">姿态·不限</option>
            <option value="侧面">侧面</option>
            <option value="正面">正面</option>
            <option value="背面">背面</option>
            <option value="飞行">飞行</option>
            <option value="觅食">觅食</option>
            <option value="理羽">理羽</option>
            <option value="鸣叫">鸣叫</option>
            <option value="静立">静立</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_habitat">
            <option value="">生境·不限</option>
            <option value="芦苇丛">芦苇丛</option>
            <option value="水面">水面</option>
            <option value="树枝">树枝</option>
            <option value="草地">草地</option>
            <option value="泥滩">泥滩</option>
            <option value="荷叶">荷叶</option>
            <option value="空中">空中</option>
            <option value="灌木">灌木</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_quality">
            <option value="">可辨识度·不限</option>
            <option value="优">优（喙眼清晰）</option>
            <option value="良">良</option>
            <option value="中">中</option>
            <option value="差">差</option>
          </select>
        </div>
        <div class="chips" style="margin-top:5px">
          <button data-has-extra="1">已判断</button>
          <button data-has-extra="0">未判断</button>
          <button data-has-extra="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>生态属性</label>
        <select id="f_ai_resident">
          <option value="">居留型·不限</option>
          <option value="留鸟">留鸟</option>
          <option value="夏候鸟">夏候鸟</option>
          <option value="冬候鸟">冬候鸟</option>
          <option value="旅鸟">旅鸟</option>
          <option value="迷鸟">迷鸟</option>
        </select>
        <div style="margin-top:5px">
          <select id="f_ai_protect">
            <option value="">保护级别·不限</option>
            <option value="国家一级">国家一级</option>
            <option value="国家二级">国家二级</option>
            <option value="三有名录">三有名录</option>
            <option value="无">无</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_rarity">
            <option value="">少见度·不限</option>
            <option value="常见">常见</option>
            <option value="一般">一般</option>
            <option value="少见">少见</option>
            <option value="罕见">罕见</option>
          </select>
        </div>
      </div>

      <div class="grp"><label>摄影美学</label>
        <div class="row">
          <input type="number" id="f_aesthetic_min" placeholder="美学≥" min="0" max="100">
          <span class="sep">·</span>
          <input type="number" id="f_bgclean_min" placeholder="背景净≥" step="0.1" min="0" max="1">
        </div>
        <div class="chips">
          <button data-aesnorm="95">Top 5%</button>
          <button data-aesnorm="90">Top 10%</button>
          <button data-aesnorm="80">Top 20%</button>
          <button data-bestframe="1">组内最佳帧</button>
          <button data-aesnorm="-1">清空</button>
        </div>
        <div class="chips" style="margin-top:5px">
          <button data-aes="85">原始≥85</button><button data-aes="70">原始≥70</button>
          <button data-aes="-1">清空原始</button>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_light">
            <option value="">光线·不限</option>
            <option value="顺光">顺光</option>
            <option value="侧光">侧光</option>
            <option value="逆光">逆光</option>
            <option value="顶光">顶光</option>
            <option value="阴天">阴天</option>
            <option value="弱光">弱光</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_comp">
            <option value="">构图·不限</option>
            <option value="居中">居中</option>
            <option value="黄金分割">黄金分割</option>
            <option value="留白充分">留白充分</option>
            <option value="太满">太满</option>
            <option value="被裁切">被裁切</option>
          </select>
        </div>
        <div style="margin-top:5px">
          <select id="f_ai_env">
            <option value="">环境·不限</option>
            <option value="纯背景">纯背景</option>
            <option value="杂乱背景">杂乱背景</option>
            <option value="有水">有水</option>
            <option value="有植被">有植被</option>
            <option value="有建筑">有建筑</option>
            <option value="人工设施">人工设施</option>
          </select>
        </div>
        <div class="chips" style="margin-top:5px">
          <button data-has-extra2="1">已判生态/美学</button>
          <button data-has-extra2="0">未判</button>
        </div>
      </div>

      <div class="grp"><label>动作 / 姿态</label>
        <select id="f_action">
          <option value="">不限</option>
          <option value="飞行">飞行（飞版）</option>
          <option value="停歇">停歇（站版）</option>
        </select>
      </div>

      <div class="grp"><label>鸟眼可见</label>
        <select id="f_eye">
          <option value="">不限</option>
          <option value="both">双眼都可见（好片）</option>
          <option value="one">只有一只眼</option>
          <option value="none">双眼都不可见</option>
          <option value="any">至少一只眼</option>
        </select>
      </div>

      <div class="grp"><label>头部锐度（0-1000）</label>
        <div class="row"><input type="number" id="f_head_min" placeholder="最低" min="0" max="1000">
          <span class="sep">→</span><input type="number" id="f_head_max" placeholder="最高" min="0" max="1000"></div>
        <div class="chips">
          <button data-head="300">≥300</button><button data-head="200">≥200</button>
          <button data-head="100">≥100</button><button data-head="-1">清空</button>
        </div>
      </div>

      <div class="grp"><label>姿态数据</label>
        <select id="f_has_pose">
          <option value="">不限</option>
          <option value="1">已跑鸟眼/动作</option>
          <option value="0">未跑</option>
        </select>
      </div>

      <div class="grp"><label>鸟框大小（px）</label>
        <div class="row"><input type="number" id="f_box_min" placeholder="最低" min="0">
          <span class="sep">→</span><input type="number" id="f_box_max" placeholder="最高" min="0"></div>
        <div class="chips"><button data-box="300">≥300</button><button data-box="600">≥600</button>
          <button data-box="-1">清空</button></div>
      </div>

      <div class="grp"><label>ISO</label>
        <div class="row"><input type="number" id="f_iso_min" placeholder="最低">
          <span class="sep">→</span><input type="number" id="f_iso_max" placeholder="最高"></div>
        <div class="chips"><button data-iso="6400">≥6400</button><button data-iso="3200">≥3200</button>
          <button data-iso="-1">清空</button></div>
      </div>

      <div class="grp"><label>快门（不慢于）</label>
        <select id="f_shutter">
          <option value="">不限</option>
          <option value="0.0005">1/2000 及更快</option>
          <option value="0.001">1/1000 及更快</option>
          <option value="0.002">1/500 及更快</option>
          <option value="0.004">1/250 及更快</option>
          <option value="0.01">1/100 及更快</option>
        </select>
      </div>

      <div class="grp"><label>连拍组号</label>
        <div class="row"><input type="number" id="f_group" placeholder="如 330"></div>
      </div>

      <div class="grp"><label>关键词</label>
        <div class="row"><input id="f_q" placeholder="文件名 / 物种 / 备注"></div>
      </div>

      <div class="grp"><label>在线状态</label>
        <select id="f_online">
          <option value="1">仅在线文件</option>
          <option value="">含失效记录</option>
          <option value="0">仅失效记录</option>
        </select>
      </div>

      <div class="grp" style="margin-top:16px">
        <button id="btn_reset" style="width:100%">重置全部筛选</button>
      </div>
    </div>
  </aside>

  <main id="main">
    <div id="top">
      <button id="btn_side" title="收起/展开筛选">☰ 筛选</button>
      <div class="themes" id="theme_box">
        <button data-theme="dark" class="on" title="深色背景（默认）">🌙 暗</button>
        <button data-theme="light" title="浅色背景，看片更接近印刷效果">☀ 亮</button>
        <button data-theme="gray" title="中性灰背景，减少明暗干扰判断">◐ 灰</button>
      </div>
      <select id="f_order">
        <option value="score">按分数 ↓</option>
        <option value="time">按时间 ↓</option>
        <option value="time_asc">按时间 ↑</option>
        <option value="group">按组号</option>
        <option value="box">按鸟框大小</option>
        <option value="conf">按融合置信度</option>
        <option value="arbconf">按 AI 置信度</option>
        <option value="arbstab">按 AI 自洽率</option>
        <option value="bdconf">按 birder 置信度</option>
        <option value="btconf">按 BirdTrace 置信度</option>
        <option value="aes">按美学分（原始）</option>
        <option value="aesnorm">按美学分（归一化）</option>
        <option value="bgclean">按背景净度</option>
        <option value="head">按头部锐度</option>
        <option value="iso">按 ISO</option>
        <option value="name">按文件名</option>
      </select>
      <select id="f_size">
        <option value="48">48/页</option>
        <option value="60" selected>60/页</option>
        <option value="120">120/页</option>
        <option value="240">240/页</option>
      </select>
      <button id="btn_export" title="把当前筛选结果导出 CSV">导出筛选结果</button>
      <button id="btn_know" title="查看鸟类识别知识库（AI 裁决沉淀的鉴别要点）">📚 知识库</button>
      <button id="btn_album" title="按物种浏览：每个物种一张封面 + 统计">🖼 物种相册</button>
      <button id="btn_report" title="全库统计报表：生态/美学/分布">📊 报表</button>
      <span class="stat" id="stat"></span>
    </div>
    <div id="content"><div class="grid" id="grid"></div><div id="pager"></div></div>
  </main>
</div>

<div id="lb">
  <div id="lbStage">
    <div id="lbBar">
      <span class="nm" id="lb_name">—</span>
      <span class="dim" id="lb_dim"></span>
      <span style="flex:1"></span>
      <button id="btn_kind">切全幅</button>
      <button id="btn_close">关闭 ✕</button>
    </div>
    <button id="lbPrev" class="lbNav" title="上一张 (←)">‹</button>
    <button id="lbNext" class="lbNav" title="下一张 (→)">›</button>
    <img id="lbImg" alt="">
    <div id="lbZoom">
      <button data-zoom="out">－</button>
      <span class="lv" id="lb_lv">100%</span>
      <button data-zoom="in">＋</button>
      <button data-zoom="fit">适应</button>
      <button data-zoom="one">1:1</button>
      <button data-zoom="reset">居中</button>
    </div>
  </div>
  <div id="lbSide">
    <div class="sec" id="lb_species"></div>
    <div class="sec" id="lb_photo"></div>
    <div class="sec" id="lb_dets"></div>
    <div class="sec" id="lb_tools"></div>
    <div class="acts">
      <button class="pick" data-v="pick">P 入选</button>
      <button class="reject" data-v="reject">X 剔除</button>
      <button class="unsure" data-v="unsure">U 存疑</button>
      <button data-v="">清除</button>
    </div>
  </div>
</div>
<div id="know">
  <div id="knowBox">
    <div id="knowBar">
      <span class="nm">📚 鸟类识别知识库</span>
      <span class="dim" id="know_sub"></span>
      <span style="flex:1"></span>
      <input id="know_q" placeholder="搜索物种" style="width:140px">
      <button id="know_close">关闭 ✕</button>
    </div>
    <div id="knowBody">
      <div id="knowList"></div>
      <div id="knowDetail"></div>
    </div>
  </div>
</div>
<div id="album">
  <div id="albumBox">
    <div id="albumBar">
      <span class="nm">🖼 物种相册</span>
      <span class="dim" id="album_sub"></span>
      <span style="flex:1"></span>
      <input id="album_q" placeholder="搜索物种" style="width:150px">
      <button id="album_close">关闭 ✕</button>
    </div>
    <div id="albumBody"><div id="albumGrid"></div></div>
  </div>
</div>
<div id="report">
  <div id="reportBox">
    <div id="reportBar">
      <span class="nm">📊 统计报表</span>
      <span class="dim" id="report_sub"></span>
      <span style="flex:1"></span>
      <button id="report_close">关闭 ✕</button>
    </div>
    <div id="reportBody"></div>
  </div>
</div>
<div id="toast"></div>

<script>
"use strict";
const $ = id => document.getElementById(id);
const S = {page:1, size:60, total:0, items:[], cur:-1, kind:'crop', scale:1, tx:0, ty:0,
           meta:null, fitScale:1, natW:0, natH:0, dragging:false, lastReq:0, t:null,
           loadedMax:0, loading:false, theme:'dark'};

/* ---------------- 工具 ---------------- */
const esc = s => (s==null?'':String(s)).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtP = p => p==null ? '—' : (p*100).toFixed(1)+'%';
const fmtN = (v,d=1) => v==null ? '—' : Number(v).toFixed(d);
function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show');
  clearTimeout(S.t); S.t=setTimeout(()=>t.classList.remove('show'), 1400); }
function val(id){ const e=$(id); return e ? (e.value||'').trim() : ''; }
function num(id){ const v=val(id); return v==='' ? '' : v; }

/* ---------------- 筛选参数 ---------------- */
const FILTERS = ['f_status','f_verdict','f_date_from','f_date_to','f_score_min','f_score_max',
  'f_model','f_species','f_conf_min','f_conf_max','f_has','f_agree','f_box_min','f_box_max',
  'f_iso_min','f_iso_max','f_shutter','f_group','f_q','f_online','f_order','f_size',
  'f_action','f_eye','f_head_min','f_head_max','f_has_pose',
  'f_has_arb','f_arb_vote','f_arb_conf_min','f_arb_stab_min',
  'f_ai_age','f_ai_sex','f_ai_pose','f_ai_habitat','f_ai_quality',
  'f_ai_resident','f_ai_protect','f_ai_rarity','f_ai_light','f_ai_comp','f_ai_env',
  'f_aesthetic_min','f_bgclean_min'];
// has_extra / has_extra2 / 美学归一化 / 组内最佳帧 都由 chips 按钮设置，无下拉框
let HAS_EXTRA = '', HAS_EXTRA2 = '', AESNORM = '', BEST_FRAME = '';

function params(extra){
  const p = new URLSearchParams();
  p.set('page', S.page); p.set('size', S.size);
  const map = {f_status:'status', f_verdict:'verdict', f_date_from:'date_from', f_date_to:'date_to',
    f_score_min:'score_min', f_score_max:'score_max', f_model:'model', f_species:'species',
    f_conf_min:'conf_min', f_conf_max:'conf_max', f_has:'has', f_agree:'agree',
    f_box_min:'box_min', f_box_max:'box_max', f_iso_min:'iso_min', f_iso_max:'iso_max',
    f_shutter:'shutter_max', f_group:'group', f_q:'q', f_online:'online', f_order:'order',
    f_action:'action', f_eye:'eye', f_head_min:'head_min', f_head_max:'head_max',
    f_has_pose:'has_pose', f_has_arb:'has_arb', f_arb_vote:'arb_vote',
    f_arb_conf_min:'arb_conf_min', f_arb_stab_min:'arb_stab_min',
    f_ai_age:'ai_age', f_ai_sex:'ai_sex', f_ai_pose:'ai_pose',
    f_ai_habitat:'ai_habitat', f_ai_quality:'ai_quality',
    f_ai_resident:'ai_resident', f_ai_protect:'ai_protect', f_ai_rarity:'ai_rarity',
    f_ai_light:'ai_light', f_ai_comp:'ai_comp', f_ai_env:'ai_env',
    f_aesthetic_min:'aesthetic_min', f_bgclean_min:'bgclean_min'};
  for(const id in map){ const v=val(id); if(v!=='') p.set(map[id], v); }
  if(HAS_EXTRA) p.set('has_extra', HAS_EXTRA);
  if(HAS_EXTRA2) p.set('has_extra2', HAS_EXTRA2);
  if(AESNORM) p.set('aesnorm_min', AESNORM);
  if(BEST_FRAME) p.set('best_frame', BEST_FRAME);
  if(extra) for(const k in extra) p.set(k, extra[k]);
  return p;
}

/* ---------------- 物种下拉（随模型切换） ---------------- */
function fillSpecies(){
  const m = val('f_model') || 'arb';
  const sel = $('f_species');
  const keep = sel.value;
  const list = (S.meta && S.meta.species && S.meta.species[m]) || [];
  const tot = list.reduce((a,x)=>a+x[1],0);
  const names = {arb:'AI 连拍裁决', ens:'融合结论', bt:'BirdTrace', alt:'firefly373',
                 ai:'CLIP-b32', l14:'CLIP-l14', final:'旧最终结论'};
  if(!list.length){
    sel.innerHTML = '<option value="">'+(names[m]||m)+' 暂无结果，先跑识别</option>';
    return;
  }
  sel.innerHTML = '<option value="">全部物种（'+tot+' 张）</option>';
  for(const [name, n] of list){
    const o = document.createElement('option');
    o.value = name; o.textContent = name + ' (' + n + ')';
    sel.appendChild(o);
  }
  if(keep && [...sel.options].some(o=>o.value===keep)) sel.value = keep;
}

/* ---------------- 列表 ---------------- */
async function load(){
  const p = params();
  const r = await fetch('/api/list?' + p.toString());
  const d = await r.json();
  S.items = d.items || []; S.total = d.total || 0;
  const pages = Math.max(1, Math.ceil(S.total / S.size));
  if(S.page > pages && pages >= 1){ S.page = pages; return load(); }
  const model = val('f_model') || 'final';
  $('stat').innerHTML = '共 <b>' + S.total + '</b> 张 · 第 ' + S.page + '/' + pages + ' 页 · 用时 ' + (d.ms||0) + 'ms';

  const g = $('grid');
  if(!S.items.length){
    g.innerHTML = '<div class="empty">没有匹配的照片<br><br>试试放宽日期或分数条件</div>';
    renderPager(pages); return;
  }
  g.innerHTML = S.items.map((x,i)=>{
    const v = x.verdict || '';
    const tag = v ? '<div class="tag '+v+'">'+(v==='pick'?'入选':v==='reject'?'剔除':'存疑')+'</div>' : '';
    const sc = x.score!=null ? '<div class="badge">'+Math.round(x.score)+'</div>' : '';
    const badges = [];
    if(x.species_ai2) badges.push('<i style="color:var(--acc)">AI</i>');
    if(x.species_ens) badges.push('<i>融合</i>');
    if(x.species_bt) badges.push('<i>BT</i>');
    if(x.species_alt) badges.push('<i>373</i>');
    if(x.species_ai) badges.push('<i>b32</i>');
    if(x.action) badges.push('<i style="color:'+(x.action==='飞行'?'var(--warn)':'var(--fg2)')+'">'+esc(x.action)+'</i>');
    if(x.eye_l_vis!=null && x.eye_r_vis!=null && (x.eye_l_vis>=0.3 || x.eye_r_vis>=0.3))
      badges.push('<i style="color:var(--ok)">眼</i>');
    const mb = badges.length ? '<div class="mbadge">'+badges.join('')+'</div>' : '';
    const sp = x.sp_show ? esc(x.sp_show) + (x.sp_p_show!=null ? ' <span style="color:var(--sp)">'+Math.round(x.sp_p_show*100)+'%</span>' : '')
                         : '<span style="color:var(--fg4)">未识别</span>';
    const ph = x.online
      ? '<img class="ph" loading="lazy" src="/thumb/'+x.id+'">'
      : '<div class="ph miss">源文件已失效</div>';
    const when = (x.shot_at||'').replace(/^(\d{4}):(\d\d):(\d\d)\s*/,'$1-$2-$3 ');
    return '<div class="card" data-i="'+i+'" onclick="openLb('+i+')">'+ph+tag+sc+
      '<div class="meta"><div class="nm">'+esc(x.name)+'</div>'+
      '<div class="sp">'+sp+'</div>'+
      '<div class="ex">G'+esc(x.group_id||0)+' · '+esc(when.slice(5,16))+'</div>'+
      '<div class="ex">'+esc(x.shutter||'—')+' · ISO '+esc(x.iso!=null?x.iso:'—')+
        (x.box_long?' · '+Math.round(x.box_long)+'px':'')+
        (x.q_head?' · 头'+Math.round(x.q_head):'')+'</div>'+
      (mb || '')+'</div></div>';
  }).join('');
  renderPager(pages);
}

function renderPager(pages){
  const p = $('pager');
  let html = '<button onclick="goPage(1)"'+(S.page<=1?' disabled':'')+'>首页</button>'+
             '<button onclick="goPage('+(S.page-1)+')"'+(S.page<=1?' disabled':'')+'>上一页</button>'+
             '<span>'+S.page+' / '+pages+'</span>'+
             '<button onclick="goPage('+(S.page+1)+')"'+(S.page>=pages?' disabled':'')+'>下一页</button>'+
             '<button onclick="goPage('+pages+')"'+(S.page>=pages?' disabled':'')+'>末页</button>';
  p.innerHTML = html;
}
function goPage(n){ const pages=Math.max(1,Math.ceil(S.total/S.size));
  n = Math.min(Math.max(1,n), pages); if(n===S.page) return; S.page=n; load();
  $('content').scrollTop = 0; }

/* ---------------- 大图 ---------------- */
function imgUrl(maxpx){
  const x = S.items[S.cur]; if(!x) return '';
  const pad = S.kind==='crop' ? 0.35 : 0;
  return '/image/'+x.id+'?kind='+S.kind+'&pad='+pad+'&max='+(maxpx||0)+'&t='+(x.mtime||0);
}

function applyTransform(){
  const im = $('lbImg');
  im.style.transform = 'translate(-50%,-50%) translate('+S.tx+'px,'+S.ty+'px) scale('+S.scale+')';
  $('lb_lv').textContent = Math.round(S.scale*100)+'%';
}

function fitImage(){
  const im = $('lbImg');
  const st = $('lbStage');
  if(!im.naturalWidth){ return; }
  const aw = st.clientWidth - 24, ah = st.clientHeight - 96;
  const s = Math.min(aw/im.naturalWidth, ah/im.naturalHeight);
  S.fitScale = s > 0 ? s : 1;
  S.scale = S.fitScale; S.tx = 0; S.ty = 0;
  im.style.width = im.naturalWidth + 'px';
  im.style.height = im.naturalHeight + 'px';
  applyTransform();
}

function loadBig(maxpx){
  const im = $('lbImg');
  im.onload = () => {
    im.style.width = im.naturalWidth + 'px';
    im.style.height = im.naturalHeight + 'px';
    fitImage();
  };
  im.onerror = () => { toast('图片加载失败（源文件可能已被移动）'); };
  S.loadedMax = maxpx || 0;
  im.src = imgUrl(maxpx);
}

/* 高清替换：低清先显示，放大后无缝换更高分辨率 */
function upgradeIfNeeded(){
  if(S.loadedMax >= 2400 || S.loading) return;
  const im = $('lbImg');
  if(!im.naturalWidth) return;
  if(S.scale * Math.max(im.naturalWidth, im.naturalHeight) < 1500) return;
  S.loading = true;
  const url = imgUrl(2400);
  const pre = new Image();
  pre.onload = () => {
    S.loading = false;
    const ks = S.scale, kx = S.tx, ky = S.ty;
    im.src = url;
    im.onload = () => {
      im.style.width = im.naturalWidth + 'px';
      im.style.height = im.naturalHeight + 'px';
      S.scale = ks; S.tx = kx; S.ty = ky;
      applyTransform();
    };
    S.loadedMax = 2400;
  };
  pre.onerror = () => { S.loading = false; };
  pre.src = url;
}

async function openLb(i){
  S.cur = i;
  const x = S.items[i];
  $('lb').classList.add('show');
  document.querySelectorAll('.card.sel').forEach(e=>e.classList.remove('sel'));
  const card = document.querySelector('.card[data-i="'+i+'"]');
  if(card) card.classList.add('sel');

  $('lb_name').textContent = x.name || '—';
  $('lb_dim').textContent = 'G'+(x.group_id||0)+' · '+(x.shot_at||'')+' · '+(x.W||'?')+'×'+(x.H||'?');
  $('lbPrev').disabled = (i <= 0);
  $('lbNext').disabled = (i >= S.items.length-1);
  $('lb_dim').textContent += ' · ' + (i+1) + '/' + S.items.length;
  S.kind = 'crop'; $('btn_kind').textContent = '切全幅';
  S.scale = 1; S.tx = 0; S.ty = 0;
  S.loadedMax = 0; S.loading = false;
  loadBig(2400);
  await loadDetail(x.id);
}

async function loadDetail(pid){
  let d;
  try { d = await (await fetch('/api/detail/'+pid)).json(); }
  catch(e){ return; }
  if(!d.ok){ $('lb_species').innerHTML='<h3>详情</h3><div style="color:var(--bad)">'+esc(d.msg||'读取失败')+'</div>'; return; }
  renderSpecies(d); renderPhoto(d); renderDets(d); renderTools(d);
}

function spBox(title, name, p, top3, cls){
  const has = name && name !== '';
  return '<div class="spbox '+(cls||'')+'"><div class="t">'+esc(title)+'</div>'+
    '<div class="n'+(has?'':' na')+'">'+esc(has?name:'无结果')+'</div>'+
    (p!=null ? '<div class="p">置信 '+fmtP(p)+'</div><div class="bar"><i style="width:'+Math.min(100,p*100)+'%"></i></div>' : '')+
    (top3 && top3.length ? '<div class="t3">'+top3.map(t=>esc(t.zh||t.sp||'')+' '+fmtP(t.p)).join(' · ')+'</div>' : '')+
  '</div>';
}

function parseT3(s){
  if(!s) return [];
  try { const a = JSON.parse(s); return Array.isArray(a)?a.slice(0,3):[]; } catch(e){ return []; }
}

function renderSpecies(d){
  const p = d.photo;
  const lab = d.labels && d.labels.length ? d.labels[d.labels.length-1] : null;
  let h = '<h3>物种 · 多模型并列</h3>';
  h += spBox('人工标注（labels.species）', lab && lab.species ? lab.species : '', null, null, 'human');

  // AI 连拍组裁决（当前最准）
  if(p.species_ai2){
    const vm = {correct:'纠正原模型', confirm:'确认原模型', unsure:'存疑', new:'新增'};
    const vc = {correct:'var(--warn)', confirm:'var(--ok)', unsure:'var(--fg3)', new:'var(--acc)'};
    let a = '<div class="spbox ens"><div class="t">AI 连拍裁决（多图综合 · '+
      (d.arb ? d.arb.model : '')+'）</div>'+
      '<div class="n">'+esc(p.species_ai2)+'</div>'+
      (p.species_ai2_sci ? '<div class="t3">'+esc(p.species_ai2_sci)+'</div>' : '')+
      (p.species_ai2_p!=null ? '<div class="p">置信 '+fmtP(p.species_ai2_p)+'</div>'+
        '<div class="bar"><i style="width:'+Math.round(p.species_ai2_p*100)+'%"></i></div>' : '');
    if(p.species_ai2_stab!=null){
      a += '<div class="t3">自洽率 '+fmtP(p.species_ai2_stab)+
        (d.arb && d.arb.consensus ? '（'+esc(d.arb.consensus)+'）' : '')+'</div>';
    }
    if(p.species_ai2_vote){
      a += '<div class="t3" style="color:'+(vc[p.species_ai2_vote]||'var(--fg3)')+'">'+
        esc(vm[p.species_ai2_vote]||p.species_ai2_vote)+'</div>';
    }
    if(p.species_ai2_reason){
      a += '<div class="t3" style="color:var(--fg2)">依据：'+esc(p.species_ai2_reason)+'</div>';
    }
    if(d.arb && d.arb.features && d.arb.features.length){
      a += '<div class="t3">' + d.arb.features.map(f=>'<span class="pill">'+esc(f)+'</span>').join('') + '</div>';
    }
    if(d.arb && d.arb.alternatives && d.arb.alternatives.length){
      a += '<div class="t3">易混：' + d.arb.alternatives.map(x=>
        esc(x.species_zh)+' '+fmtP(x.confidence)).join(' · ') + '</div>';
    }
    if(p.species_ai2 && p.species_ai2 !== '无法判断'){
      a += '<div style="margin-top:4px"><button data-know="'+esc(p.species_ai2)+
        '" style="padding:2px 8px;font-size:11px">查看该物种知识库</button></div>';
    }
    a += '</div>';
    h += a;
  } else {
    h += '<div class="spbox"><div class="t">AI 连拍裁决</div>'+
         '<div class="n na">未裁决</div>'+
         '<div class="t3">跑 ai_arbitrate.py 可让 AI 综合整组多张给出结论</div></div>';
  }

  // 融合结论
  const ag = p.species_ens_agree;
  const agTxt = ag === 1 ? ' · 两模型一致' : ag === 0 ? ' · 两模型不一致' : (ag === -1 ? ' · 仅单模型' : '');
  h += spBox('融合结论（BirdTrace×2 + 373）' + agTxt, p.species_ens, p.species_ens_p, null, 'ens');

  h += spBox('BirdTrace 10480类（中国先验 · 实测76%）', p.species_bt, p.species_bt_p,
             parseT3(p.species_bt_top3), 'bt');
  h += spBox('firefly373 中国鸟373类', p.species_alt, p.species_alt_p, parseT3(p.species_alt_top3));
  h += spBox('CLIP-b32（旧·60类 · 实测48%）', p.species_ai, p.species_p, parseT3(p.species_top3));
  h += spBox('CLIP-l14（旧·60类）', p.species_l14, p.species_l14_p, parseT3(p.species_l14_top3));
  h += spBox('旧最终结论（species_final · '+(p.species_final_src||'未定')+'）', p.species_final, null, null, 'final');

  // AI 额外判断（年龄/性别/姿态/生境/羽色/行为/可辨识度）
  if(p.ai_extra_at){
    let e = '<h3 style="margin-top:10px">AI 额外判断</h3>';
    e += '<div class="spbox act"><div class="t">可辨识度（这张能不能用来认鸟）</div>'+
      '<div class="n'+(p.ai_quality?'':' na')+'">'+esc(p.ai_quality||'未判断')+'</div>'+
      (p.ai_quality_reason?'<div class="t3" style="color:var(--fg2)">'+esc(p.ai_quality_reason)+'</div>':'')+
      '</div>';
    e += '<div class="spbox"><div class="t">年龄 / 性别（综合 '+(p.ai_extra_imgs||1)+' 张连拍判断）</div>'+
      '<div class="t3" style="margin-top:3px">年龄：'+esc(p.ai_age||'不确定')+
      (p.ai_age_conf!=null?'（'+fmtP(p.ai_age_conf)+'）':'')+
      '　性别：'+esc(p.ai_sex||'不确定')+
      (p.ai_sex_conf!=null && p.ai_sex_conf>0?'（'+fmtP(p.ai_sex_conf)+'）':'')+'</div>'+
      (p.ai_age_sex_reason?'<div class="t3" style="color:var(--fg2)">依据：'+esc(p.ai_age_sex_reason)+'</div>':'')+
      (p.ai_plumage?'<div class="t3">羽色：'+esc(p.ai_plumage)+'</div>':'')+'</div>';
    e += '<div class="spbox"><div class="t">姿态 / 生境 / 行为</div>'+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_pose||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_habitat||'—')+'</span></div>'+
      (p.ai_behavior?'<div class="t3">'+esc(p.ai_behavior)+'</div>':'')+'</div>';
    h += e;
  }

  // AI 生态属性 + 摄影美学（v9）
  if(p.ai_extra2_at){
    let g = '<h3 style="margin-top:10px">生态属性 · 摄影美学</h3>';
    g += '<div class="spbox ens"><div class="t">生态属性（物种级）</div>'+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_resident||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_protect||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_rarity||'—')+'</span></div>'+
      (p.ai_protect && p.ai_protect!=='无' && p.ai_protect!=='不确定'
        ? '<div class="t3" style="color:var(--warn)">⚠ 受保护物种</div>' : '')+'</div>';
    g += '<div class="spbox"><div class="t">美学评分（这张作为作品）</div>'+
      '<div class="n">'+(p.ai_aesthetic!=null?Math.round(p.ai_aesthetic)+' / 100':'无结果')+'</div>'+
      (p.ai_aesthetic!=null?'<div class="bar"><i style="width:'+Math.round(p.ai_aesthetic)+'%"></i></div>':'')+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_light||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_comp||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_eye_contact||'—')+'</span></div>'+
      '<div class="t3">环境：'+esc(p.ai_env||'—')+
      (p.ai_bg_clean!=null?' · 背景净度 '+fmtP(p.ai_bg_clean):'')+
      ' · 羽色 '+esc(p.ai_plumage_cat||'—')+'</div></div>';
    h += g;
  }

  // birder 开源框架
  if(p.species_bd){    h += spBox('birder 开源框架（'+(p.species_bd_src||'')+' · 实测对中国鸟种覆盖有限）',
               p.species_bd_zh || p.species_bd, p.species_bd_p,
               parseT3(p.species_bd_top3), '');
  }

  // 姿态 / 动作
  if(p.pose_at || p.action){
    let a = '<h3 style="margin-top:10px">姿态 · 动作 · 鸟眼</h3>';
    a += '<div class="spbox act"><div class="t">动作（EfficientNet-B3 飞版检测）</div>'+
      '<div class="n'+(p.action?'':' na')+'">'+esc(p.action || '未检测')+'</div>'+
      (p.flight_p!=null ? '<div class="p">飞版概率 '+fmtP(p.flight_p)+'</div>'+
        '<div class="bar"><i style="width:'+Math.round(p.flight_p*100)+'%"></i></div>' : '')+'</div>';
    a += '<div class="spbox"><div class="t">头部锐度（眼周 Tenengrad，已做尺寸补偿）</div>'+
      '<div class="n'+(p.q_head?'':' na')+'">'+(p.q_head!=null?Math.round(p.q_head)+' / 1000':'无结果')+'</div>'+
      (p.q_head!=null ? '<div class="bar"><i style="width:'+Math.min(100,p.q_head/10)+'%"></i></div>' : '')+
      (p.head_sharp!=null ? '<div class="t3">原始梯度 '+fmtN(p.head_sharp,1)+
        (p.roi_px?' · ROI '+Math.round(p.roi_px)+'px':'')+'</div>' : '')+'</div>';
    a += '<div class="spbox"><div class="t">鸟眼关键点（CUB-200 ResNet50）</div>'+
      '<div class="t3" style="margin-top:3px">左眼 '+fmtP(p.eye_l_vis)+' · 右眼 '+fmtP(p.eye_r_vis)+
      ' · 喙 '+fmtP(p.beak_vis)+'</div>'+
      '<div class="t3">'+(p.eye_l_vis>=0.3 && p.eye_r_vis>=0.3 ? '✓ 双眼清晰可见'
        : (p.eye_l_vis>=0.3 || p.eye_r_vis>=0.3 ? '仅单眼可见' : '双眼均不可见（侧面/背对/失焦）'))+'</div></div>';
    h += a;
  }
  $('lb_species').innerHTML = h;
}

function renderPhoto(d){
  const p = d.photo;
  const rows = [
    ['ID', p.id], ['文件名', p.name], ['状态', p.status], ['在线', p.online?'是':'否（源文件失效）'],
    ['拍摄时间', p.shot_at], ['连拍组', p.group_id], ['综合分', fmtN(p.score)],
    ['对焦锐度', fmtN(p.q_focus,3)], ['拉普拉斯', fmtN(p.q_lap,2)],
    ['检测置信', fmtN(p.conf,3)], ['鸟框长边', p.box_long?Math.round(p.box_long)+' px':'—'],
    ['鸟框占比', p.box_frac!=null?(p.box_frac*100).toFixed(2)+'%':'—'],
    ['鸟数', p.n_bird], ['尺寸', (p.W||'?')+' × '+(p.H||'?')],
    ['ISO', p.iso], ['快门', p.shutter], ['光圈', p.fnum], ['焦距', p.focal?p.focal+'mm':'—'],
    ['曝光补偿', p.ev], ['测光', p.meter], ['白平衡', p.wb], ['模式', p.prog],
    ['镜头', p.lens], ['机身', p.camera], ['过曝', fmtN(p.over,2)], ['欠曝', fmtN(p.under,2)],
    ['鸟眼分', fmtN(p.q_eye,3)], ['鸟眼来源', p.q_eye_src],
    ['导入批次', p.import_id], ['处理时间', p.processed_at], ['文件大小', p.size?(p.size/1048576).toFixed(1)+' MB':'—'],
    ['路径', p.path]
  ];
  let h = '<h3>照片记录（photos）</h3><table>';
  for(const [k,v] of rows){
    if(v==null || v==='') continue;
    h += '<tr><td class="k">'+esc(k)+'</td><td class="v">'+esc(v)+'</td></tr>';
  }
  h += '</table>';
  if(d.labels && d.labels.length){
    const l = d.labels[d.labels.length-1];
    h += '<h3 style="margin-top:10px">人工标注（labels）</h3><table>'+
      '<tr><td class="k">结论</td><td class="v">'+esc(l.verdict||'—')+'</td></tr>'+
      '<tr><td class="k">物种</td><td class="v">'+esc(l.species||'—')+'</td></tr>'+
      '<tr><td class="k">理由</td><td class="v">'+esc(l.reason||'—')+'</td></tr>'+
      '<tr><td class="k">标注人</td><td class="v">'+esc(l.by||'—')+'</td></tr>'+
      '<tr><td class="k">时间</td><td class="v">'+esc(l.at||'—')+'</td></tr></table>';
  }
  $('lb_photo').innerHTML = h;
}

function renderDets(d){
  const ds = d.detections || [];
  if(!ds.length){ $('lb_dets').innerHTML = '<h3>检测框（detections）</h3><div style="color:var(--fg4)">无检测记录</div>'; return; }
  let h = '<h3>检测框（detections）· '+ds.length+' 个</h3><table>';
  ds.forEach((x,i)=>{
    h += '<tr><td class="k">#'+(i+1)+'</td><td class="v">'+
      '置信 '+fmtN(x.conf,3)+' · 长边 '+Math.round(x.box_long||0)+'px · 占比 '+((x.box_frac||0)*100).toFixed(3)+'%'+
      (x.ok?'':' <span style="color:var(--bad)">(已过滤)</span>')+'</td></tr>';
  });
  h += '</table>';
  $('lb_dets').innerHTML = h;
}

function renderTools(d){
  const ts = d.tools || [];
  if(!ts.length){ $('lb_tools').innerHTML = '<h3>外部工具（tool_measurements）</h3><div style="color:var(--fg4)">无测量记录</div>'; return; }
  let h = '<h3>外部工具（tool_measurements）</h3>';
  ts.forEach(x=>{
    h += '<div class="spbox"><div class="t">'+esc(x.tool)+' · '+(x.version||'')+'</div>';
    const parts = [];
    if(x.quality!=null) parts.push('质量 '+fmtN(x.quality,1)+(x.quality_label?' ('+x.quality_label+')':''));
    if(x.q_eye!=null) parts.push('鸟眼 '+fmtN(x.q_eye,3));
    if(x.aesthetics!=null) parts.push('美学 '+fmtN(x.aesthetics,1));
    if(x.species) parts.push('物种 '+x.species+(x.species_p!=null?' '+fmtP(x.species_p):''));
    if(x.af_point) parts.push('对焦 '+x.af_point);
    if(x.flight!=null) parts.push('飞版 '+x.flight);
    h += '<div class="v" style="color:var(--fg)">'+(parts.length?esc(parts.join(' · ')):'<span style="color:var(--fg4)">无有效字段</span>')+'</div>';
    h += '</div>';
  });
  $('lb_tools').innerHTML = h;
}

function closeLb(){ $('lb').classList.remove('show'); S.cur=-1; }
function step(d){
  const n = S.cur + d;
  if(n < 0 || n >= S.items.length){ toast(d>0?'已是本页最后一张':'已是本页第一张'); return; }
  openLb(n);
}
function toggleKind(){
  if(S.cur<0) return;
  S.kind = S.kind==='crop' ? 'full' : 'crop';
  $('btn_kind').textContent = S.kind==='crop' ? '切全幅' : '切裁切';
  S.scale = 1; S.tx = 0; S.ty = 0; S.loadedMax = 0;
  loadBig(2400);
}
function zoom(dir){
  if(S.cur<0) return;
  if(dir==='fit'){ fitImage(); return; }
  if(dir==='reset'){ S.tx=0; S.ty=0; applyTransform(); return; }
  if(dir==='one'){
    const im=$('lbImg'); if(!im.naturalWidth) return;
    S.scale = 1; S.tx=0; S.ty=0; applyTransform(); return;
  }
  const k = dir==='in' ? 1.25 : 0.8;
  const ns = Math.min(8, Math.max(0.05, S.scale*k));
  S.scale = ns;
  if(ns > 1) upgradeIfNeeded();
  applyTransform();
}

async function setVerdict(v){
  if(S.cur<0) return;
  const x = S.items[S.cur];
  const body = {id:x.id, verdict:v, species:x.species_final||x.species_ai||''};
  const r = await fetch('/api/label', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify(body)});
  if(!r.ok){ toast('保存失败'); return; }
  x.verdict = v || null;
  toast(v==='pick'?'已标记入选':v==='reject'?'已标记剔除':v==='unsure'?'已标记存疑':'已清除标注');
  if(v && S.cur < S.items.length-1) step(1); else closeLb();
}

/* ---------------- 事件 ---------------- */
$('lbImg').addEventListener('wheel', e=>{
  e.preventDefault();
  const im = $('lbImg'), st = $('lbStage');
  const rect = st.getBoundingClientRect();
  const cx = e.clientX - rect.left - rect.width/2;
  const cy = e.clientY - rect.top - rect.height/2;
  const k = e.deltaY < 0 ? 1.12 : 0.89;
  const ns = Math.min(8, Math.max(0.05, S.scale*k));
  const f = ns / S.scale;
  S.tx = (S.tx - cx)*f + cx;
  S.ty = (S.ty - cy)*f + cy;
  S.scale = ns;
  if(ns > 1) upgradeIfNeeded();
  applyTransform();
}, {passive:false});

const stage = $('lbStage');
stage.addEventListener('mousedown', e=>{
  if(e.target.closest('button')) return;
  S.dragging = true; stage.classList.add('drag');
  S._x = e.clientX; S._y = e.clientY; S._tx = S.tx; S._ty = S.ty;
});
window.addEventListener('mousemove', e=>{
  if(!S.dragging) return;
  S.tx = S._tx + (e.clientX - S._x);
  S.ty = S._ty + (e.clientY - S._y);
  applyTransform();
});
window.addEventListener('mouseup', ()=>{ S.dragging=false; stage.classList.remove('drag'); });
stage.addEventListener('dblclick', e=>{
  if(e.target.closest('button')) return;
  if(S.scale > S.fitScale*1.05){ fitImage(); } else { S.scale = Math.max(1, S.fitScale*2.5); applyTransform(); }
});

document.addEventListener('keydown', e=>{
  const tag = (e.target.tagName||'').toLowerCase();
  if(tag==='input' || tag==='select' || tag==='textarea') return;
  if(!$('lb').classList.contains('show')){
    if(e.key==='ArrowRight'){ e.preventDefault(); goPage(S.page+1); }
    if(e.key==='ArrowLeft'){ e.preventDefault(); goPage(S.page-1); }
    return;
  }
  const k = e.key;
  if(k==='p'||k==='P'){ e.preventDefault(); setVerdict('pick'); }
  else if(k==='x'||k==='X'){ e.preventDefault(); setVerdict('reject'); }
  else if(k==='u'||k==='U'){ e.preventDefault(); setVerdict('unsure'); }
  else if(k===' '){ e.preventDefault(); toggleKind(); }
  else if(k==='Escape'){ closeLb(); }
  else if(k==='ArrowRight'){ e.preventDefault(); step(1); }
  else if(k==='ArrowLeft'){ e.preventDefault(); step(-1); }
  else if(k==='+'||k==='='){ e.preventDefault(); zoom('in'); }
  else if(k==='-'){ e.preventDefault(); zoom('out'); }
  else if(k==='0'){ e.preventDefault(); zoom('fit'); }
  else if(k==='1'){ e.preventDefault(); zoom('one'); }
});

$('lbPrev').onclick = ()=>step(-1);
$('lbNext').onclick = ()=>step(1);
$('btn_close').onclick = closeLb;
$('btn_kind').onclick = toggleKind;
document.querySelectorAll('#lbZoom button').forEach(b=>b.onclick=()=>zoom(b.dataset.zoom));
document.querySelectorAll('#lbSide .acts button').forEach(b=>b.onclick=()=>setVerdict(b.dataset.v));
$('btn_side').onclick = ()=>{ $('side').classList.toggle('hide'); if(S.cur<0) setTimeout(fitImage,60); };

/* 筛选即时生效 */
['f_status','f_verdict','f_model','f_species','f_has','f_agree','f_shutter','f_online','f_order',
 'f_action','f_eye','f_has_pose','f_has_arb','f_arb_vote',
 'f_ai_age','f_ai_sex','f_ai_pose','f_ai_habitat','f_ai_quality',
 'f_ai_resident','f_ai_protect','f_ai_rarity','f_ai_light','f_ai_comp','f_ai_env']
  .forEach(id=>$(id).addEventListener('change', ()=>{ if(id==='f_model') fillSpecies(); S.page=1; load(); }));
['f_date_from','f_date_to','f_score_min','f_score_max','f_conf_min','f_conf_max',
 'f_box_min','f_box_max','f_iso_min','f_iso_max','f_group','f_head_min','f_head_max',
 'f_arb_conf_min','f_arb_stab_min','f_aesthetic_min','f_bgclean_min']
  .forEach(id=>$(id).addEventListener('change', ()=>{ S.page=1; load(); }));
$('f_q').addEventListener('keydown', e=>{ if(e.key==='Enter'){ S.page=1; load(); } });
$('f_size').addEventListener('change', ()=>{ S.size = parseInt(val('f_size'),10)||60; S.page=1; load(); });

document.querySelectorAll('.chips button').forEach(b=>{
  b.onclick = ()=>{
    const d = b.dataset;
    if(d.days!==undefined){
      if(d.days==='-1'){ $('f_date_from').value=''; $('f_date_to').value=''; }
      else {
        const n = parseInt(d.days,10);
        const to = new Date(); const from = new Date();
        from.setDate(from.getDate() - n);
        $('f_date_from').value = isoDay(from);
        $('f_date_to').value = isoDay(to);
      }
    }
    if(d.score!==undefined){
      if(d.score==='-1'){ $('f_score_min').value=''; $('f_score_max').value=''; }
      else $('f_score_min').value = d.score;
    }
    if(d.conf!==undefined){
      if(d.conf==='-1'){ $('f_conf_min').value=''; $('f_conf_max').value=''; }
      else $('f_conf_min').value = d.conf;
    }
    if(d.box!==undefined){
      if(d.box==='-1'){ $('f_box_min').value=''; $('f_box_max').value=''; }
      else $('f_box_min').value = d.box;
    }
    if(d.iso!==undefined){
      if(d.iso==='-1'){ $('f_iso_min').value=''; $('f_iso_max').value=''; }
      else $('f_iso_min').value = d.iso;
    }
    if(d.head!==undefined){
      if(d.head==='-1'){ $('f_head_min').value=''; $('f_head_max').value=''; }
      else $('f_head_min').value = d.head;
    }
    if(d.arbvote!==undefined){
      $('f_arb_vote').value = (d.arbvote==='-1' ? '' : d.arbvote);
    }
    if(d.arbstab!==undefined){
      $('f_arb_stab_min').value = d.arbstab;
    }
    if(d['has-extra']!==undefined){
      HAS_EXTRA = (d['has-extra']==='-1' ? '' : d['has-extra']);
    }
    if(d['has-extra2']!==undefined){
      HAS_EXTRA2 = (d['has-extra2']==='-1' ? '' : d['has-extra2']);
    }
    if(d.aes!==undefined){
      $('f_aesthetic_min').value = (d.aes==='-1' ? '' : d.aes);
    }
    if(d.aesnorm!==undefined){
      AESNORM = (d.aesnorm==='-1' ? '' : d.aesnorm);
    }
    if(d.bestframe!==undefined){
      BEST_FRAME = (d.bestframe==='-1' ? '' : d.bestframe);
    }
    S.page = 1; load();
  };
});
function isoDay(dt){
  const p = n => String(n).padStart(2,'0');
  return dt.getFullYear()+'-'+p(dt.getMonth()+1)+'-'+p(dt.getDate());
}

$('btn_reset').onclick = ()=>{
  HAS_EXTRA = ''; HAS_EXTRA2 = ''; AESNORM = ''; BEST_FRAME = '';
  FILTERS.forEach(id=>{
    const e = $(id); if(!e) return;
    if(e.tagName==='INPUT') e.value='';
    else if(id==='f_status') e.value='bird';
    else if(id==='f_online') e.value='1';
    else if(id==='f_size') e.value='60';
    else if(id==='f_order') e.value='score';
    else e.selectedIndex = 0;
  });
  S.size = 60; S.page = 1; fillSpecies(); load();
};

$('btn_export').onclick = ()=>{
  const p = params(); p.set('page',1); p.set('size', 100000);
  window.open('/api/export?' + p.toString(), '_blank');
};

/* ---------------- 主题 ---------------- */
const THEME_KEY = 'birdlib.theme';
function setTheme(t){
  if(!['dark','light','gray'].includes(t)) t = 'dark';
  document.documentElement.setAttribute('data-theme', t === 'dark' ? '' : t);
  document.querySelectorAll('#theme_box button').forEach(b=>{
    b.classList.toggle('on', b.dataset.theme === t);
  });
  try { localStorage.setItem(THEME_KEY, t); } catch(e){}
  S.theme = t;
  // 主题切换后图片自适应尺寸可能变，重算一次
  if(S.cur >= 0 && $('lb').classList.contains('show')) setTimeout(fitImage, 30);
}

/* ---------------- 知识库 ---------------- */
let KN = {items:[], cur:null};

async function openKnow(species){
  $('know').classList.add('show');
  if(!KN.items.length){
    const d = await (await fetch('/api/knowledge')).json();
    if(!d.ok){
      $('knowList').innerHTML = '<div class="empty2">'+esc(d.msg||'知识库为空')+'</div>';
      $('knowDetail').innerHTML = '<div class="empty2">先运行 <code>python knowledge_build.py</code> 建立知识库</div>';
      return;
    }
    KN.items = d.items || [];
    $('know_sub').textContent = d.n_species + ' 个物种 · ' + d.n_cases + ' 条案例';
    renderKnowList();
  }
  if(species) loadKnowDetail(species);
  else if(KN.items.length) loadKnowDetail(KN.items[0].species_zh);
}

function renderKnowList(){
  const q = (val('know_q')||'').toLowerCase();
  const list = KN.items.filter(x =>
    !q || x.species_zh.toLowerCase().includes(q) || (x.scientific||'').toLowerCase().includes(q));
  if(!list.length){ $('knowList').innerHTML = '<div class="empty2">无匹配</div>'; return; }
  $('knowList').innerHTML = list.map(x=>{
    const on = (KN.cur === x.species_zh) ? ' on' : '';
    return '<div class="ki'+on+'" data-sp="'+esc(x.species_zh)+'">'+
      '<div class="n">'+esc(x.species_zh)+'</div>'+
      '<div class="s">'+esc(x.scientific||'')+'</div>'+
      '<div class="m">'+x.n_cases+' 例 · '+x.n_groups+' 组 · 置信 '+
        (x.avg_conf!=null?(x.avg_conf*100).toFixed(0)+'%':'—')+
        (x.avg_stab!=null?' · 自洽 '+(x.avg_stab*100).toFixed(0)+'%':'')+'</div></div>';
  }).join('');
}

async function loadKnowDetail(sp){
  KN.cur = sp;
  renderKnowList();
  const d = await (await fetch('/api/knowledge?species='+encodeURIComponent(sp))).json();
  if(!d.ok){ $('knowDetail').innerHTML = '<div class="empty2">'+esc(d.msg||'无数据')+'</div>'; return; }
  const it = d.item;
  let h = '<h2>'+esc(it.species_zh)+'</h2>'+
    '<div class="sci">'+esc(it.scientific||'')+(it.species_en?' · '+esc(it.species_en):'')+'</div>'+
    '<div style="color:var(--fg2)">'+it.n_cases+' 条案例 / '+it.n_groups+' 组 · 平均置信 '+
      (it.avg_conf!=null?(it.avg_conf*100).toFixed(1)+'%':'—')+
      ' · 平均自洽 '+(it.avg_stab!=null?(it.avg_stab*100).toFixed(0)+'%':'—')+'</div>';

  if(d.features && d.features.length){
    const mx = Math.max(...d.features.map(f=>f.n));
    h += '<h3>鉴别要点（按支持次数）</h3>';
    h += d.features.map(f=>'<div class="frow"><span class="fname">'+esc(f.feature)+'</span>'+
      '<span class="fbar"><i style="width:'+Math.round(f.n/mx*100)+'%"></i></span>'+
      '<span class="fn">'+f.n+'×</span></div>').join('');
  }

  if(it.confusable && it.confusable.length){
    h += '<h3>易混种（AI 主动列出的备选）</h3><div>'+
      it.confusable.map(x=>'<span class="pill">'+esc(x.species)+' ×'+x.n+'</span>').join('')+'</div>';
  }

  if(d.cases && d.cases.length){
    h += '<h3>案例（'+d.cases.length+' 条，可直接人工核对）</h3>';
    const vm = {correct:'纠正', confirm:'确认', unsure:'存疑', new:'新增'};
    h += d.cases.map(c=>{
      let f = [];
      try { f = c.features || []; } catch(e){}
      let al = [];
      try { al = c.alternatives || []; } catch(e){}
      return '<div class="case"><div class="ch">'+
        '<span class="csp">'+esc(c.species_zh)+'</span>'+
        '<span class="cbadge '+(c.verdict||'')+'">'+esc(vm[c.verdict]||c.verdict||'')+'</span>'+
        '<span style="color:var(--fg3);font-size:11px">G'+c.group_id+
        ' · 置信 '+(c.confidence!=null?(c.confidence*100).toFixed(0)+'%':'—')+
        ' · '+esc((c.created_at||'').slice(0,16))+'</span></div>'+
        (c.reason?'<div class="creason">'+esc(c.reason)+'</div>':'')+
        (f.length?'<div class="creason" style="color:var(--fg3)">'+
          f.map(x=>'<span class="pill">'+esc(x)+'</span>').join('')+'</div>':'')+
        (al.length?'<div class="cprev">易混：'+al.map(x=>esc(x.species_zh)+' '+
          ((x.confidence||0)*100).toFixed(0)+'%').join('、')+'</div>':'')+
        (c.prev_bt&&c.prev_bt!==c.species_zh?'<div class="cprev">原 BirdTrace 判为 '+
          esc(c.prev_bt)+' → AI 纠正</div>':'')+
        '</div>';
    }).join('');
  }
  $('knowDetail').innerHTML = h;
  $('knowDetail').scrollTop = 0;
}

$('btn_know').onclick = ()=>openKnow();
$('know_close').onclick = ()=>{ $('know').classList.remove('show'); };
$('know_q').addEventListener('input', renderKnowList);
$('know').addEventListener('click', e=>{ if(e.target.id==='know') $('know').classList.remove('show'); });
// 事件委托：物种列表点击 + 大图里「查看知识库」按钮
$('knowList').addEventListener('click', e=>{
  const ki = e.target.closest('.ki');
  if(ki && ki.dataset.sp) loadKnowDetail(ki.dataset.sp);
});
document.addEventListener('click', e=>{
  const btn = e.target.closest('[data-know]');
  if(btn && btn.dataset.know) openKnow(btn.dataset.know);
});

/* ---------------- 物种相册 ---------------- */
let ALBUM = {items:[], model:''};

async function openAlbum(){
  $('album').classList.add('show');
  const model = val('f_model') || 'arb';
  const d = await (await fetch('/api/species?model='+encodeURIComponent(model))).json();
  if(!d.ok){ $('albumGrid').innerHTML = '<div class="empty2">无数据</div>'; return; }
  ALBUM.items = d.items || [];
  ALBUM.model = d.model;
  $('album_sub').textContent = d.n_species + ' 个物种 · ' + d.total + ' 张 · 按「'+
    ({arb:'AI裁决',ens:'融合',bt:'BirdTrace',alt:'373',ai:'b32',l14:'l14',final:'旧结论'}[d.model]||d.model)+'」';
  renderAlbum();
}

function renderAlbum(){
  const q = (val('album_q')||'').toLowerCase();
  const list = ALBUM.items.filter(x =>
    !q || x.species.toLowerCase().includes(q) ||
    (x.sp||'').toLowerCase().includes(q));
  if(!list.length){ $('albumGrid').innerHTML = '<div class="empty2">无匹配物种</div>'; return; }
  $('albumGrid').innerHTML = list.map(x=>{
    const img = x.cover_id
      ? '<img loading="lazy" src="/thumb/'+x.cover_id+'">'
      : '<div style="aspect-ratio:4/3;background:var(--imgbg)"></div>';
    return '<div class="spcard" data-sp="'+esc(x.species)+'">'+img+
      '<div class="info"><div class="nm">'+esc(x.species)+'</div>'+
      '<div class="st">'+x.n+' 张 · '+x.g+' 组'+
        (x.aes?' · 美学'+Math.round(x.aes):'')+'</div>'+
      '<div class="st">最高分 '+(x.best!=null?Math.round(x.best):'—')+
        ' · 置信 '+(x.ap!=null?Math.round(x.ap*100)+'%':'—')+'</div></div></div>';
  }).join('');
}

$('albumGrid').addEventListener('click', e=>{
  const card = e.target.closest('.spcard');
  if(!card || !card.dataset.sp) return;
  const sp = card.dataset.sp;
  $('album').classList.remove('show');
  const sel = $('f_species');
  const opt = [...sel.options].find(o=>o.value===sp);
  if(opt){ sel.value = sp; S.page=1; load(); toast('已筛选：'+sp); }
  else { toast('该物种不在当前模型下拉里，请切换模型'); }
});
$('btn_album').onclick = openAlbum;
$('album_close').onclick = ()=>{ $('album').classList.remove('show'); };
$('album_q').addEventListener('input', renderAlbum);
$('album').addEventListener('click', e=>{ if(e.target.id==='album') $('album').classList.remove('show'); });

/* ---------------- 统计报表 ---------------- */
function rbox(title, arr, total){
  if(!arr || !arr.length) return '';
  const mx = Math.max(...arr.map(x=>x[1])) || 1;
  const sum = total || arr.reduce((a,x)=>a+x[1],0);
  return '<div class="rbox"><h3>'+esc(title)+'</h3>'+
    arr.map(([k,n])=>
      '<div class="rbar"><span class="n">'+esc(k==null?'(空)':k)+'</span>'+
      '<span class="t"><i style="width:'+Math.round(n/mx*100)+'%"></i></span>'+
      '<span class="v">'+n+'</span></div>').join('')+'</div>';
}

async function openReport(){
  $('report').classList.add('show');
  $('reportBody').innerHTML = '<div class="empty2">加载中…</div>';
  const d = await (await fetch('/api/report')).json();
  const s = d.summary || {};
  $('report_sub').textContent = s.bird + ' 张有鸟 · ' + s.species + ' 物种 · ' + s.groups + ' 组';
  let h = '<div class="rsum">';
  const tiles = [
    ['照片总数', s.total], ['在线', s.online], ['有鸟', s.bird],
    ['连拍组', s.groups], ['物种数', s.species],
    ['AI 裁决组', s.arb_groups], ['七维判断', s.n_extra],
    ['生态美学', s.n_extra2], ['知识物种', s.n_knowledge],
  ];
  for(const [l,v] of tiles){
    h += '<div class="k"><div class="v">'+(v==null?'—':v)+'</div><div class="l">'+esc(l)+'</div></div>';
  }
  h += '</div><div class="rgrid">';
  h += rbox('物种 Top30', d.species, s.bird);
  h += rbox('保护级别', d.protect);
  h += rbox('居留型', d.resident);
  h += rbox('少见度', d.rarity);
  h += rbox('年龄', d.age);
  h += rbox('性别', d.sex);
  h += rbox('姿态', d.pose);
  h += rbox('生境', d.habitat);
  h += rbox('可辨识度', d.quality);
  h += rbox('光线', d.light);
  h += rbox('构图', d.comp);
  h += rbox('环境', d.env);
  h += rbox('羽色类别', d.plumage_cat);
  h += rbox('动作（飞版）', d.action);
  h += rbox('综合分分布', d.score_hist);
  h += rbox('美学分分布', d.aesthetic_hist);
  h += '</div>';
  $('reportBody').innerHTML = h;
}
$('btn_report').onclick = openReport;
$('report_close').onclick = ()=>{ $('report').classList.remove('show'); };
$('report').addEventListener('click', e=>{ if(e.target.id==='report') $('report').classList.remove('show'); });

/* ---------------- 启动 ---------------- */
(async ()=>{
  let saved = 'dark';
  try { saved = localStorage.getItem(THEME_KEY) || 'dark'; } catch(e){}
  setTheme(saved);
  document.querySelectorAll('#theme_box button').forEach(b=>{
    b.onclick = () => setTheme(b.dataset.theme);
  });
  const m = await (await fetch('/api/meta')).json();
  S.meta = m;
  $('dbinfo').innerHTML = esc(m.db) + ' · 库内 ' + m.total_all + ' 张 · 有鸟 ' + m.total_bird +
    ' 张 · ' + m.n_dates + ' 个拍摄日<br>AI 裁决 ' + (m.n_arb_grp||0) + ' 组 / ' + (m.n_arb||0) +
    ' 张 · 七维 ' + (m.n_extra||0) + ' · 生态美学 ' + (m.n_extra2||0) +
    (m.aes_avg!=null ? ' (均分'+m.aes_avg+')' : '');
  fillSpecies();
  const t = new Date();
  $('f_date_from').value = isoDay(new Date(t.getTime() - 2*86400000));
  $('f_date_to').value = isoDay(t);
  S.size = 60;
  load();
})();
</script></body></html>
"""

PAGE = PAGE.replace("__VER__", VERSION).replace("__DB__", os.path.basename(DEFAULT_DB))


# ============================== 路由 ==============================

@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")


@app.route("/favicon.ico")
def favicon():
    return Response(status=204)


@app.route("/api/meta")
def api_meta():
    c = con()
    dates = []
    for r in c.execute("SELECT DISTINCT %s d FROM photos p WHERE p.shot_at IS NOT NULL ORDER BY d DESC" % DATE_EXPR):
        if r[0]:
            dates.append(r[0].replace("-", ":"))
    total_all = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    total_bird = c.execute("SELECT COUNT(*) FROM photos WHERE status='bird'").fetchone()[0]
    species = {}
    for k, (col, _p, _n) in MODEL_COLS.items():
        species[k] = [[r[0], r[1]] for r in c.execute(
            "SELECT %s s, COUNT(*) n FROM photos WHERE %s IS NOT NULL AND %s<>'' "
            "GROUP BY s ORDER BY n DESC" % (col, col, col))]
    # 动作 / 鸟眼覆盖
    actions = {r[0] or "": r[1] for r in c.execute(
        "SELECT action, COUNT(*) FROM photos GROUP BY action")}
    n_pose = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(pose_at,'')<>''").fetchone()[0]
    n_bt = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(species_bt,'')<>''").fetchone()[0]
    n_ens = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(species_ens,'')<>''").fetchone()[0]
    n_arb = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(species_ai2,'')<>''").fetchone()[0]
    n_arb_grp = c.execute("SELECT COUNT(*) FROM bird_arbitration WHERE ok=1").fetchone()[0]
    n_extra = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(ai_extra_at,'')<>''").fetchone()[0]
    n_bd = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(species_bd,'')<>''").fetchone()[0]
    extra_stats = {}
    for col in ("ai_age", "ai_sex", "ai_pose", "ai_habitat", "ai_quality",
                "ai_resident", "ai_protect", "ai_rarity", "ai_light",
                "ai_comp", "ai_env", "ai_plumage_cat"):
        try:
            extra_stats[col] = {r[0]: r[1] for r in c.execute(
                "SELECT %s, COUNT(*) FROM photos WHERE IFNULL(%s,'')<>'' GROUP BY %s"
                % (col, col, col))}
        except sqlite3.Error:
            extra_stats[col] = {}
    n_extra2 = c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(ai_extra2_at,'')<>''").fetchone()[0]
    aes_avg = c.execute("SELECT ROUND(AVG(ai_aesthetic),1) FROM photos "
                        "WHERE ai_aesthetic IS NOT NULL").fetchone()[0]
    c.close()
    return jsonify({"db": os.path.basename(DB), "dates": dates, "n_dates": len(dates),
                    "total_all": total_all, "total_bird": total_bird,
                    "species": species, "version": VERSION,
                    "actions": actions, "n_pose": n_pose,
                    "n_bt": n_bt, "n_ens": n_ens,
                    "n_arb": n_arb, "n_arb_grp": n_arb_grp,
                    "n_extra": n_extra, "n_bd": n_bd, "extra": extra_stats,
                    "n_extra2": n_extra2, "aes_avg": aes_avg})


def _build_where(a):
    where, args = [], []

    st = (a.get("status") or "").strip()
    if st:
        where.append("p.status=?")
        args.append(st)

    vd = (a.get("verdict") or "").strip()
    if vd == "none":
        where.append("(l.verdict IS NULL OR l.verdict='')")
    elif vd:
        where.append("l.verdict=?")
        args.append(vd)

    d1, d2 = norm_date(a.get("date_from")), norm_date(a.get("date_to"))
    if d1:
        where.append(DATE_EXPR + " >= ?")
        args.append(d1)
    if d2:
        where.append(DATE_EXPR + " <= ?")
        args.append(d2)

    def fnum(key):
        v = (a.get(key) or "").strip()
        try:
            return float(v) if v != "" else None
        except ValueError:
            return None

    for key, col, op in (("score_min", "p.score", ">="), ("score_max", "p.score", "<="),
                         ("box_min", "p.box_long", ">="), ("box_max", "p.box_long", "<="),
                         ("iso_min", "p.iso", ">="), ("iso_max", "p.iso", "<=")):
        v = fnum(key)
        if v is not None:
            where.append("%s %s ?" % (col, op))
            args.append(v)

    sh = fnum("shutter_max")
    if sh is not None:
        where.append("p.shutter_s IS NOT NULL AND p.shutter_s <= ?")
        args.append(sh)

    gid = (a.get("group") or "").strip()
    if gid:
        try:
            where.append("p.group_id=?")
            args.append(int(gid))
        except ValueError:
            pass

    q = (a.get("q") or "").strip()
    if q:
        where.append("(p.name LIKE ? OR IFNULL(p.species_ai,'') LIKE ? OR IFNULL(p.species_final,'') LIKE ?"
                     " OR IFNULL(p.species_l14,'') LIKE ? OR IFNULL(p.species_alt,'') LIKE ?"
                     " OR IFNULL(l.species,'') LIKE ? OR IFNULL(l.reason,'') LIKE ?)")
        args += ["%" + q + "%"] * 7

    on = (a.get("online") or "").strip()
    if on == "1":
        where.append("p.online=1")
    elif on == "0":
        where.append("p.online=0")

    # 物种 + 置信度（按选定模型）
    mk = (a.get("model") or DEFAULT_MODEL).strip()
    if mk not in MODEL_COLS:
        mk = DEFAULT_MODEL
    col, pcol, _ = MODEL_COLS[mk]
    sp = (a.get("species") or "").strip()
    if sp:
        where.append("%s = ?" % col)
        args.append(sp)
    c1, c2 = fnum("conf_min"), fnum("conf_max")
    if pcol and (c1 is not None or c2 is not None):
        if c1 is not None:
            where.append("%s >= ?" % pcol)
            args.append(c1)
        if c2 is not None:
            where.append("%s <= ?" % pcol)
            args.append(c2)

    # 模型覆盖
    has = (a.get("has") or "").strip()
    if has == "any2":
        where.append("""((CASE WHEN IFNULL(p.species_bt,'')<>'' THEN 1 ELSE 0 END)
                       + (CASE WHEN IFNULL(p.species_alt,'')<>'' THEN 1 ELSE 0 END)
                       + (CASE WHEN IFNULL(p.species_ai,'')<>'' THEN 1 ELSE 0 END)) >= 2""")
    elif has == "bt_alt":
        where.append("IFNULL(p.species_bt,'')<>'' AND IFNULL(p.species_alt,'')<>''")
    elif has:
        for k in [x for x in has.split(",") if x.strip()]:
            if k in MODEL_COLS:
                cc = MODEL_COLS[k][0]
                where.append("IFNULL(%s,'')<>''" % cc)

    # 模型一致性
    ag = (a.get("agree") or "").strip()
    if ag == "agree":
        where.append("p.species_ens_agree = 1")
    elif ag == "disagree":
        where.append("p.species_ens_agree = 0")
    elif ag == "bt_vs_b32_same":
        where.append("IFNULL(p.species_bt,'')<>'' AND IFNULL(p.species_ai,'')<>'' AND p.species_bt = p.species_ai")
    elif ag == "bt_vs_b32_diff":
        where.append("IFNULL(p.species_bt,'')<>'' AND IFNULL(p.species_ai,'')<>'' AND p.species_bt <> p.species_ai")
    elif ag == "diff_final":
        where.append("IFNULL(p.species_ens,'')<>'' AND IFNULL(p.species_final,'')<>'' AND p.species_ens <> p.species_final")
    elif ag == "arb_diff_ens":
        where.append("IFNULL(p.species_ai2,'')<>'' AND IFNULL(p.species_ens,'')<>'' AND p.species_ai2 <> p.species_ens")
    elif ag == "arb_same_ens":
        where.append("IFNULL(p.species_ai2,'')<>'' AND IFNULL(p.species_ens,'')<>'' AND p.species_ai2 = p.species_ens")

    # ---- AI 连拍裁决（v6 新增）----
    av = (a.get("arb_vote") or "").strip()
    if av:
        where.append("p.species_ai2_vote = ?")
        args.append(av)

    a1 = fnum("arb_conf_min")
    if a1 is not None:
        where.append("p.species_ai2_p >= ?")
        args.append(a1)
    a2 = fnum("arb_stab_min")
    if a2 is not None:
        where.append("p.species_ai2_stab >= ?")
        args.append(a2)

    ha = (a.get("has_arb") or "").strip()
    if ha == "1":
        where.append("IFNULL(p.species_ai2,'')<>''")
    elif ha == "0":
        where.append("IFNULL(p.species_ai2,'')=''")

    # ---- AI 扩展判断（v8）----
    for key, col in (("ai_age", "p.ai_age"), ("ai_sex", "p.ai_sex"),
                     ("ai_pose", "p.ai_pose"), ("ai_habitat", "p.ai_habitat"),
                     ("ai_quality", "p.ai_quality")):
        v = (a.get(key) or "").strip()
        if v:
            where.append("%s = ?" % col)
            args.append(v)

    hq = (a.get("has_extra") or "").strip()
    if hq == "1":
        where.append("IFNULL(p.ai_extra_at,'')<>''")
    elif hq == "0":
        where.append("IFNULL(p.ai_extra_at,'')=''")

    # ---- AI 第三批：生态属性 + 摄影美学（v9）----
    for key, col in (("ai_resident", "p.ai_resident"), ("ai_protect", "p.ai_protect"),
                     ("ai_rarity", "p.ai_rarity"), ("ai_comp", "p.ai_comp"),
                     ("ai_light", "p.ai_light"), ("ai_env", "p.ai_env"),
                     ("ai_plumage_cat", "p.ai_plumage_cat"),
                     ("ai_eye_contact", "p.ai_eye_contact")):
        v = (a.get(key) or "").strip()
        if v:
            where.append("%s = ?" % col)
            args.append(v)

    def fa(key):
        v = (a.get(key) or "").strip()
        try:
            return float(v) if v != "" else None
        except ValueError:
            return None

    ae1, ae2 = fa("aesthetic_min"), fa("aesthetic_max")
    if ae1 is not None:
        where.append("p.ai_aesthetic >= ?")
        args.append(ae1)
    if ae2 is not None:
        where.append("p.ai_aesthetic <= ?")
        args.append(ae2)

    # 归一化美学分（AI 原始分偏保守，归一化后才能挑封面）
    an1 = fa("aesnorm_min")
    if an1 is not None:
        where.append("p.ai_aes_norm >= ?")
        args.append(an1)

    if (a.get("best_frame") or "").strip() == "1":
        where.append("IFNULL(p.ai_aes_in_group,0)>=100")

    bc1 = fa("bgclean_min")
    if bc1 is not None:
        where.append("p.ai_bg_clean >= ?")
        args.append(bc1)

    h2 = (a.get("has_extra2") or "").strip()
    if h2 == "1":
        where.append("IFNULL(p.ai_extra2_at,'')<>''")
    elif h2 == "0":
        where.append("IFNULL(p.ai_extra2_at,'')=''")

    # birder 覆盖
    hb = (a.get("has_bd") or "").strip()
    if hb == "1":
        where.append("IFNULL(p.species_bd,'')<>''")
    elif hb == "0":
        where.append("IFNULL(p.species_bd,'')=''")

    # ---- 姿态 / 鸟眼 / 动作（v5 新增）----
    act = (a.get("action") or "").strip()
    if act:
        where.append("p.action = ?")
        args.append(act)

    eye = (a.get("eye") or "").strip()
    if eye == "both":
        where.append("p.eye_l_vis>=0.3 AND p.eye_r_vis>=0.3")
    elif eye == "one":
        where.append("((p.eye_l_vis>=0.3 AND p.eye_r_vis<0.3) OR (p.eye_l_vis<0.3 AND p.eye_r_vis>=0.3))")
    elif eye == "none":
        where.append("p.eye_l_vis<0.3 AND p.eye_r_vis<0.3")
    elif eye == "any":
        where.append("(p.eye_l_vis>=0.3 OR p.eye_r_vis>=0.3)")

    h1, h2 = fnum("head_min"), fnum("head_max")
    if h1 is not None:
        where.append("p.q_head >= ?")
        args.append(h1)
    if h2 is not None:
        where.append("p.q_head <= ?")
        args.append(h2)

    if (a.get("has_pose") or "").strip() == "1":
        where.append("IFNULL(p.pose_at,'')<>''")
    elif (a.get("has_pose") or "").strip() == "0":
        where.append("IFNULL(p.pose_at,'')=''")

    w = ("WHERE " + " AND ".join(where)) if where else ""
    return w, args, mk


ORDER_MAP = {
    "score": "p.score DESC NULLS LAST, p.id",
    "time": "p.shot_at DESC, p.id DESC",
    "time_asc": "p.shot_at ASC, p.id ASC",
    "group": "p.group_id ASC, p.score DESC",
    "box": "p.box_long DESC NULLS LAST, p.id",
    "conf": "p.species_ens_p DESC NULLS LAST, p.species_bt_p DESC NULLS LAST, p.id",
    "btconf": "p.species_bt_p DESC NULLS LAST, p.id",
    "arbconf": "p.species_ai2_p DESC NULLS LAST, p.id",
    "arbstab": "p.species_ai2_stab DESC NULLS LAST, p.id",
    "bdconf": "p.species_bd_p DESC NULLS LAST, p.id",
    "aes": "p.ai_aesthetic DESC NULLS LAST, p.id",
    "aesnorm": "p.ai_aes_norm DESC NULLS LAST, p.id",
    "bgclean": "p.ai_bg_clean DESC NULLS LAST, p.id",
    "head": "p.q_head DESC NULLS LAST, p.id",
    "iso": "p.iso DESC NULLS LAST, p.id",
    "name": "p.name ASC",
}


@app.route("/api/list")
def api_list():
    import time as _t
    t0 = _t.time()
    a = request.args
    try:
        page = max(1, int(a.get("page", 1)))
    except ValueError:
        page = 1
    try:
        size = min(500, max(1, int(a.get("size", 60))))
    except ValueError:
        size = 60

    w, args, mk = _build_where(a)
    order = ORDER_MAP.get((a.get("order") or "score").strip(), ORDER_MAP["score"])

    c = con()
    total = c.execute(
        "SELECT COUNT(*) FROM photos p LEFT JOIN labels l ON l.photo_id=p.id " + w, args).fetchone()[0]
    rows = c.execute("""
        SELECT p.id,p.name,p.group_id,p.score,p.box_long,p.shot_at,p.online,p.mtime,
               p.W,p.H,p.shutter,p.iso,p.fnum,p.focal,p.q_focus,p.conf,
               p.species_ai2,p.species_ai2_p,p.species_ai2_sci,p.species_ai2_vote,
               p.species_ai2_stab,p.species_ai2_run,
               p.species_ens,p.species_ens_p,p.species_ens_agree,
               p.species_bt,p.species_bt_p,p.species_bt_top3,
               p.species_ai,p.species_p,p.species_l14,p.species_l14_p,
               p.species_alt,p.species_alt_p,p.species_final,p.species_final_src,
               p.action,p.action_p,p.flight_p,p.q_head,p.head_sharp,
               p.eye_l_vis,p.eye_r_vis,p.beak_vis,p.pose_at,
               p.ai_age,p.ai_sex,p.ai_pose,p.ai_habitat,p.ai_quality,
               p.ai_extra_at,p.species_bd,p.species_bd_p,p.species_bd_zh,p.species_bd_src,
               p.ai_resident,p.ai_protect,p.ai_rarity,p.ai_aesthetic,p.ai_comp,
               p.ai_light,p.ai_eye_contact,p.ai_env,p.ai_bg_clean,p.ai_plumage_cat,
               p.ai_extra2_at,p.ai_aes_norm,p.ai_aes_in_group,
               l.verdict,l.species
        FROM photos p LEFT JOIN labels l ON l.photo_id=p.id
        %s ORDER BY %s LIMIT ? OFFSET ?""" % (w, order),
        args + [size, (page - 1) * size]).fetchall()
    c.close()

    col, pcol, _ = MODEL_COLS[mk]
    pcol_fb = pcol or ("species_p" if mk == "final" else None)
    items = []
    for r in rows:
        d = dict(r)
        sp_show = d[col] or d["species_ens"] or d["species_bt"] or d["species_final"] or d["species_ai"]
        sp_p_show = d.get(pcol_fb) if pcol_fb else None
        if mk == "final" and sp_show and d["species_ai"] and sp_show != d["species_ai"]:
            # final 被人工改过，b32 置信度不再代表它
            sp_p_show = None
        if not sp_show and d["species_l14"]:
            sp_show, sp_p_show = d["species_l14"], d["species_l14_p"]
        if not sp_show and d["species_alt"]:
            sp_show, sp_p_show = d["species_alt"], d["species_alt_p"]
        items.append({
            "id": d["id"], "name": d["name"], "group_id": d["group_id"],
            "score": d["score"], "box_long": d["box_long"], "shot_at": d["shot_at"],
            "online": d["online"], "mtime": d["mtime"], "W": d["W"], "H": d["H"],
            "shutter": d["shutter"], "iso": d["iso"], "fnum": d["fnum"], "focal": d["focal"],
            "q_focus": d["q_focus"], "conf": d["conf"],
            "species_ens": d["species_ens"], "species_ens_p": d["species_ens_p"],
            "species_ens_agree": d["species_ens_agree"],
            "species_bt": d["species_bt"], "species_bt_p": d["species_bt_p"],
            "species_ai": d["species_ai"], "species_l14": d["species_l14"],
            "species_alt": d["species_alt"], "species_final": d["species_final"],
            "species_final_src": d["species_final_src"],
            "species_ai2": d["species_ai2"], "species_ai2_p": d["species_ai2_p"],
            "species_ai2_sci": d["species_ai2_sci"], "species_ai2_vote": d["species_ai2_vote"],
            "species_ai2_stab": d["species_ai2_stab"], "species_ai2_run": d["species_ai2_run"],
            "ai_age": d["ai_age"], "ai_sex": d["ai_sex"], "ai_pose": d["ai_pose"],
            "ai_habitat": d["ai_habitat"], "ai_quality": d["ai_quality"],
            "ai_extra_at": d["ai_extra_at"],
            "species_bd": d["species_bd"], "species_bd_p": d["species_bd_p"],
            "species_bd_zh": d["species_bd_zh"], "species_bd_src": d["species_bd_src"],
            "ai_resident": d["ai_resident"], "ai_protect": d["ai_protect"],
            "ai_rarity": d["ai_rarity"], "ai_aesthetic": d["ai_aesthetic"],
            "ai_comp": d["ai_comp"], "ai_light": d["ai_light"],
            "ai_eye_contact": d["ai_eye_contact"], "ai_env": d["ai_env"],
            "ai_bg_clean": d["ai_bg_clean"], "ai_plumage_cat": d["ai_plumage_cat"],
            "ai_extra2_at": d["ai_extra2_at"],
            "ai_aes_norm": d["ai_aes_norm"], "ai_aes_in_group": d["ai_aes_in_group"],
            "verdict": d["verdict"], "label_species": d["species"],
            "sp_show": sp_show, "sp_p_show": sp_p_show,
        })
    return jsonify({"total": total, "page": page, "size": size, "model": mk,
                    "items": items, "ms": int((_t.time() - t0) * 1000)})


@app.route("/api/detail/<int:pid>")
def api_detail(pid):
    c = con()
    p = c.execute("SELECT * FROM photos WHERE id=?", (pid,)).fetchone()
    if not p:
        c.close()
        return jsonify({"ok": False, "msg": "记录不存在"})
    dets = [dict(r) for r in c.execute(
        "SELECT conf,x1,y1,x2,y2,box_long,box_frac,ok FROM detections WHERE photo_id=? "
        "ORDER BY conf DESC", (pid,))]
    labels = [dict(r) for r in c.execute(
        "SELECT photo_id,species,verdict,reason,note,by,at FROM labels WHERE photo_id=?", (pid,))]
    tools = [dict(r) for r in c.execute("""
        SELECT tm.tool, tr.version, tm.quality, tm.quality_label, tm.q_eye, tm.q_eye_grade,               tm.species, tm.species_p, tm.aesthetics, tm.flight, tm.af_point,
               tm.over, tm.under, tm.created_at
        FROM tool_measurements tm LEFT JOIN tool_runs tr ON tr.id=tm.run_id
        WHERE tm.photo_id=? ORDER BY tm.tool""", (pid,))]
    # AI 连拍组裁决记录（该组最近一次）
    arb = None
    if p["species_ai2_run"]:
        r = c.execute("""SELECT id,group_id,n_photos,model,species_zh,species_en,scientific,
                                confidence,reason,features,alternatives,prev_ens,prev_bt,
                                prev_373,verdict,n_samples,consensus,samples,latency_ms,
                                tokens_in,tokens_out,reasoning_tokens,created_at
                         FROM bird_arbitration WHERE id=?""", (p["species_ai2_run"],)).fetchone()
        if r:
            arb = dict(r)
            for k in ("features", "alternatives", "samples"):
                try:
                    arb[k] = json.loads(arb[k]) if arb[k] else []
                except Exception:
                    arb[k] = []
    c.close()
    return jsonify({"ok": True, "photo": dict(p), "detections": dets,
                    "labels": labels, "tools": tools, "arb": arb})


@app.route("/api/export")
def api_export():
    import csv
    import io
    a = request.args
    w, args, mk = _build_where(a)
    order = ORDER_MAP.get((a.get("order") or "score").strip(), ORDER_MAP["score"])
    c = con()
    rows = c.execute("""
        SELECT p.id,p.name,p.shot_at,p.group_id,p.status,p.score,p.box_long,
               p.species_ens,p.species_ens_p,p.species_ens_agree,
               p.species_bt,p.species_bt_p,
               p.species_ai,p.species_p,p.species_l14,p.species_l14_p,
               p.species_alt,p.species_alt_p,p.species_final,p.species_final_src,
               p.action,p.flight_p,p.q_head,p.head_sharp,
               p.eye_l_vis,p.eye_r_vis,p.beak_vis,
               p.iso,p.shutter,p.fnum,p.focal,p.q_focus,p.conf,l.verdict,l.species,p.path
        FROM photos p LEFT JOIN labels l ON l.photo_id=p.id
        %s ORDER BY %s""" % (w, order), args).fetchall()
    c.close()
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(["id", "文件名", "拍摄时间", "组号", "状态", "综合分", "鸟框长边",
                 "融合物种", "融合置信", "模型一致",
                 "BirdTrace物种", "BirdTrace置信",
                 "b32物种", "b32置信", "l14物种", "l14置信", "373物种", "373置信",
                 "旧最终物种", "旧最终来源",
                 "动作", "飞版概率", "头部锐度", "头部锐度原始",
                 "左眼可见", "右眼可见", "喙可见",
                 "ISO", "快门", "光圈", "焦距", "对焦锐度",
                 "检测置信", "标注结论", "标注物种", "完整路径"])
    for r in rows:
        wr.writerow([r["id"], r["name"], r["shot_at"], r["group_id"], r["status"], r["score"],
                     r["box_long"], r["species_ens"], r["species_ens_p"],
                     {1: "一致", 0: "不一致", -1: "单模型"}.get(r["species_ens_agree"], ""),
                     r["species_bt"], r["species_bt_p"],
                     r["species_ai"], r["species_p"], r["species_l14"],
                     r["species_l14_p"], r["species_alt"], r["species_alt_p"],
                     r["species_final"], r["species_final_src"],
                     r["action"], r["flight_p"], r["q_head"], r["head_sharp"],
                     r["eye_l_vis"], r["eye_r_vis"], r["beak_vis"],
                     r["iso"], r["shutter"],
                     r["fnum"], r["focal"], r["q_focus"], r["conf"], r["verdict"],
                     r["species"], r["path"]])
    out = buf.getvalue()
    fn = "筛选导出_%s_%d条.csv" % (datetime.now().strftime("%Y%m%d_%H%M%S"), len(rows))
    return Response("\ufeff" + out, mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''%s"
                             % urllib.parse.quote(fn)})


@app.route("/thumb/<int:pid>")
def thumb(pid):
    c = con()
    r = c.execute("SELECT id,path,ext,mtime,box,online,W,H FROM photos WHERE id=?", (pid,)).fetchone()
    c.close()
    if not r:
        return "", 404
    if not r["online"]:
        return "源文件已失效（换卡或搬移）", 410
    try:
        p = thumb_of(r)
    except Exception:
        p = None
    if not p:
        return "", 404
    return send_file(p, mimetype="image/jpeg", max_age=604800)


@app.route("/image/<int:pid>")
def image(pid):
    kind = request.args.get("kind", "crop")
    if kind not in ("crop", "full"):
        kind = "crop"
    try:
        pad = float(request.args.get("pad", 0.35))
    except ValueError:
        pad = 0.35
    pad = min(3.0, max(0.0, pad))
    try:
        maxpx = int(request.args.get("max", 2400))
    except ValueError:
        maxpx = 2400
    if maxpx not in (0, 1200, 2400, 3200, 4000):
        maxpx = 2400
    p, err, code = big_image(pid, kind, pad, maxpx)
    if not p:
        return err, code
    return send_file(p, mimetype="image/jpeg", max_age=604800)


@app.route("/api/label", methods=["POST"])
def api_label():
    d = request.get_json(force=True)
    pid = int(d["id"])
    v = (d.get("verdict") or "").strip()
    sp = (d.get("species") or "").strip()
    reason = (d.get("reason") or "").strip()
    c = con()
    if not v and not sp:
        c.execute("DELETE FROM labels WHERE photo_id=?", (pid,))
    else:
        c.execute("""INSERT INTO labels(photo_id,species,verdict,reason,by,at) VALUES(?,?,?,?,?,?)
                     ON CONFLICT(photo_id) DO UPDATE SET
                       species=excluded.species, verdict=excluded.verdict,
                       reason=excluded.reason, by=excluded.by, at=excluded.at""",
                  (pid, sp or None, v or None, reason or None, "viewer",
                   datetime.now().isoformat(timespec='seconds')))
    c.commit()
    c.close()
    return jsonify({"ok": True})


@app.route("/api/knowledge")
def api_knowledge():
    """鸟类识别知识库：每个物种的鉴别要点、易混种、案例"""
    sp = (request.args.get("species") or "").strip()
    c = con()
    # 表可能还没建（没跑过 knowledge_build.py）
    has = c.execute("""SELECT COUNT(*) FROM sqlite_master
                       WHERE type='table' AND name='bird_knowledge'""").fetchone()[0]
    if not has:
        c.close()
        return jsonify({"ok": False, "msg": "知识库未建立，先跑 knowledge_build.py",
                        "items": []})
    if sp:
        r = c.execute("SELECT * FROM bird_knowledge WHERE species_zh=?", (sp,)).fetchone()
        if not r:
            c.close()
            return jsonify({"ok": False, "msg": "该物种暂无知识条目", "items": []})
        d = dict(r)
        for k in ("top_features", "confusable"):
            try:
                d[k] = json.loads(d[k]) if d[k] else []
            except Exception:
                d[k] = []
        cases = [dict(x) for x in c.execute("""
            SELECT arb_id,group_id,species_zh,scientific,confidence,verdict,reason,
                   features,alternatives,prev_bt,prev_ens,prev_373,created_at
            FROM bird_knowledge_case WHERE species_zh=? ORDER BY arb_id DESC LIMIT 20""", (sp,))]
        for x in cases:
            for k in ("features", "alternatives"):
                try:
                    x[k] = json.loads(x[k]) if x[k] else []
                except Exception:
                    x[k] = []
        feats = [dict(x) for x in c.execute("""
            SELECT feature,n,avg_conf FROM bird_knowledge_feat
            WHERE species_zh=? ORDER BY n DESC, avg_conf DESC""", (sp,))]
        c.close()
        return jsonify({"ok": True, "item": d, "cases": cases, "features": feats})
    items = [dict(r) for r in c.execute("""
        SELECT species_zh,scientific,n_cases,n_groups,avg_conf,avg_stab,
               top_features,confusable FROM bird_knowledge ORDER BY n_cases DESC""")]
    for d in items:
        for k in ("top_features", "confusable"):
            try:
                d[k] = json.loads(d[k]) if d[k] else []
            except Exception:
                d[k] = []
    n_case = c.execute("SELECT COUNT(*) FROM bird_knowledge_case").fetchone()[0]
    c.close()
    return jsonify({"ok": True, "items": items, "n_species": len(items), "n_cases": n_case})


@app.route("/api/species")
def api_species():
    """物种相册：每个物种的代表照 + 统计"""
    c = con()
    mk = (request.args.get("model") or DEFAULT_MODEL).strip()
    if mk not in MODEL_COLS:
        mk = DEFAULT_MODEL
    col, pcol, _ = MODEL_COLS[mk]
    # 每个物种取综合分最高的一张当封面
    rows = [dict(r) for r in c.execute("""
        SELECT %s sp, COUNT(*) n, COUNT(DISTINCT p.group_id) g,
               ROUND(AVG(p.species_ai2_p),3) ap,
               ROUND(AVG(p.ai_aesthetic),1) aes,
               MAX(p.score) best,
               MIN(p.shot_at) t0, MAX(p.shot_at) t1
        FROM photos p WHERE p.online=1 AND p.status='bird' AND IFNULL(%s,'')<>''
        GROUP BY sp ORDER BY n DESC""" % (col, col))]
    for d in rows:
        cov = c.execute("""SELECT id FROM photos p
                           WHERE p.online=1 AND p.status='bird' AND p.%s=?
                           ORDER BY p.score DESC NULLS LAST, p.id LIMIT 1""" % col,
                        (d["sp"],)).fetchone()
        d["cover_id"] = cov["id"] if cov else None
        d["species"] = d["sp"]
    c.close()
    return jsonify({"ok": True, "model": mk, "items": rows,
                    "n_species": len(rows), "total": sum(x["n"] for x in rows)})


@app.route("/api/report")
def api_report():
    """统计报表：按维度聚合，给数据看板用"""
    c = con()
    out = {}

    def dist(col, where="online=1 AND status='bird'", limit=20):
        return [[r[0], r[1]] for r in c.execute(
            "SELECT %s v, COUNT(*) n FROM photos WHERE %s AND IFNULL(%s,'')<>'' "
            "GROUP BY v ORDER BY n DESC LIMIT %d" % (col, where, col, limit))]

    out["age"] = dist("ai_age")
    out["sex"] = dist("ai_sex")
    out["pose"] = dist("ai_pose")
    out["habitat"] = dist("ai_habitat")
    out["quality"] = dist("ai_quality")
    out["resident"] = dist("ai_resident")
    out["protect"] = dist("ai_protect")
    out["rarity"] = dist("ai_rarity")
    out["comp"] = dist("ai_comp")
    out["light"] = dist("ai_light")
    out["env"] = dist("ai_env")
    out["plumage_cat"] = dist("ai_plumage_cat")
    out["action"] = dist("action")
    out["species"] = dist("species_ai2", limit=30)

    # 按天统计
    out["by_date"] = [[r[0], r[1], r[2]] for r in c.execute("""
        SELECT substr(shot_at,1,10) d, COUNT(*) n, SUM(status='bird') b
        FROM photos WHERE online=1 AND shot_at IS NOT NULL
        GROUP BY d ORDER BY d DESC""")]

    # 分数分布
    out["score_hist"] = [[r[0], r[1]] for r in c.execute("""
        SELECT CAST(score/10 AS INT)*10 b, COUNT(*) n FROM photos
        WHERE online=1 AND status='bird' AND score IS NOT NULL
        GROUP BY b ORDER BY b""")]

    # 美学分布
    out["aesthetic_hist"] = [[r[0], r[1]] for r in c.execute("""
        SELECT CAST(ai_aesthetic/10 AS INT)*10 b, COUNT(*) n FROM photos
        WHERE online=1 AND status='bird' AND ai_aesthetic IS NOT NULL
        GROUP BY b ORDER BY b""")]

    # 保护级别统计
    prot = {r[0]: r[1] for r in c.execute("""
        SELECT ai_protect, COUNT(DISTINCT species_ai2) FROM photos
        WHERE online=1 AND status='bird' AND IFNULL(ai_protect,'')<>''
        GROUP BY ai_protect""")}
    out["protect_species"] = prot

    # 汇总
    out["summary"] = {
        "total": c.execute("SELECT COUNT(*) FROM photos").fetchone()[0],
        "online": c.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0],
        "bird": c.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'").fetchone()[0],
        "groups": c.execute("SELECT COUNT(*) FROM groups").fetchone()[0],
        "species": c.execute("SELECT COUNT(DISTINCT species_ai2) FROM photos "
                            "WHERE online=1 AND status='bird' AND IFNULL(species_ai2,'')<>'' "
                            "AND species_ai2<>'无法判断'").fetchone()[0],
        "arb_groups": c.execute("SELECT COUNT(*) FROM bird_arbitration WHERE ok=1").fetchone()[0],
        "n_extra": c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(ai_extra_at,'')<>''").fetchone()[0],
        "n_extra2": c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(ai_extra2_at,'')<>''").fetchone()[0],
        "n_knowledge": c.execute("SELECT COUNT(*) FROM bird_knowledge").fetchone()[0],
    }
    c.close()
    return jsonify(out)


@app.route("/api/stats")
def api_stats():
    """筛选面板用不到，但便于命令行核对"""
    c = con()
    out = {}
    out["status"] = {r[0]: r[1] for r in c.execute("SELECT status,COUNT(*) FROM photos GROUP BY status")}
    out["verdict"] = {r[0] or "none": r[1] for r in c.execute(
        "SELECT verdict,COUNT(*) FROM labels GROUP BY verdict")}
    out["dates"] = [[r[0], r[1]] for r in c.execute(
        "SELECT %s d, COUNT(*) FROM photos p WHERE p.shot_at IS NOT NULL GROUP BY d ORDER BY d DESC" % DATE_EXPR)]
    out["models"] = {k: c.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(%s,'')<>''" % v[0]).fetchone()[0]
                     for k, v in MODEL_COLS.items()}
    c.close()
    return jsonify(out)


def main():
    global DB, THUMB_W
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--thumb", type=int, default=THUMB_W)
    a = ap.parse_args()
    if not os.path.exists(a.db):
        print("数据库不存在：%s\n先运行 python birddb.py init && python birddb.py import <目录>" % a.db)
        return
    DB = a.db
    THUMB_W = a.thumb
    print("鸟片库查看器 v%s  http://%s:%d" % (VERSION, a.host, a.port))
    print("数据库 %s" % os.path.abspath(DB))
    print("组件版本 viewer.py %s" % COMPONENTS.get("viewer.py", "?"))
    app.run(host=a.host, port=a.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()

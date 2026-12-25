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
import time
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
import species_calendar as SC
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

# /api/meta 的 60 秒内存缓存（P1-4：12 个 GROUP BY 聚合实测 350 ms）
_META_CACHE = {}


# ============================== 基础工具 ==============================

def con():
    c = sqlite3.connect(DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def norm_date(s):
    """'2026-12-13' / '2026:12:13' -> '2026:12:13'（库内统一用冒号）"""
    return (s or "").strip().replace("-", ":")


# 优化（P1-4）：原来用 substr(REPLACE(p.shot_at,'-',':'),1,10)，每次查询都要算表达式，
# 用不上索引。db_optimize.py 已把它物化成 photos.shot_date 生成列 + 索引。
# 这里优先用新列；万一老库还没跑迁移，自动退回原表达式。
def _has_shot_date(c):
    try:
        cols = {r[1] for r in c.execute("PRAGMA table_info(photos)")}
        return "shot_date" in cols
    except Exception:
        return False


_shot_date_ready = None
try:
    _cc = sqlite3.connect(DEFAULT_DB, timeout=10)
    _shot_date_ready = _has_shot_date(_cc)
    _cc.close()
except Exception:
    _shot_date_ready = False

DATE_EXPR = "p.shot_date" if _shot_date_ready else "substr(REPLACE(p.shot_at,'-',':'),1,10)"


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

PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "static", "index.html")


def load_page():
    """页面从 static/index.html 读取（P3-1：把 1631 行内嵌 HTML 拆出去）

    不改成 render_template 的原因：页面里已有大量 JS 字符串拼接，
    再套一层 Jinja2 会引入 {{ }} 冲突。这里只做简单占位符替换。
    """
    try:
        with open(PAGE_FILE, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return "<h1>找不到 static/index.html</h1>"


PAGE = ""   # 兼容旧引用；实际内容由 load_page() 提供


@app.route("/")
def index():
    """页面从 static/index.html 读取（P3-1）

    每次请求都读盘：开发时改 HTML/CSS/JS 刷新即生效，不用重启 viewer。
    """
    page = load_page().replace("__VER__", VERSION).replace(
        "__DB__", os.path.basename(DEFAULT_DB))
    return Response(page, mimetype="text/html")


@app.route("/static/<path:fn>")
def static_file(fn):
    """静态资源（app.css / app.js）"""
    from flask import send_from_directory
    return send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), fn)


@app.route("/物种图鉴_<any>.html")
def guide_file(any=""):
    """物种图鉴（make_guide.py 生成的静态页）"""
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)),
                               "物种图鉴_%s.html" % any, mimetype="text/html")


@app.route("/时间线_<any>.html")
def timeline_file(any=""):
    """时间线图表（timeline.py --html 生成）"""
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)),
                               "时间线_%s.html" % any, mimetype="text/html")


@app.route("/报告_<any>.html")
def report_file(any=""):
    """通用报告页"""
    from flask import send_from_directory
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)),
                               "报告_%s.html" % any, mimetype="text/html")


@app.route("/favicon.ico")
def favicon():
    return Response(status=204)


@app.route("/api/meta")
def api_meta():
    """元数据：日期、物种、各维度分布

    优化（P1-4）：原来每次请求都重跑 12 个 GROUP BY 聚合（实测 350 ms）。
    meta 只在数据变化时才有意义，加 60 秒内存缓存；改库后最多 1 分钟自动刷新。
    """
    global _META_CACHE
    now = time.time()
    if _META_CACHE and (now - _META_CACHE["at"]) < 60:
        return jsonify(_META_CACHE["data"])
    data = _build_meta()
    _META_CACHE = {"at": now, "data": data}
    return jsonify(data)


def _build_meta():
    c = con()
    dates = []
    for r in c.execute("SELECT DISTINCT %s d FROM photos p WHERE p.shot_at IS NOT NULL ORDER BY d DESC" % DATE_EXPR):
        if r[0]:
            dates.append(r[0].replace("-", ":"))
    total_all = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    total_bird = c.execute("SELECT COUNT(*) FROM photos WHERE status='bird'").fetchone()[0]
    species = {}
    for k, (col, _p, _n) in MODEL_COLS.items():
        # 修复（B6）：「无法判断」不是物种，不能出现在物种下拉/报表里。
        # 它仍可通过「AI 存疑」筛选查到，只是不算一个物种条目。
        species[k] = [[r[0], r[1]] for r in c.execute(
            "SELECT %s s, COUNT(*) n FROM photos WHERE %s IS NOT NULL AND %s<>'' "
            "AND %s<>'无法判断' GROUP BY s ORDER BY n DESC" % (col, col, col, col))]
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
    return {"db": os.path.basename(DB), "dates": dates, "n_dates": len(dates),
            "total_all": total_all, "total_bird": total_bird,
            "species": species, "version": VERSION,
            "actions": actions, "n_pose": n_pose,
            "n_bt": n_bt, "n_ens": n_ens,
            "n_arb": n_arb, "n_arb_grp": n_arb_grp,
            "n_extra": n_extra, "n_bd": n_bd, "extra": extra_stats,
            "n_extra2": n_extra2, "aes_avg": aes_avg}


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
               p.ai_protect_src,p.ai_rarity_src,p.ai_species_meta_at,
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
            "ai_protect_src": d["ai_protect_src"], "ai_rarity_src": d["ai_rarity_src"],
            "ai_species_meta_at": d["ai_species_meta_at"],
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
    # 修复（B6）：「无法判断」不算物种，排除（但可通过「AI 存疑」筛选找到）
    rows = [dict(r) for r in c.execute("""
        SELECT %s sp, COUNT(*) n, COUNT(DISTINCT p.group_id) g,
               ROUND(AVG(p.species_ai2_p),3) ap,
               ROUND(AVG(p.ai_aesthetic),1) aes,
               MAX(p.score) best,
               MIN(p.shot_at) t0, MAX(p.shot_at) t1
        FROM photos p WHERE p.online=1 AND p.status='bird' AND IFNULL(%s,'')<>''
          AND %s<>'无法判断'
        GROUP BY sp ORDER BY n DESC""" % (col, col, col))]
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
    # 修复（B6）：「无法判断」不是物种
    out["species"] = [[r[0], r[1]] for r in c.execute("""
        SELECT species_ai2 v, COUNT(*) n FROM photos
        WHERE online=1 AND status='bird' AND IFNULL(species_ai2,'')<>''
          AND species_ai2<>'无法判断'
        GROUP BY v ORDER BY n DESC LIMIT 30""")]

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


@app.route("/api/calendar")
def api_calendar():
    """物种 × 日期拍摄时间表（数据实时从当前 DB 计算，不缓存）"""
    try:
        return jsonify(SC.build_calendar(DB))
    except Exception as e:
        return jsonify({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}), 500


@app.route("/api/calendar.csv")
def api_calendar_csv():
    kind = (request.args.get("kind") or "matrix").strip()
    if kind not in ("matrix", "date_detail", "date_summary", "species_summary"):
        kind = "matrix"
    try:
        data = SC.build_calendar(DB)
        fn, payload = SC.csv_bytes(data, kind)
    except Exception as e:
        return Response("导出失败：%s" % e, status=500, mimetype="text/plain")
    return Response(payload, content_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename*=UTF-8''%s"
                                                     % urllib.parse.quote(fn)})


@app.route("/api/calendar.xlsx")
def api_calendar_xlsx():
    import tempfile
    try:
        data = SC.build_calendar(DB)
        fd, tmp = tempfile.mkstemp(suffix=".xlsx", prefix="species_calendar_")
        os.close(fd)
        try:
            SC.write_workbook(data, tmp)
            with open(tmp, "rb") as f:
                payload = f.read()
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        fn = "物种日期时间表_%s.xlsx" % SC.stamp_for(data)
        return Response(payload,
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename*=UTF-8''%s"
                                                         % urllib.parse.quote(fn)})
    except Exception as e:
        return Response("导出失败：%s" % e, status=500, mimetype="text/plain")


@app.route("/api/calendar.html")
def api_calendar_html():
    try:
        data = SC.build_calendar(DB)
        return Response(SC.render_html(data), mimetype="text/html")
    except Exception as e:
        return Response("生成失败：%s" % e, status=500, mimetype="text/html")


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

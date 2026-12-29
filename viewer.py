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
from collections import Counter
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
import photo_enhance as PE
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

# 读请求结果缓存：以主库 + WAL 文件的大小/mtime 为失效信号，数据一改立即失效。
# v3.10.0：增加磁盘持久缓存（_cache/viewer）与启动预热。原先进程重启后第一次 meta/report 要
# 0.2–0.5s 重建；磁盘缓存校验签名一致即可直接加载，首请求回到毫秒级。
# 设置 BIRDDB_VIEWER_DISK_CACHE=0 可禁用（测试/排障用）。
_READ_CACHE = {}
_LIST_CACHE = {}          # /api/list 查询结果 LRU（进程内；key=原始 query string）
_LIST_CACHE_MAX = 96
_CACHE_DIR = os.path.join(HERE, "_cache", "viewer")
_CACHE_FORMAT = 2
_DISK_CACHE_ENABLED = os.environ.get("BIRDDB_VIEWER_DISK_CACHE", "1").lower() not in ("0", "false", "no")
_MISS = object()


def _cache_sig():
    sig = [DB]
    # 注意不要包含 -shm：只读连接也会刷新它的 mtime，导致缓存几乎永不命中。
    # 主库写/检查点会改 DB，正常写入会改 -wal（大小/时间），足以作失效信号。
    for p in (DB, DB + "-wal"):
        try:
            st = os.stat(p)
            sig.extend((st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append(None)
    return tuple(sig)


def _cache_file(key):
    # 文件名不直接使用用户输入：sha1 固定长，前缀仅便于人看
    import re
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)[:32]
    return os.path.join(_CACHE_DIR, "%s_%s.json" % (safe, hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]))


def _disk_cache_get(key, sig):
    if not _DISK_CACHE_ENABLED:
        return _MISS
    p = _cache_file(key)
    try:
        with open(p, encoding="utf-8") as f:
            payload = json.load(f)
        if (isinstance(payload, dict) and payload.get("format") == _CACHE_FORMAT
                and payload.get("key") == key and tuple(payload.get("sig") or []) == sig):
            return payload.get("data")
    except (OSError, ValueError, TypeError):
        pass
    return _MISS


def _disk_cache_put(key, sig, data):
    if not _DISK_CACHE_ENABLED:
        return
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        p = _cache_file(key)
        tmp = "%s.tmp.%d.%d" % (p, os.getpid(), threading.get_ident())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"format": _CACHE_FORMAT, "key": key, "sig": list(sig), "data": data},
                      f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, p)
    except OSError:
        # 缓存失败绝不影响读请求；下次再重建即可
        pass


def _cached_json(key, builder):
    sig = _cache_sig()
    hit = _READ_CACHE.get(key)
    if hit is not None and hit[0] == sig:
        return hit[1]
    disk = _disk_cache_get(key, sig)
    if disk is not _MISS:
        _READ_CACHE[key] = (sig, disk)
        return disk
    data = builder()
    _READ_CACHE[key] = (sig, data)
    _disk_cache_put(key, sig, data)
    return data


def _warm_specs():
    return [("meta", _build_meta), ("report", _build_report), ("stats", _build_stats),
            ("calendar", lambda: SC.build_calendar(DB)),
            ("species:" + DEFAULT_MODEL, lambda: _build_species(DEFAULT_MODEL))]


def _preload_disk_caches():
    """只从磁盘加载未过期的缓存，不重建（保持服务秒启动）；返回 (loaded, missing)。"""
    sig = _cache_sig()
    loaded = missing = 0
    for k, _fn in _warm_specs():
        hit = _READ_CACHE.get(k)
        if hit is not None and hit[0] == sig:
            loaded += 1
            continue
        disk = _disk_cache_get(k, sig)
        if disk is not _MISS:
            _READ_CACHE[k] = (sig, disk)
            loaded += 1
        else:
            missing += 1
    return loaded, missing


def _warm_all_caches():
    """预热首屏最常用的派生读模型（不依赖 Flask request context）；返回是否全部成功。"""
    ok = True
    for k, fn in _warm_specs():
        try:
            _cached_json(k, fn)
        except Exception as e:
            ok = False
            print("[cache] warm %s failed: %s: %s" % (k, type(e).__name__, e), file=sys.stderr)
    return ok


_WARM_THREAD = None
_WARM_STOP = threading.Event()


def _start_cache_warmer(interval=2.0):
    """后台发现 DB/WAL 签名变化时重建缓存；只在 app main() 启动，测试 import 不起线程。"""
    global _WARM_THREAD
    if _WARM_THREAD is not None:
        return
    _WARM_STOP.clear()

    def loop():
        last = None
        while not _WARM_STOP.is_set():
            try:
                cur = _cache_sig()
                if cur != last:
                    # 只有全部成功才前移 last；遇到写库锁等临时错误，下个 tick 重试
                    if _warm_all_caches():
                        last = _cache_sig()
            except Exception:
                pass
            if _WARM_STOP.wait(interval):
                break
    _WARM_THREAD = threading.Thread(target=loop, name="birddb-cache-warmer", daemon=True)
    _WARM_THREAD.start()


_META_CACHE = {}   # 兼容 v3.6 引用；实际缓存统一走 _READ_CACHE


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
        # table_info 不返回 GENERATED 列；用 table_xinfo 才能识别 fresh DB 的 shot_date 生成列
        cols = {r[1] for r in c.execute("PRAGMA table_xinfo(photos)")}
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
    key = hashlib.md5(("%d|%s|%.2f|%d|%s|%s|%s|%s|%s" % (
        pid, kind, pad, maxpx, r["mtime"], r["box"], r["W"], r["H"], r["processed_at"] or "")).encode()).hexdigest()[:20]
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

    优化：v3.7.0 改为一次扫描内存聚合；并统一按 DB 文件签名缓存，数据改动立即失效。
    """
    return jsonify(_cached_json("meta", _build_meta))


_EXTRA_STAT_COLS = ("ai_age", "ai_sex", "ai_pose", "ai_habitat", "ai_quality",
                    "ai_resident", "ai_protect", "ai_rarity", "ai_light",
                    "ai_comp", "ai_env", "ai_plumage_cat")


def _build_meta():
    """一次顺序扫描 + Python 内存聚合，替代 25 次全表 GROUP BY。

    返回结构与 v3.6.0 完全一致：dates / species[7 个模型] / actions /
    n_pose / n_bt / n_ens / n_arb / n_arb_grp / n_extra / n_bd /
    extra[12 维] / n_extra2 / aes_avg。
    """
    c = con()
    cols = ["shot_at", "status", "action", "pose_at", "species_bt", "species_ens",
            "online", "species_ai2", "ai_extra_at", "species_bd", "ai_extra2_at", "ai_aesthetic"] + list(_EXTRA_STAT_COLS)
    cols = list(dict.fromkeys(cols + [v[0] for v in MODEL_COLS.values()]))
    rows = c.execute("SELECT %s FROM photos" % ",".join(cols)).fetchall()
    c.close()
    dates = set()
    species_c = {k: Counter() for k in MODEL_COLS}
    actions = Counter()
    extra_c = {col: Counter() for col in _EXTRA_STAT_COLS}
    n_bird = n_pose = n_bt = n_ens = n_arb = n_extra = n_bd = n_extra2 = 0
    aes_sum, aes_n = 0.0, 0
    for r in rows:
        online = bool(r["online"])
        if online and r["shot_at"]:
            dates.add(str(r["shot_at"])[:10].replace("-", ":"))
        # v3.10.0：全部鸟相关统计统一口径=在线有鸟（与 /api/list 默认筛选一致）；
        # 旧版这里把 offline/nobird 也算入，KPI 比可筛照片多出几千。
        if not (online and r["status"] == "bird"):
            continue
        n_bird += 1
        for k, (col, _pc, _name) in MODEL_COLS.items():
            v = r[col]
            if v is not None and v != "" and v != "无法判断":
                species_c[k][v] += 1
        actions[r["action"] or ""] += 1
        if r["pose_at"]:
            n_pose += 1
        if r["species_bt"]:
            n_bt += 1
        if r["species_ens"]:
            n_ens += 1
        if r["species_ai2"]:
            n_arb += 1
        if r["ai_extra_at"]:
            n_extra += 1
        if r["species_bd"]:
            n_bd += 1
        for col in _EXTRA_STAT_COLS:
            v = r[col]
            if v is not None and v != "":
                extra_c[col][v] += 1
        if r["ai_extra2_at"]:
            n_extra2 += 1
        if r["ai_aesthetic"] is not None:
            aes_sum += float(r["ai_aesthetic"])
            aes_n += 1
    species = {k: [[name, n] for name, n in cnt.most_common()] for k, cnt in species_c.items()}
    extra_stats = {col: dict(cnt.most_common()) for col, cnt in extra_c.items()}
    c2 = con()
    n_arb_grp = c2.execute(
        "SELECT COUNT(DISTINCT group_id) FROM photos WHERE online=1 AND status='bird' "
        "AND group_id IS NOT NULL AND IFNULL(species_ai2,'')<>''").fetchone()[0]
    c2.close()
    return {"db": os.path.basename(DB), "dates": sorted(dates, reverse=True), "n_dates": len(dates),
            "total_all": len(rows), "total_bird": n_bird,
            "species": species, "version": VERSION,
            "actions": dict(actions.most_common()), "n_pose": n_pose,
            "n_bt": n_bt, "n_ens": n_ens,
            "n_arb": n_arb, "n_arb_grp": n_arb_grp,
            "n_extra": n_extra, "n_bd": n_bd, "extra": extra_stats,
            "n_extra2": n_extra2, "aes_avg": round(aes_sum / aes_n, 1) if aes_n else None}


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

    # 人工星级筛选：stars=0..5 精确（0=未标星）、star_min / star_max 区间
    if _has_stars():
        sx = (a.get("stars") or "").strip()
        if sx.lstrip("-").isdigit() and 0 <= int(sx) <= 5:
            where.append("COALESCE(p.stars,0)=?")
            args.append(int(sx))
        for key, op in (("star_min", ">="), ("star_max", "<=")):
            sv = (a.get(key) or "").strip()
            if sv.lstrip("-").isdigit() and 0 <= int(sv) <= 5:
                where.append("COALESCE(p.stars,0) %s ?" % op)
                args.append(int(sv))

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
                         ("final_min", "p.score_final", ">="), ("final_max", "p.score_final", "<="),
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
    # v3.8.0：默认按全部细项完成后的综合分 v2；旧 L2 技术分保留为 score
    "final": "p.score_final DESC NULLS LAST, p.score DESC NULLS LAST, p.id",
    "score": "p.score DESC NULLS LAST, p.id",
    "time": "p.shot_at DESC, p.id DESC",
    "time_asc": "p.shot_at ASC, p.id ASC",
    "group": "p.group_id ASC, p.score_final DESC NULLS LAST, p.score DESC, p.id",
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
    "stars": "COALESCE(p.stars,0) DESC, p.score_final DESC NULLS LAST, p.score DESC NULLS LAST, p.id",
}

# 老库可能尚未跑过 birddb.connect 补列，防御性检查 photos.stars 是否存在
_stars_col_ok = {}


def _has_stars():
    try:
        if DB not in _stars_col_ok:
            cc = sqlite3.connect(DB, timeout=10)
            cols = {r[1] for r in cc.execute("PRAGMA table_info(photos)")}
            cc.close()
            _stars_col_ok[DB] = "stars" in cols
        return _stars_col_ok[DB]
    except Exception:
        return False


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

    qkey = request.query_string.decode("utf-8", "replace")
    sig_list = _cache_sig()
    _hit = _LIST_CACHE.get(qkey)
    if _hit is not None and _hit[0] == sig_list:
        _LIST_CACHE.pop(qkey, None)
        _LIST_CACHE[qkey] = _hit            # LRU 提升
        _d = _hit[1]
        return jsonify({"total": _d["total"], "page": _d["page"], "size": _d["size"],
                        "model": _d["model"], "items": _d["items"],
                        "ms": int((_t.time() - t0) * 1000)})

    w, args, mk = _build_where(a)
    order = ORDER_MAP.get((a.get("order") or "final").strip(), ORDER_MAP["final"])

    c = con()
    total = c.execute(
        "SELECT COUNT(*) FROM photos p LEFT JOIN labels l ON l.photo_id=p.id " + w, args).fetchone()[0]
    rows = c.execute("""
        SELECT p.id,p.name,p.group_id,p.score,p.score_final,p.box_long,p.shot_at,p.online,p.mtime,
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
               %s AS stars, l.verdict,l.species
        FROM photos p LEFT JOIN labels l ON l.photo_id=p.id
        %s ORDER BY %s LIMIT ? OFFSET ?""" % ("COALESCE(p.stars,0)" if _has_stars() else "0", w, order),
        args + [size, (page - 1) * size]).fetchall()
    c.close()

    col, pcol, _ = MODEL_COLS[mk]
    pcol_fb = pcol or ("species_p" if mk == "final" else None)
    items = []
    for r in rows:
        d = dict(r)
        label_sp = d["species"] if d.get("species") else None
        # 文件头声明的人类标注优先：人工标签非空时，卡片与搜索显示人工物种，不让模型旧种覆盖。
        sp_show = label_sp or d[col] or d["species_ens"] or d["species_bt"] or d["species_final"] or d["species_ai"]
        sp_p_show = None if label_sp else (d.get(pcol_fb) if pcol_fb else None)
        if mk == "final" and sp_show and d["species_ai"] and sp_show != d["species_ai"]:
            # final 被人工改过，b32 置信度不再代表它
            sp_p_show = None
        if not sp_show and d["species_l14"]:
            sp_show, sp_p_show = d["species_l14"], d["species_l14_p"]
        if not sp_show and d["species_alt"]:
            sp_show, sp_p_show = d["species_alt"], d["species_alt_p"]
        items.append({
            "id": d["id"], "name": d["name"], "group_id": d["group_id"],
            "score": d["score"], "score_final": d["score_final"],
            "box_long": d["box_long"], "shot_at": d["shot_at"],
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
            "stars": d.get("stars") or 0,
            "sp_show": sp_show, "sp_p_show": sp_p_show,
        })
    data = {"total": total, "page": page, "size": size, "model": mk, "items": items}
    _LIST_CACHE[qkey] = (sig_list, data)
    if len(_LIST_CACHE) > _LIST_CACHE_MAX:
        _LIST_CACHE.pop(next(iter(_LIST_CACHE)))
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
    try:
        enhancements = PE.list_enhancements(DB, pid, limit=20)
    except Exception:
        enhancements = []
    return jsonify({"ok": True, "photo": dict(p), "detections": dets,
                    "labels": labels, "tools": tools, "arb": arb,
                    "enhancements": enhancements})


@app.route("/api/enhance", methods=["POST"])
def api_enhance():
    """按需生成保真后期成片（非破坏性，不覆盖原件/不改识别分）。

    只走 CPU 的快速 natural/detail 流程；Real-ESRGAN 4x 超分请用 CLI：
        python photo_enhance.py run --id <ID> --sr x4v3
    """
    d = request.get_json(silent=True) or {}
    try:
        pid = int(d.get("id"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "msg": "缺少照片 id"}), 400
    kind = d.get("kind") if d.get("kind") in ("crop", "full") else "crop"
    profile = d.get("profile") if d.get("profile") in ("natural", "detail") else "natural"
    try:
        pad = max(0.0, min(0.6, float(d.get("pad", 0.15))))
    except (TypeError, ValueError):
        pad = 0.15
    try:
        rec = PE.enhance_photo(DB, pid, kind=kind, profile=profile, pad=pad,
                               denoise="auto", sr="none", created_by="viewer")
    except ValueError as e:
        return jsonify({"ok": False, "msg": str(e)}), 404
    except Exception as e:
        return jsonify({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}), 500
    return jsonify({"ok": True, "enhancement": rec})


@app.route("/api/enhancements/<int:pid>")
def api_enhancements(pid):
    try:
        rows = PE.list_enhancements(DB, pid, limit=50)
    except Exception as e:
        return jsonify({"ok": False, "msg": "%s: %s" % (type(e).__name__, e), "items": []}), 500
    return jsonify({"ok": True, "items": rows})


@app.route("/enhanced/<int:eid>")
def enhanced_file(eid):
    c = con()
    r = c.execute("SELECT out_path FROM enhancements WHERE id=?", (eid,)).fetchone()
    c.close()
    if not r or not os.path.isfile(r["out_path"]):
        return "增强成片不存在", 404
    download = request.args.get("download") == "1"
    fn = os.path.basename(r["out_path"])
    return send_file(r["out_path"], mimetype="image/jpeg", max_age=604800,
                     as_attachment=download, download_name=fn)


@app.route("/api/export")
def api_export():
    import csv
    import io
    a = request.args
    w, args, mk = _build_where(a)
    order = ORDER_MAP.get((a.get("order") or "final").strip(), ORDER_MAP["final"])
    c = con()
    rows = c.execute("""
        SELECT p.id,p.name,p.shot_at,p.group_id,p.status,p.score,p.score_final,p.box_long,
               p.species_ens,p.species_ens_p,p.species_ens_agree,
               p.species_bt,p.species_bt_p,
               p.species_ai,p.species_p,p.species_l14,p.species_l14_p,
               p.species_alt,p.species_alt_p,p.species_final,p.species_final_src,
               p.action,p.flight_p,p.q_head,p.head_sharp,
               p.eye_l_vis,p.eye_r_vis,p.beak_vis,
               p.iso,p.shutter,p.fnum,p.focal,p.q_focus,p.conf,l.verdict,l.species,p.path,
               %s AS stars
        FROM photos p LEFT JOIN labels l ON l.photo_id=p.id
        %s ORDER BY %s""" % ("COALESCE(p.stars,0)" if _has_stars() else "0", w, order), args).fetchall()
    c.close()
    buf = io.StringIO()
    wr = csv.writer(buf)
    wr.writerow(["id", "文件名", "拍摄时间", "组号", "状态", "综合分（旧技术v1）", "后置综合分v2", "鸟框长边",
                 "融合物种", "融合置信", "模型一致",
                 "BirdTrace物种", "BirdTrace置信",
                 "b32物种", "b32置信", "l14物种", "l14置信", "373物种", "373置信",
                 "旧最终物种", "旧最终来源",
                 "动作", "飞版概率", "头部锐度", "头部锐度原始",
                 "左眼可见", "右眼可见", "喙可见",
                 "ISO", "快门", "光圈", "焦距", "对焦锐度",
                 "检测置信", "标注结论", "标注物种", "完整路径", "星级"])
    for r in rows:
        wr.writerow([r["id"], r["name"], r["shot_at"], r["group_id"], r["status"], r["score"], r["score_final"],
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
                     r["species"], r["path"], r["stars"] or 0])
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
    has_sp = "species" in d
    sp = (d.get("species") or "").strip() if has_sp else None
    reason = (d.get("reason") or "").strip()
    c = con()
    if not v and not sp:
        # 清除：直接删行（旧实现前端总带自动物种，导致“清除”变成仅写回一个模型猜测的 labels 行）
        c.execute("DELETE FROM labels WHERE photo_id=?", (pid,))
    else:
        if not has_sp:
            old = c.execute("SELECT species FROM labels WHERE photo_id=?", (pid,)).fetchone()
            sp = old["species"] if old else None
        c.execute("""INSERT INTO labels(photo_id,species,verdict,reason,by,at) VALUES(?,?,?,?,?,?)
                     ON CONFLICT(photo_id) DO UPDATE SET
                       species=excluded.species, verdict=excluded.verdict,
                       reason=excluded.reason, by=excluded.by, at=excluded.at""",
                  (pid, sp or None, v or None, reason or None, "viewer",
                   datetime.now().isoformat(timespec='seconds')))
    c.commit()
    c.close()
    return jsonify({"ok": True})


# ============================== 人工星级 1-5 与星标精选导出 ==============================

@app.route("/api/star", methods=["POST"])
def api_star():
    d = request.get_json(force=True, silent=True) or {}
    if d.get("id") is not None:
        ids = [d["id"]]
    elif isinstance(d.get("ids"), list):
        ids = d["ids"]
    else:
        ids = []
    try:
        ids = [int(x) for x in ids][:500]
        st = int(d.get("stars"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "msg": "id / stars 参数格式错误"}), 400
    if not ids or st not in (0, 1, 2, 3, 4, 5):
        return jsonify({"ok": False, "msg": "缺少有效照片 id，或星级不在 0-5 之间"}), 400
    if not _has_stars():
        # 触发 MIGRATE_COLS 自动补列
        birddb.connect(DB).close()
        _stars_col_ok[DB] = True
    now = datetime.now().isoformat(timespec="seconds")
    c = con()
    found = 0
    for pid in ids:
        cur = c.execute("UPDATE photos SET stars=?, star_at=? WHERE id=?",
                        (st, now if st > 0 else None, pid))
        found += cur.rowcount or 0
    c.commit()
    c.close()
    return jsonify({"ok": True, "stars": st, "updated": found, "ids": ids})


@app.route("/api/star_stats")
def api_star_stats():
    counts = {str(i): 0 for i in range(6)}
    if _has_stars():
        c = con()
        for k, n in c.execute("SELECT COALESCE(stars,0) s, COUNT(*) n FROM photos WHERE online=1 GROUP BY s"):
            counts[str(int(k or 0))] = n
        c.close()
    total_starred = sum(n for k, n in counts.items() if k != "0")
    return jsonify({"ok": True, "counts": counts, "total_starred": total_starred})


@app.route("/starred_album.html")
def starred_album_html():
    import starred_album as SA
    min_stars = request.args.get("min_stars", "1")
    try:
        min_stars = min(5, max(1, int(min_stars)))
    except ValueError:
        min_stars = 1
    order = request.args.get("order", "stars")
    per_page = 1 if request.args.get("per_page") == "1" else 2
    rows = SA.load_starred(DB, min_stars=min_stars, group_by=order)
    html = SA.build_album_html(rows, min_stars=min_stars, per_page=per_page, group_by=order)
    return Response(html, mimetype="text/html; charset=utf-8")


@app.route("/api/starred.pdf")
@app.route("/api/starred_pdf")
def api_starred_pdf():
    import starred_album as SA
    min_stars = request.args.get("min_stars", "1")
    try:
        min_stars = min(5, max(1, int(min_stars)))
    except ValueError:
        min_stars = 1
    order = request.args.get("order", "stars")
    per_page = 1 if request.args.get("per_page") == "1" else 2
    rows = SA.load_starred(DB, min_stars=min_stars, group_by=order)
    if not rows:
        return jsonify({"ok": False, "msg": "还没有符合条件的星标照片（请先给照片标 1-5 星）"}), 400
    out_dir = os.path.join(HERE, "_starred_album")
    os.makedirs(out_dir, exist_ok=True)
    fn = "星标精选集_%s星以上_%s.pdf" % ("%d" % min_stars, datetime.now().strftime("%Y%m%d_%H%M%S"))
    out_pdf = os.path.join(out_dir, fn)
    SA.export_pdf(DB, out_pdf, min_stars=min_stars, order=order, per_page=per_page)
    return send_file(out_pdf, mimetype="application/pdf", as_attachment=True,
                     download_name=fn)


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


def _build_species(mk=DEFAULT_MODEL):
    """物种相册数据构建（纯函数，无 request 依赖，可预热/持久化）。"""
    if mk not in MODEL_COLS:
        mk = DEFAULT_MODEL
    c = con()
    col, pcol, _ = MODEL_COLS[mk]
    ap_sql = ("ROUND(AVG(species_p),3) AS ap" if pcol else "NULL AS ap")
    # 每个物种取综合分最高的一张当封面。
    # v3.7.0 窗口去 N+1；v3.10.0：ap 按所选模型置信列算，不再永远 avg(species_ai2_p)。
    rows = [dict(r) for r in c.execute("""
        WITH f AS (
            SELECT p.id, p.%s AS sp, p.%s AS species_p, p.group_id, p.ai_aesthetic,
                   p.score, p.score_final, p.shot_at
            FROM photos p
            WHERE p.online=1 AND p.status='bird'
              AND p.%s IS NOT NULL AND p.%s<>'' AND p.%s<>'无法判断'
        ), agg AS (
            SELECT sp, COUNT(*) n, COUNT(DISTINCT group_id) g,
                   %s,
                   ROUND(AVG(ai_aesthetic),1) aes,
                   MAX(score) best, MAX(score_final) best_final,
                   MIN(shot_at) t0, MAX(shot_at) t1
            FROM f GROUP BY sp
        ), ranked AS (
            SELECT id, sp, ROW_NUMBER() OVER (
                PARTITION BY sp ORDER BY score_final DESC NULLS LAST, score DESC NULLS LAST, id) rn
            FROM f
        )
        SELECT agg.sp, agg.n, agg.g, agg.ap, agg.aes, agg.best, agg.best_final,
               agg.t0, agg.t1, ranked.id AS cover_id
        FROM agg JOIN ranked ON ranked.sp=agg.sp AND ranked.rn=1
        ORDER BY agg.n DESC""" % (col, pcol or "species_p", col, col, col, ap_sql))]
    for d in rows:
        d["species"] = d["sp"]
    c.close()
    return {"ok": True, "model": mk, "items": rows,
            "n_species": len(rows), "total": sum(x["n"] for x in rows)}


@app.route("/api/species")
def api_species():
    """物种相册：每个物种的代表照 + 统计（内存+磁盘签名缓存）"""
    mk = (request.args.get("model") or DEFAULT_MODEL).strip()
    if mk not in MODEL_COLS:
        mk = DEFAULT_MODEL
    return jsonify(_cached_json("species:" + mk, lambda: _build_species(mk)))


@app.route("/api/report")
def api_report():
    return jsonify(_cached_json("report", _build_report))


def _build_report():
    """统计报表：一次有序扫描后在内存聚合，返回结构与 v3.6.0 一致。"""
    c = con()
    out = {}
    dims = ("ai_age", "ai_sex", "ai_pose", "ai_habitat", "ai_quality",
            "ai_resident", "ai_protect", "ai_rarity", "ai_comp", "ai_light",
            "ai_env", "ai_plumage_cat", "action")
    cols = list(dims) + ["online", "status", "shot_at", "species_ai2", "score", "score_final",
                         "ai_aesthetic", "ai_extra_at", "ai_extra2_at"]
    rows = c.execute("SELECT %s FROM photos" % ",".join(cols)).fetchall()
    dists = {d: Counter() for d in dims}
    species_c = Counter()
    by_date = {}
    score_hist = Counter()
    final_hist = Counter()
    aes_hist = Counter()
    protect_species = {}
    total = online_n = bird_n = n_extra = n_extra2 = 0
    for r in rows:
        total += 1
        on = bool(r["online"])
        bird = on and r["status"] == "bird"
        if on:
            online_n += 1
        if bird:
            bird_n += 1
        if bird:
            for d in dims:
                v = r[d]
                if v is not None and v != "":
                    dists[d][v] += 1
            v = r["species_ai2"]
            if v is not None and v != "" and v != "无法判断":
                species_c[v] += 1
            sc = r["score"]
            if sc is not None:
                score_hist[int(sc / 10) * 10] += 1
            sf = r["score_final"]
            if sf is not None:
                final_hist[int(sf / 10) * 10] += 1
            aes = r["ai_aesthetic"]
            if aes is not None:
                aes_hist[int(aes / 10) * 10] += 1
            prot = r["ai_protect"]
            if prot:
                s = protect_species.setdefault(prot, set())
                if v is not None:
                    s.add(v)
            if r["ai_extra_at"]:
                n_extra += 1
            if r["ai_extra2_at"]:
                n_extra2 += 1
        if on and r["shot_at"] is not None:
            d = str(r["shot_at"])[:10]
            cell = by_date.setdefault(d, [0, 0])
            cell[0] += 1
            if r["status"] == "bird":
                cell[1] += 1

    # API 键名沿用 v3.6.0（age/sex/...），内部列名是 ai_age/ai_sex/...
    out_names = {"ai_age": "age", "ai_sex": "sex", "ai_pose": "pose",
                 "ai_habitat": "habitat", "ai_quality": "quality",
                 "ai_resident": "resident", "ai_protect": "protect",
                 "ai_rarity": "rarity", "ai_comp": "comp", "ai_light": "light",
                 "ai_env": "env", "ai_plumage_cat": "plumage_cat", "action": "action"}
    for d in dims:
        out[out_names[d]] = [[v, n] for v, n in dists[d].most_common(20)]
    out["species"] = [[v, n] for v, n in species_c.most_common(30)]
    out["by_date"] = [[d, v[0], v[1]] for d, v in sorted(by_date.items(), reverse=True)]
    out["score_hist"] = [[b, score_hist[b]] for b in sorted(score_hist)]
    out["final_score_hist"] = [[b, final_hist[b]] for b in sorted(final_hist)]
    out["aesthetic_hist"] = [[b, aes_hist[b]] for b in sorted(aes_hist)]
    out["protect_species"] = {k: len(v) for k, v in protect_species.items()}

    c2 = con()
    groups_n = c2.execute("SELECT COUNT(DISTINCT group_id) FROM photos "
                          "WHERE online=1 AND status='bird' AND group_id IS NOT NULL").fetchone()[0]
    arb_groups = c2.execute("SELECT COUNT(DISTINCT group_id) FROM photos "
                            "WHERE online=1 AND status='bird' AND group_id IS NOT NULL "
                            "AND IFNULL(species_ai2,'')<>''").fetchone()[0]
    try:
        knowledge_n = c2.execute("SELECT COUNT(*) FROM bird_knowledge").fetchone()[0]
    except sqlite3.Error:
        knowledge_n = 0
    c.close()
    c2.close()
    out["summary"] = {
        "total": total, "online": online_n, "bird": bird_n,
        "groups": groups_n, "species": len(species_c), "arb_groups": arb_groups,
        "n_extra": n_extra, "n_extra2": n_extra2, "n_knowledge": knowledge_n,
    }
    return out


def _calendar_cached():
    """保留接口返回的生成时间为本次请求时间；底层矩阵按 DB 文件签名缓存。"""
    return dict(_cached_json("calendar", lambda: SC.build_calendar(DB)), generated_at=time.strftime("%Y-%m-%d %H:%M:%S"))


@app.route("/api/calendar")
def api_calendar():
    """物种 × 日期拍摄时间表（按 DB 签名缓存，数据一改立即重建）"""
    try:
        return jsonify(_calendar_cached())
    except Exception as e:
        return jsonify({"ok": False, "msg": "%s: %s" % (type(e).__name__, e)}), 500


@app.route("/api/calendar.csv")
def api_calendar_csv():
    kind = (request.args.get("kind") or "matrix").strip()
    if kind not in ("matrix", "date_detail", "date_summary", "species_summary"):
        kind = "matrix"
    try:
        data = _calendar_cached()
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
        data = _calendar_cached()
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
        data = _calendar_cached()
        return Response(SC.render_html(data), mimetype="text/html")
    except Exception as e:
        return Response("生成失败：%s" % e, status=500, mimetype="text/html")


@app.route("/api/stats")
def api_stats():
    """筛选面板用不到，但便于命令行核对（内存+磁盘签名缓存）"""
    return jsonify(_cached_json("stats", _build_stats))


def _build_stats():
    # v3.7.0：一次扫描替代十余次 COUNT(DISTINCT col)/GROUP BY。
    c = con()
    out = {}
    status_c, verdict_c, date_c = Counter(), Counter(), Counter()
    model_c = {k: 0 for k in MODEL_COLS}
    cols = ["status", "shot_at"] + [v[0] for v in MODEL_COLS.values()]
    for r in c.execute("SELECT %s FROM photos" % ",".join(cols)):
        status_c[r["status"]] += 1
        if r["shot_at"] is not None:
            date_c[str(r["shot_at"])[:10].replace("-", ":")] += 1
        for k, (col, _pc, _name) in MODEL_COLS.items():
            if r[col]:
                model_c[k] += 1
    for r in c.execute("SELECT verdict,COUNT(*) FROM labels GROUP BY verdict"):
        verdict_c[r[0] or "none"] += r[1]
    c.close()
    out["status"] = dict(status_c)
    out["verdict"] = dict(verdict_c)
    out["dates"] = [[d, date_c[d]] for d in sorted(date_c, reverse=True)]
    out["models"] = model_c
    return out


def main():
    global DB, THUMB_W
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--thumb", type=int, default=THUMB_W)
    ap.add_argument("--no-cache-warmer", action="store_true",
                    help="不启动后台缓存预热线程（仍使用内存/磁盘缓存）")
    ap.add_argument("--warm-cache-only", action="store_true",
                    help="只构建并写盘首屏读模型缓存后退出（部署/批处理后调用）")
    a = ap.parse_args()
    if not os.path.exists(a.db):
        print("数据库不存在：%s\n先运行 python birddb.py init && python birddb.py import <目录>" % a.db)
        return
    DB = a.db
    THUMB_W = a.thumb
    print("鸟片库查看器 v%s  http://%s:%d" % (VERSION, a.host, a.port))
    print("数据库 %s" % os.path.abspath(DB))
    print("组件版本 viewer.py %s" % COMPONENTS.get("viewer.py", "?"))
    if a.warm_cache_only:
        _tw = time.perf_counter()
        _ok = _warm_all_caches()
        print("[cache] 预热%s，用时 %.1f ms（磁盘缓存→%s）" % (
            "完成" if _ok else "部分失败", (time.perf_counter() - _tw) * 1000, _CACHE_DIR))
        return
    _tw = time.perf_counter()
    _loaded, _missing = _preload_disk_caches()
    print("[cache] 磁盘缓存预载 %d/%d（%d 缺失，后台构建；%.1f ms）" % (
        _loaded, _loaded + _missing, _missing, (time.perf_counter() - _tw) * 1000))
    if not a.no_cache_warmer:
        # 缺失项后台建，不再让 app.run 之前同步等 1.5s；首次请求若撞上未建完会自行构建。
        _start_cache_warmer()
    app.run(host=a.host, port=a.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()

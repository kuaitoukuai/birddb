# -*- coding: utf-8 -*-
"""starred_album.py —— 星标精选集导出（1-5 星人工标记 → HTML 预览 / PDF）

把查看器里标记星级的照片导出成适合打印/收藏的 PDF 精选集：
  - 默认按星级降序（5★ 在前，同星级按 score_final 综合分排序），也可按物种分组；
  - A4 竖版，每页 2 张（默认）或 1 张大幅，图片保持原始宽高比不拉伸；
  - 每张附：星级、物种（人工标签优先于 AI 裁决）与学名、文件名、拍摄时间、连拍组、
    快门/光圈/ISO/焦距、综合分 v2、页码；
  - 离线 PDF / CLI 导出把图片以 base64 内嵌到 HTML（并发解码加速）；
  - 在线预览（viewer `/starred_album.html`）传 URL `uris` 直接复用 `/image` 缓存与大图懒加载，秒开。

命令行：
    python starred_album.py --min-stars 3 --out 星标精选.pdf
    python starred_album.py --min-stars 1 --order species --per-page 1
"""
import os
import sys
import base64
import sqlite3
import tempfile
import pathlib
import html as _html
import argparse
from datetime import datetime
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
MAX_EXPORT_N = 300     # 单次导出照片上限，避免超大 HTML/内存膨胀

CHROME_CANDIDATES = [
    os.path.expandvars(r"%LOCALAPPDATA%\ms-playwright\chromium-1243\chrome-win64\chrome.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\ms-playwright\chromium_headless_shell-1243\chrome-headless-shell-win64\chrome-headless-shell.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
]


def _esc(s):
    return _html.escape("" if s is None else str(s))


def _star_str(n):
    n = max(0, min(5, int(n or 0)))
    return "★" * n + "☆" * (5 - n)


def load_starred(db, min_stars=1, group_by="stars", max_n=MAX_EXPORT_N):
    """读取 online=1 且 stars >= min_stars 的照片（含非 bird 状态——用户主动打星均入选）。

    老库没有 stars 列时直接返回 []（路由走「无星标」提示而不是 500）。
    """
    min_stars = max(0, min(5, int(min_stars or 1)))
    max_n = max(1, min(2000, int(max_n or MAX_EXPORT_N)))
    con = sqlite3.connect("file:" + os.path.abspath(db) + "?mode=ro", uri=True, timeout=60)
    con.row_factory = sqlite3.Row
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
        if "stars" not in cols:
            return []
        rows = [dict(r) for r in con.execute("""
            SELECT p.id, p.name, p.path, p.ext, p.box, p.W, p.H, p.mtime, p.stars, p.star_at,
                   p.shot_at, p.group_id, p.score, p.score_final, p.shutter, p.iso, p.fnum,
                   p.focal, p.species_ai2, p.species_ai2_sci, p.species_ens, p.species_bt, p.species_ai,
                   l.species AS label_species, l.verdict AS label_verdict
            FROM photos p LEFT JOIN labels l ON l.photo_id=p.id
            WHERE p.online=1 AND p.stars >= ?
            ORDER BY p.id""", (min_stars,))]
    finally:
        con.close()
    total_match = len(rows)
    for r in rows:
        sp = r.get("label_species") or r.get("species_ai2") or r.get("species_ens") or r.get("species_bt") or r.get("species_ai") or "未识别"
        if sp == "无法判断" and r.get("species_bt"):
            sp = "未确认（参考：" + str(r["species_bt"]) + "）"
        r["sp_show"] = sp
        r["sci_show"] = (r.get("species_ai2_sci") or "") if r.get("species_ai2") == sp else ""
        sfinal = r.get("score_final") if r.get("score_final") is not None else (r.get("score") or 0)
        r["_sf"] = sfinal or 0
    if group_by == "species":
        rows.sort(key=lambda r: (r["sp_show"], -(r.get("stars") or 0), -r["_sf"], r.get("shot_at") or "", r["id"]))
    elif group_by == "time":
        rows.sort(key=lambda r: (r.get("shot_at") or "", -(r.get("stars") or 0), r["id"]))
    else:
        rows.sort(key=lambda r: (-(r.get("stars") or 0), -r["_sf"], r.get("shot_at") or "", r["id"]))
    truncated = total_match > max_n
    rows = rows[:max_n]
    for r in rows:
        r["_truncated_from"] = total_match if truncated else 0
    _fill_missing_sci(rows, db)
    return rows


def _fill_missing_sci(rows, db):
    need = {r["sp_show"] for r in rows if not r.get("sci_show") and "（" not in r["sp_show"] and r["sp_show"] not in ("未识别", "无法判断")}
    if not need:
        return
    try:
        con = sqlite3.connect("file:" + os.path.abspath(db) + "?mode=ro", uri=True, timeout=30)
        try:
            found = {}
            qm = ",".join("?" * len(need))
            for nm, sc in con.execute(
                    f"SELECT species_ai2, species_ai2_sci FROM photos WHERE species_ai2 IN ({qm}) AND IFNULL(species_ai2_sci,'')<>''", list(need)):
                found.setdefault(nm, sc)
        finally:
            con.close()
        for r in rows:
            if not r.get("sci_show"):
                r["sci_show"] = found.get(r["sp_show"], "")
    except Exception:
        pass


def _img_data_uri(r, maxpx=1400, pad=0.32):
    """解码并裁切（不写原图），编码为 JPEG base64 data URI。优先复用已缓存的裁切大图。"""
    import cv2
    import viewer
    # 优先走 viewer 的大图缓存（命中时无需重解原图，提速 10-50 倍）
    try:
        cache_p, err, _code = viewer.big_image(r["id"], "crop", pad, 1600)
        if cache_p and os.path.isfile(cache_p):
            raw = open(cache_p, "rb").read()
            return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
    except Exception:
        pass
    img = viewer.load_preview_of(dict(r))
    if img is None:
        return ""
    h, w = img.shape[:2]
    if r.get("box"):
        try:
            import json
            b = json.loads(r["box"])
            sx, sy = w / float(r.get("W") or w), h / float(r.get("H") or h)
            x1, y1, x2, y2 = b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy
            px, py = (x2 - x1) * pad, (y2 - y1) * pad
            X1, Y1 = max(0, int(x1 - px)), max(0, int(y1 - py))
            X2, Y2 = min(w, int(x2 + px)), min(h, int(y2 + py))
            if X2 - X1 > 40 and Y2 - Y1 > 40:
                img = img[Y1:Y2, X1:X2]
        except Exception:
            pass
    h, w = img.shape[:2]
    if max(w, h) > maxpx:
        sc = maxpx / float(max(w, h))
        img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode("ascii")


def _build_uris_parallel(rows):
    """并发 4 线程生成 base64 图片（RAW 解码与 JPEG 编码均释放 GIL，提速约 3–4 倍）。"""
    from concurrent.futures import ThreadPoolExecutor
    if not rows:
        return {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        vals = list(ex.map(_img_data_uri, rows))
    return {r["id"]: vals[i] for i, r in enumerate(rows)}


def build_album_html(rows, min_stars=1, per_page=2, group_by="stars", title="星标精选集", uris=None):
    per_page = 1 if int(per_page or 2) == 1 else 2
    star_cnt = Counter(int(r.get("stars") or 0) for r in rows)
    species_set = sorted({r["sp_show"] for r in rows if r["sp_show"] not in ("未识别", "无法判断") and "（" not in r["sp_show"]})
    truncated_from = rows[0].get("_truncated_from", 0) if rows else 0

    pages = []
    cur = []
    cur_sp = None
    for r in rows:
        sp = r["sp_show"]
        if group_by == "species" and cur and (len(cur) == per_page or sp != cur_sp):
            pages.append(cur); cur = []
        elif len(cur) == per_page:
            pages.append(cur); cur = []
        cur.append(r); cur_sp = sp
    if cur:
        pages.append(cur)

    total_pages = 1 + (1 if species_set else 0) + len(pages)
    mode_txt = {"stars": "按星级与综合分排序", "species": "按物种分组", "time": "按拍摄时间排序"}.get(group_by, group_by)
    img_h_mm = 222 if per_page == 1 else 106

    def photo_card(r, idx):
        uri = (uris or {}).get(r["id"], "") if uris is not None else _img_data_uri(r)
        when = (r.get("shot_at") or "").replace(":", "-", 2)
        exif = " · ".join([x for x in [
            r.get("shutter"), ("光圈 f/" + str(round(r["fnum"], 1))) if r.get("fnum") else None,
            ("ISO " + str(int(r["iso"]))) if r.get("iso") else None,
            ("焦距 " + str(int(r["focal"])) + "mm") if r.get("focal") else None] if x])
        sci = ('<span class="sci">%s</span>' % _esc(r["sci_show"])) if r.get("sci_show") else ""
        return (
            '<div class="card">'
            '<div class="imgwrap" style="height:%dmm"><img src="%s" loading="%s" alt=""/></div>'
            '<div class="cap">'
            '<div class="l1"><span class="stars">%s</span> <span class="sp">%s</span>%s <span class="fn">%s</span></div>'
            '<div class="l2">第 %d / %d 张 · 编号 #%s · 连拍组 %s</div>'
            '<div class="l3">%s%s%s</div>'
            '</div></div>'
        ) % (
            img_h_mm, _esc(uri) if not uri.startswith("data:") else uri,
            "eager" if uri.startswith("data:") else "lazy", _star_str(r.get("stars") or 0),
            _esc(r["sp_show"]), sci, _esc(r["name"]),
            idx, len(rows), r["id"], _esc(r.get("group_id") or "—"),
            _esc(when), ("　·　" + _esc(exif)) if exif else "",
            ("　·　综合分 %.1f" % r["_sf"]) if r.get("_sf") else "",
        )

    out = ['<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>%s</title>' % _esc(title)]
    out.append("""<style>
@page { size: A4 portrait; margin: 0; }
* { box-sizing: border-box; }
body { margin: 0; padding: 0; font-family: "Microsoft YaHei", "SimHei", "PingFang SC", sans-serif; color: #222; background: #fff; }
.page { width: 210mm; height: 297mm; position: relative; overflow: hidden; page-break-after: always; padding: 10mm 11mm 14mm; background: #fff; }
.page:last-child { page-break-after: auto; }
.cover { display: flex; flex-direction: column; justify-content: center; align-items: center; text-align: center; background: #f8f7f4; }
.cover h1 { font-size: 30pt; margin: 0 0 6mm; color: #1e2a36; letter-spacing: 1.5pt; }
.cover .sub { font-size: 13pt; color: #556; margin-bottom: 10mm; }
.badgebox { background: #fff; border: 1px solid #e2dfd7; border-radius: 3mm; padding: 6mm 10mm; margin: 4mm 0; min-width: 110mm; }
.row { display: flex; justify-content: space-between; font-size: 12pt; margin: 3mm 0; }
.stars { color: #e6a100; letter-spacing: 1px; font-weight: bold; }
.meta { font-size: 10.5pt; color: #666; margin-top: 10mm; line-height: 1.8; }
.index h2 { font-size: 18pt; margin: 2mm 0 5mm; border-bottom: 2px solid #2b4a6f; padding-bottom: 2mm; }
.index table { width: 100%; border-collapse: collapse; font-size: 10pt; }
.index td, .index th { border-bottom: 0.4px solid #ddd; padding: 1.8mm 2mm; text-align: left; }
.card { border: 0.5px solid #e6e6e6; border-radius: 2mm; overflow: hidden; margin-bottom: 5mm; background: #fff; page-break-inside: avoid; }
.imgwrap { background: #15181d; display: flex; align-items: center; justify-content: center; }
.imgwrap img { max-width: 100%; max-height: 100%; width: auto; height: auto; object-fit: contain; display: block; }
.cap { padding: 2.4mm 3.5mm; }
.cap .l1 { font-size: 13pt; font-weight: bold; display: flex; align-items: baseline; gap: 2.5mm; flex-wrap: wrap; }
.cap .l1 .stars { font-size: 11.5pt; }
.cap .l1 .sp { color: #1f3f63; }
.cap .sci { font-size: 10pt; font-style: italic; font-weight: normal; color: #555; }
.cap .fn { margin-left: auto; font-size: 9.5pt; font-weight: normal; color: #555; }
.cap .l2 { font-size: 8.5pt; color: #777; margin-top: 1.2mm; }
.cap .l3 { font-size: 9.5pt; color: #444; margin-top: 1.2mm; }
.pageno { position: absolute; bottom: 5mm; right: 11mm; font-size: 9pt; color: #888; }
.ptitle { font-size: 10pt; color: #555; margin: 0 0 3mm; }
</style></head><body>""")

    out.append('<div class="page cover"><h1>%s</h1><div class="sub">鸟片库 · 人工星标精选照片册</div><div class="badgebox">' % _esc(title))
    out.append('<div class="row"><span>入选张数</span><b>%d 张</b></div>' % len(rows))
    out.append('<div class="row"><span>入选门槛</span><span>%d 星及以上</span></div>' % min_stars)
    out.append('<div class="row"><span>编排方式</span><span>%s</span></div>' % _esc(mode_txt))
    for s in range(5, 0, -1):
        out.append('<div class="row"><span class="stars">%s</span><span>%d 张</span></div>' % (_star_str(s), star_cnt.get(s, 0)))
    out.append('</div>')
    trunc_html = ("<br>已按条件共匹配 %d 张，为避免文件过大本册收录前 %d 张" % (truncated_from, len(rows))) if truncated_from else ""
    out.append('<div class="meta">生成时间：%s<br>物种参考：%d 个（人工标签优先，AI 裁决为辅，仅供图鉴参考）%s</div><div class="pageno">第 1 / %d 页</div></div>'
               % (datetime.now().strftime("%Y-%m-%d %H:%M"), len(species_set), _esc(trunc_html), total_pages))

    pno = 1
    if species_set:
        pno += 1
        out.append('<div class="page index"><h2>目录 · 本册入选照片概览</h2><table><tr><th>#</th><th>物种</th><th>入选张数</th><th>最高星级</th></tr>')
        by_sp = {}
        for r in rows:
            by_sp.setdefault(r["sp_show"], []).append(r)
        sp_sorted = sorted(by_sp.items(), key=lambda kv: (-max(x["stars"] for x in kv[1]), kv[0]))
        for i, (sp, rs) in enumerate(sp_sorted[:28], 1):
            out.append('<tr><td>%d</td><td>%s</td><td>%d</td><td class="stars">%s</td></tr>' % (i, _esc(sp), len(rs), _star_str(max(x["stars"] for x in rs))))
        out.append('</table>')
        if len(sp_sorted) > 28:
            out.append('<div style="margin-top:3mm;color:#666;font-size:10pt">…另有 %d 个物种未在目录页展开</div>' % (len(sp_sorted) - 28))
        out.append('<div class="pageno">第 %d / %d 页</div></div>' % (pno, total_pages))

    done_idx = 0
    for pg in pages:
        pno += 1
        out.append('<div class="page">')
        if group_by == "species" and pg:
            out.append('<div class="ptitle">本页：%s</div>' % _esc(pg[0]["sp_show"]))
        for r in pg:
            done_idx += 1
            out.append(photo_card(r, done_idx))
        out.append('<div class="pageno">第 %d / %d 页</div></div>' % (pno, total_pages))
    out.append("</body></html>")
    return "\n".join(out)


def export_pdf(db, out_pdf, min_stars=1, order="stars", per_page=2, max_n=MAX_EXPORT_N, keep_html=False):
    """生成星标精选集 PDF，返回 (out_pdf, html_path_or_None, 照片张数)。

    keep_html=False（HTTP 导出默认）用临时目录存 HTML 并自动清理，避免巨型文件堆积在磁盘；
    keep_html=True（CLI 可选）在 PDF 旁保留同名 .html 离线副本。
    """
    rows = load_starred(db, min_stars=min_stars, group_by=order, max_n=max_n)
    if not rows:
        raise ValueError("没有符合条件的星标照片")
    uris = _build_uris_parallel(rows)
    out_pdf = os.path.abspath(out_pdf)
    os.makedirs(os.path.dirname(out_pdf), exist_ok=True)

    html_path = os.path.splitext(out_pdf)[0] + ".html" if keep_html else None
    from playwright.sync_api import sync_playwright
    with tempfile.TemporaryDirectory(prefix="birddb_album_") as tdir:
        hpath = html_path or os.path.join(tdir, "album.html")
        html_txt = build_album_html(rows, min_stars=min_stars, per_page=per_page, group_by=order, uris=uris)
        with open(hpath, "w", encoding="utf-8") as f:
            f.write(html_txt)
        b = None
        try:
            with sync_playwright() as p:
                exe = next((x for x in CHROME_CANDIDATES if os.path.isfile(x)), None)
                b = (p.chromium.launch(executable_path=exe, headless=True, args=["--no-sandbox"])
                     if exe else p.chromium.launch(headless=True))
                pg = b.new_page(viewport={"width": 794, "height": 1123})
                pg.goto(pathlib.Path(hpath).as_uri(), wait_until="load", timeout=120000)
                pg.wait_for_timeout(300)
                pg.pdf(path=out_pdf, format="A4", print_background=True, prefer_css_page_size=True,
                       margin={"top": "0", "bottom": "0", "left": "0", "right": "0"})
        finally:
            if b is not None:
                try:
                    b.close()
                except Exception:
                    pass
    if not os.path.isfile(out_pdf) or os.path.getsize(out_pdf) < 10000:
        raise RuntimeError("PDF 生成失败或文件异常小：%s" % out_pdf)
    return out_pdf, html_path, len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="星标精选集 PDF 导出")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--min-stars", type=int, default=1)
    ap.add_argument("--order", default="stars", choices=["stars", "species", "time"])
    ap.add_argument("--per-page", type=int, default=2, choices=[1, 2])
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    out = args.out or os.path.join(HERE, "_starred_album",
                                   "星标精选集_%d星以上_%s.pdf" % (args.min_stars, datetime.now().strftime("%Y%m%d_%H%M%S")))
    pdf, html_p, n = export_pdf(args.db, out, min_stars=args.min_stars, order=args.order, per_page=args.per_page, keep_html=True)
    print("导出完成：%d 张 → %s" % (n, pdf))

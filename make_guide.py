# -*- coding: utf-8 -*-
"""make_guide.py —— 生成可发布的物种图鉴（P4-2）

从已有的知识库 + 查表元数据 + 照片生成一个静态 HTML 图鉴：
    每个物种：封面大图 + 学名 + 保护级别 + 居留型 + 少见度
              鉴别要点（AI 裁决沉淀的 key_features）
              易混种（AI 给出的 alternatives）
              代表照网格
              拍摄统计（张数/组数/最佳帧/时间段）

数据来源全部是本机已有：
    photos            照片与 AI 判断
    bird_species_meta 查表得到的保护级别/少见度/审美
    bird_knowledge    知识库（物种级鉴别要点）
    bird_knowledge_feat  特征短语
    bird_knowledge_case  案例

用法：
    python make_guide.py                    # 全部物种
    python make_guide.py --min-photos 10    # 只要 ≥10 张的物种
    python make_guide.py --species 池鹭,白鹭
    python make_guide.py --limit 20         # 只取前 20 个物种
"""
import os
import sys
import json
import html
import sqlite3
import argparse
from datetime import datetime
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>@@TITLE@@</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#0e1014;color:#e6e8ec;
     font:14px/1.6 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
a{color:#5aa9ff;text-decoration:none}
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:26px;margin:0 0 6px}
.sub{color:#8b93a1;font-size:13px;margin-bottom:22px}
.toc{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:26px;
     padding:12px;background:#161a21;border-radius:10px;border:1px solid #232833}
.toc a{font-size:12px;padding:4px 9px;background:#1f2530;border-radius:6px;color:#b8c0cd}
.toc a:hover{background:#2b3444;color:#fff}
.sp{background:#161a21;border:1px solid #232833;border-radius:12px;
    margin-bottom:22px;overflow:hidden}
.sp h2{margin:0;padding:14px 18px;font-size:19px;background:#1a1f28;
       border-bottom:1px solid #232833;display:flex;align-items:center;gap:10px}
.sci{font-style:italic;color:#8b93a1;font-size:13px;font-weight:400}
.pill{font-size:11px;padding:2px 8px;border-radius:20px;background:#232833;color:#b8c0cd;font-weight:400}
.prot{background:#4a2020;color:#ff9b9b}
.hot{background:#4a3a1a;color:#ffd07a}
.body{padding:16px 18px}
.cover{width:100%;max-height:430px;object-fit:contain;background:#0a0c10;
       border-radius:8px;display:block;margin-bottom:14px}
.row{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin-bottom:14px}
.box{background:#131720;border:1px solid #1e2430;border-radius:8px;padding:11px 13px}
.box h3{margin:0 0 7px;font-size:11px;color:#8b93a1;letter-spacing:.6px;
        text-transform:uppercase;font-weight:600}
.box ul{margin:0;padding-left:18px}
.box li{margin:3px 0}
.kv{display:flex;justify-content:space-between;padding:2px 0;font-size:12.5px}
.kv b{font-weight:600;color:#cdd4de}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(120px,1fr));gap:7px;margin-top:12px}
.grid img{width:100%;aspect-ratio:4/3;object-fit:cover;border-radius:6px;background:#0a0c10}
.mix{color:#ffb75e}
footer{text-align:center;color:#5c6473;font-size:12px;margin-top:40px}
</style></head><body><div class="wrap">
<h1>@@TITLE@@</h1>
<div class="sub">@@SUBTITLE@@</div>
@@TOC@@
@@BODY@@
<footer>由 make_guide.py 生成 · 数据来自鸟片库.ai 判断与查表元数据</footer>
</div></body></html>"""


def load(con, args):
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    has_meta = "ai_protect_src" in cols
    sql = """
        SELECT species_ai2 sp, COUNT(*) n,
               COUNT(DISTINCT group_id) g,
               MAX(score) best_score,
               ROUND(AVG(ai_aesthetic),1) aes,
               MIN(shot_at) t0, MAX(shot_at) t1,
               SUM(ai_quality='优') q_you, SUM(ai_quality='良') q_liang,
               SUM(ai_quality='差') q_cha,
               MAX(ai_protect) prot, MAX(ai_resident) res, MAX(ai_rarity) rar
        FROM photos
        WHERE online=1 AND status='bird' AND IFNULL(species_ai2,'')<>''
          AND species_ai2<>'无法判断'
        GROUP BY sp ORDER BY n DESC"""
    rows = [dict(r) for r in con.execute(sql)]
    if args.species:
        want = {s.strip() for s in args.species.split(",") if s.strip()}
        rows = [r for r in rows if r["sp"] in want]
    rowsv = [r for r in rows if r["n"] >= args.min_photos]
    if args.limit:
        rowsv = rowsv[:args.limit]
    out = []
    for r in rowsv:
        sp = r["sp"]
        # 查表元数据（更权威）
        m = None
        try:
            m = con.execute("SELECT * FROM bird_species_meta WHERE zh=?", (sp,)).fetchone()
        except sqlite3.Error:
            pass
        # 知识库
        kn = None
        try:
            kn = con.execute("SELECT * FROM bird_knowledge WHERE species=?", (sp,)).fetchone()
        except sqlite3.Error:
            pass
        feats = []
        try:
            feats = [x[0] for x in con.execute(
                "SELECT DISTINCT feature FROM bird_knowledge_feat WHERE species=? LIMIT 24", (sp,))]
        except sqlite3.Error:
            pass
        # AI 裁决特征（从 bird_arbitration 聚合）
        ai_feats = []
        try:
            for x in con.execute("""SELECT features FROM bird_arbitration
                                    WHERE ok=1 AND species_zh=?""", (sp,)):
                try:
                    for f in json.loads(x[0] or "[]"):
                        if f and f not in ai_feats:
                            ai_feats.append(f)
                except Exception:
                    pass
        except sqlite3.Error:
            pass
        # 易混种
        alts = defaultdict(float)
        try:
            for x in con.execute("""SELECT alternatives FROM bird_arbitration
                                    WHERE ok=1 AND species_zh=?""", (sp,)):
                try:
                    for a in json.loads(x[0] or "[]"):
                        zh = a.get("zh") if isinstance(a, dict) else None
                        p = a.get("p") if isinstance(a, dict) else None
                        if zh and zh != sp:
                            alts[zh] = max(alts[zh], float(p or 0))
                except Exception:
                    pass
        except sqlite3.Error:
            pass
        # 代表照：美学最高的 8 张
        shots = list(con.execute("""SELECT id FROM photos
            WHERE online=1 AND status='bird' AND species_ai2=?
            ORDER BY ai_aesthetic DESC NULLS LAST, score DESC NULLS LAST LIMIT 8""", (sp,)))
        cover = shots[0][0] if shots else None

        out.append({
            "sp": sp, "n": r["n"], "g": r["g"], "aes": r["aes"],
            "t0": r["t0"], "t1": r["t1"], "prot": r["prot"], "res": r["res"],
            "rar": r["rar"], "q_you": r["q_you"] or 0, "q_cha": r["q_cha"] or 0,
            "meta": dict(m) if m else None,
            "kn": dict(kn) if kn else None,
            "feats": feats, "ai_feats": ai_feats[:10],
            "alts": sorted(alts.items(), key=lambda x: -x[1])[:5],
            "cover": cover, "shots": [x[0] for x in shots],
        })
    return out


def render(items, title, subtitle):
    if not items:
        return _fill(title, subtitle, "", "<p>没有符合条件的物种</p>")

    toc = '<div class="toc">' + "".join(
        '<a href="#s%d">%s (%d)</a>' % (i, html.escape(x["sp"]), x["n"])
        for i, x in enumerate(items)) + '</div>'

    parts = []
    for i, x in enumerate(items):
        m = x["meta"] or {}
        prot = m.get("protect") or x["prot"] or ""
        sci = m.get("sci") or ""
        en = m.get("en") or ""

        pills = []
        if prot and prot not in ("无", "不确定"):
            cls = "prot" if prot.startswith("国家") else ""
            pills.append('<span class="pill %s">%s</span>' % (cls, html.escape(prot)))
        if x["res"] and x["res"] != "不确定":
            pills.append('<span class="pill">%s</span>' % html.escape(x["res"]))
        if x["rar"] and x["rar"] != "不确定":
            cls = "hot" if x["rar"] in ("少见", "罕见") else ""
            pills.append('<span class="pill %s">%s</span>' % (cls, html.escape(x["rar"])))

        cover = ('<img class="cover" src="/thumb/%d" loading="lazy">' % x["cover"]
                 if x["cover"] else "")

        stats = []
        stats.append('<div class="kv"><span>照片</span><b>%d 张</b></div>' % x["n"])
        stats.append('<div class="kv"><span>连拍组</span><b>%d 组</b></div>' % x["g"])
        if x["aes"]:
            stats.append('<div class="kv"><span>平均美学</span><b>%s</b></div>' % x["aes"])
        stats.append('<div class="kv"><span>可辨识度</span><b>优%d / 差%d</b></div>'
                     % (x["q_you"], x["q_cha"]))
        if m.get("aesthetic"):
            stats.append('<div class="kv"><span>鸟种审美(参考)</span><b>%.1f</b></div>'
                         % m["aesthetic"])
        if x["t0"]:
            stats.append('<div class="kv"><span>拍摄跨度</span><b>%s ~ %s</b></div>'
                         % (html.escape(str(x["t0"])[:10]), html.escape(str(x["t1"])[:10])))

        # 鉴别要点：知识库 + AI 特征
        feat_items = []
        if x["kn"]:
            for f in ("summary", "key_points", "confusable", "tip"):
                v = x["kn"].get(f) if isinstance(x["kn"], dict) else None
                if v:
                    feat_items.append("<li>%s</li>" % html.escape(str(v)[:200]))
        for f in (x["feats"] or [])[:12]:
            feat_items.append("<li>%s</li>" % html.escape(str(f)))
        if not feat_items:
            for f in x["ai_feats"]:
                feat_items.append("<li>%s</li>" % html.escape(str(f)))

        alt_items = ['<li>%s <span class="mix">%.0f%%</span></li>'
                     % (html.escape(a), p * 100) for a, p in x["alts"]]

        descr = (m.get("descr") or "")[:300]

        body = ['<div class="sp" id="s%d">' % i]
        body.append('<h2>%s <span class="sci">%s</span> %s</h2>'
                    % (html.escape(x["sp"]), html.escape(sci or en),
                       "".join(pills)))
        body.append('<div class="body">')
        body.append(cover)
        if descr:
            body.append('<p style="color:#8b93a1;font-size:12.5px">%s</p>'
                        % html.escape(descr))
        body.append('<div class="row">')
        body.append('<div class="box"><h3>拍摄统计</h3>%s</div>' % "".join(stats))
        if feat_items:
            body.append('<div class="box"><h3>鉴别要点</h3><ul>%s</ul></div>'
                        % "".join(feat_items[:14]))
        if alt_items:
            body.append('<div class="box"><h3>易混种</h3><ul>%s</ul></div>'
                        % "".join(alt_items))
        body.append('</div>')
        if len(x["shots"]) > 1:
            body.append('<div class="grid">%s</div>'
                        % "".join('<img src="/thumb/%d" loading="lazy">' % s
                                  for s in x["shots"]))
        body.append('</div></div>')
        parts.append("".join(body))

    return _fill(title, subtitle, toc, "".join(parts))


def _fill(title, subtitle, toc, body):
    """用替换而非 % 格式化：PAGE 里有 CSS 的 % 会与格式化冲突"""
    return (PAGE.replace("@@TITLE@@", html.escape(title))
                .replace("@@SUBTITLE@@", html.escape(subtitle))
                .replace("@@TOC@@", toc)
                .replace("@@BODY@@", body))


def main():
    ap = argparse.ArgumentParser(description="生成物种图鉴 HTML")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--out", default="")
    ap.add_argument("--min-photos", type=int, default=1)
    ap.add_argument("--species", default="")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--title", default="鸟片库 · 物种图鉴")
    a = ap.parse_args()

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    items = load(con, a)
    con.close()
    if not items:
        print("没有符合条件的物种")
        return

    total = sum(x["n"] for x in items)
    sub = ("%d 个物种 · %d 张照片 · 生成于 %s"
           % (len(items), total, datetime.now().strftime("%Y-%m-%d %H:%M")))
    h = render(items, a.title, sub)
    out = a.out or os.path.join(HERE, "物种图鉴_%s.html"
                                % datetime.now().strftime("%Y%m%d"))
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(h)
    print("已生成：%s" % out)
    print("  %d 个物种 / %d 张照片 / %.0f KB" % (len(items), total,
                                                os.path.getsize(out) / 1024))
    print("\n查看方式：viewer 启动后访问 http://127.0.0.1:8765/%s"
          % os.path.basename(out))
    print("（或直接双击打开，但缩略图需要 viewer 在运行）")


if __name__ == "__main__":
    main()

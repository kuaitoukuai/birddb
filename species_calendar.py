# -*- coding: utf-8 -*-
"""species_calendar.py —— 物种 × 日期拍摄时间表（v1.0.0）

用户口径（唯一真相）：
  · 范围：photos.online=1 AND photos.status='bird'（在线、有鸟）
  · 物种：species_ai2（AI 连拍裁决结果）；空值 /「无法判断」不是物种，单独计入 unresolved
  · 日期：EXIF 拍摄时间 shot_at 的前 10 位，统一为 YYYY-MM-DD
  · 张数：一条 photos 记录 = 一张照片；同一张照片不重复计数

产出：
  1) 按物种 × 日期：每个物种在各个日期的照片张数矩阵（并给出总张数 / 拍摄天数 / 首末拍）
  2) 按日期 × 物种：每天拍到的物种与张数（并给出当天有鸟数 / 未识别数 / 物种数）

命令：
  python species_calendar.py build --out-dir "..."    # 建视图 + 导出 JSON/CSV/XLSX/HTML
  python species_calendar.py views                   # 只建 SQL 视图
  python species_calendar.py summary                 # 终端看摘要
  python species_calendar.py matrix                  # 终端看矩阵

供 viewer.py 复用：
  from species_calendar import build_calendar, write_csv, write_workbook, render_html
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
TEMPLATE_PATH = os.path.join(HERE, "species_calendar_template.html")
SPECIES_FIELD = "species_ai2"
UNKNOWN = "无法判断"
STAMP_FMT = "%Y%m%d"


def _norm_date(shot_at):
    """EXIF 拍摄时间 -> YYYY-MM-DD（库内原始为 2026:12:24 12:31:49 或 2026-12-24 ...）"""
    s = (shot_at or "").strip()
    if len(s) < 10:
        return ""
    return s[:10].replace(":", "-").replace("/", "-")


def _connect_ro(db_path):
    con = sqlite3.connect(db_path, timeout=30)
    con.row_factory = sqlite3.Row
    # 只读查询：防止误写
    con.execute("PRAGMA query_only=ON")
    return con


def build_calendar(db_path=DEFAULT_DB):
    """构建两张时间表的数据结构（JSON 可直接序列化）。"""
    if not os.path.isfile(db_path):
        raise FileNotFoundError("数据库不存在：%s" % db_path)
    con = _connect_ro(db_path)
    total_online = con.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0]
    rows = con.execute(
        "SELECT status, species_ai2, shot_at FROM photos "
        "WHERE online=1 AND shot_at IS NOT NULL AND shot_at<>'' ORDER BY shot_at, id"
    ).fetchall()
    con.close()

    dates = {}          # date -> stats
    species_counts = defaultdict(Counter)   # species -> Counter(date->n)
    dated_online = 0
    for r in rows:
        d = _norm_date(r["shot_at"])
        if not d:
            continue
        dated_online += 1
        st = dates.get(d)
        if st is None:
            st = dates[d] = {"photos": 0, "birds": 0, "valid": 0, "unresolved": 0,
                             "species": Counter()}
        st["photos"] += 1
        if r["status"] != "bird":
            continue
        st["birds"] += 1
        sp = (r["species_ai2"] or "").strip()
        if sp and sp != UNKNOWN:
            st["valid"] += 1
            st["species"][sp] += 1
            species_counts[sp][d] += 1
        else:
            st["unresolved"] += 1

    all_dates = sorted(dates)
    bird_dates = [d for d in all_dates if dates[d]["birds"] > 0]
    valid_dates = [d for d in all_dates if dates[d]["valid"] > 0]

    # —— 表 1：按物种分类（行=物种，列=有有效物种记录的日期）——
    species_rows = []
    for sp, cnt in species_counts.items():
        present = [d for d in valid_dates if cnt.get(d, 0) > 0]
        total = sum(cnt.values())
        species_rows.append({
            "name": sp,
            "total": total,
            "n_dates": len(present),
            "first": present[0] if present else None,
            "last": present[-1] if present else None,
            "counts": [int(cnt.get(d, 0)) for d in valid_dates],
        })
    species_rows.sort(key=lambda x: (-x["total"], x["name"]))

    # —— 表 2：按日期分类（行=日期；包含无有鸟照片的拍摄日，UI 可筛选）——
    by_date = []
    for d in all_dates:
        st = dates[d]
        sp_list = [{"name": k, "count": int(v)} for k, v in sorted(
            st["species"].items(), key=lambda kv: (-kv[1], kv[0]))]
        by_date.append({
            "date": d,
            "photos": int(st["photos"]),
            "birds": int(st["birds"]),
            "valid": int(st["valid"]),
            "unresolved": int(st["unresolved"]),
            "n_species": len(sp_list),
            "species": sp_list,
        })

    valid_photos = sum(dates[d]["valid"] for d in all_dates)
    unresolved = sum(dates[d]["unresolved"] for d in all_dates)
    bird_photos = sum(dates[d]["birds"] for d in all_dates)
    summary = {
        "total_online": int(total_online),
        "dated_online": int(dated_online),
        "undated_online": int(total_online - dated_online),
        "bird_photos": int(bird_photos),
        "valid_photos": int(valid_photos),
        "unresolved_photos": int(unresolved),
        "n_species": len(species_rows),
        "n_dates": len(all_dates),
        "n_bird_dates": len(bird_dates),
        "n_valid_dates": len(valid_dates),
        "first_date": all_dates[0] if all_dates else None,
        "last_date": all_dates[-1] if all_dates else None,
        "first_bird_date": bird_dates[0] if bird_dates else None,
        "last_bird_date": bird_dates[-1] if bird_dates else None,
    }
    return {
        "ok": True,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "db": os.path.basename(db_path),
        "db_path": os.path.abspath(db_path),
        "scope": {
            "online_only": True,
            "status": "bird",
            "species_field": SPECIES_FIELD,
            "species_field_label": "AI 连拍裁决物种（species_ai2）",
            "exclude_unresolved": True,
            "unknown_label": UNKNOWN,
            "count_unit": "照片（一条在线有鸟记录 = 一张）",
            "date_field": "EXIF shot_at 前 10 位（YYYY-MM-DD）",
        },
        "summary": summary,
        "dates": valid_dates,          # 矩阵列：有有效物种记录的日期
        "bird_dates": bird_dates,      # 有鸟记录（含仅无法判断）的日期
        "all_dates": all_dates,        # 有在线入库记录的日期
        "species": species_rows,
        "by_date": by_date,
    }


# ============================== SQL 视图 ==============================

VIEWS_SQL = """
DROP VIEW IF EXISTS v_species_summary;
DROP VIEW IF EXISTS v_species_date;
DROP VIEW IF EXISTS v_date_species;

CREATE VIEW v_species_date AS
SELECT species_ai2 AS species,
       substr(shot_at,1,10) AS shot_day,
       COUNT(*) AS n_photos,
       COUNT(DISTINCT group_id) AS n_groups,
       ROUND(AVG(score),1) AS avg_score,
       MAX(score) AS best_score,
       MIN(shot_at) AS first_shot_at,
       MAX(shot_at) AS last_shot_at
FROM photos
WHERE online=1 AND status='bird'
  AND species_ai2 IS NOT NULL AND species_ai2<>'' AND species_ai2<>'无法判断'
  AND shot_at IS NOT NULL AND shot_at<>''
GROUP BY species_ai2, substr(shot_at,1,10);

CREATE VIEW v_date_species AS
SELECT substr(shot_at,1,10) AS shot_day,
       CASE WHEN species_ai2 IS NULL OR species_ai2='' OR species_ai2='无法判断'
            THEN NULL ELSE species_ai2 END AS species,
       COUNT(*) AS n_photos
FROM photos
WHERE online=1 AND status='bird'
  AND shot_at IS NOT NULL AND shot_at<>''
GROUP BY substr(shot_at,1,10),
         CASE WHEN species_ai2 IS NULL OR species_ai2='' OR species_ai2='无法判断'
              THEN NULL ELSE species_ai2 END;

CREATE VIEW v_species_summary AS
SELECT species,
       SUM(n_photos) AS n_photos,
       COUNT(*) AS n_dates,
       MIN(shot_day) AS first_day,
       MAX(shot_day) AS last_day,
       SUM(n_groups) AS n_groups
FROM v_species_date
GROUP BY species;
"""


def ensure_views(db_path=DEFAULT_DB):
    """在数据库里创建/刷新物种-日期视图（幂等）。"""
    con = sqlite3.connect(db_path, timeout=60)
    con.executescript(VIEWS_SQL)
    con.commit()
    con.close()
    return ["v_species_date", "v_date_species", "v_species_summary"]


# ============================== CSV ==============================

def _stamp(data):
    return time.strftime(STAMP_FMT, time.strptime(data["generated_at"], "%Y-%m-%d %H:%M:%S"))


def matrix_rows(data):
    """按物种 × 日期矩阵（第一行表头，最后一行为合计）。"""
    dates = data["dates"]
    out = [["物种", "总张数", "拍摄天数", "首拍", "末拍"] + dates]
    for sp in data["species"]:
        out.append([sp["name"], sp["total"], sp["n_dates"], sp["first"] or "", sp["last"] or ""]
                   + [int(x) for x in sp["counts"]])
    if data["species"]:
        col_totals = [sum(sp["counts"][i] for sp in data["species"]) for i in range(len(dates))]
        out.append(["合计", sum(sp["total"] for sp in data["species"]), len(dates),
                    dates[0] if dates else "", dates[-1] if dates else ""] + col_totals)
    return out


def date_detail_rows(data):
    """按日期 × 物种明细（长表）：日期, 物种, 照片数。只列有效物种。"""
    out = [["日期", "物种", "照片数"]]
    for d in data["by_date"]:
        for sp in d["species"]:
            out.append([d["date"], sp["name"], sp["count"]])
    return out


def date_summary_rows(data):
    out = [["日期", "在线照片数", "有鸟照片数", "有效物种照片数", "无法判断", "物种数", "物种清单（张数）"]]
    for d in data["by_date"]:
        lst = "；".join("%s %d" % (x["name"], x["count"]) for x in d["species"])
        if not d["birds"]:
            lst = "—（无有鸟照片）"
        out.append([d["date"], d["photos"], d["birds"], d["valid"], d["unresolved"], d["n_species"], lst])
    s = data["summary"]
    out.append(["合计", s["dated_online"], s["bird_photos"], s["valid_photos"],
                s["unresolved_photos"], s["n_species"], ""])
    return out


def species_summary_rows(data):
    out = [["物种", "总张数", "拍摄天数", "首拍", "末拍", "出现日期及张数"]]
    for sp in data["species"]:
        lst = "；".join("%s（%d）" % (d, n) for d, n in zip(data["dates"], sp["counts"]) if n)
        out.append([sp["name"], sp["total"], sp["n_dates"], sp["first"] or "", sp["last"] or "", lst])
    s = data["summary"]
    out.append(["合计", s["valid_photos"], s["n_valid_dates"],
                data["dates"][0] if data["dates"] else "", data["dates"][-1] if data["dates"] else "", ""])
    return out


def _write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerows(rows)


def write_csvs(data, out_dir, prefix=None):
    """写出 4 个 CSV。返回 {kind: 路径}。"""
    os.makedirs(out_dir, exist_ok=True)
    prefix = prefix or ("物种日期时间表_" + _stamp(data))
    paths = {}
    for kind, rows, suffix in (
        ("matrix", matrix_rows(data), "按物种矩阵.csv"),
        ("date_detail", date_detail_rows(data), "按日期明细.csv"),
        ("date_summary", date_summary_rows(data), "按日期汇总.csv"),
        ("species_summary", species_summary_rows(data), "按物种汇总.csv"),
    ):
        p = os.path.join(out_dir, prefix + "_" + suffix)
        _write_csv(p, rows)
        paths[kind] = p
    return paths


def csv_bytes(data, kind):
    """给 viewer /api/calendar.csv 用：返回 (filename, bytes)。"""
    mapping = {
        "matrix": (matrix_rows(data), "按物种矩阵.csv"),
        "date_detail": (date_detail_rows(data), "按日期明细.csv"),
        "date_summary": (date_summary_rows(data), "按日期汇总.csv"),
        "species_summary": (species_summary_rows(data), "按物种汇总.csv"),
    }
    rows, suffix = mapping[kind]
    import io
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerows(rows)
    fn = "物种日期时间表_" + _stamp(data) + "_" + suffix
    return fn, ("\ufeff" + buf.getvalue()).encode("utf-8")


# ============================== XLSX ==============================

def workbook_tips(data):
    """XLSX「读表提示」：所有数字由 data 派生，空库/字段缺失时也安全。"""
    tips = [
        "1. 表 1 只列「有有效物种记录」的日期；无有效物种的日期不占矩阵列，但在「按日期汇总」可见。",
    ]
    latest = None
    for d in reversed(data.get("by_date") or []):
        if d.get("birds"):
            latest = d
            break
    if latest:
        sp = "、".join("%s %d张" % (x.get("name") or "", x.get("count") or 0)
                       for x in latest.get("species") or []) or "无有效物种记录"
        tips.append("2. 最近有鸟日期 %s：在线 %d 张，有鸟 %d 张，有效物种 %d 张，无法判断 %d 张；%s。" % (
            latest.get("date") or "", latest.get("photos") or 0, latest.get("birds") or 0,
            latest.get("valid") or 0, latest.get("unresolved") or 0, sp))
    else:
        tips.append("2. 当前没有有鸟记录。")
    tips += [
        "3. 表 1 底部「合计」= 该日期所有有效物种照片数；与「按日期汇总」的有效物种照片数一致。",
        "4. 本工作簿由 species_calendar.py 生成；库内同时有 SQL 视图 v_species_date / v_date_species。",
    ]
    return tips


def write_workbook(data, path):
    """生成排版好的 Excel 工作簿（说明 + 2 张时间表 + 2 张汇总）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    FONT = "Microsoft YaHei"
    title_font = Font(name=FONT, size=16, bold=True, color="1F2937")
    sub_font = Font(name=FONT, size=10, color="6B7280")
    head_font = Font(name=FONT, size=10.5, bold=True, color="FFFFFF")
    bold_font = Font(name=FONT, size=10, bold=True, color="111827")
    body_font = Font(name=FONT, size=10, color="1F2937")
    faint_font = Font(name=FONT, size=10, color="9CA3AF")
    link_font = Font(name=FONT, size=10, color="2563EB")
    dark_fill = PatternFill("solid", fgColor="1F4E78")
    band_fill = PatternFill("solid", fgColor="F3F6FB")
    total_fill = PatternFill("solid", fgColor="D9E2F3")
    note_fill = PatternFill("solid", fgColor="FFF7E6")
    thin = Side(style="thin", color="D9E2F3")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    center = Alignment(horizontal="center", vertical="center")
    left = Alignment(horizontal="left", vertical="center")
    wrap = Alignment(horizontal="left", vertical="center", wrap_text=True)

    def style_header(ws, row, ncols, height=30):
        ws.row_dimensions[row].height = height
        for c in range(1, ncols + 1):
            cell = ws.cell(row=row, column=c)
            cell.font = head_font
            cell.fill = dark_fill
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = border

    def title_block(ws, ncols, title, subtitle, extra=None):
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
        ws.cell(row=1, column=1, value=title).font = title_font
        ws.cell(row=1, column=1).alignment = left
        ws.row_dimensions[1].height = 30
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=ncols)
        ws.cell(row=2, column=1, value=subtitle).font = sub_font
        ws.cell(row=2, column=1).alignment = left
        ws.row_dimensions[2].height = 18

    wb = Workbook()
    # ---------- 说明 ----------
    ws = wb.active
    ws.title = "说明"
    ws.sheet_view.showGridLines = False
    ws.merge_cells("A1:H1")
    ws["A1"] = "物种拍摄时间表"
    ws["A1"].font = title_font
    ws["A1"].alignment = left
    ws.row_dimensions[1].height = 32
    ws.merge_cells("A2:H2")
    ws["A2"] = "按物种看：这个物种曾在哪些日期拍到、各多少张 ｜ 按日期看：这一天拍到了哪些物种、各多少张"
    ws["A2"].font = sub_font
    ws.row_dimensions[2].height = 20

    s = data["summary"]
    info = [
        ("生成时间", data["generated_at"]),
        ("数据库", data["db_path"]),
        ("统计口径", "在线（online=1）且有鸟（status='bird'）的照片；物种取 AI 连拍裁决 species_ai2；"
                    "空值/「无法判断」不计入物种，单独记为未识别；一条 photos 记录 = 一张照片。"),
        ("日期口径", "EXIF 拍摄时间 shot_at 前 10 位，统一为 YYYY-MM-DD；同一天内按拍摄时间排序。"),
        ("与旧报表的区别", "「无法判断」不当作物种；本表按「物种×日期」和「日期×物种」交叉出两张时间表，"
                          "而不是只做物种总数或按天总数。"),
    ]
    r = 4
    for k, v in info:
        ws.cell(row=r, column=1, value=k).font = bold_font
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
        c = ws.cell(row=r, column=2, value=v)
        c.font = body_font
        c.alignment = wrap
        if k == "统计口径":
            c.fill = note_fill
            ws.row_dimensions[r].height = 34
        elif k == "与旧报表的区别":
            ws.row_dimensions[r].height = 34
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="核心数字").font = Font(name=FONT, size=12, bold=True, color="1F4E78")
    r += 1
    stats = [
        ("在线记录", s["total_online"], "含视频/边车/无拍摄时间的记录"),
        ("有拍摄日期记录", s["dated_online"], "有 shot_at 的在线记录"),
        ("无拍摄日期记录", s["undated_online"], "多为视频/边车/Thumbs.db"),
        ("有鸟照片", s["bird_photos"], "online=1 且 status='bird'"),
        ("有效物种照片", s["valid_photos"], "有明确物种、可计入时间表"),
        ("无法判断", s["unresolved_photos"], "有鸟但未识别，不计入物种"),
        ("物种数", s["n_species"], "有效物种去重数"),
        ("有记录的日期数", s["n_dates"], "有在线照片的日期"),
        ("有鸟日期数", s["n_bird_dates"], "至少 1 张有鸟照片"),
        ("有效物种日期数", s["n_valid_dates"], "至少 1 张明确物种照片"),
    ]
    ws.cell(row=r, column=1, value="指标").font = head_font
    ws.cell(row=r, column=1).fill = dark_fill
    ws.cell(row=r, column=2, value="数值").font = head_font
    ws.cell(row=r, column=2).fill = dark_fill
    ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
    ws.cell(row=r, column=3, value="说明").font = head_font
    ws.cell(row=r, column=3).fill = dark_fill
    r += 1
    for name, val, note in stats:
        ws.cell(row=r, column=1, value=name).font = body_font
        c = ws.cell(row=r, column=2, value=val)
        c.font = bold_font
        c.alignment = center
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=8)
        ws.cell(row=r, column=3, value=note).font = sub_font
        for cc in range(1, 9):
            ws.cell(row=r, column=cc).border = border
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="工作簿导航").font = Font(name=FONT, size=12, bold=True, color="1F4E78")
    r += 1
    nav = [
        ("按物种×日期", "表 1：行=物种、列=日期；格子=该物种当天照片张数，蓝越深张数越多；点列头可看日期。"),
        ("按日期×物种", "表 2 明细：日期 / 物种 / 照片数（长表，可直接筛选、透视）。"),
        ("按日期汇总", "每天拍到的物种清单 + 有鸟数 / 有效物种数 / 无法判断数（含无鸟的拍摄日）。"),
        ("按物种汇总", "每个物种的总张数、拍摄天数、首拍、末拍、出现日期及张数。"),
    ]
    for k, v in nav:
        ws.cell(row=r, column=1, value=k).font = bold_font
        ws.merge_cells(start_row=r, start_column=2, end_row=r, end_column=8)
        ws.cell(row=r, column=2, value=v).font = body_font
        ws.cell(row=r, column=2).alignment = wrap
        r += 1

    r += 1
    ws.cell(row=r, column=1, value="读表提示").font = Font(name=FONT, size=12, bold=True, color="1F4E78")
    r += 1
    # 读表提示必须根据当前数据生成，不能把某一批的统计写死进每次导出的工作簿。
    tips = workbook_tips(data)
    for t in tips:
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
        c = ws.cell(row=r, column=1, value=t)
        c.font = body_font
        c.alignment = wrap
        ws.row_dimensions[r].height = 20
        r += 1

    ws.column_dimensions["A"].width = 22
    for col in "BCDEFGH":
        ws.column_dimensions[col].width = 18
    ws.freeze_panes = "A4"

    # ---------- 表 1：按物种 × 日期 ----------
    ws1 = wb.create_sheet("按物种×日期")
    ws1.sheet_view.showGridLines = False
    dates = data["dates"]
    ncols = 5 + len(dates)
    title_block(ws1, ncols, "表 1 · 按物种 × 日期（照片张数）",
                "行=物种（按总张数降序）｜列=日期（升序）｜蓝底越深=当天该物种照片越多；0=当天未记录到该物种")
    hrow = 4
    header = ["物种", "总张数", "拍摄天数", "首拍", "末拍"] + dates
    for i, v in enumerate(header, 1):
        ws1.cell(row=hrow, column=i, value=v)
    style_header(ws1, hrow, ncols, 34)
    # date columns header rotate? keep horizontal; width 11.5
    max_cell = max([max(sp["counts"]) for sp in data["species"]] + [1])
    start = (219, 234, 254)   # light blue
    end = (29, 78, 216)       # strong blue

    def heat_fill(v):
        if v <= 0:
            return PatternFill("solid", fgColor="F3F4F6"), "9CA3AF"
        t = 0.14 + 0.82 * ((v / max_cell) ** 0.55)
        rgb = tuple(int(start[i] + (end[i] - start[i]) * t) for i in range(3))
        return PatternFill("solid", fgColor="FF%02X%02X%02X" % rgb), ("FFFFFF" if t > 0.55 else "1F2937")

    rr = hrow + 1
    for idx, sp in enumerate(data["species"]):
        ws1.cell(row=rr, column=1, value=sp["name"]).font = bold_font
        ws1.cell(row=rr, column=2, value=sp["total"]).font = body_font
        ws1.cell(row=rr, column=3, value=sp["n_dates"]).font = body_font
        ws1.cell(row=rr, column=4, value=sp["first"] or "").font = body_font
        ws1.cell(row=rr, column=5, value=sp["last"] or "").font = body_font
        for c in range(1, 6):
            cell = ws1.cell(row=rr, column=c)
            cell.border = border
            cell.alignment = left if c == 1 else center
            if idx % 2 == 1 and c == 1:
                cell.fill = band_fill
        for j, v in enumerate(sp["counts"]):
            cell = ws1.cell(row=rr, column=6 + j, value=int(v))
            fill, fg = heat_fill(int(v))
            cell.fill = fill
            cell.font = Font(name=FONT, size=10, color=fg, bold=(v > 0))
            cell.alignment = center
            cell.border = border
        rr += 1

    # 合计行
    col_totals = [sum(sp["counts"][i] for sp in data["species"]) for i in range(len(dates))]
    total_row = ["合计", sum(sp["total"] for sp in data["species"]), len(dates),
                 dates[0] if dates else "", dates[-1] if dates else ""] + col_totals
    for i, v in enumerate(total_row, 1):
        cell = ws1.cell(row=rr, column=i, value=v)
        cell.font = bold_font
        cell.fill = total_fill
        cell.alignment = left if i == 1 else center
        cell.border = border
    ws1.freeze_panes = "F5"
    ws1.auto_filter.ref = "A%d:%s%d" % (hrow, get_column_letter(ncols), rr - 1)
    ws1.column_dimensions["A"].width = 20
    ws1.column_dimensions["B"].width = 9
    ws1.column_dimensions["C"].width = 10
    ws1.column_dimensions["D"].width = 12
    ws1.column_dimensions["E"].width = 12
    for j in range(len(dates)):
        ws1.column_dimensions[get_column_letter(6 + j)].width = 11.5
    ws1.row_dimensions[hrow].height = 36

    # ---------- 表 2 明细：按日期 × 物种 ----------
    ws2 = wb.create_sheet("按日期×物种")
    ws2.sheet_view.showGridLines = False
    title_block(ws2, 3, "表 2 · 按日期 × 物种（照片张数）",
                "每一天拍到了哪些物种、各多少张；只列有效物种；「无法判断」不计入物种，见「按日期汇总」")
    hrow2 = 4
    for i, v in enumerate(["日期", "物种", "照片数"], 1):
        ws2.cell(row=hrow2, column=i, value=v)
    style_header(ws2, hrow2, 3, 28)
    rr = hrow2 + 1
    for d in data["by_date"]:
        for sp in d["species"]:
            ws2.cell(row=rr, column=1, value=d["date"]).font = body_font
            ws2.cell(row=rr, column=2, value=sp["name"]).font = body_font
            ws2.cell(row=rr, column=3, value=sp["count"]).font = body_font
            for c in range(1, 4):
                cell = ws2.cell(row=rr, column=c)
                cell.border = border
                cell.alignment = center if c != 2 else left
            rr += 1
    ws2.freeze_panes = "A5"
    ws2.auto_filter.ref = "A4:C%d" % (rr - 1)
    ws2.column_dimensions["A"].width = 13
    ws2.column_dimensions["B"].width = 20
    ws2.column_dimensions["C"].width = 10

    # ---------- 表 2 汇总：按日期汇总 ----------
    import math

    def _disp_units(txt):
        """中文按 2 个显示单位、ASCII 按 1 个，估算 Excel 换行行数。"""
        return sum(2 if ord(ch) > 127 else 1 for ch in (txt or ""))

    def _row_height(txt, col_units=108):
        lines = max(1, int(math.ceil(_disp_units(txt) / float(col_units))))
        return max(28, lines * 15 + 7)

    ws3 = wb.create_sheet("按日期汇总")
    ws3.sheet_view.showGridLines = False
    title_block(ws3, 7, "表 2 · 按日期汇总（每天拍到了哪些物种）",
                "包含所有有在线照片的拍摄日；无有鸟照片的日期保留并标注，方便对照；张数均指照片张数")
    hrow3 = 4
    headers3 = ["日期", "在线照片数", "有鸟照片数", "有效物种照片数", "无法判断", "物种数", "物种清单（张数）"]
    for i, v in enumerate(headers3, 1):
        ws3.cell(row=hrow3, column=i, value=v)
    style_header(ws3, hrow3, 7, 32)
    rr = hrow3 + 1
    for d in data["by_date"]:
        lst = ("；".join("%s %d" % (x["name"], x["count"]) for x in d["species"])
               if d["species"] else ("—（无有鸟照片）" if not d["birds"] else "—"))
        vals = [d["date"], d["photos"], d["birds"], d["valid"], d["unresolved"], d["n_species"], lst]
        for i, v in enumerate(vals, 1):
            cell = ws3.cell(row=rr, column=i, value=v)
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap if i == 7 else center
            if not d["birds"]:
                cell.font = faint_font
                cell.fill = band_fill
        ws3.row_dimensions[rr].height = _row_height(lst)
        rr += 1
    vals = ["合计", s["dated_online"], s["bird_photos"], s["valid_photos"],
            s["unresolved_photos"], s["n_species"], ""]
    for i, v in enumerate(vals, 1):
        cell = ws3.cell(row=rr, column=i, value=v)
        cell.font = bold_font
        cell.fill = total_fill
        cell.border = border
        cell.alignment = center
    ws3.freeze_panes = "A5"
    ws3.auto_filter.ref = "A4:G%d" % (rr - 1)
    ws3.column_dimensions["A"].width = 13
    for col in "BCDEF":
        ws3.column_dimensions[col].width = 13
    ws3.column_dimensions["G"].width = 108

    # ---------- 按物种汇总 ----------
    ws4 = wb.create_sheet("按物种汇总")
    ws4.sheet_view.showGridLines = False
    title_block(ws4, 6, "表 1 · 按物种汇总（这个物种在哪些日期有照片）",
                "每个物种的总张数、拍摄天数、首拍、末拍、出现日期及张数；按总张数降序")
    hrow4 = 4
    for i, v in enumerate(["物种", "总张数", "拍摄天数", "首拍", "末拍", "出现日期及张数"], 1):
        ws4.cell(row=hrow4, column=i, value=v)
    style_header(ws4, hrow4, 6, 30)
    rr = hrow4 + 1
    for sp in data["species"]:
        lst = "；".join("%s（%d）" % (d, n) for d, n in zip(dates, sp["counts"]) if n)
        vals = [sp["name"], sp["total"], sp["n_dates"], sp["first"] or "", sp["last"] or "", lst]
        for i, v in enumerate(vals, 1):
            cell = ws4.cell(row=rr, column=i, value=v)
            cell.font = body_font
            cell.border = border
            cell.alignment = wrap if i == 6 else center
            if i == 1:
                cell.font = bold_font
                cell.alignment = left
        ws4.row_dimensions[rr].height = _row_height(lst)
        rr += 1
    vals = ["合计", s["valid_photos"], s["n_valid_dates"],
            dates[0] if dates else "", dates[-1] if dates else "", ""]
    for i, v in enumerate(vals, 1):
        cell = ws4.cell(row=rr, column=i, value=v)
        cell.font = bold_font
        cell.fill = total_fill
        cell.border = border
        cell.alignment = center
    ws4.freeze_panes = "A5"
    ws4.auto_filter.ref = "A4:F%d" % (rr - 1)
    ws4.column_dimensions["A"].width = 20
    ws4.column_dimensions["B"].width = 10
    ws4.column_dimensions["C"].width = 10
    ws4.column_dimensions["D"].width = 12
    ws4.column_dimensions["E"].width = 12
    ws4.column_dimensions["F"].width = 108

    wb.save(path)
    return path


# ============================== HTML ==============================

def render_html(data, title="物种拍摄时间表"):
    """生成独立可打开的 HTML（数据内嵌，无外部依赖）。"""
    if not os.path.isfile(TEMPLATE_PATH):
        raise FileNotFoundError("模板不存在：%s" % TEMPLATE_PATH)
    tpl = open(TEMPLATE_PATH, encoding="utf-8").read()
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return tpl.replace("__TITLE__", title).replace("__DATA__", payload)


def stamp_for(data):
    return _stamp(data)


def write_all(data, out_dir, prefix=None, make_xlsx=True, make_html=True):
    """导出完整交付物：JSON + 4 CSV + XLSX + HTML。返回 {kind: 路径}。"""
    os.makedirs(out_dir, exist_ok=True)
    prefix = prefix or ("物种日期时间表_" + _stamp(data))
    paths = write_csvs(data, out_dir, prefix)
    p_json = os.path.join(out_dir, prefix + ".json")
    with open(p_json, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    paths["json"] = p_json
    if make_xlsx:
        p_x = os.path.join(out_dir, prefix + ".xlsx")
        write_workbook(data, p_x)
        paths["xlsx"] = p_x
    if make_html:
        p_h = os.path.join(out_dir, prefix + ".html")
        with open(p_h, "w", encoding="utf-8") as f:
            f.write(render_html(data))
        paths["html"] = p_h
    return paths


# ============================== CLI ==============================

def cmd_summary(data):
    s = data["summary"]
    print("=" * 78)
    print("物种 × 日期拍摄时间表  %s" % data["generated_at"])
    print("=" * 78)
    print("数据库: %s" % data["db_path"])
    print("口径: 在线 + 有鸟；物种=species_ai2（AI 连拍裁决）；空/无法判断 不计入物种")
    print("在线记录 %d | 有日期 %d | 无日期 %d | 有鸟 %d | 有效物种 %d | 无法判断 %d" % (
        s["total_online"], s["dated_online"], s["undated_online"], s["bird_photos"],
        s["valid_photos"], s["unresolved_photos"]))
    print("物种 %d | 有记录日期 %d | 有鸟日期 %d | 有效物种日期 %d | 范围 %s ~ %s" % (
        s["n_species"], s["n_dates"], s["n_bird_dates"], s["n_valid_dates"],
        s["first_date"], s["last_date"]))
    print("\n=== 按日期（每天拍到了哪些物种、各多少张） ===")
    for d in data["by_date"]:
        if not d["birds"]:
            print("  %s  在线 %d 张 · 无有鸟照片" % (d["date"], d["photos"]))
            continue
        lst = "、".join("%s %d" % (x["name"], x["count"]) for x in d["species"][:8])
        more = " 等%d种" % d["n_species"] if d["n_species"] > 8 else ""
        print("  %s  有鸟 %4d · 有效 %4d · 未识别 %2d · %2d 种 | %s%s" % (
            d["date"], d["birds"], d["valid"], d["unresolved"], d["n_species"], lst, more))
    print("\n=== 按物种（每个物种在哪些日期有照片） ===")
    for sp in data["species"]:
        ds = ["%s(%d)" % (d, n) for d, n in zip(data["dates"], sp["counts"]) if n]
        print("  %-10s 共%4d 张 / %2d 天 | %s" % (sp["name"], sp["total"], sp["n_dates"], "、".join(ds)))


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="物种 × 日期拍摄时间表")
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build", help="建视图并导出全部文件")
    p.add_argument("--out-dir", default=os.path.join(HERE, "物种时间表导出"))
    p.add_argument("--prefix", default="")
    p.add_argument("--no-xlsx", action="store_true")
    p.add_argument("--no-html", action="store_true")
    p.add_argument("--no-views", action="store_true")
    p = sub.add_parser("views", help="只建 SQL 视图")
    p = sub.add_parser("summary", help="终端看摘要")
    p = sub.add_parser("matrix", help="终端看物种×日期矩阵")
    p.add_argument("--names", default="", help="逗号分隔的物种名（留空=全部）")
    a = ap.parse_args()

    if a.cmd == "views":
        print("已刷新视图:", ", ".join(ensure_views(a.db)))
        return
    if a.cmd == "build":
        data = build_calendar(a.db)
        if not a.no_views:
            ensure_views(a.db)
        paths = write_all(data, a.out_dir, a.prefix or None,
                          make_xlsx=not a.no_xlsx, make_html=not a.no_html)
        for k, pth in paths.items():
            print("%-14s %s" % (k, pth))
        cmd_summary(data)
        return
    data = build_calendar(a.db)
    if a.cmd == "summary":
        cmd_summary(data)
    elif a.cmd == "matrix":
        names = [x.strip() for x in (a.names or "").split(",") if x.strip()]
        rows = data["species"]
        if names:
            rows = [r for r in rows if r["name"] in names]
        print("%-10s %6s %4s | %s" % ("物种", "总张", "天", " ".join(d[5:] for d in data["dates"])))
        for r in rows:
            print("%-10s %6d %4d | %s" % (r["name"], r["total"], r["n_dates"],
                                           " ".join("%6d" % n for n in r["counts"])))


if __name__ == "__main__":
    main()

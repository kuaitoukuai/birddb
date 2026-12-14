# -*- coding: utf-8 -*-
"""每个物种 score>80 的高分片：快门 / ISO 众数统计。
两个口径：按张数（实际出片量）、按连拍组去重（排除同组几十帧重复计权）。
"""
import os, sys, sqlite3
from collections import Counter, defaultdict
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "鸟片库.db")
OUT = os.path.join(BASE, "高分片快门ISO统计_20261211.xlsx")

HEAD_FILL = PatternFill("solid", fgColor="2F5597")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=10)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WARN = PatternFill("solid", fgColor="FFF2CC")


def style(ws, widths, note=None):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    hr = 2 if note else 1
    for c in ws[hr]:
        c.fill, c.font, c.alignment, c.border = HEAD_FILL, HEAD_FONT, Alignment("center", "center", wrap_text=True), BORDER
    ws.row_dimensions[hr].height = 30
    ws.freeze_panes = "A%d" % (hr + 1)


def iso_band(v):
    if v is None:
        return "未知"
    if v <= 400: return "≤400"
    if v <= 800: return "401-800"
    if v <= 1600: return "801-1600"
    if v <= 3200: return "1601-3200"
    if v <= 6400: return "3201-6400"
    return ">6400"


def main():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    rows = list(con.execute("""
        SELECT p.species_final sp, p.group_id, p.shutter, p.shutter_s, p.iso,
               p.score, p.name, p.shot_at
        FROM photos p
        WHERE p.online=1 AND p.status='bird' AND p.score>80
          AND p.species_final IS NOT NULL
          AND p.id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        ORDER BY p.species_final, p.score DESC
    """))
    # 每组只取最高分那张（已按 score DESC 排序）
    groups, seen = [], set()
    for r in rows:
        k = (r["sp"], r["group_id"])
        if k not in seen:
            seen.add(k)
            groups.append(r)

    by_sp = defaultdict(list)
    for r in rows: by_sp[r["sp"]].append(r)
    by_sp_g = defaultdict(list)
    for r in groups: by_sp_g[r["sp"]].append(r)

    wb = openpyxl.Workbook()

    # ---- 1. 按张数 ----
    ws = wb.active
    ws.title = "按张数统计"
    ws.append(["口径：score>80 的高分帧，按实际张数统计。同一连拍组的多帧参数相同，会被重复计入。"])
    ws.append(["物种", "高分张数", "组数", "快门众数", "占比%", "快门第2", "ISO众数", "占比%", "ISO第2",
               "ISO中位", "ISO最低", "ISO最高", "常用ISO档"])
    for sp, rs in sorted(by_sp.items(), key=lambda kv: -len(kv[1])):
        sh = Counter(r["shutter"] for r in rs if r["shutter"])
        iso = Counter(int(r["iso"]) for r in rs if r["iso"] is not None)
        isos = sorted(int(r["iso"]) for r in rs if r["iso"] is not None)
        med = isos[len(isos)//2] if isos else None
        sh1 = sh.most_common(2); iso1 = iso.most_common(2)
        b = Counter(iso_band(r["iso"]) for r in rs if r["iso"] is not None).most_common(1)
        ws.append([sp, len(rs), len({r["group_id"] for r in rs}),
                   sh1[0][0] if sh1 else None, round(100*sh1[0][1]/len(rs)) if sh1 else None,
                   sh1[1][0] if len(sh1) > 1 else None,
                   iso1[0][0] if iso1 else None, round(100*iso1[0][1]/len(rs)) if iso1 else None,
                   iso1[1][0] if len(iso1) > 1 else None,
                   med, min(isos) if isos else None, max(isos) if isos else None,
                   b[0][0] if b else None])
    style(ws, [18, 10, 8, 12, 8, 11, 10, 8, 10, 10, 10, 10, 13], note=True)
    ws.auto_filter.ref = "A2:M%d" % ws.max_row
    for row in ws.iter_rows(min_row=3, max_row=ws.max_row):
        if row[4].value is not None and row[4].value < 50:
            row[7].fill = WARN
            row[4].fill = WARN

    # ---- 2. 按组去重 ----
    ws2 = wb.create_sheet("按组去重")
    ws2.append(["口径：score>80，每个物种每个连拍组只取最高分那张，避免一个组几十帧重复计权。"])
    ws2.append(["物种", "高分张数", "组数", "快门众数", "占比%", "快门第2", "ISO众数", "占比%", "ISO第2", "ISO中位"])
    for sp, rs in sorted(by_sp_g.items(), key=lambda kv: -len(kv[1])):
        sh = Counter(r["shutter"] for r in rs if r["shutter"])
        iso = Counter(int(r["iso"]) for r in rs if r["iso"] is not None)
        isos = sorted(int(r["iso"]) for r in rs if r["iso"] is not None)
        med = isos[len(isos)//2] if isos else None
        sh1 = sh.most_common(2); iso1 = iso.most_common(2)
        ws2.append([sp, len(by_sp[sp]), len(rs),
                    sh1[0][0] if sh1 else None, round(100*sh1[0][1]/len(rs)) if sh1 else None,
                    sh1[1][0] if len(sh1) > 1 else None,
                    iso1[0][0] if iso1 else None, round(100*iso1[0][1]/len(rs)) if iso1 else None,
                    iso1[1][0] if len(iso1) > 1 else None, med])
    style(ws2, [18, 10, 8, 12, 8, 11, 10, 8, 10, 10], note=True)
    ws2.auto_filter.ref = "A2:J%d" % ws2.max_row

    # ---- 3. 物种 × 快门 交叉（按组）----
    ws3 = wb.create_sheet("快门分布_按组")
    shutters = sorted({r["shutter"] for r in groups if r["shutter"]},
                      key=lambda x: con.execute("SELECT shutter_s FROM photos WHERE shutter=? LIMIT 1", (x,)).fetchone()[0])
    ws3.append(["每个物种每个连拍组取 1 张；数字为组数。"])
    ws3.append(["物种"] + shutters + ["合计"])
    for sp, rs in sorted(by_sp_g.items(), key=lambda kv: -len(kv[1])):
        ct = Counter(r["shutter"] for r in rs)
        ws3.append([sp] + [ct.get(s, 0) or None for s in shutters] + [len(rs)])
    style(ws3, [18] + [11]*len(shutters) + [8], note=True)

    # ---- 4. 物种 × ISO档 交叉（按组）----
    ws4 = wb.create_sheet("ISO档分布_按组")
    bands = ["≤400", "401-800", "801-1600", "1601-3200", "3201-6400", ">6400"]
    ws4.append(["每个物种每个连拍组取 1 张；数字为组数。"])
    ws4.append(["物种"] + bands + ["合计"])
    for sp, rs in sorted(by_sp_g.items(), key=lambda kv: -len(kv[1])):
        ct = Counter(iso_band(r["iso"]) for r in rs)
        ws4.append([sp] + [ct.get(b, 0) or None for b in bands] + [len(rs)])
    style(ws4, [18] + [12]*len(bands) + [8], note=True)

    # ---- 5. 高分明细 ----
    ws5 = wb.create_sheet("高分明细195")
    ws5.append(["共 %d 张 score>80 的高分帧，按物种+分数排序。" % len(rows)])
    ws5.append(["物种", "组", "文件名", "总分", "快门", "ISO", "光圈", "焦距", "测光", "白平衡", "曝光模式", "拍摄时间", "路径"])
    full = {r["path"]: r for r in con.execute(
        "SELECT path,shutter,iso,fnum,focal,meter,wb,prog FROM photos WHERE online=1 AND score>80")}
    for p in rows:
        path = os.path.join(p["sp"], p["name"])  # 不用于查询，仅占位
        # rows 未带 path，这里按 name+score 找不唯一，直接重查明细
    detail = list(con.execute("""
        SELECT p.species_final sp, p.group_id, p.name, p.score, p.shutter, p.iso,
               p.fnum, p.focal, p.meter, p.wb, p.prog, p.shot_at, p.path
        FROM photos p
        WHERE p.online=1 AND p.status='bird' AND p.score>80 AND p.species_final IS NOT NULL
          AND p.id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        ORDER BY p.species_final, p.score DESC"""))
    for r in detail:
        ws5.append([r["sp"], r["group_id"], r["name"], round(r["score"], 1), r["shutter"],
                    int(r["iso"]) if r["iso"] else None, r["fnum"], r["focal"],
                    r["meter"], r["wb"], r["prog"], r["shot_at"], r["path"]])
    style(ws5, [18, 7, 18, 8, 10, 9, 8, 8, 10, 10, 12, 19, 60], note=True)
    ws5.auto_filter.ref = "A2:M%d" % ws5.max_row

    wb.save(OUT)
    print("已生成", OUT)
    for s in wb.sheetnames:
        print("  ", s, wb[s].max_row - 2, "行")
    print("\n高分帧 %d 张 / %d 物种；按组去重 %d 组" % (len(rows), len(by_sp), len(groups)))
    con.close()


if __name__ == "__main__":
    main()

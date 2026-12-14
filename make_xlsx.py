# -*- coding: utf-8 -*-
"""从鸟片库生成 Excel 清单：精华 / 物种统计 / 全部鸟帧 / 剔除 / 存疑"""
import os, sys, sqlite3
from collections import Counter, defaultdict
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "鸟片库.db")
OUT = os.path.join(BASE, "鸟片库清单_20261211.xlsx")

HEAD_FILL = PatternFill("solid", fgColor="2F5597")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=10)
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")
BAD_FILL = PatternFill("solid", fgColor="FCE4E4")


def style_sheet(ws, widths, freeze="A2", n_head=1):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for c in ws[n_head]:
        c.fill, c.font, c.alignment, c.border = HEAD_FILL, HEAD_FONT, Alignment("center", "center"), BORDER
    ws.freeze_panes = freeze
    ws.row_dimensions[n_head].height = 22


def main():
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    wb = openpyxl.Workbook()

    # ---------- 1. 精华 ----------
    import json
    idx = json.load(open(os.path.join(BASE, "精华_Z盘_20261211", "export_index.json"), encoding="utf-8"))
    # 老版 export_index 没有曝光字段，按路径从库里补
    ex_map = {r["path"]: dict(r) for r in con.execute(
        "SELECT path,shutter,iso,fnum,focal,ev,meter,wb,prog,lens,camera FROM photos")}
    ws = wb.active
    ws.title = "精华268"
    cols = ["排名", "物种", "物种置信度", "物种来源", "总分", "对焦评分", "组", "文件",
            "时间", "快门", "ISO", "光圈", "焦距mm", "EV", "测光", "白平衡",
            "鸟框px", "画面占比%", "检测置信度"]
    ws.append(cols)
    for r in idx:
        e = ex_map.get(r.get("路径")) or {}
        ws.append([r["排名"], r["物种"], r["物种置信度"], r["物种来源"], r["总分"],
                   round(r["对焦评分"], 2) if r["对焦评分"] else None, r["组"], r["文件"],
                   r["时间"], e.get("shutter"), int(e["iso"]) if e.get("iso") else None, e.get("fnum"),
                   e.get("focal"), e.get("ev"), e.get("meter"), e.get("wb"),
                   round(r["鸟框px"]) if r["鸟框px"] else None,
                   r["画面占比%"], round(r["检测置信度"], 3) if r["检测置信度"] else None])
    style_sheet(ws, [6, 16, 11, 13, 8, 10, 6, 16, 17, 10, 7, 7, 8, 6, 9, 9, 10, 11, 11])
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        p = row[2].value
        if p is not None and p < 0.45:
            for c in row:
                c.fill = WARN_FILL
    ws.auto_filter.ref = ws.dimensions

    # ---------- 2. 物种统计 ----------
    ws2 = wb.create_sheet("物种统计")
    ws2.append(["物种", "张数", "组数", "CLIP均信", "均总分", "最高总分", "可信度评级"])
    rows = list(con.execute("""
        SELECT species_final sp, COUNT(*) n, COUNT(DISTINCT group_id) g,
               AVG(species_p) p, AVG(score) s, MAX(score) mx
        FROM photos WHERE online=1 AND status='bird'
          AND id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        GROUP BY species_final ORDER BY n DESC"""))
    for r in rows:
        p = r["p"] or 0
        lvl = "高" if p >= 0.6 else ("中" if p >= 0.4 else "低（需人工确认）")
        ws2.append([r["sp"] or "-", r["n"], r["g"], round(p, 3), round(r["s"] or 0, 1),
                    round(r["mx"] or 0, 1), lvl])
    style_sheet(ws2, [18, 8, 8, 10, 9, 10, 18])
    for row in ws2.iter_rows(min_row=2, max_row=ws2.max_row):
        if row[6].value.startswith("低"):
            for c in row:
                c.fill = WARN_FILL

    # ---------- 3. 全部鸟帧 ----------
    ws3 = wb.create_sheet("全部鸟帧2712")
    ws3.append(["文件名", "物种", "物种置信度", "来源", "总分", "对焦评分", "组", "拍摄时间",
                "快门", "ISO", "光圈", "焦距mm", "EV", "测光", "白平衡", "曝光模式",
                "鸟框px", "画面占比%", "路径"])
    for r in con.execute("""
        SELECT name, species_final, species_p, species_final_src, score, q_focus,
               group_id, shot_at, shutter, iso, fnum, focal, ev, meter, wb, prog,
               box_long, box_frac, path
        FROM photos WHERE online=1 AND status='bird'
          AND id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        ORDER BY score DESC"""):
        ws3.append([r["name"], r["species_final"], r["species_p"], r["species_final_src"],
                    round(r["score"] or 0, 1), round(r["q_focus"] or 0, 2), r["group_id"],
                    r["shot_at"], r["shutter"], int(r["iso"]) if r["iso"] else None, r["fnum"], r["focal"],
                    r["ev"], r["meter"], r["wb"], r["prog"],
                    round(r["box_long"] or 0), round((r["box_frac"] or 0) * 100, 2), r["path"]])
    style_sheet(ws3, [16, 16, 11, 15, 8, 10, 6, 18, 10, 7, 7, 8, 6, 9, 9, 18, 10, 11, 60])
    ws3.auto_filter.ref = ws3.dimensions

    # ---------- 4. 人工剔除 ----------
    ws4 = wb.create_sheet("剔除163")
    ws4.append(["文件名", "组", "原CLIP判定", "剔除原因", "路径"])
    for r in con.execute("""
        SELECT p.name, p.group_id, p.species_ai, l.reason, p.path
        FROM labels l JOIN photos p ON p.id=l.photo_id
        WHERE l.verdict='reject' ORDER BY p.group_id"""):
        ws4.append([r["name"], r["group_id"], r["species_ai"], r["reason"], r["path"]])
    style_sheet(ws4, [16, 6, 16, 32, 60])

    # ---------- 5. 存疑 ----------
    ws5 = wb.create_sheet("存疑54")
    ws5.append(["文件名", "组", "CLIP判定", "置信度", "说明", "路径"])
    for r in con.execute("""
        SELECT p.name, p.group_id, p.species_ai, p.species_p, l.reason, p.path
        FROM labels l JOIN photos p ON p.id=l.photo_id
        WHERE l.verdict='unsure' ORDER BY p.group_id"""):
        ws5.append([r["name"], r["group_id"], r["species_ai"], r["species_p"], r["reason"], r["path"]])
    style_sheet(ws5, [16, 6, 16, 10, 30, 60])

    # ---------- 6. 曝光分布 ----------
    ws6 = wb.create_sheet("曝光分布")
    ws6.append(["分档", "张数", "占比%", "均总分", "均对焦分", "均画面占比%", "过曝率%", "欠曝率%"])
    base = """FROM photos WHERE online=1 AND status='bird'
              AND id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')"""

    def band(label, cond):
        r = con.execute(f"""SELECT COUNT(*) n, AVG(score) s, AVG(q_focus) q,
                                   AVG(box_frac)*100 f, AVG(over) ov, AVG(under) un {base}
                            AND {cond}""").fetchone()
        return (label, r["n"], round(100.0 * r["n"] / max(1, tot), 1),
                round(r["s"] or 0, 1), round(r["q"] or 0, 2),
                round(r["f"] or 0, 2), round(r["ov"] or 0, 2), round(r["un"] or 0, 2))

    tot = con.execute(f"SELECT COUNT(*) {base}").fetchone()[0]
    ws6.append(["— ISO 分档 —"] + [None] * 7)
    for lb, cd in [("ISO ≤400", "iso<=400"),
                   ("ISO 401–800", "iso>400 AND iso<=800"),
                   ("ISO 801–1600", "iso>800 AND iso<=1600"),
                   ("ISO 1601–3200", "iso>1600 AND iso<=3200"),
                   ("ISO 3201–6400", "iso>3200 AND iso<=6400"),
                   ("ISO >6400", "iso>6400")]:
        ws6.append(list(band(lb, cd)))
    ws6.append(["— 快门分档 —"] + [None] * 7)
    for lb, cd in [("≥1/2000", "shutter_s<=0.0005"),
                   ("1/1000–1/2000", "shutter_s>0.0005 AND shutter_s<=0.001"),
                   ("1/500–1/1000", "shutter_s>0.001 AND shutter_s<=0.002"),
                   ("1/250–1/500", "shutter_s>0.002 AND shutter_s<=0.004"),
                   ("1/125–1/250", "shutter_s>0.004 AND shutter_s<=0.008"),
                   ("<1/125", "shutter_s>0.008")]:
        ws6.append(list(band(lb, cd)))
    ws6.append(["— 其他 —"] + [None] * 7)
    for k, sql in [("测光模式", "meter"), ("白平衡", "wb"), ("曝光模式", "prog")]:
        ws6.append([k] + [None] * 7)
        for r in con.execute(f"""SELECT {sql} v, COUNT(*) n {base}
                                 AND {sql} IS NOT NULL AND {sql}!=''
                                 GROUP BY v ORDER BY n DESC LIMIT 6"""):
            ws6.append(["   " + str(r["v"]), r["n"], round(100.0 * r["n"] / max(1, tot), 1)]
                       + [None] * 5)
    style_sheet(ws6, [18, 8, 8, 9, 11, 13, 9, 9])
    for row in ws6.iter_rows(min_row=2, max_row=ws6.max_row):
        if row[0].value and str(row[0].value).startswith("—"):
            for c in row:
                c.fill = PatternFill("solid", fgColor="D9E2F3")
                c.font = Font(bold=True, size=10)

    wb.save(OUT)
    print("已生成", OUT)
    for s in wb.sheetnames:
        print("  ", s, wb[s].max_row - 1, "行")
    con.close()


if __name__ == "__main__":
    main()

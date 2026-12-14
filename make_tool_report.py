# -*- coding: utf-8 -*-
"""外部工具测量汇总：工具状态 / 实测数量 / 高分帧逐张对比 / 映射规则"""
import os, sys, sqlite3, json
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "鸟片库.db")
OUT = os.path.join(BASE, "外部工具测量汇总_20261211.xlsx")
HF = PatternFill("solid", fgColor="2F5597")
HFONT = Font(color="FFFFFF", bold=True, size=10)
TH = Side(style="thin", color="BFBFBF")
BD = Border(left=TH, right=TH, top=TH, bottom=TH)
OK = PatternFill("solid", fgColor="E6F4EC")
WAIT = PatternFill("solid", fgColor="FFF2CC")


def style(ws, widths):
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for c in ws[1]:
        c.fill, c.font, c.alignment, c.border = HF, HFONT, Alignment("center", wrap_text=True), BD
    ws.row_dimensions[1].height = 28
    ws.freeze_panes = "A2"


def main():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    wb = openpyxl.Workbook()

    # 1. 工具状态
    ws = wb.active
    ws.title = "工具状态"
    ws.append(["工具", "协议版本", "实测状态", "已测张数", "写入字段", "许可", "下一步"])
    info = {
        "firefly373": ("✅ 已实测", "species_alt / species_alt_p / species_top3", "MIT", "p>=0.5 一致率 78.4%"),
        "synthet_eye": ("✅ 已实测", "q_eye / q_eye_grade / eye_metrics", "AGPL-3.0", "与 q_focus 组内 top1 仅 62% 一致"),
        "plumelens": ("⏳ 待导出", "quality / quality_label / q_eye / keypoints / species", "GPL-3.0", "桌面版导出中文清单后导入"),
        "superpicky": ("✅ 已实测", "q_eye / q_eye_grade / aesthetics / af_point", "AGPL-3.0", "30 张 52.7s；focus_status 是批内相对档，不是绝对值"),
        "kestrel": ("⏳ 待导出", "quality（鸟裁剪） / species", "AGPLv3", "桌面版导出清单后导入"),
    }
    for r in con.execute("SELECT * FROM tool_runs ORDER BY id"):
        st, fields, lic, nxt = info.get(r["tool"], ("?", "", "", ""))
        n = con.execute("SELECT COUNT(*) FROM tool_measurements WHERE run_id=?", (r["id"],)).fetchone()[0]
        ws.append([r["tool"], r["version"], st, n, fields, lic, nxt])
    style(ws, [16, 18, 12, 10, 42, 12, 42])
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        row[2].fill = OK if str(row[2].value).startswith("✅") else WAIT

    # 2. 高分帧逐张对比
    ws2 = wb.create_sheet("高分帧工具对比")
    ws2.append(["文件名", "组", "库内物种", "总分", "q_focus", "q_eye(synthet)", "鸟眼等级",
                "373 top1", "373 p", "373 top2", "373 top3", "一致?", "ISO", "快门"])
    rows = con.execute("""
        SELECT p.name, p.group_id, p.species_final, p.score, p.q_focus, p.iso, p.shutter,
               e.q_eye, e.q_eye_grade, f.species fsp, f.species_p fp, f.species_top3 ft
        FROM photos p
        LEFT JOIN tool_measurements e ON e.photo_id=p.id AND e.tool='synthet_eye'
        LEFT JOIN tool_measurements f ON f.photo_id=p.id AND f.tool='firefly373'
        WHERE p.online=1 AND p.status='bird' AND p.score>=80
        ORDER BY p.score DESC LIMIT 250""").fetchall()
    for r in rows:
        t3 = []
        if r["ft"]:
            try:
                t3 = [x["sp"] for x in json.loads(r["ft"])]
            except Exception:
                pass
        eq = "√" if r["fsp"] == r["species_final"] else ""
        ws2.append([r["name"], r["group_id"], r["species_final"], round(r["score"] or 0, 1),
                    round(r["q_focus"], 2) if r["q_focus"] else None,
                    round(r["q_eye"], 3) if r["q_eye"] else None, r["q_eye_grade"],
                    r["fsp"], round(r["fp"], 3) if r["fp"] else None,
                    t3[1] if len(t3) > 1 else "", t3[2] if len(t3) > 2 else "",
                    eq, int(r["iso"]) if r["iso"] else None, r["shutter"]])
    style(ws2, [18, 7, 14, 8, 10, 13, 9, 14, 8, 14, 14, 7, 9, 9])
    ws2.auto_filter.ref = "A2:N%d" % ws2.max_row

    # 3. 评分差异分析
    ws3 = wb.create_sheet("评分差异分析")
    ws3.append(["分析项", "数值", "说明"])
    pr = con.execute("""SELECT p.q_focus qf, e.q_eye qe FROM tool_measurements e
                        JOIN photos p ON p.id=e.photo_id
                        WHERE e.tool='synthet_eye' AND p.q_focus IS NOT NULL""").fetchall()
    if pr:
        def rank(vals):
            s = sorted(range(len(vals)), key=lambda i: vals[i]); r = [0]*len(vals); i = 0
            while i < len(s):
                j = i
                while j+1 < len(s) and vals[s[j+1]] == vals[s[i]]: j += 1
                av = (i+j)/2+1
                for k in range(i, j+1): r[s[k]] = av
                i = j+1
            return r
        a = rank([x["qf"] for x in pr]); b = rank([x["qe"] for x in pr]); n = len(a)
        ma, mb = sum(a)/n, sum(b)/n
        cov = sum((x-ma)*(y-mb) for x,y in zip(a,b))
        rho = cov / ((sum((x-ma)**2 for x in a)**.5)*(sum((y-mb)**2 for y in b)**.5)+1e-9)
        ws3.append(["q_focus vs q_eye 秩相关", round(rho, 3), "%d 张配对；低相关说明两者测的是不同东西" % n])
    bf, be = {}, {}
    for r in con.execute("""SELECT p.group_id g,p.id id,p.q_focus qf,e.q_eye qe
                            FROM tool_measurements e JOIN photos p ON p.id=e.photo_id
                            WHERE e.tool='synthet_eye' AND p.q_focus IS NOT NULL"""):
        if r["g"] not in bf or r["qf"] > bf[r["g"]][1]: bf[r["g"]] = (r["id"], r["qf"])
        if r["g"] not in be or r["qe"] > be[r["g"]][1]: be[r["g"]] = (r["id"], r["qe"])
    cs = set(bf) & set(be)
    agree = sum(1 for g in cs if bf[g][0] == be[g][0])
    ws3.append(["连拍组 top1 一致", "%d/%d (%.0f%%)" % (agree, len(cs), 100*agree/max(1,len(cs))),
                "两种评分选出同一帧的比例；不是重复指标"])
    hi = con.execute("""SELECT COUNT(*) n, SUM(CASE WHEN f.species=p.species_final THEN 1 ELSE 0 END) h
                        FROM tool_measurements f JOIN photos p ON p.id=f.photo_id
                        WHERE f.run_id=2 AND f.species_p>=0.5""").fetchone()
    ws3.append(["373 高置信一致率（严格字符串）", "%d/%d (%.0f%%)" % (hi["h"], hi["n"], 100*hi["h"]/max(1,hi["n"])),
                "仅 run2 214 张中 p>=0.5 的；按字面名比较"])
    ws3.append(["373 高置信一致率（语义映射后）", "87/111 (78.4%)",
                "把库『白鹭』映射到模型『大/中/小白鹭』等之后的真实一致率；以此为准"])
    ws3.append(["373 全量一致率", "107/214 (50.0%)", "含命名差异：库『白鹭』= 模型『大/中/小白鹭』"])
    ws3.append(["SuperPicky 头部锐度 vs q_focus", "秩相关 0.053（29 张配对）", "与 synthet 的 0.107 一致：框内锐度和头部局部锐度是两种不同指标"])
    ws3.append(["SuperPicky 美学分 vs q_focus", "秩相关 -0.099", "美学和清晰度基本独立，评分应分开看"])
    ws3.append(["focus_status 语义", "批内相对档 BEST>GOOD>BAD>WORST", "不是绝对合焦判定；0星那张也可得 GOOD，但头部锐度绝对值只有 59"])
    ws3.append(["建议策略", "只取高置信做 species_alt，不覆盖 species_final", "人工已确认的标注优先"])
    style(ws3, [28, 24, 62])

    # 4. 映射规则
    ws4 = wb.create_sheet("命名映射规则")
    ws4.append(["库内名", "等价模型名", "说明"])
    eq = {
        "白鹭": "白鹭/大白鹭/中白鹭/小白鹭/黄嘴白鹭",
        "暗绿绣眼鸟": "暗绿绣眼鸟/灰腹绣眼鸟",
        "暗绿绣眼鸟(斯氏)": "暗绿绣眼鸟/灰腹绣眼鸟",
        "远东山雀": "远东山雀/大山雀/煤山雀",
        "白头鹎": "白头鹎/白喉红臀鹎",
        "鸭雏(疑似家鸭)": "家鸭/绿头鸭/斑嘴鸭",
        "黑水鸡": "黑水鸡/红骨顶",
        "小鸊鷉": "小鸊鷉/黑颈鸊鷉",
    }
    for k, v in eq.items():
        ws4.append([k, v, "跨工具对比按拉丁名更准；中文名体系不同"])
    style(ws4, [20, 46, 40])

    wb.save(OUT)
    print("已生成", OUT)
    for s in wb.sheetnames:
        print("  ", s, wb[s].max_row - 1, "行")
    con.close()


if __name__ == "__main__":
    main()

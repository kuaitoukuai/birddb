# -*- coding: utf-8 -*-
"""GUI 工具导出结果导入器：PlumeLens / SuperPicky / Project Kestrel。
这三个是桌面应用，模型随包，需人工/CLI 导出报告后，用本脚本写进统一测量表。
不修改源照片，不覆盖 q_focus / score / species_final / group_id。

子命令：
  template   生成工具导出文件应包含的列说明 + 空白 CSV 模板
  import     把工具导出的 CSV/JSONL 标准化入库
"""
import os, sys, json, csv, argparse, datetime

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import birddb

TOOLS = {
    "plumelens": {
        "name": "PlumeLens/鉴翎 v0.7.10",
        "cols": ["name", "quality", "quality_label", "q_eye", "q_eye_grade",
                 "species", "species_p", "keypoints", "flight", "raw"],
        "note": "从『照片导出→中文清单』取 CSV；复核里的头眼局部清晰度填 q_eye",
    },
    "superpicky": {
        "name": "SuperPicky 4.6.x",
        "cols": ["name", "quality", "quality_label", "q_eye", "q_eye_grade",
                 "aesthetics", "af_point", "species", "flight", "raw"],
        "note": "`SuperPicky --cli process --jsonl` 输出逐行 JSON；头部锐度→q_eye，星级→q_eye_grade",
    },
    "kestrel": {
        "name": "Project Kestrel",
        "cols": ["name", "quality", "quality_label", "species", "species_p", "raw"],
        "note": "桌面版导出清单；鸟裁剪质量分→quality（它只评鸟体，不含背景）",
    },
}


def cmd_template(args):
    t = TOOLS[args.tool]
    out = args.out or os.path.join(BASE, "_external", "template_%s.csv" % args.tool)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(t["cols"])
        w.writerow(["9L5A2327.CR2"] + [""] * (len(t["cols"]) - 1))
    print("工具 %s 模板 → %s" % (t["name"], out))
    print("说明：%s" % t["note"])
    print("列：%s" % ", ".join(t["cols"]))
    print("name 用原始文件名（含扩展名），可用 photo_id 代替；留空的列不写。")


def cmd_import(args):
    t = TOOLS[args.tool]
    c = birddb.connect(args.db)
    run = c.execute("SELECT tool FROM tool_runs WHERE id=?", (args.run_id,)).fetchone()
    if not run:
        print("run_id 不存在"); sys.exit(2)
    tool = run["tool"]

    by_name = {}
    for p, i in c.execute("SELECT path,id FROM photos"):
        by_name.setdefault(os.path.basename(p), []).append(i)

    def getrows():
        if args.jsonl.endswith(".jsonl"):
            for line in open(args.jsonl, encoding="utf-8"):
                if line.strip() and not line.startswith("#"):
                    yield json.loads(line)
        else:
            yield from csv.DictReader(open(args.jsonl, encoding="utf-8-sig"))

    now = datetime.datetime.now().isoformat(timespec="seconds")
    n = skip = 0
    for d in getrows():
        pid = d.get("photo_id")
        if not pid:
            cand = by_name.get(d.get("name", ""), [])
            if len(cand) == 1:
                pid = cand[0]
        if not pid:
            skip += 1; continue
        raw = d.get("raw") or {k: v for k, v in d.items() if k not in ("name", "photo_id")}
        if not isinstance(raw, str):
            raw = json.dumps(raw, ensure_ascii=False)
        c.execute("""INSERT OR REPLACE INTO tool_measurements
            (photo_id,run_id,tool,quality,quality_label,q_eye,q_eye_grade,
             eye_metrics,keypoints,species,species_p,species_top3,
             aesthetics,flight,af_point,raw,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                  (pid, args.run_id, tool,
                   _num(d.get("quality")), d.get("quality_label"),
                   _num(d.get("q_eye")), _int(d.get("q_eye_grade")),
                   d.get("eye_metrics"), d.get("keypoints"),
                   d.get("species"), _num(d.get("species_p")),
                   d.get("species_top3"), _num(d.get("aesthetics")),
                   _int(d.get("flight")), d.get("af_point"), raw, now))
        n += 1
    c.commit()
    c.execute("UPDATE tool_runs SET finished=datetime('now'), n_images=?, n_ok=? WHERE id=?",
              (n, n, args.run_id)) if False else None
    c.execute("UPDATE tool_runs SET finished=datetime('now'), n_images=?, n_ok=? WHERE id=?",
              (n, n, args.run_id))
    c.commit()
    print("导入 %d 条，跳过 %d 条（工具 %s）" % (n, skip, tool))
    c.close()


def _num(v):
    if v in (None, "", "-"): return None
    try: return float(v)
    except Exception: return None


def _int(v):
    x = _num(v)
    return int(x) if x is not None else None


def main():
    ap = argparse.ArgumentParser(description="GUI 工具导出导入器")
    ap.add_argument("--db", default=os.path.join(BASE, "鸟片库.db"))
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("template", help="生成导出模板")
    p.add_argument("--tool", required=True, choices=list(TOOLS))
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_template)

    p = sub.add_parser("import", help="导入工具导出")
    p.add_argument("--tool", required=True, choices=list(TOOLS))
    p.add_argument("jsonl", help="CSV 或 JSONL")
    p.add_argument("--run-id", type=int, required=True)
    p.set_defaults(func=cmd_import)

    a = ap.parse_args(); a.func(a)


if __name__ == "__main__":
    main()

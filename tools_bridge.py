# -*- coding: utf-8 -*-
"""外部工具测量桥接：把 PlumeLens / SuperPicky / synthet / Kestrel / Firefly373
的输出统一写进 tool_runs + tool_measurements，并回填 photos 汇总列。
绝不覆盖 q_focus / score / species_final / group_id / 人工标注。

子命令：
  run-start   登记一次运行，返回 run_id
  run-end     收尾更新统计
  ingest      把标准化 JSONL 写入测量表
  summary     查看各工具已测数据
  blank       生成待填模板（文件名→photo_id 映射）
"""
import os, sys, json, sqlite3, argparse, datetime, csv

sys.stdout.reconfigure(encoding='utf-8')
DEFAULT_DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")
TOOLS = {
    "plumelens": "PlumeLens/鉴翎 v0.7.10（1591 类中文鸟种 + 11 姿态点）",
    "superpicky": "SuperPicky v4.x（鸟眼锐度 + RAW 对焦点 + TOPIQ 美学）",
    "synthet_eye": "synthet/eye-pose-v0（6 点鸟眼局部锐度）",
    "kestrel": "Project Kestrel（CR2 鸟裁剪质量分）",
    "firefly373": "Firefly-ZJ ConvNeXt 373 类中国鸟种",
}
MEASURE_COLS = ["photo_id", "quality", "quality_label", "q_eye", "q_eye_grade",
                "eye_metrics", "keypoints", "species", "species_p", "species_top3",
                "aesthetics", "flight", "af_point", "over", "under", "raw"]


def con(db):
    import birddb
    return birddb.connect(db)


def cmd_run_start(args):
    c = con(args.db)
    now = datetime.datetime.now().isoformat(timespec='seconds')
    params = {}
    if args.params:
        params = json.loads(args.params)
    cur = c.execute("""INSERT INTO tool_runs(tool,version,started,params,note)
                       VALUES(?,?,?,?,?)""",
                    (args.tool, args.version or "", now, json.dumps(params, ensure_ascii=False), args.note or ""))
    c.commit()
    print(cur.lastrowid)
    c.close()


def cmd_run_end(args):
    c = con(args.db)
    now = datetime.datetime.now().isoformat(timespec='seconds')
    r = c.execute("SELECT COUNT(*) n, SUM(quality IS NOT NULL) q, SUM(q_eye IS NOT NULL) e, "
                  "SUM(species IS NOT NULL) s FROM tool_measurements WHERE run_id=?", (args.run_id,)).fetchone()
    c.execute("UPDATE tool_runs SET finished=?, n_images=?, n_ok=? WHERE id=?",
              (now, r["n"], max(r["q"] or 0, r["e"] or 0, r["s"] or 0), args.run_id))
    c.execute("UPDATE tool_runs SET note=? WHERE id=?",
              ((args.note + " | " if args.note else "") + "meas=%d q=%d eye=%d sp=%d" %
               (r["n"], r["q"] or 0, r["e"] or 0, r["s"] or 0), args.run_id))
    c.commit()
    print("run %d 收尾：%d 条测量" % (args.run_id, r["n"]))
    c.close()


def cmd_ingest(args):
    """JSONL 每行一条：{"path" 或 "photo_id", ...测量字段...}"""
    c = con(args.db)
    run_id = args.run_id
    tool = c.execute("SELECT tool FROM tool_runs WHERE id=?", (run_id,)).fetchone()
    if not tool:
        print("run_id 不存在")
        sys.exit(2)
    tool = tool["tool"]
    by_path = {r[0]: r[1] for r in c.execute("SELECT path,id FROM photos")}
    by_name = {}
    for p, i in by_path.items():
        by_name.setdefault(os.path.basename(p), []).append(i)

    now = datetime.datetime.now().isoformat(timespec='seconds')
    n = skip = 0
    updates = []
    with open(args.jsonl, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            d = json.loads(line)
            pid = d.get("photo_id")
            if not pid:
                p = d.get("path")
                pid = by_path.get(p) if p else None
                if not pid and d.get("name"):
                    cand = by_name.get(d["name"], [])
                    if len(cand) == 1:
                        pid = cand[0]
                    elif len(cand) > 1 and d.get("dir"):
                        pid = next((i for pp, i in by_path.items()
                                    if os.path.basename(pp) == d["name"] and d["dir"] in pp), None)
            if not pid:
                skip += 1
                continue
            vals = []
            for col in MEASURE_COLS[1:]:
                v = d.get(col)
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                vals.append(v)
            raw = d.get("raw") or {k: v for k, v in d.items() if k not in ("path", "photo_id", "name")}
            if not isinstance(raw, str):
                raw = json.dumps(raw, ensure_ascii=False)
            try:
                c.execute("""INSERT OR REPLACE INTO tool_measurements
                    (photo_id,run_id,tool,quality,quality_label,q_eye,q_eye_grade,
                     eye_metrics,keypoints,species,species_p,species_top3,
                     aesthetics,flight,af_point,over,under,raw,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          [pid, run_id, tool] + vals[:-1] + [raw, now])
            except sqlite3.Error as e:
                print("  ! %s: %s" % (d.get("name", pid), e))
                skip += 1
                continue
            # 只回填 photos 汇总列，existing 非空不覆盖（除非 --force）
            if d.get("q_eye") is not None or d.get("species"):
                updates.append((d.get("q_eye"), tool, d.get("species"),
                                d.get("species_p"), tool, pid))
            n += 1
    if updates and args.force:
        c.executemany("""UPDATE photos SET q_eye=COALESCE(?,q_eye), q_eye_src=COALESCE(?,q_eye_src),
                         species_alt=COALESCE(?,species_alt), species_alt_p=COALESCE(?,species_alt_p),
                         species_alt_src=COALESCE(?,species_alt_src) WHERE id=?""", updates)
    elif updates:
        c.executemany("""UPDATE photos SET q_eye=COALESCE(q_eye,?), q_eye_src=COALESCE(q_eye_src,?),
                         species_alt=COALESCE(species_alt,?), species_alt_p=COALESCE(species_alt_p,?),
                         species_alt_src=COALESCE(species_alt_src,?) WHERE id=?""", updates)
    c.commit()
    print("写入 %d 条，跳过 %d 条（run_id=%d, tool=%s）" % (n, skip, run_id, tool))
    c.close()


def cmd_summary(args):
    c = con(args.db)
    print("=== 工具运行记录 ===")
    for r in c.execute("SELECT * FROM tool_runs ORDER BY id"):
        print("  #%d %-14s %s  %s→%s  meas=%s ok=%s  %s" %
              (r["id"], r["tool"], r["version"] or "-", (r["started"] or "")[:16],
               (r["finished"] or "未收尾")[:16], r["n_images"], r["n_ok"], r["note"] or ""))
    print("\n=== 各工具已测数量 ===")
    for r in c.execute("""SELECT tool, COUNT(*) n, SUM(quality IS NOT NULL) q,
                                 SUM(q_eye IS NOT NULL) e, SUM(species IS NOT NULL) s
                          FROM tool_measurements GROUP BY tool ORDER BY n DESC"""):
        print("  %-14s %5d 条  quality=%d q_eye=%d species=%d" %
              (r["tool"], r["n"], r["q"] or 0, r["e"] or 0, r["s"] or 0))
    print("\n=== photos 汇总列 ===")
    tot = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    for col in ["q_eye", "species_alt"]:
        n = c.execute("SELECT COUNT(*) FROM photos WHERE %s IS NOT NULL" % col).fetchone()[0]
        print("  %-12s %d / %d" % (col, n, tot))
    c.close()


def cmd_blank(args):
    """导出待填模板 CSV"""
    c = con(args.db)
    where = "online=1 AND status='bird'"
    args2 = []
    if args.name:
        where += " AND name=?"; args2.append(args.name)
    if args.limit:
        where += " LIMIT %d" % args.limit
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["photo_id", "name", "path", "quality", "quality_label", "q_eye",
                    "q_eye_grade", "species", "species_p", "aesthetics", "flight", "af_point", "raw"])
        for r in c.execute("SELECT id,name,path FROM photos WHERE " + where, args2):
            w.writerow([r["id"], r["name"], r["path"]] + [""] * 10)
    print("模板已生成", os.path.abspath(args.out))
    c.close()


def main():
    ap = argparse.ArgumentParser(description="外部工具测量桥接")
    ap.add_argument("--db", default=DEFAULT_DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run-start", help="登记一次运行")
    p.add_argument("--tool", required=True, choices=list(TOOLS))
    p.add_argument("--version", default="")
    p.add_argument("--note", default="")
    p.add_argument("--params", default="", help="JSON 字符串")
    p.set_defaults(func=cmd_run_start)

    p = sub.add_parser("run-end", help="收尾")
    p.add_argument("run_id", type=int)
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_run_end)

    p = sub.add_parser("ingest", help="写入标准化 JSONL")
    p.add_argument("jsonl")
    p.add_argument("--run-id", type=int, required=True)
    p.add_argument("--force", action="store_true", help="覆盖 photos 汇总列已有值")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("summary", help="查看已测数据")
    p.set_defaults(func=cmd_summary)

    p = sub.add_parser("blank", help="导出待填模板 CSV")
    p.add_argument("--out", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_blank)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

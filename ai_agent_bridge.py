# -*- coding: utf-8 -*-
"""ai_agent_bridge.py —— 用 DSH Agent 的视觉能力做批量判断（绕过 API key 限制）

为什么需要这个：
    models.json 里的 API key 全部失效（DeepSeek + mimo 都 401），
    但当前对话本身是通过 workbuddy 积分通道（deepseek-v4.1-flash ×0.11）运行的，
    **它支持图片输入**。所以可以由 Agent 本人看图判断，而不是走外部 API。

    机制：本脚本负责
      1. export  把待判断组裁成 JPG + 生成任务清单（JSON）
      2. （Agent 读图判断，产出 JSON）
      3. import  把判断结果写回数据库

用法（三步）：
    python ai_agent_bridge.py export --batch 1 --groups-per-batch 12
    #   → 产出 _aiwork/batch_1/*.jpg + _aiwork/batch_1/task.json
    #   Agent 读图后写 _aiwork/batch_1/result.json
    python ai_agent_bridge.py import _aiwork/batch_1/result.json
    python ai_agent_bridge.py status      # 看还有多少批次要处理
"""
import os
import sys
import json
import sqlite3
import argparse
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
WORK = os.path.join(HERE, "_aiwork")

PROMPT_VER = "v1-agent-20261215"
IMG_SIZE = 448
IMG_PAD = 0.28
IMGS_PER_GROUP = 3


def pending_groups(con, limit=0):
    """有待判断项的组"""
    sql = """
      SELECT p.group_id gid, COUNT(*) n,
             SUM(CASE WHEN IFNULL(p.ai_extra_at,'')='' THEN 1 ELSE 0 END) miss_extra,
             SUM(CASE WHEN IFNULL(p.ai_extra2_at,'')='' THEN 1 ELSE 0 END) miss_extra2,
             SUM(CASE WHEN IFNULL(p.species_ai2,'')='' THEN 1 ELSE 0 END) miss_species,
             GROUP_CONCAT(DISTINCT p.species_bt) bt_guess
      FROM photos p
      WHERE p.online=1 AND p.status='bird' AND p.group_id IS NOT NULL
        AND (IFNULL(p.ai_extra_at,'')='' OR IFNULL(p.ai_extra2_at,'')=''
             OR IFNULL(p.species_ai2,'')='')
      GROUP BY p.group_id
      ORDER BY p.group_id
    """
    rows = [dict(r) for r in con.execute(sql)]
    return rows[:limit] if limit else rows


def make_sheet(tasks, outdir, cell=200, cols=4, imgs_per_group=3):
    """把多组拼成一张对照表，一次读图能判多组（效率关键）

    布局：每行一个组，行首标注组号，行内是该组的 N 张裁图。
    Agent 读一张表就能看清多组，比一组一张图的效率高 4-8 倍。
    """
    import cv2
    import numpy as np

    rows = len(tasks)
    label_w = 82
    h = rows * (cell + 8) + 10
    w = label_w + cols * (cell + 6) + 10
    sheet = np.full((h, w, 3), 26, dtype=np.uint8)

    for ri, t in enumerate(tasks):
        y = 8 + ri * (cell + 8)
        # 组号标签
        cv2.putText(sheet, "G%d" % t["group_id"], (6, y + cell // 2 + 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.62, (90, 200, 255), 2, cv2.LINE_AA)
        for ci, f in enumerate(t["files"][:cols]):
            p = os.path.join(outdir, f["file"])
            if not os.path.isfile(p):
                continue
            # 中文路径下 cv2.imread 会失败，必须用 imdecode + np.fromfile
            try:
                buf = np.fromfile(p, dtype=np.uint8)
                img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
            except Exception:
                img = None
            if img is None:
                continue
            img = cv2.resize(img, (cell, cell), interpolation=cv2.INTER_AREA)
            x = label_w + ci * (cell + 6)
            sheet[y:y + cell, x:x + cell] = img
            cv2.putText(sheet, str(ci + 1), (x + 4, y + 15),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 0), 1, cv2.LINE_AA)
    out = os.path.join(outdir, "sheet.jpg")
    # 写盘同样要绕过中文路径
    ok, buf = cv2.imencode(".jpg", sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if ok:
        buf.tofile(out)
        return out
    return None


def cmd_export(a):
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    import ai_common as AC

    all_groups = pending_groups(con)

    # 修复：原来按 (batch-1)*N 算起点，前面导入后待处理减少，起点会越界。
    # 现在改为「取还没导出过 result.json 的前 N 组」。
    done_batches = set()
    if os.path.isdir(WORK):
        for d in os.listdir(WORK):
            if d.startswith("batch_") and os.path.isfile(
                    os.path.join(WORK, d, "result.json")):
                done_batches.add(d)
    already = set()
    for d in done_batches:
        tp = os.path.join(WORK, d, "task.json")
        if os.path.isfile(tp):
            try:
                t = json.load(open(tp, encoding="utf-8"))
                for x in t.get("tasks") or []:
                    already.add(x["group_id"])
            except Exception:
                pass

    remain = [g for g in all_groups if g["gid"] not in already]
    if not remain:
        print("✓ 全部待处理组都已有判断结果（共 %d 组待处理）" % len(all_groups))
        print("  若想重跑某批，删掉对应 _aiwork/batch_N/result.json 再导出")
        con.close()
        return

    # 自动选一个没被占用的批号
    batch_no = a.batch
    if os.path.isdir(os.path.join(WORK, "batch_%d" % batch_no)) and \
            os.path.isfile(os.path.join(WORK, "batch_%d" % batch_no, "result.json")):
        batch_no = 1
        while os.path.isdir(os.path.join(WORK, "batch_%d" % batch_no)) and \
                os.path.isfile(os.path.join(WORK, "batch_%d" % batch_no, "result.json")):
            batch_no += 1

    gids = remain[:a.groups_per_batch]
    a.batch = batch_no
    print("（剩余待判 %d 组，本批取 %d 组，批号 %d）"
          % (len(remain), len(gids), batch_no))

    outdir = os.path.join(WORK, "batch_%d" % a.batch)
    os.makedirs(outdir, exist_ok=True)
    for f in os.listdir(outdir):
        if f.endswith(".jpg") or f == "result.json":
            os.remove(os.path.join(outdir, f))

    tasks = []
    n_img = 0
    for g in gids:
        gid = g["gid"]
        rows = [dict(r) for r in con.execute("""
            SELECT id,name,path,ext,box,W,H,score,species_bt,species_ens
            FROM photos WHERE group_id=? AND online=1 AND status='bird'
            ORDER BY score DESC NULLS LAST, id
            LIMIT ?""", (gid, IMGS_PER_GROUP))]
        files = []
        for r in rows:
            raw, err = AC.bbox_jpeg_bytes(r, size=IMG_SIZE, pad=IMG_PAD)
            if not raw:
                continue
            fn = "G%d_%s.jpg" % (gid, os.path.splitext(r["name"])[0])
            with open(os.path.join(outdir, fn), "wb") as f:
                f.write(raw)
            files.append({"file": fn, "photo_id": r["id"], "name": r["name"]})
            n_img += 1
        if files:
            tasks.append({
                "group_id": gid,
                "photo_ids": [x["photo_id"] for x in files],
                "files": files,
                "need": {
                    "species": g["miss_species"] > 0,
                    "extra": g["miss_extra"] > 0,
                    "extra2": g["miss_extra2"] > 0,
                },
                "bt_guess": g["bt_guess"],
                "n_photos_in_group": g["n"],
            })

    task = {
        "prompt_ver": PROMPT_VER,
        "batch": a.batch,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "dir": outdir,
        "total_batches": (len(all_groups) + a.groups_per_batch - 1) // a.groups_per_batch,
        "instruction": (
            "对每个 group：读该组的全部 jpg（同一只鸟不同姿态），"
            "综合判断后按 SCHEMA 输出一个对象。看不清的字段填「不确定」，不要瞎猜。"
            "若同组内明显不是同一只鸟（背景/主体差异大），species_zh 填「无法判断」。"
        ),
        "schema": {
            "group_id": "int",
            "species_zh": "中文名（如 池鹭）；同组不是同一只鸟则填「无法判断」",
            "scientific": "学名（如 Ardeola bacchus）",
            "confidence": "0-1",
            "reason": "≤40字定种依据",
            "key_features": ["特征1", "特征2"],
            "alternatives": [{"zh": "易混种", "p": 0.0}],
            "age": "成鸟|亚成鸟|幼鸟|雏鸟|不确定",
            "age_conf": "0-1",
            "sex": "雄|雌|不确定（仅雌雄异色种才判，同色种必须填不确定）",
            "sex_conf": "0-1",
            "pose": "侧面|正面|背面|飞行|觅食|理羽|鸣叫|静立",
            "habitat": "芦苇丛|水面|树枝|草地|泥滩|荷叶|空中|灌木|其他",
            "behavior": "≤15字",
            "plumage": "≤20字羽色描述",
            "plumage_cat": "白|黑|灰褐|棕褐|橄榄绿|黄|红|蓝|杂色",
            "quality": "优|良|中|差（第1张够不够用来认鸟）",
            "quality_reason": "≤25字",
            "aesthetic": "0-100 整数（90+参赛级/80-89优秀/65-79良好/40-64一般/20-39较差/0-19废片）",
            "comp": "居中|黄金分割|留白充分|太满|被裁切",
            "light": "顺光|侧光|逆光|顶光|阴天|弱光",
            "eye_contact": "看镜头|侧视|俯视|背对",
            "env": "纯背景|杂乱背景|有水|有植被|有建筑|人工设施",
            "bg_clean": "0-1",
        },
        "tasks": tasks,
    }
    tp = os.path.join(outdir, "task.json")
    with open(tp, "w", encoding="utf-8") as f:
        json.dump(task, f, ensure_ascii=False, indent=1)

    # 拼图（一次读图可判多组）
    sheet_path = None
    if a.sheet:
        try:
            sheet_path = make_sheet(tasks, outdir, cell=a.cell, cols=a.cols)
        except Exception as e:
            print("拼图失败（不影响单图判断）：%s" % e)

    print("第 %d 批导出完成" % a.batch)
    print("  组数 %d / 图片 %d" % (len(tasks), n_img))
    print("  目录 %s" % outdir)
    if sheet_path:
        print("  对照表 %s（每行一组，行首是组号，格内数字是第几张）" % sheet_path)
    print("  清单 %s" % tp)
    print("\nAgent 要做的事：")
    if sheet_path:
        print("  1. 先读 sheet.jpg 一眼看全部组（推荐）")
    print("  2. 对不确定的组，再单独读 %s/*.jpg" % outdir)
    print("  3. 按 task.json 的 schema 判断")
    print("  4. 写 %s/result.json（格式：[{...}, {...}]）" % outdir)
    print("  5. 跑 python ai_agent_bridge.py import \"%s\""
          % os.path.join(outdir, "result.json"))
    con.close()


def cmd_status(a):
    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row          # 漏了这行会让 dict(r) 报错
    allg = pending_groups(con)
    con.close()
    print("=== AI 待判断现状 ===")
    print("  待处理组：%d" % len(allg))
    gpb = a.groups_per_batch
    n_batch = (len(allg) + gpb - 1) // gpb
    print("  按每批 %d 组分：%d 批" % (gpb, n_batch))
    print()
    done = []
    if os.path.isdir(WORK):
        for d in sorted(os.listdir(WORK)):
            if not d.startswith("batch_"):
                continue
            p = os.path.join(WORK, d)
            has_task = os.path.isfile(os.path.join(p, "task.json"))
            has_result = os.path.isfile(os.path.join(p, "result.json"))
            if not has_task:
                continue
            n_jpg = len([f for f in os.listdir(p) if f.endswith(".jpg")])
            mark = "✓ 已导入" if has_result else ("有清单待判断" if n_jpg else "空")
            done.append((d, n_jpg, mark))
    if done:
        print("已导出的批次：")
        for d, n, m in done:
            print("  %-10s %3d 张  %s" % (d, n, m))
    else:
        print("还没有导出批次。先跑：python ai_agent_bridge.py export --batch 1")


def cmd_import(a):
    path = a.file
    if not os.path.isfile(path):
        raise SystemExit("找不到 %s" % path)
    data = json.load(open(path, encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("results") or data.get("items") or []
    if not isinstance(data, list):
        raise SystemExit("result.json 应为数组")

    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    now = datetime.now().isoformat(timespec="seconds")

    ENUMS = {
        "age": ["成鸟", "亚成鸟", "幼鸟", "雏鸟", "不确定"],
        "sex": ["雄", "雌", "不确定"],
        "pose": ["侧面", "正面", "背面", "飞行", "觅食", "理羽", "鸣叫", "静立"],
        "habitat": ["芦苇丛", "水面", "树枝", "草地", "泥滩", "荷叶", "空中", "灌木", "其他"],
        "plumage_cat": ["白", "黑", "灰褐", "棕褐", "橄榄绿", "黄", "红", "蓝", "杂色"],
        "quality": ["优", "良", "中", "差"],
        "comp": ["居中", "黄金分割", "留白充分", "太满", "被裁切"],
        "light": ["顺光", "侧光", "逆光", "顶光", "阴天", "弱光"],
        "eye_contact": ["看镜头", "侧视", "俯视", "背对"],
        "env": ["纯背景", "杂乱背景", "有水", "有植被", "有建筑", "人工设施"],
    }

    def pick(v, key, default="不确定"):
        from enum_norm import norm_enum
        return norm_enum(v, ENUMS[key], default)

    def num(v, lo, hi):
        try:
            return max(lo, min(hi, float(v)))
        except (TypeError, ValueError):
            return None

    # 读批次任务，知道哪些 photo_id 属于该组
    taskmap = {}
    tdir = os.path.dirname(os.path.abspath(path))
    tp = os.path.join(tdir, "task.json")
    if os.path.isfile(tp):
        t = json.load(open(tp, encoding="utf-8"))
        for x in t.get("tasks") or []:
            taskmap[x["group_id"]] = x

    n_groups = n_photos = 0
    skip = []
    for item in data:
        gid = item.get("group_id")
        if gid is None:
            skip.append("缺 group_id")
            continue
        gid = int(gid)
        sp = item.get("species_zh")
        if sp:
            sp = str(sp).strip()
            # 「无法判断」不是物种，保持原样直接写入（不要走别名归一）
            if sp != "无法判断":
                try:
                    import species_meta
                    sp = species_meta.canonical(sp)
                except Exception:
                    pass
        else:
            sp = "无法判断"

        # 关键修复：AI 是**组级**判断，结论要覆盖整组全部照片，
        # 不能只写导出的那 3 张（否则同组其它帧仍是空白）。
        pids = [r[0] for r in con.execute(
            "SELECT id FROM photos WHERE group_id=? AND online=1 AND status='bird'",
            (gid,))]
        if not pids:
            skip.append("G%s 无照片" % gid)
            continue
        if len(pids) > 3:
            skip.append("G%s 覆盖 %d 张（导出 3 张判组）" % (gid, len(pids)))

        vals = dict(
            sp=sp,
            conf=num(item.get("confidence"), 0, 1),
            sci=item.get("scientific"),
            reason=(item.get("reason") or "")[:200],
            feats=json.dumps(item.get("key_features") or [], ensure_ascii=False),
            alts=json.dumps(item.get("alternatives") or [], ensure_ascii=False),
            age=pick(item.get("age"), "age"),
            agec=num(item.get("age_conf"), 0, 1),
            sex=pick(item.get("sex"), "sex"),
            sexc=num(item.get("sex_conf"), 0, 1),
            pose=pick(item.get("pose"), "pose", "静立"),
            hab=pick(item.get("habitat"), "habitat", "其他"),
            beh=(item.get("behavior") or "")[:60],
            plum=(item.get("plumage") or "")[:80],
            plumcat=pick(item.get("plumage_cat"), "plumage_cat", "杂色"),
            qual=pick(item.get("quality"), "quality", "中"),
            qualr=(item.get("quality_reason") or "")[:80],
            aes=num(item.get("aesthetic"), 0, 100),
            comp=pick(item.get("comp"), "comp", "居中"),
            light=pick(item.get("light"), "light", "阴天"),
            eye=pick(item.get("eye_contact"), "eye_contact", "侧视"),
            env=pick(item.get("env"), "env", "杂乱背景"),
            bgc=num(item.get("bg_clean"), 0, 1),
        )
        for pid in pids:
            if getattr(a, "force", False):
                con.execute("""UPDATE photos SET
                    species_ai2=?, species_ai2_p=?, species_ai2_sci=?,
                    species_ai2_reason=?, species_ai2_feat=?, species_ai2_alt=?,
                    species_ai2_stab=1.0, species_ai2_at=?, species_ai2_vote='agent',
                    ai_age=?, ai_age_conf=?, ai_sex=?, ai_sex_conf=?,
                    ai_pose=?, ai_habitat=?, ai_behavior=?, ai_plumage=?, ai_plumage_cat=?,
                    ai_quality=?, ai_quality_reason=?,
                    ai_aesthetic=?, ai_comp=?, ai_light=?, ai_eye_contact=?,
                    ai_env=?, ai_bg_clean=?,
                    ai_extra_at=?, ai_extra_ver=?, ai_extra2_at=?, ai_extra2_ver=?
                  WHERE id=?""",
                           (vals["sp"], vals["conf"], vals["sci"],
                            vals["reason"], vals["feats"], vals["alts"], now,
                            vals["age"], vals["agec"], vals["sex"], vals["sexc"],
                            vals["pose"], vals["hab"], vals["beh"], vals["plum"], vals["plumcat"],
                            vals["qual"], vals["qualr"],
                            vals["aes"], vals["comp"], vals["light"], vals["eye"],
                            vals["env"], vals["bgc"],
                            now, PROMPT_VER, now, PROMPT_VER, pid))
            else:
                # 默认只补空：绝不覆盖已有的可靠裁决/AI 字段。
                con.execute("""UPDATE photos SET
                    species_ai2=COALESCE(NULLIF(species_ai2,''), ?),
                    species_ai2_p=COALESCE(species_ai2_p, ?),
                    species_ai2_sci=COALESCE(NULLIF(species_ai2_sci,''), ?),
                    species_ai2_reason=COALESCE(NULLIF(species_ai2_reason,''), ?),
                    species_ai2_feat=COALESCE(NULLIF(species_ai2_feat,''), ?),
                    species_ai2_alt=COALESCE(NULLIF(species_ai2_alt,''), ?),
                    species_ai2_at=CASE WHEN IFNULL(species_ai2,'')='' THEN ? ELSE species_ai2_at END,
                    species_ai2_vote=CASE WHEN IFNULL(species_ai2,'')='' THEN 'agent' ELSE species_ai2_vote END,
                    ai_age=COALESCE(NULLIF(ai_age,''), ?),
                    ai_age_conf=COALESCE(ai_age_conf, ?),
                    ai_sex=COALESCE(NULLIF(ai_sex,''), ?),
                    ai_sex_conf=COALESCE(ai_sex_conf, ?),
                    ai_pose=COALESCE(NULLIF(ai_pose,''), ?),
                    ai_habitat=COALESCE(NULLIF(ai_habitat,''), ?),
                    ai_behavior=COALESCE(NULLIF(ai_behavior,''), ?),
                    ai_plumage=COALESCE(NULLIF(ai_plumage,''), ?),
                    ai_plumage_cat=COALESCE(NULLIF(ai_plumage_cat,''), ?),
                    ai_quality=COALESCE(NULLIF(ai_quality,''), ?),
                    ai_quality_reason=COALESCE(NULLIF(ai_quality_reason,''), ?),
                    ai_aesthetic=COALESCE(ai_aesthetic, ?),
                    ai_comp=COALESCE(NULLIF(ai_comp,''), ?),
                    ai_light=COALESCE(NULLIF(ai_light,''), ?),
                    ai_eye_contact=COALESCE(NULLIF(ai_eye_contact,''), ?),
                    ai_env=COALESCE(NULLIF(ai_env,''), ?),
                    ai_bg_clean=COALESCE(ai_bg_clean, ?),
                    ai_extra_at=CASE WHEN ai_extra_at IS NULL THEN ? ELSE ai_extra_at END,
                    ai_extra_ver=CASE WHEN ai_extra_ver IS NULL THEN ? ELSE ai_extra_ver END,
                    ai_extra2_at=CASE WHEN ai_extra2_at IS NULL THEN ? ELSE ai_extra2_at END,
                    ai_extra2_ver=CASE WHEN ai_extra2_ver IS NULL THEN ? ELSE ai_extra2_ver END
                  WHERE id=?""",
                           (vals["sp"], vals["conf"], vals["sci"],
                            vals["reason"], vals["feats"], vals["alts"], now,
                            vals["age"], vals["agec"], vals["sex"], vals["sexc"],
                            vals["pose"], vals["hab"], vals["beh"], vals["plum"], vals["plumcat"],
                            vals["qual"], vals["qualr"],
                            vals["aes"], vals["comp"], vals["light"], vals["eye"],
                            vals["env"], vals["bgc"],
                            now, PROMPT_VER, now, PROMPT_VER, pid))
            n_photos += 1
        # 仲裁记录
        try:
            con.execute("""INSERT INTO bird_arbitration
                (group_id,n_photos,photo_ids,model,prompt_ver,
                 species_zh,scientific,confidence,reason,features,alternatives,
                 verdict,n_samples,ok,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,'agent',1,1,?)""",
                        (gid, len(pids), json.dumps(pids), "dsh-agent", PROMPT_VER,
                         vals["sp"], vals["sci"], vals["conf"], vals["reason"],
                         vals["feats"], vals["alts"], now))
        except sqlite3.Error:
            pass
        n_groups += 1
    con.commit()
    con.close()

    print("导入完成：%d 组 / %d 张照片" % (n_groups, n_photos))
    if skip:
        print("跳过 %d 项：%s" % (len(skip), skip[:5]))
    print("\n下一步：")
    print("  python aesthetic_norm.py     # 重算美学归一化")
    print("  python pipeline.py status    # 看还剩多少")


def main():
    ap = argparse.ArgumentParser(description="Agent 视觉判断桥接（绕开 API key）")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("export", help="导出某批次待判断图片 + 清单")
    p.add_argument("--batch", type=int, default=1)
    p.add_argument("--groups-per-batch", type=int, default=12)
    p.add_argument("--sheet", action="store_true", default=True,
                   help="生成对照表 sheet.jpg（默认开）")
    p.add_argument("--no-sheet", dest="sheet", action="store_false")
    p.add_argument("--cell", type=int, default=200, help="拼图格子边长")
    p.add_argument("--cols", type=int, default=3, help="每行几张")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("import", help="导入判断结果")
    p.add_argument("file")
    p.add_argument("--force", action="store_true",
                   help="显式允许覆盖整组已有 AI 结论；默认只补空")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("status", help="看进度")
    p.add_argument("--groups-per-batch", type=int, default=12)
    p.set_defaults(func=cmd_status)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

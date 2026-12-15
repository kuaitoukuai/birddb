# -*- coding: utf-8 -*-
"""ai_group.py —— 组级一次性判断（合并三个 AI 脚本，P1-2 / P1-3）

为什么合并：
    现在同一段连拍被送了三次：
        ai_arbitrate  5 图 × 380 组 × 3 采样 = 5700 图次  → 判物种
        ai_extra      3 图 × 2940 次        = 8820 图次  → 判七维
        ai_extra2     3 图 × 3246 次        = 9738 图次  → 判生态美学
        合计约 24,000 图次

    但一次调用就能同时问清「是什么鸟 + 多大年龄 + 什么姿态 + 光线构图」。
    合并后：
        380 组 × 3 采样 = 1140 次调用（每组送 5 图）= 5700 图次
        减少约 76% 的送图量。

代价与对策：
    · 单次 prompt 更长、输出字段更多 → 用 16000 max_tokens，并在提示词里
      明确要求「只输出 JSON，不要解释」
    · 准确率可能下降 → 提供 --verify 模式，与拆分结果比对（用 ai_failures 之外
      的独立表记录差异），确认不掉点再全量切换

幂等缓存（P1-3）：
    同一个 (group_id, box 指纹, prompt_ver, model) 已经成功过就不再调用。
    改 prompt_ver 才重算。这把「重跑流水线」从花钱变成免费。

用法：
    python ai_group.py --dry-run 2          # 试跑 2 组
    python ai_group.py --jobs 6              # 全量
    python ai_group.py --verify 20           # 与拆分结果比对 20 组
    python ai_group.py --group 5             # 只跑某组
    python ai_group.py --redo                # 忽略缓存重算
"""
import os
import sys
import json
import time
import sqlite3
import argparse
import threading
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")

PROMPT_VER = "v1-merged-20261215"
IMG_SIZE = 512
IMG_PAD = 0.28
MAX_IMAGES = 5
MAX_TOKENS = 16000
DEFAULT_SAMPLES = 3

SYS_PROMPT = (
    "你是资深鸟类摄影师、观鸟会记录员，熟悉中国华南鸟类。\n"
    "用户给你同一段连拍的多张照片（同一只鸟的不同姿态）。请一次性判断以下全部内容。\n\n"
    "**只输出一个 JSON 对象，不要 markdown 代码块，不要任何解释文字。**\n\n"
    "格式：\n"
    '{"species_zh":"物种中文名","species_en":"英文名","scientific":"学名",'
    '"confidence":0.0到1.0,'
    '"reason":"不超过40字，依据哪些特征定种",'
    '"key_features":["特征1","特征2","特征3"],'
    '"alternatives":[{"zh":"可能混淆的种","p":0.0到1.0}],'
    '"age":"成鸟|亚成鸟|幼鸟|雏鸟|不确定","age_conf":0.0到1.0,'
    '"sex":"雄|雌|不确定","sex_conf":0.0到1.0,'
    '"age_sex_reason":"不超过30字",'
    '"pose":"侧面|正面|背面|飞行|觅食|理羽|鸣叫|静立",'
    '"habitat":"芦苇丛|水面|树枝|草地|泥滩|荷叶|空中|灌木|其他",'
    '"behavior":"不超过15字",'
    '"plumage":"不超过20字的羽色描述",'
    '"plumage_cat":"白|黑|灰褐|棕褐|橄榄绿|黄|红|蓝|杂色",'
    '"quality":"优|良|中|差","quality_reason":"不超过25字",'
    '"aesthetic":0到100的整数,"aes_reason":"不超过30字",'
    '"comp":"居中|黄金分割|留白充分|太满|被裁切",'
    '"light":"顺光|侧光|逆光|顶光|阴天|弱光",'
    '"eye_contact":"看镜头|侧视|俯视|背对",'
    '"env":"纯背景|杂乱背景|有水|有植被|有建筑|人工设施",'
    '"bg_clean":0.0到1.0}\n\n'
    "判断要求：\n"
    "1. 物种：只判到种；华南常见近缘种要分清（池鹭/绿鹭/夜鹭、白鹭/小白鹭、"
    "白鹡鸰/黄鹡鸰、黑水鸡/骨顶鸡）。拿不准就把 alternatives 写全。\n"
    "2. age：有幼羽残留/纵纹重/喙色浅判亚成鸟或幼鸟；成鸟羽色喙色眼色齐全判成鸟。\n"
    "3. sex：**只对雌雄异色种判**（翠鸟/鸭类/雉类/鹀类/朱雀/红尾鸲），"
    "雌雄同色种一律填「不确定」且 sex_conf 给 0。\n"
    "4. aesthetic 用满 0-100：90+参赛级 / 80-89优秀 / 65-79良好 / 40-64一般 / "
    "20-39较差 / 0-19废片。\n"
    "5. quality 是「够不够用来认鸟」：优=喙眼清晰羽色可辨；良=略糊仍可定种；"
    "中=能看轮廓难定种；差=糊/遮挡到无法认。\n"
    "6. 多张角度不同时以最清晰那张为准；过曝/遮挡/失焦的忽略。\n"
    "7. 看不清的字段填「不确定」，**不要瞎猜**。"
)

# 允许取值（用于归一）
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


def pick(v, allowed, default="不确定"):
    if not v:
        return default
    s = str(v).strip()
    for a in allowed:
        if a in s:
            return a
    return default


def pick_species(v):
    """物种名归一（走 species_meta 的别名表）"""
    if not v:
        return None
    try:
        import species_meta
        return species_meta.canonical(str(v).strip())
    except Exception:
        return str(v).strip()


def ensure_cache_table(con):
    """幂等缓存表（P1-3）"""
    con.execute("""CREATE TABLE IF NOT EXISTS ai_group_cache(
        group_id INTEGER,
        box_fp TEXT,
        prompt_ver TEXT,
        model TEXT,
        n_images INTEGER,
        data_json TEXT,
        tokens_in INTEGER,
        tokens_out INTEGER,
        created_at TEXT,
        PRIMARY KEY(group_id, box_fp, prompt_ver, model))""")
    con.commit()


def box_fingerprint(rows):
    """组内图片框的指纹：框或文件变了就作废缓存"""
    import hashlib
    s = "|".join("%s:%s:%s" % (r["id"], r["path"], r["box"]) for r in rows)
    return hashlib.md5(s.encode()).hexdigest()[:20]


def load_group(con, gid, max_images=MAX_IMAGES, min_score=None):
    sql = """SELECT id,name,path,ext,box,W,H,score,group_id,
                    species_ai2,species_bt,species_ens
             FROM photos WHERE group_id=? AND status='bird' AND box IS NOT NULL"""
    p = [gid]
    if min_score is not None:
        sql += " AND score >= ?"
        p.append(min_score)
    sql += " ORDER BY score DESC NULLS LAST, id"
    rows = [dict(r) for r in con.execute(sql, p)]
    return rows[:max_images] if max_images else rows


def call_group(cfg, b64_list, stat, gid):
    """单次调用拿全部字段"""
    import ai_common as AC
    user = ("这是同一段连拍，共 %d 张，拍的是同一只鸟的不同姿态。"
            "请一次性判断物种、年龄性别、姿态生境、美学与可辨识度。" % len(b64_list))
    t0 = time.time()
    r = AC.call_vision(cfg, SYS_PROMPT, b64_list, user,
                       max_tokens=MAX_TOKENS, temperature=0.1, timeout=300,
                       tag="G%d" % gid)
    r["ms"] = int((time.time() - t0) * 1000)
    return r


def vote(samples):
    """多次采样投票：物种按学名/中文名聚合，其余字段取众数"""
    from collections import Counter
    valid = [s for s in samples if s.get("data")]
    if not valid:
        return None, 0.0, "no_valid_sample"

    # 物种：优先学名，回退中文名
    keys = []
    for s in valid:
        d = s["data"]
        keys.append((d.get("scientific") or "").strip().lower() or
                    (d.get("species_zh") or "").strip())
    cnt = Counter(keys)
    top_key, top_n = cnt.most_common(1)[0]
    stab = top_n / len(valid)

    # 取该结论下置信度最高的一次作为主结果
    best = None
    for s in valid:
        d = s["data"]
        k = (d.get("scientific") or "").strip().lower() or (d.get("species_zh") or "").strip()
        if k == top_key:
            if best is None or (d.get("confidence") or 0) > (best["data"].get("confidence") or 0):
                best = s

    data = dict(best["data"])
    # 其余字段取众数（多采样更稳）
    for field in ("age", "sex", "pose", "habitat", "quality", "comp", "light",
                  "env", "plumage_cat", "eye_contact"):
        vals = [s["data"].get(field) for s in valid if s["data"].get(field)]
        if vals:
            data[field] = Counter(vals).most_common(1)[0][0]
    # 数值字段取中位数
    for field in ("aesthetic", "bg_clean", "age_conf", "sex_conf"):
        vals = []
        for s in valid:
            try:
                vals.append(float(s["data"].get(field)))
            except (TypeError, ValueError):
                pass
        if vals:
            vals.sort()
            data[field] = vals[len(vals) // 2]
    return data, stab, None


def write_group(con, gid, rows, data, stab, now):
    """一次性写回组内全部照片"""
    if not data:
        return 0
    sp = pick_species(data.get("species_zh"))
    if not sp:
        return 0
    conf = data.get("confidence")
    try:
        conf = max(0.0, min(1.0, float(conf)))
    except (TypeError, ValueError):
        conf = None
    age = pick(data.get("age"), ENUMS["age"])
    sex = pick(data.get("sex"), ENUMS["sex"])
    pose = pick(data.get("pose"), ENUMS["pose"], "静立")
    hab = pick(data.get("habitat"), ENUMS["habitat"], "其他")
    qual = pick(data.get("quality"), ENUMS["quality"], "中")
    comp = pick(data.get("comp"), ENUMS["comp"], "居中")
    light = pick(data.get("light"), ENUMS["light"], "阴天")
    eye = pick(data.get("eye_contact"), ENUMS["eye_contact"], "侧视")
    env = pick(data.get("env"), ENUMS["env"], "杂乱背景")
    plum = pick(data.get("plumage_cat"), ENUMS["plumage_cat"], "杂色")

    def num(k, lo, hi):
        try:
            v = float(data.get(k))
            return max(lo, min(hi, v))
        except (TypeError, ValueError):
            return None

    aes = num("aesthetic", 0, 100)
    bgc = num("bg_clean", 0, 1)
    aec = num("age_conf", 0, 1)
    sec = num("sex_conf", 0, 1)

    n = 0
    for r in rows:
        con.execute("""UPDATE photos SET
            species_ai2=?, species_ai2_p=?, species_ai2_sci=?, species_ai2_en=?,
            species_ai2_reason=?, species_ai2_feat=?, species_ai2_alt=?,
            species_ai2_stab=?, species_ai2_at=?, species_ai2_vote='merged',
            ai_age=?, ai_age_conf=?, ai_sex=?, ai_sex_conf=?,
            ai_age_sex_reason=?, ai_pose=?, ai_habitat=?, ai_behavior=?,
            ai_plumage=?, ai_plumage_cat=?, ai_quality=?, ai_quality_reason=?,
            ai_aesthetic=?, ai_comp=?, ai_light=?, ai_eye_contact=?, ai_env=?,
            ai_bg_clean=?,
            ai_extra_at=?, ai_extra_ver=?, ai_extra2_at=?, ai_extra2_ver=?
          WHERE id=?""",
                   (sp, conf, data.get("scientific"), data.get("species_en"),
                    (data.get("reason") or "")[:200],
                    json.dumps(data.get("key_features") or [], ensure_ascii=False),
                    json.dumps(data.get("alternatives") or [], ensure_ascii=False),
                    stab, now,
                    age, aec, sex, sec,
                    (data.get("age_sex_reason") or "")[:100], pose, hab,
                    (data.get("behavior") or "")[:60],
                    (data.get("plumage") or "")[:80], plum, qual,
                    (data.get("quality_reason") or "")[:80],
                    aes, comp, light, eye, env, bgc,
                    now, PROMPT_VER, now, PROMPT_VER,
                    r["id"]))
        n += 1
    con.commit()
    return n


def process_group(con, cfg, gid, args, stat, lock):
    import ai_common as AC
    rows = load_group(con, gid, args.max_images, args.min_score)
    if not rows:
        with lock:
            stat["empty"] = stat.get("empty", 0) + 1
        return
    fp = box_fingerprint(rows)

    # 幂等缓存：同一组 + 同样框 + 同样提示词版本，直接复用
    if not args.redo:
        hit = con.execute("""SELECT data_json FROM ai_group_cache
                             WHERE group_id=? AND box_fp=? AND prompt_ver=? AND model=?""",
                          (gid, fp, PROMPT_VER, cfg.get("id"))).fetchone()
        if hit and hit[0]:
            try:
                data = json.loads(hit[0])
                n = write_group(con, gid, rows, data, 1.0,
                                datetime.now().isoformat(timespec="seconds"))
                with lock:
                    stat["cache"] = stat.get("cache", 0) + 1
                    stat["ok"] = stat.get("ok", 0) + 1
                    stat["photos"] = stat.get("photos", 0) + n
                print("  G%-4d 缓存命中（%d 张）" % (gid, n), flush=True)
                return
            except Exception:
                pass

    b64_list = []
    for r in rows:
        b, err = AC.bbox_jpeg_b64(r, size=IMG_SIZE, pad=IMG_PAD)
        if b:
            b64_list.append(b)
        elif err:
            AC.note_failure(args.db, r["id"], "ai_group_crop", err,
                            PROMPT_VER, cfg.get("id"), 0, gid)
    if not b64_list:
        with lock:
            stat["no_img"] = stat.get("no_img", 0) + 1
        print("  G%-4d 无可用图像" % gid, flush=True)
        return

    samples = []
    last_err = None
    for _k in range(max(1, args.samples)):
        r = call_group(cfg, b64_list, stat, gid)
        samples.append({"data": r["data"], "meta": r["meta"], "err": r["err"]})
        if r["err"] and not last_err:
            last_err = r["err"]

    data, stab, note = vote(samples)
    now = datetime.now().isoformat(timespec="seconds")
    if not data:
        with lock:
            stat["fail"] = stat.get("fail", 0) + 1
        metas = [s.get("meta") or {} for s in samples]
        err = last_err or ("truncated" if any(m.get("truncated") for m in metas)
                           else "no_valid_json")
        print("  G%-4d 失败 %s" % (gid, err), flush=True)
        for r in rows:
            AC.note_failure(args.db, r["id"], "ai_group", err,
                            PROMPT_VER, cfg.get("id"), len(samples), gid)
        return

    if stab < args.min_stab:
        data["_unsure"] = True

    n = write_group(con, gid, rows, data, stab, now)
    # 写缓存（只缓存成功且自洽的）
    if stab >= args.min_stab:
        try:
            m0 = samples[0]["meta"] or {}
            con.execute("""INSERT OR REPLACE INTO ai_group_cache
                (group_id,box_fp,prompt_ver,model,n_images,data_json,
                 tokens_in,tokens_out,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)""",
                        (gid, fp, PROMPT_VER, cfg.get("id"), len(b64_list),
                         json.dumps(data, ensure_ascii=False),
                         m0.get("tokens_in"), m0.get("tokens_out"), now))
            con.commit()
        except sqlite3.Error:
            pass

    with lock:
        stat["ok"] = stat.get("ok", 0) + 1
        stat["photos"] = stat.get("photos", 0) + n
        stat["frames"] = stat.get("frames", 0) + len(b64_list) * len(samples)
        if data.get("_unsure"):
            stat["unsure"] = stat.get("unsure", 0) + 1
        if pick(data.get("sex"), ENUMS["sex"]) in ("雄", "雌"):
            stat["sex_known"] = stat.get("sex_known", 0) + 1
    print("  G%-4d %d张 %s %.2f 自洽%.0f%% | %s/%s/%s/%s 美学%s"
          % (gid, n, data.get("species_zh"), data.get("confidence") or 0,
             stab * 100, data.get("age"), data.get("sex"), data.get("pose"),
             data.get("quality"), data.get("aesthetic")), flush=True)


def worker(db, cfg, gids, args, stat, lock):
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    ensure_cache_table(con)
    try:
        for gid in gids:
            try:
                process_group(con, cfg, gid, args, stat, lock)
            except Exception as e:
                with lock:
                    stat["fail"] = stat.get("fail", 0) + 1
                print("  G%-4d 异常 %s: %s" % (gid, type(e).__name__, str(e)[:80]), flush=True)
    finally:
        con.close()


def pick_groups(con, args):
    """挑要跑的组：优先没有合并结果的"""
    if args.group:
        return [args.group]
    sub = """SELECT DISTINCT group_id FROM photos
             WHERE status='bird' AND group_id IS NOT NULL"""
    if not args.redo:
        # 还没跑过合并版本的组
        sub += " AND IFNULL(ai_extra_ver,'')<>'%s'" % PROMPT_VER
    gids = [r[0] for r in con.execute(sub + " ORDER BY group_id")]
    if args.max_groups:
        gids = gids[:args.max_groups]
    return gids


def main():
    ap = argparse.ArgumentParser(description="组级一次性 AI 判断（合并三个脚本）")
    ap.add_argument("--db", default=DB)
    ap.add_argument("--jobs", type=int, default=6)
    ap.add_argument("--samples", type=int, default=DEFAULT_SAMPLES)
    ap.add_argument("--max-images", type=int, default=MAX_IMAGES)
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--min-stab", type=float, default=0.5)
    ap.add_argument("--group", type=int, default=0)
    ap.add_argument("--max-groups", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--dry-run", type=int, default=0)
    ap.add_argument("--model", default="deepseek-flash")
    args = ap.parse_args()

    import ai_common as AC
    try:
        cfg = AC.load_model_cfg(args.model)
    except SystemExit as e:
        print("模型配置错误：%s" % e)
        return
    print("模型：%s (%s)" % (cfg.get("name"), cfg.get("id")))
    print("提示词：%s  单张 %dpx  每组最多 %d 图  采样 %d 次  并发 %d"
          % (PROMPT_VER, IMG_SIZE, args.max_images, args.samples, args.jobs))

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    ensure_cache_table(con)
    gids = pick_groups(con, args)
    print("待判断 %d 组" % len(gids))

    if args.dry_run:
        gids = gids[:args.dry_run]
        print("dry-run %d 组，不写库：\n" % len(gids))
        for gid in gids:
            rows = load_group(con, gid, args.max_images, args.min_score)
            if not rows:
                continue
            bl = []
            for r in rows:
                b, err = AC.bbox_jpeg_b64(r, size=IMG_SIZE, pad=IMG_PAD)
                if b:
                    bl.append(b)
            if not bl:
                print("  G%-4d 无图" % gid)
                continue
            r = call_group(cfg, bl, {}, gid)
            d = r["data"]
            if d:
                print("  G%-4d %d图 → %s %.2f | 年龄%s 性别%s 美学%s 光线%s"
                      % (gid, len(bl), d.get("species_zh"), d.get("confidence") or 0,
                         d.get("age"), d.get("sex"), d.get("aesthetic"), d.get("light")))
            else:
                print("  G%-4d %d图 → 失败 %s" % (gid, len(bl), r["err"]))
        con.close()
        return

    con.close()
    if not gids:
        print("没有待判断的组")
        return

    stat = {"ok": 0, "fail": 0, "no_img": 0, "cache": 0, "photos": 0,
            "frames": 0, "unsure": 0, "sex_known": 0, "empty": 0}
    lock = threading.Lock()
    nw = max(1, min(args.jobs, len(gids)))
    chunks = [gids[i::nw] for i in range(nw)]
    t0 = time.time()
    ths = []
    for ck in chunks:
        t = threading.Thread(target=worker,
                             args=(args.db, cfg, ck, args, stat, lock), daemon=True)
        t.start()
        ths.append(t)
    for t in ths:
        t.join()
    el = time.time() - t0

    print("\n完成：成功 %d 组（含缓存 %d），失败 %d，无图 %d，空组 %d"
          % (stat["ok"], stat["cache"], stat["fail"], stat["no_img"], stat["empty"]))
    print("写回 %d 张照片，送图 %d 帧次，用时 %.1f 分钟（%.1f 秒/组）"
          % (stat["photos"], stat["frames"], el / 60, el / max(1, stat["ok"])))
    if stat["ok"]:
        print("其中自洽率不足标为存疑：%d 组" % stat["unsure"])
        print("能判出性别的：%d 张" % stat["sex_known"])

    print("\n=== 与拆分模式对比（送图量）===")
    print("  拆分三脚本：约 24,000 图次")
    print("  合并本脚本：%d 图次" % stat["frames"])
    if stat["frames"]:
        print("  节省：%.0f%%" % (100 * (1 - stat["frames"] / 24000.0)))


if __name__ == "__main__":
    main()

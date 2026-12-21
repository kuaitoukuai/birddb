# -*- coding: utf-8 -*-
"""ai_extra2.py —— AI 第三批判断：生态属性 + 摄影美学

为什么做：
    ai_extra.py 判的是「这只鸟本身」（年龄/性别/姿态/生境/羽色/行为/可辨识度）。
    本脚本判的是「这照片作为作品」和「这个物种的生态背景」：

    生态属性（对归档/科普有用）
      ai_resident  留鸟|夏候鸟|冬候鸟|旅鸟|迷鸟    —— 华南鸟种按季节分布
      ai_protect   国家一级|国家二级|三有名录|无   —— 合规与科普价值
      ai_rarity    常见|一般|少见|罕见             —— 记录价值

    摄影维度（对选片有用）
      ai_aesthetic 0-100 美学评分                  —— 直接排序挑封面
      ai_comp      居中|黄金分割|留白充分|太满|被裁切
      ai_light     顺光|侧光|逆光|顶光|阴天|弱光     —— 拍鸟最看重光线
      ai_eye_contact 看镜头|侧视|俯视|背对          —— 有眼神光的优先
      ai_env       纯背景|杂乱背景|有水|有植被|有建筑|人工设施
      ai_bg_clean  0-1 背景干净度                  —— 主体突出程度
      ai_plumage_cat 白|黑|灰褐|棕褐|橄榄绿|黄|红|蓝|杂色

关键设计：
    · 送「同组 3 张」而不是 1 张：美学/构图需要横向比较，AI 会挑出组内最好的那张
    · 明确告知 AI 已在物种裁决阶段确定的物种名，让它专注判生态与美学
    · 生态属性（居留型/保护级别）是**物种级**结论，回填到该组每张
    · 美学/构图/光线是**单帧级**结论，只写本张

用法：
    python ai_extra2.py --dry-run 3
    python ai_extra2.py --jobs 8 --group-images 3
    python ai_extra2.py --only-new 2026-12-14
"""
import os
import sys
import json
import time
import base64
import sqlite3
import argparse
import urllib.request
import urllib.error
import threading
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
MODELS_JSON = os.path.join(os.path.expanduser("~"), ".workbuddy", "models.json")

PROMPT_VER = "v2-eco-aes-20261214"
IMG_SIZE = 448
IMG_PAD = 0.30
MAX_TOKENS = 4000
GROUP_IMAGES = 3

SYS = (
    "你是资深鸟类摄影师、观鸟会记录员，熟悉中国华南鸟类。\n"
    "用户会给你同一段连拍的多张照片（同一只鸟），并告诉你这个物种名。\n"
    "请判断两件事：(A) 这个物种的生态属性；(B) **第 1 张照片**的摄影质量。\n\n"
    "只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。格式：\n"
    '{"resident":"留鸟|夏候鸟|冬候鸟|旅鸟|迷鸟|不确定",'
    '"protect":"国家一级|国家二级|三有名录|无|不确定",'
    '"rarity":"常见|一般|少见|罕见|不确定",'
    '"aesthetic":0到100的整数,'
    '"comp":"居中|黄金分割|留白充分|太满|被裁切",'
    '"light":"顺光|侧光|逆光|顶光|阴天|弱光",'
    '"eye_contact":"看镜头|侧视|俯视|背对",'
    '"env":"纯背景|杂乱背景|有水|有植被|有建筑|人工设施",'
    '"bg_clean":0.0到1.0,'
    '"plumage_cat":"白|黑|灰褐|棕褐|橄榄绿|黄|红|蓝|杂色",'
    '"aes_reason":"不超过30字，为什么这个美学分"}\n\n'
    "判断要求：\n"
    "1. resident：按中国华南（广东/福建一带）的分布判断。全年可见=留鸟；"
    "夏半年繁殖=夏候鸟；冬半年越冬=冬候鸟；迁徙季短暂停留=旅鸟；(如野外记录罕见偏离分布=迷鸟。\n"
    "2. protect：按《国家重点保护野生动物名录》。一级/二级要准确；"
    "多数常见鸟属「三有名录」；家禽家鸭等填「无」；拿不准填「不确定」，**不要瞎猜**。\n"
    "3. aesthetic：这是照片好不好看，不是物种稀不稀有。**请用满整个 0-100 区间**，"
    "不要都给中间分。参照尺（务必对齐）：\n"
    "    90-100 = 可参赛/可出版的精品（主体极锐、光线有塑形、背景干净、姿态生动）\n"
    "    80-89  = 优秀（明显好于随手拍，拿得出手）\n"
    "    65-79  = 良好（技术合格，能发朋友圈）\n"
    "    40-64  = 一般（能看，但有明显瑕疵：糊/杂乱/光线平）\n"
    "    20-39  = 较差（主体不清晰或严重遮挡）\n"
    "    0-19   = 废片（认不出是鸟）\n"
    "4. bg_clean：背景越干净（纯色水面/虚化）越接近 1，杂乱枝叶遮挡越接近 0。\n"
    "5. 多张照片时，aesthetic/comp/light/env 只针对**第 1 张**。"
)


def load_model_cfg(prefer="deepseek-flash"):
    if not os.path.isfile(MODELS_JSON):
        raise SystemExit("找不到 %s" % MODELS_JSON)
    arr = json.load(open(MODELS_JSON, encoding="utf-8"))
    cands = [x for x in arr if x.get("supportsImages") and x.get("apiKey") and x.get("url")]
    for x in cands:
        if x.get("id") == prefer:
            return x
    if cands:
        return cands[0]
    raise SystemExit("models.json 里没有支持图片的模型")


def crop_b64(row, size=IMG_SIZE, pad=IMG_PAD):
    import cv2
    import birddb
    img = birddb.load_preview(row["path"], row["ext"] or "")
    if img is None:
        return None
    h, w = img.shape[:2]
    try:
        x1, y1, x2, y2 = [float(v) for v in json.loads(row["box"])]
    except Exception:
        return None
    sx, sy = w / float(row["W"] or w), h / float(row["H"] or h)
    x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), 64)
    X1 = max(0, min(int(cx - side / 2), w - side)) if w > side else 0
    Y1 = max(0, min(int(cy - side / 2), h - side)) if h > side else 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None
    sub = cv2.resize(sub, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", sub, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return base64.b64encode(buf.tobytes()).decode() if ok else None


def call(cfg, b64_list, species):
    txt = "物种判定为：%s。\n" % species if species else ""
    txt += "共 %d 张，同一只鸟。请判生态属性，并对第 1 张判美学/构图/光线/环境。" % len(b64_list)
    content = [{"type": "text", "text": txt}]
    for i, b in enumerate(b64_list):
        if len(b64_list) > 1:
            content.append({"type": "text", "text": "第 %d 张%s" % (i + 1, "（主图）" if i == 0 else "")})
        content.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + b}})
    body = {"model": cfg.get("id") or "deepseek-flash",
            "messages": [{"role": "system", "content": SYS},
                         {"role": "user", "content": content}],
            "max_tokens": MAX_TOKENS, "temperature": 0.1}
    t0 = time.time()
    req = urllib.request.Request(cfg["url"], data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + cfg["apiKey"]})
    with urllib.request.urlopen(req, timeout=300) as r:
        out = json.loads(r.read().decode())
    el = int((time.time() - t0) * 1000)
    u = out.get("usage") or {}
    t = (out["choices"][0]["message"].get("content") or "").strip()
    return parse_json(t), {"ms": el, "in": u.get("prompt_tokens"), "raw": t}


def parse_json(txt):
    s = (txt or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        p = s.split("```")
        s = p[1] if len(p) > 1 else s
        if s.lower().startswith("json"):
            s = s[4:]
    s = s.strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(s[i:j + 1])
        except Exception:
            return None
    return None


def pick(v, allowed, default="不确定"):
    if not v:
        return default
    v = str(v).strip()
    for a in allowed:
        if a in v:
            return a
    return default


RESIDENTS = ["留鸟", "夏候鸟", "冬候鸟", "旅鸟", "迷鸟", "不确定"]
PROTECTS = ["国家一级", "国家二级", "三有名录", "无", "不确定"]
RARITY = ["常见", "一般", "少见", "罕见", "不确定"]
COMPS = ["居中", "黄金分割", "留白充分", "太满", "被裁切"]
LIGHTS = ["顺光", "侧光", "逆光", "顶光", "阴天", "弱光"]
EYES = ["看镜头", "侧视", "俯视", "背对"]
ENVS = ["纯背景", "杂乱背景", "有水", "有植被", "有建筑", "人工设施"]
PLUM = ["白", "黑", "灰褐", "棕褐", "橄榄绿", "黄", "红", "蓝", "杂色"]


def process(con, cfg, row, args, stat, lock, sibs):
    try:
        b0 = crop_b64(row)
    except Exception:
        b0 = None
    if not b0:
        with lock:
            stat["no_img"] += 1
        return
    lst = [b0]
    if args.group_images > 1 and sibs:
        for s in sibs:
            if len(lst) >= args.group_images:
                break
            if s["id"] == row["id"]:
                continue
            try:
                sb = crop_b64(s)
            except Exception:
                sb = None
            if sb:
                lst.append(sb)

    sp = row.get("species_ai2") or row.get("species_bt") or ""
    if sp == "无法判断":
        sp = ""
    try:
        d, meta = call(cfg, lst, sp)
    except Exception as e:
        with lock:
            stat["fail"] += 1
        print("  %-14s 失败 %s" % (row["name"], str(e)[:70]), flush=True)
        return
    if not d:
        with lock:
            stat["no_json"] += 1
        print("  %-14s JSON失败 %s" % (row["name"], (meta.get("raw") or "")[:50]), flush=True)
        return

    def num(k, lo, hi):
        try:
            v = float(d.get(k))
            return max(lo, min(hi, v))
        except Exception:
            return None

    res = pick(d.get("resident"), RESIDENTS)
    pro = pick(d.get("protect"), PROTECTS)
    rar = pick(d.get("rarity"), RARITY)
    comp = pick(d.get("comp"), COMPS, "居中")
    light = pick(d.get("light"), LIGHTS, "阴天")
    eye = pick(d.get("eye_contact"), EYES, "侧视")
    env = pick(d.get("env"), ENVS, "杂乱背景")
    plum = pick(d.get("plumage_cat"), PLUM, "杂色")
    aes = num("aesthetic", 0, 100)
    bgc = num("bg_clean", 0.0, 1.0)
    now = datetime.now().isoformat(timespec="seconds")

    con.execute("""UPDATE photos SET ai_resident=?,ai_protect=?,ai_rarity=?,
                   ai_aesthetic=?,ai_comp=?,ai_light=?,ai_eye_contact=?,ai_env=?,
                   ai_bg_clean=?,ai_plumage_cat=?,ai_extra2_at=? WHERE id=?""",
                (res, pro, rar, round(aes, 1) if aes is not None else None,
                 comp, light, eye, env, round(bgc, 3) if bgc is not None else None,
                 plum, now, row["id"]))
    # 生态属性是物种级 —— 回填同组（只补空）
    gid = row.get("group_id")
    if gid and (res != "不确定" or pro not in ("不确定",)):
        con.execute("""UPDATE photos SET
                         ai_resident=COALESCE(ai_resident,?),
                         ai_protect=COALESCE(ai_protect,?),
                         ai_rarity=COALESCE(ai_rarity,?)
                       WHERE group_id=? AND status='bird' AND online=1 AND IFNULL(ai_extra2_at,'')=''""",
                    (res, pro, rar, gid))
    con.commit()
    with lock:
        stat["ok"] += 1
        stat["frames"] = stat.get("frames", 0) + len(lst)
        stat["res_" + res] = stat.get("res_" + res, 0) + 1
        stat["prot_" + pro] = stat.get("prot_" + pro, 0) + 1
        if aes is not None:
            stat["aes_sum"] = stat.get("aes_sum", 0.0) + aes
            stat["aes_n"] = stat.get("aes_n", 0) + 1
    print("  %-14s %d图 %s/%s/%s 美学%s" % (
        row["name"], len(lst), res, pro, rar,
        ("%.0f" % aes) if aes is not None else "-"), flush=True)


def worker(db, cfg, chunk, args, stat, lock, sib_map):
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    try:
        for row in chunk:
            try:
                process(con, cfg, row, args, stat, lock, sib_map.get(row.get("group_id")))
            except Exception as e:
                with lock:
                    stat["fail"] += 1
                print("  %-14s 异常 %s" % (row.get("name"), type(e).__name__), flush=True)
    finally:
        con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only-new", default="", metavar="DATE")
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--group-images", type=int, default=GROUP_IMAGES)
    ap.add_argument("--dry-run", type=int, default=0)
    ap.add_argument("--model", default="deepseek-flash")
    a = ap.parse_args()

    import birddb
    cfg = load_model_cfg(a.model)
    print("视觉模型: %s (%s)" % (cfg.get("name"), cfg.get("id")))
    print("提示词: %s  并发 %d  每组 %d 图" % (PROMPT_VER, a.jobs, a.group_images))

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    need = {"ai_resident": "TEXT", "ai_protect": "TEXT", "ai_rarity": "TEXT",
            "ai_aesthetic": "REAL", "ai_comp": "TEXT", "ai_light": "TEXT",
            "ai_eye_contact": "TEXT", "ai_env": "TEXT", "ai_bg_clean": "REAL",
            "ai_plumage_cat": "TEXT", "ai_extra2_at": "TEXT"}
    add = [c for c in need if c not in cols]
    for c in add:
        con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, need[c]))
    if add:
        con.commit()
        print("[schema] 补列: %s" % ", ".join(add))

    q = """SELECT id,name,path,ext,box,W,H,score,group_id,species_ai2,species_bt FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if a.min_score is not None:
        q += " AND score >= %f" % a.min_score
    if a.only_new:
        q += " AND processed_at > '%s'" % a.only_new.replace("'", "")
    if not a.redo:
        q += " AND IFNULL(ai_extra2_at,'')=''"
    q += " ORDER BY score DESC NULLS LAST, id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]
    print("待判断 %d 张" % len(rows))

    sib_map = {}
    if a.group_images > 1:
        for r in con.execute("""SELECT id,group_id,name,path,ext,box,W,H,score
                                FROM photos WHERE status='bird' AND box IS NOT NULL
                                  AND group_id IS NOT NULL
                                ORDER BY group_id, score DESC NULLS LAST"""):
            sib_map.setdefault(r["group_id"], []).append(dict(r))

    if not rows:
        con.close()
        return
    if a.dry_run:
        for r in rows[:a.dry_run]:
            try:
                b = crop_b64(r)
            except Exception:
                continue
            if not b:
                continue
            lst = [b]
            for s in (sib_map.get(r.get("group_id")) or []):
                if len(lst) >= a.group_images:
                    break
                if s["id"] == r["id"]:
                    continue
                try:
                    sb = crop_b64(s)
                except Exception:
                    sb = None
                if sb:
                    lst.append(sb)
            try:
                d, m = call(cfg, lst, r.get("species_ai2") or "")
            except Exception as e:
                print("  %-14s 失败 %s" % (r["name"], str(e)[:50])); continue
            print("  %-14s %d图 %s" % (r["name"], len(lst),
                                        json.dumps(d, ensure_ascii=False)[:250] if d else "解析失败"))
        con.close()
        return
    con.close()

    stat = {"ok": 0, "fail": 0, "no_img": 0, "no_json": 0}
    lock = threading.Lock()
    nw = max(1, min(a.jobs, len(rows)))
    chunks = [rows[i::nw] for i in range(nw)]
    t0 = time.time()
    ths = []
    for ck in chunks:
        t = threading.Thread(target=worker, args=(a.db, cfg, ck, a, stat, lock, sib_map), daemon=True)
        t.start()
        ths.append(t)
    for t in ths:
        t.join()
    el = time.time() - t0
    ok = stat.get("ok", 0)
    print("\n完成：成功 %d，失败 %d，无图 %d，JSON失败 %d，用时 %.1f 分钟（%.1f 张/s）"
          % (ok, stat.get("fail", 0), stat.get("no_img", 0), stat.get("no_json", 0),
             el / 60, ok / max(1, el)))
    print("送图 %d 帧（平均 %.1f 图/次）" % (stat.get("frames", 0), stat.get("frames", 0) / max(1, ok)))
    print("居留型: %s" % {k[4:]: v for k, v in stat.items() if k.startswith("res_")})
    print("保护级别: %s" % {k[5:]: v for k, v in stat.items() if k.startswith("prot_")})
    if stat.get("aes_n"):
        print("平均美学分: %.1f（%d 张）" % (stat["aes_sum"] / stat["aes_n"], stat["aes_n"]))

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    for lab, col in (("构图", "ai_comp"), ("光线", "ai_light"),
                     ("视线", "ai_eye_contact"), ("环境", "ai_env"),
                     ("羽色类别", "ai_plumage_cat")):
        print("\n=== %s ===" % lab)
        for r in con.execute("""SELECT %s v, COUNT(*) n FROM photos
                                WHERE IFNULL(%s,'')<>'' GROUP BY v ORDER BY n DESC"""
                             % (col, col)):
            print("  %-10s %5d" % (r["v"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

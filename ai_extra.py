# -*- coding: utf-8 -*-
"""ai_extra.py —— 用视觉大模型判断更多维度（年龄/性别/姿态/生境/羽色/行为/可辨识度）

为什么做：
    v1.9 的 ai_arbitrate 只判「是什么种」。但对拍鸟选片和归档，
    「成鸟还是亚成鸟」「雌还是雄」「什么姿态」「生境是什么」「画质能不能用」
    同样关键，而且这些正好是视觉模型擅长的、传统 CV 做不好的事。

关键设计：**多图 + 已知物种上下文**
    · 送图时把「同组相邻连拍」的多张一起发（默认 3 张），多角度更容易判年龄/性别
      （侧面看喙色、正面看胸斑、飞版看翼斑）
    · 同时告诉模型「AI 裁决已判定这组是 XX」，让它专注判年龄性别，不必重新认种
    · 结论回填到该组**每张**（年龄/性别是这只鸟的属性，不是这一帧的属性）；
      姿态/生境/行为/可辨识度是**逐帧**属性，只用本帧图判断

写库（都在 photos 表，绝不覆盖物种列）：
    ai_age / ai_age_conf     成鸟|亚成鸟|幼鸟|雏鸟|不确定
    ai_sex / ai_sex_conf     雄|雌|不确定
    ai_pose                  正面|侧面|背面|飞行|觅食|理羽|鸣叫|求偶|育雏|静立
    ai_habitat               芦苇丛|水面|树枝|草地|岩壁|空中|泥滩|荷叶
    ai_plumage               羽色/羽饰的一句话描述
    ai_behavior              正在做什么
    ai_quality               可辨识度 优|良|中|差
    ai_quality_reason        为什么

用法：
    python ai_extra.py --dry-run 5
    python ai_extra.py --jobs 8 --group-images 3    # 每组送 3 张判年龄性别
    python ai_extra.py --group-images 1             # 退回单张模式
    python ai_extra.py --only-new 2026-12-14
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

PROMPT_VER = "v2-multiframe-20261214"
IMG_SIZE = 448
IMG_PAD = 0.30
MAX_TOKENS = 4000
GROUP_IMAGES = 3        # 判年龄/性别时，同组送几张

SYS = (
    "你是资深鸟类摄影师兼观鸟专家。用户会给你同一段连拍中的多张照片（同一只鸟的不同角度/姿态），"
    "并告诉你这个物种已经被判定为某个种。\n"
    "请**基于全部照片综合判断**这只鸟的年龄与性别，并针对第 1 张照片判断姿态/生境/行为/可辨识度。\n\n"
    "只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字。格式：\n"
    '{"age":"成鸟|亚成鸟|幼鸟|雏鸟|不确定","age_conf":0.0到1.0,'
    '"sex":"雄|雌|不确定","sex_conf":0.0到1.0,'
    '"age_sex_reason":"不超过30字，依据哪张照片的什么特征",'
    '"pose":"正面|侧面|背面|飞行|觅食|理羽|鸣叫|求偶|育雏|静立",'
    '"habitat":"芦苇丛|水面|树枝|草地|岩壁|空中|泥滩|荷叶|灌木|其他",'
    '"plumage":"不超过20字的羽色羽饰描述",'
    '"behavior":"不超过15字，第1张正在做什么",'
    '"quality":"优|良|中|差",'
    '"quality_reason":"不超过25字，为什么这个可辨识度"}\n\n'
    "判断要求：\n"
    "1. age：能看清成鸟特征（成鸟羽色/眼色/喙色）判成鸟；有幼羽残留、纵纹重、喙色浅判亚成鸟/幼鸟。\n"
    "2. sex：**只有雌雄异色种**（翠鸟、鸭类、雉类、鹀类、朱雀等）才判；"
    "若该物种雌雄同色（如白鹭、池鹭、翠鸟以外的多数鹭类），一律填「不确定」且 sex_conf 给 0。\n"
    "3. 多张照片角度不同时，**以最清晰那张为准**；过曝/遮挡/失焦的忽略。\n"
    "4. quality 是「第 1 张够不够用来认鸟」：优=喙眼清晰羽色可辨；良=略糊仍可定种；"
    "中=能看轮廓难定种；差=糊/遮挡/过曝到无法认。\n"
    "5. 看不清的字段填「不确定」，不要瞎猜。"
)


def load_model_cfg(prefer="deepseek-flash"):
    if not os.path.isfile(MODELS_JSON):
        raise SystemExit("找不到 %s" % MODELS_JSON)
    arr = json.load(open(MODELS_JSON, encoding="utf-8"))
    cands = [x for x in arr if x.get("supportsImages") and x.get("apiKey") and x.get("url")]
    if not cands:
        raise SystemExit("models.json 里没有支持图片的模型")
    for x in cands:
        if x.get("id") == prefer:
            return x
    return cands[0]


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


def call(cfg, b64_list, species_hint=""):
    """b64_list[0] 是主图（判姿态/生境/可辨识度），其余是辅助图（判年龄性别）"""
    txt = "这个物种已被判定为：%s。\n" % species_hint if species_hint else ""
    txt += "共 %d 张照片，同一只鸟。请综合判断年龄与性别，并对第 1 张判姿态/生境/行为/可辨识度。" % len(b64_list)
    content = [{"type": "text", "text": txt}]
    for i, b in enumerate(b64_list):
        if len(b64_list) > 1:
            content.append({"type": "text", "text": "第 %d 张%s" % (i + 1, "（主图）" if i == 0 else "")})
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + b}})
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
    txt2 = (out["choices"][0]["message"].get("content") or "").strip()
    return parse_json(txt2), {"ms": el, "in": u.get("prompt_tokens"), "out": u.get("completion_tokens"),
                              "raw": txt2}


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


def norm(v, allowed, default="不确定"):
    if not v:
        return default
    v = str(v).strip()
    for a in allowed:
        if a in v:
            return a
    return default


AGES = ["成鸟", "亚成鸟", "幼鸟", "雏鸟", "不确定"]
SEXES = ["雄", "雌", "不确定"]
POSES = ["正面", "侧面", "背面", "飞行", "觅食", "理羽", "鸣叫", "求偶", "育雏", "静立"]
HABITATS = ["芦苇丛", "水面", "树枝", "草地", "岩壁", "空中", "泥滩", "荷叶", "灌木", "其他"]
QUALS = ["优", "良", "中", "差"]


def process(con, cfg, row, args, stat, lock, siblings=None):
    """row 是主图；siblings 是同组其它帧（用来多角度判年龄/性别）"""
    try:
        b0 = crop_b64(row)
    except Exception:
        b0 = None
    if not b0:
        with lock:
            stat["no_img"] += 1
        return

    # 多图：主图 + 同组辅助图（去重、限制数量）
    b64_list = [b0]
    if args.group_images > 1 and siblings:
        for s in siblings:
            if len(b64_list) >= args.group_images:
                break
            if s["id"] == row["id"]:
                continue
            try:
                sb = crop_b64(s)
            except Exception:
                sb = None
            if sb:
                b64_list.append(sb)

    hint = row.get("species_ai2") or row.get("species_bt") or ""
    if hint == "无法判断":
        hint = ""
    try:
        d, meta = call(cfg, b64_list, hint)
    except Exception as e:
        with lock:
            stat["fail"] += 1
        print("  %-14s 失败 %s" % (row["name"], str(e)[:80]), flush=True)
        return
    if not d:
        with lock:
            stat["no_json"] += 1
        print("  %-14s JSON 失败 %s" % (row["name"], (meta.get("raw") or "")[:60]), flush=True)
        return

    def fnum(k):
        try:
            return max(0.0, min(1.0, float(d.get(k))))
        except Exception:
            return None

    age = norm(d.get("age"), AGES)
    sex = norm(d.get("sex"), SEXES)
    pose = norm(d.get("pose"), POSES, "静立")
    hab = norm(d.get("habitat"), HABITATS, "其他")
    qual = norm(d.get("quality"), QUALS, "中")
    now = datetime.now().isoformat(timespec="seconds")

    con.execute("""UPDATE photos SET ai_age=?,ai_age_conf=?,ai_sex=?,ai_sex_conf=?,
                   ai_pose=?,ai_habitat=?,ai_plumage=?,ai_behavior=?,
                   ai_quality=?,ai_quality_reason=?,ai_extra_at=?,
                   ai_age_sex_reason=?,ai_extra_imgs=? WHERE id=?""",
                (age, fnum("age_conf"), sex, fnum("sex_conf"), pose, hab,
                 (d.get("plumage") or "")[:80], (d.get("behavior") or "")[:60],
                 qual, (d.get("quality_reason") or "")[:80], now,
                 (d.get("age_sex_reason") or "")[:100], len(b64_list), row["id"]))

    # 年龄/性别是「这只鸟」的属性，回填到同组其它帧（只补空，不覆盖）
    if args.group_images > 1 and age != "不确定" or (sex in ("雄", "雌")):
        gid = row.get("group_id")
        if gid:
            con.execute("""UPDATE photos SET ai_age=COALESCE(ai_age,?), ai_age_conf=COALESCE(ai_age_conf,?),
                           ai_sex=COALESCE(ai_sex,?), ai_sex_conf=COALESCE(ai_sex_conf,?)
                           WHERE group_id=? AND status='bird'
                             AND IFNULL(ai_age,'')='' AND IFNULL(ai_sex,'')=''""",
                        (age, fnum("age_conf"), sex, fnum("sex_conf"), gid))
    con.commit()
    with lock:
        stat["ok"] += 1
        stat["frames"] = stat.get("frames", 0) + len(b64_list)
        stat["age_" + age] = stat.get("age_" + age, 0) + 1
        stat["qual_" + qual] = stat.get("qual_" + qual, 0) + 1
        if sex in ("雄", "雌"):
            stat["sex_known"] = stat.get("sex_known", 0) + 1
    print("  %-14s %d图 %s/%s/%s/%s/%s %dms" % (
        row["name"], len(b64_list), age, sex, pose, hab, qual, meta.get("ms") or 0), flush=True)


def worker(db, cfg, chunk, args, stat, lock, sib_map):
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    try:
        for row in chunk:
            process(con, cfg, row, args, stat, lock, sib_map.get(row.get("group_id")))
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
    ap.add_argument("--group-images", type=int, default=GROUP_IMAGES,
                    help="判年龄/性别时同组送几张（默认 3，1=单张模式）")
    ap.add_argument("--dry-run", type=int, default=0)
    ap.add_argument("--model", default="deepseek-flash")
    a = ap.parse_args()

    import birddb
    cfg = load_model_cfg(a.model)
    print("视觉模型: %s (%s)" % (cfg.get("name"), cfg.get("id")))
    print("提示词: %s  单张 %dpx  并发 %d  每组送 %d 图" % (
        PROMPT_VER, IMG_SIZE, a.jobs, a.group_images))

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    need = {"ai_age": "TEXT", "ai_age_conf": "REAL", "ai_sex": "TEXT", "ai_sex_conf": "REAL",
            "ai_pose": "TEXT", "ai_habitat": "TEXT", "ai_plumage": "TEXT", "ai_behavior": "TEXT",
            "ai_quality": "TEXT", "ai_quality_reason": "TEXT", "ai_extra_at": "TEXT",
            "ai_age_sex_reason": "TEXT", "ai_extra_imgs": "INTEGER"}
    add = []
    for c, t in need.items():
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
            add.append(c)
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
        q += " AND IFNULL(ai_extra_at,'')=''"
    q += " ORDER BY score DESC NULLS LAST, id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]
    print("待判断 %d 张" % len(rows))

    # 同组其它帧（按分数排序，供多图参考）
    sib_map = {}
    if a.group_images > 1:
        for r in con.execute("""SELECT id,group_id,name,path,ext,box,W,H,score
                                FROM photos WHERE status='bird' AND box IS NOT NULL
                                  AND group_id IS NOT NULL
                                ORDER BY group_id, score DESC NULLS LAST"""):
            sib_map.setdefault(r["group_id"], []).append(dict(r))
        n_multi = sum(1 for r in rows if len(sib_map.get(r.get("group_id")) or []) > 1)
        print("其中 %d 张有多帧可参考（判年龄/性别更准）" % n_multi)

    if not rows:
        con.close()
        return
    if a.dry_run:
        rows = rows[:a.dry_run]
        print("dry-run %d 张，不写库" % len(rows))
        for r in rows:
            try:
                b = crop_b64(r)
            except Exception as e:
                print("  %-14s 读图失败 %s" % (r["name"], type(e).__name__))
                continue
            if not b:
                continue
            lst = [b]
            if a.group_images > 1:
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
                print("  %-14s 调用失败 %s" % (r["name"], str(e)[:60]))
                continue
            print("  %-14s %d图 %s" % (r["name"], len(lst),
                                        json.dumps(d, ensure_ascii=False)[:230] if d else "解析失败"))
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
    print("送图总帧数 %d（平均 %.1f 图/次）" % (stat.get("frames", 0),
          stat.get("frames", 0) / max(1, ok)))
    print("年龄分布: %s" % {k[4:]: v for k, v in stat.items() if k.startswith("age_")})
    print("可辨识度: %s" % {k[5:]: v for k, v in stat.items() if k.startswith("qual_")})
    print("能判性别的: %d 张" % stat.get("sex_known", 0))

    con = sqlite3.connect(a.db, timeout=60)
    con.row_factory = sqlite3.Row
    print("\n=== 姿态分布 ===")
    for r in con.execute("""SELECT ai_pose p, COUNT(*) n FROM photos
                            WHERE IFNULL(ai_pose,'')<>'' GROUP BY p ORDER BY n DESC"""):
        print("  %-8s %5d" % (r["p"], r["n"]))
    print("\n=== 生境分布 ===")
    for r in con.execute("""SELECT ai_habitat h, COUNT(*) n FROM photos
                            WHERE IFNULL(ai_habitat,'')<>'' GROUP BY h ORDER BY n DESC"""):
        print("  %-10s %5d" % (r["h"], r["n"]))
    print("\n=== 年龄分布 ===")
    for r in con.execute("""SELECT ai_age a, COUNT(*) n FROM photos
                            WHERE IFNULL(ai_age,'')<>'' GROUP BY a ORDER BY n DESC"""):
        print("  %-10s %5d" % (r["a"], r["n"]))
    print("\n=== 可辨识度 ===")
    for r in con.execute("""SELECT ai_quality q, COUNT(*) n FROM photos
                            WHERE IFNULL(ai_quality,'')<>'' GROUP BY q ORDER BY n DESC"""):
        print("  %-6s %5d" % (r["q"], r["n"]))
    con.close()


if __name__ == "__main__":
    main()

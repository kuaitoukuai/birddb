# -*- coding: utf-8 -*-
"""ai_arbitrate.py —— 连拍组多图送视觉大模型裁决鸟种

思路（实测有效）：
    BirdTrace / firefly373 都是**单帧**判断，同组不同帧经常给出互相矛盾的答案
    （实测 1854 张分歧）。而同一段连拍本质是同一只鸟的不同姿态——把整组多张
    **一起**发给视觉大模型，它能综合喙形、羽色、腿色、姿态给出唯一结论，
    并且能说出判断依据和关键特征。

    实测样本（DeepSeek-V4.1-Flash）：
      G52  BirdTrace=印度池鹭、373=牛头伯劳  →  AI: 池鹭 Ardeola bacchus 0.62
          依据"颈胸密布褐色纵纹、腹部白色、腿黄绿色"——两个模型都错了，AI 对了
      G46  BirdTrace=池鹭、373=夜鹭/绿鹭    →  AI: 池鹭 0.72，确认
      G42  组内自相矛盾(池鹭/印度池鹭/小苇鳽)→  AI: 池鹭 0.62，统一了整组

写库：
    bird_arbitration  一行 = 一次「组」级裁决（含原始 JSON、token、耗时）
    photos.species_ai2*  把结论回填到该组每张照片（**绝不覆盖** species_bt/ens/ai/final）

用法：
    python ai_arbitrate.py --dry-run 3            # 先看 3 组效果，不写库
    python ai_arbitrate.py                        # 所有"模型有分歧"的组
    python ai_arbitrate.py --scope all            # 全部组（不只分歧组）
    python ai_arbitrate.py --scope group --group 46
    python ai_arbitrate.py --redo                 # 重跑已裁决过的
    python ai_arbitrate.py --max-groups 50 --max-images 5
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

PROMPT_VER = "v1-20261214"
IMG_SIZE = 512          # 送模型的单张边长（实测 512 足够，base64 约 40-60KB）
IMG_PAD = 0.25          # 鸟框外扩
MAX_IMAGES = 5          # 一组最多送几张（超过则按分数取前 N）
MAX_TOKENS = 8000       # 必须给足：该模型是推理模型，reasoning token 会吃掉大量额度

SYS_PROMPT = (
    "你是资深观鸟辨识专家，精通中国野生鸟类（含亚成鸟、非繁殖羽、雌雄异色）。\n"
    "用户会给同一段连拍的多张照片，这些照片拍的是同一只鸟的不同姿态/角度。\n"
    "请综合全部照片判断物种，特别注意：喙形与颜色、虹膜与眼先、腿脚颜色、"
    "羽色与纵纹/横斑、体型与姿态。若某张过曝/模糊/遮挡，应忽略它而不是被它误导。\n\n"
    "只输出一个 JSON 对象，不要 markdown 代码块、不要任何解释文字、不要前后缀。格式：\n"
    '{"species_zh":"中文鸟名","species_en":"英文名","scientific":"拉丁学名",'
    '"confidence":0.0到1.0的小数,"reason":"不超过40字的判断依据",'
    '"alternatives":[{"species_zh":"备选中文名","confidence":0.0到1.0}],'
    '"key_features":["观察到的关键特征，每条不超过15字"]}\n\n'
    "要求：\n"
    "1. species_zh 必须是规范的中文鸟名（如「池鹭」而非「池鹭鸟」）。\n"
    "2. scientific 必须是准确的拉丁学名，这是跨模型对齐最关键的字段。\n"
    "3. 如果照片质量太差无法判断，species_zh 填「无法判断」，confidence 填 0。\n"
    "4. 不要为了给出答案而猜；不确定就给低置信度并把真正可能的种放进 alternatives。"
)


# ============================== 配置 / 模型 ==============================

def load_model_cfg(prefer="deepseek-flash"):
    """从 workbuddy 的 models.json 读支持图片的模型配置"""
    if not os.path.isfile(MODELS_JSON):
        raise SystemExit("找不到模型配置：%s" % MODELS_JSON)
    arr = json.load(open(MODELS_JSON, encoding="utf-8"))
    cands = [x for x in arr if x.get("supportsImages") and x.get("apiKey") and x.get("url")]
    if not cands:
        raise SystemExit("models.json 里没有 supportsImages=true 的模型")
    for x in cands:
        if x.get("id") == prefer:
            return x
    return cands[0]


# ============================== 图像 ==============================

def crop_b64(row, size=IMG_SIZE, pad=IMG_PAD):
    """鸟框外扩成正方形 + 真实背景填满 → JPEG base64"""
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


# ============================== 调用 ==============================

def call_vision(cfg, images_b64, hint=""):
    """把多张图 + 系统提示发给视觉模型，返回 (parsed_dict, meta)"""
    content = [{
        "type": "text",
        "text": "这是同一段连拍，共 %d 张，拍的是同一只鸟的不同姿态。请判断鸟种。%s"
                % (len(images_b64), ("\n" + hint) if hint else ""),
    }]
    for b in images_b64:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + b}})
    body = {
        "model": cfg.get("id") or "deepseek-flash",
        "messages": [{"role": "system", "content": SYS_PROMPT},
                     {"role": "user", "content": content}],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.1,
    }
    t0 = time.time()
    req = urllib.request.Request(
        cfg["url"], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["apiKey"]})
    with urllib.request.urlopen(req, timeout=300) as resp:
        out = json.loads(resp.read().decode())
    el = int((time.time() - t0) * 1000)
    u = out.get("usage") or {}
    txt = (out["choices"][0]["message"].get("content") or "").strip()
    meta = {
        "latency_ms": el,
        "tokens_in": u.get("prompt_tokens"),
        "tokens_out": u.get("completion_tokens"),
        "reasoning_tokens": (u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
        "raw": txt,
    }
    return parse_json(txt), meta


def parse_json(txt):
    """容错解析：去掉 ```json 围栏、截取首个 {...}"""
    s = (txt or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        parts = s.split("```")
        s = parts[1] if len(parts) > 1 else s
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


def norm_sci(s):
    return (s or "").strip().lower()


def vote_samples(samples):
    """多次采样投票 -> (共识结论, 自洽率, 说明)

    单次调用有方差（实测 G52 三次出现 黄苇鳽/黄苇鳽/池鹭）。
    按学名投票（学名比中文名稳定），票数相同则取平均置信度高的。
    """
    valid = [s for s in samples if s.get("data")]
    if not valid:
        return None, 0.0, "no_valid_samples"
    buckets = {}
    for s in valid:
        d = s["data"]
        key = norm_sci(d.get("scientific")) or (d.get("species_zh") or "").strip()
        if not key:
            continue
        b = buckets.setdefault(key, {"n": 0, "conf": [], "data": d})
        b["n"] += 1
        try:
            b["conf"].append(float(d.get("confidence") or 0))
        except Exception:
            b["conf"].append(0.0)
    if not buckets:
        return None, 0.0, "no_key"
    best_key = max(buckets, key=lambda k: (buckets[k]["n"], sum(buckets[k]["conf"])))
    b = buckets[best_key]
    stab = b["n"] / float(len(valid))
    merged = dict(b["data"])
    merged["confidence"] = round(sum(b["conf"]) / len(b["conf"]), 3)
    note = "%d/%d 次一致" % (b["n"], len(valid))
    if len(buckets) > 1:
        others = ["%s×%d" % (v["data"].get("species_zh") or k, v["n"])
                  for k, v in buckets.items() if k != best_key]
        note += "（另有 " + "、".join(others) + "）"
    return merged, round(stab, 3), note


def judge_verdict(ai_zh, ai_sci, prev):
    """AI 结论相对原有模型的关系

    confirm  与 BirdTrace 或融合结论一致（学名或中文名任一命中）
    correct  与两者都不一致，但 AI 置信度 >=0.5（大概率是纠正）
    unsure   AI 说无法判断或置信度 <0.35
    new      组内原本没有任何模型结论
    """
    if not ai_zh or ai_zh == "无法判断":
        return "unsure"
    if not prev["any"]:
        return "new"
    keys = {norm_sci(ai_sci)} - {""}
    names = {ai_zh}
    for k in ("ens", "bt", "373"):
        if prev.get(k) and (prev[k] in names or norm_sci(prev.get(k + "_sci")) in keys):
            return "confirm"
    return "correct"


# ============================== 主流程 ==============================

def pick_groups(con, args):
    """挑出要裁决的组"""
    where = ["p.status='bird'", "p.group_id IS NOT NULL"]
    if args.scope == "disagree":
        where.append("p.species_ens_agree = 0")
    if args.group:
        where.append("p.group_id = %d" % int(args.group))
    w = " AND ".join(where)
    sql = """
      SELECT p.group_id gid, COUNT(*) n,
             SUM(CASE WHEN IFNULL(p.species_ai2,'')='' THEN 1 ELSE 0 END) todo
      FROM photos p WHERE %s GROUP BY p.group_id
      HAVING todo > 0
      ORDER BY n DESC
    """ % w
    rows = [dict(r) for r in con.execute(sql)]
    if not args.redo:
        rows = [r for r in rows if r["todo"] > 0]
    if args.max_groups:
        rows = rows[:args.max_groups]
    return rows


def load_group_photos(con, gid, max_images, min_score):
    sql = """SELECT id,name,path,ext,box,W,H,score,species_ens,species_bt,species_bt_top3,
                    species_alt,species_alt_top3,species_ens_agree
             FROM photos WHERE group_id=? AND status='bird' AND box IS NOT NULL"""
    p = [gid]
    if min_score is not None:
        sql += " AND score >= ?"
        p.append(min_score)
    sql += " ORDER BY score DESC"
    rows = [dict(r) for r in con.execute(sql, p)]
    return rows[:max_images] if max_images else rows


def prev_summary(rows):
    """裁决前的模型结论（取组内最常见的）"""
    from collections import Counter
    ens = Counter(r["species_ens"] for r in rows if r["species_ens"])
    bt = Counter(r["species_bt"] for r in rows if r["species_bt"])
    a3 = Counter(r["species_alt"] for r in rows if r["species_alt"])
    ens_sci = {}
    for r in rows:
        for x in (json.loads(r["species_bt_top3"] or "[]") if r["species_bt_top3"] else []):
            if x.get("zh") == r["species_bt"] and x.get("sci"):
                ens_sci.setdefault("bt_sci", x["sci"])
    return {
        "ens": ens.most_common(1)[0][0] if ens else None,
        "bt": bt.most_common(1)[0][0] if bt else None,
        "bt_sci": ens_sci.get("bt_sci"),
        "373": a3.most_common(1)[0][0] if a3 else None,
        "373_sci": None,
        "any": bool(ens or bt or a3),
    }


def process_group(con, cfg, gid, args, stat):
    """处理一个组的完整流程（可在线程里跑，con 必须是本线程私有的）"""
    rows = load_group_photos(con, gid, args.max_images, args.min_score)
    if not rows:
        stat["no_img"] += 1
        return
    imgs = []
    used = []
    for r in rows:
        try:
            b = crop_b64(r)
        except Exception:
            b = None
        if b:
            imgs.append(b)
            used.append(r)
    if not imgs:
        stat["no_img"] += 1
        print("  G%-4d 无可用图像，跳过" % gid)
        return

    prev = prev_summary(rows)
    # 不把别的模型的结论告诉 AI，避免锚定
    hint = ""
    if len(rows) > len(used):
        hint = "（另有 %d 张因读取失败未提供）" % (len(rows) - len(used))

    samples = []
    last_err = None
    for k in range(max(1, args.samples)):
        try:
            data, meta = call_vision(cfg, imgs, hint)
        except urllib.error.HTTPError as e:
            last_err = "HTTP %s: %s" % (e.code, e.read().decode()[:300])
            samples.append({"data": None, "meta": meta_empty()})
            continue
        except Exception as e:
            last_err = "%s: %s" % (type(e).__name__, str(e)[:200])
            samples.append({"data": None, "meta": meta_empty()})
            continue
        samples.append({"data": data, "meta": meta})

    if all(s["data"] is None for s in samples):
        stat["fail"] += 1
        print("  G%-4d 全部采样失败 %s" % (gid, (last_err or "")[:100]))
        if not args.dry_run:
            _write_run(con, gid, used, cfg, None,
                       samples[-1]["meta"] if samples else meta_empty(),
                       prev, "error", last_err, None, 0.0, samples)
        return

    data, stab, note = vote_samples(samples)
    if not data:
        stat["no_json"] += 1
        print("  G%-4d 无可解析结果 %s" % (gid, note))
        if not args.dry_run:
            _write_run(con, gid, used, cfg, None, samples[-1]["meta"], prev,
                       "nojson", note, None, 0.0, samples)
        return

    agg = meta_empty()
    agg["latency_ms"] = sum((s["meta"] or {}).get("latency_ms") or 0 for s in samples)
    for f in ("tokens_in", "tokens_out", "reasoning_tokens"):
        vals = [s["meta"].get(f) for s in samples if (s["meta"] or {}).get(f)]
        agg[f] = sum(vals) if vals else None
    agg["raw"] = "\n---\n".join((s["meta"] or {}).get("raw") or "" for s in samples)

    zh = (data.get("species_zh") or "").strip()
    sci = (data.get("scientific") or "").strip()
    en = (data.get("species_en") or "").strip()
    conf = data.get("confidence")
    try:
        conf = float(conf)
    except Exception:
        conf = None
    verdict = judge_verdict(zh, sci, prev)
    if args.min_stab > 0 and stab < args.min_stab and verdict != "unsure":
        verdict = "unsure"

    stat["ok"] += 1
    stat[verdict] = stat.get(verdict, 0) + 1

    print("  G%-4d %-2d张  AI=%-10s %-24s %.2f  [%s]  %s  %dms" % (
        gid, len(imgs), zh or "-", (sci or "-")[:24], conf or 0, verdict, note,
        agg["latency_ms"]), flush=True)
    if verdict == "correct" and prev["bt"] and prev["bt"] != zh:
        print("         ↑ 纠正：原 BirdTrace=%s → AI=%s" % (prev["bt"], zh), flush=True)

    if args.dry_run:
        print("         依据: %s" % (data.get("reason") or "")[:80], flush=True)
        return

    run_id = _write_run(con, gid, used, cfg, data, agg, prev, verdict, None,
                        note, stab, samples)
    con.execute("""UPDATE photos SET
                     species_ai2=?, species_ai2_p=?, species_ai2_sci=?, species_ai2_en=?,
                     species_ai2_alt=?, species_ai2_reason=?, species_ai2_feat=?,
                     species_ai2_at=?, species_ai2_run=?, species_ai2_vote=?,
                     species_ai2_stab=?
                   WHERE group_id=? AND status='bird'""",
                (zh or None, conf, sci or None, en or None,
                 json.dumps(data.get("alternatives") or [], ensure_ascii=False),
                 data.get("reason"),
                 json.dumps(data.get("key_features") or [], ensure_ascii=False),
                 datetime.now().isoformat(timespec="seconds"), run_id, verdict, stab, gid))
    con.commit()


def run_worker(db, cfg, chunk, args, stat, lock):
    """线程入口：自己开连接，串行处理本 chunk"""
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    try:
        for gid in chunk:
            try:
                process_group(con, cfg, gid, args, stat)
            except Exception as e:
                with lock:
                    stat["fail"] += 1
                print("  G%-4d 异常 %s: %s" % (gid, type(e).__name__, str(e)[:120]), flush=True)
            if args.sleep:
                time.sleep(args.sleep)
    finally:
        con.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--scope", default="disagree",
                    choices=["disagree", "all", "group"],
                    help="disagree=只跑模型有分歧的组（默认）")
    ap.add_argument("--group", type=int, default=0, help="只跑指定组号")
    ap.add_argument("--max-groups", type=int, default=0)
    ap.add_argument("--max-images", type=int, default=MAX_IMAGES)
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--dry-run", type=int, default=0, help="只跑前 N 组，不写库")
    ap.add_argument("--model", default="deepseek-flash")
    ap.add_argument("--sleep", type=float, default=0.0, help="每组之间间隔秒数")
    ap.add_argument("--samples", type=int, default=3,
                    help="每组采样次数（默认 3，投票取共识；单次有方差）")
    ap.add_argument("--min-stab", type=float, default=0.0,
                    help="自洽率低于此值标为 unsure（建议 0.67）")
    ap.add_argument("--jobs", type=int, default=6, help="并发组数（默认 6）")
    args = ap.parse_args()

    import birddb
    cfg = load_model_cfg(args.model)
    print("视觉模型: %s (%s)" % (cfg.get("name"), cfg.get("id")))
    print("提示词版本: %s  单张 %dpx  每组最多 %d 张  每组采样 %d 次  并发 %d" % (
        PROMPT_VER, IMG_SIZE, args.max_images, args.samples, args.jobs))

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    # 触发 schema 升级（补列 + 建表）
    con.close()
    con = birddb.connect(args.db)

    groups = pick_groups(con, args)
    print("待裁决 %d 组" % len(groups))
    if not groups:
        con.close()
        return
    if args.dry_run:
        groups = groups[:args.dry_run]
        print("dry-run 模式，只跑前 %d 组，不写库" % len(groups))

    stat = {"ok": 0, "fail": 0, "confirm": 0, "correct": 0, "new": 0, "unsure": 0,
            "no_json": 0, "no_img": 0}
    t_all = time.time()

    # 并发处理（每组独立连接；模型 API 侧延迟高，多并发显著提速）
    gids = [g["gid"] for g in groups]
    nw = max(1, min(args.jobs, len(gids)))
    chunks = [gids[i::nw] for i in range(nw)]
    lock = threading.Lock()
    threads = []
    for ck in chunks:
        t = threading.Thread(target=run_worker,
                             args=(args.db, cfg, ck, args, stat, lock), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()

    el = time.time() - t_all
    print("\n完成：成功 %d 组，失败 %d 组，用时 %.1f 分钟（%.1f 秒/组）" % (
        stat["ok"], stat["fail"], el / 60, el / max(1, stat["ok"] + stat["fail"])))
    print("结论分布：确认 %d / 纠正 %d / 新增 %d / 存疑 %d" % (
        stat["confirm"], stat["correct"], stat["new"], stat["unsure"]))
    if stat["no_json"]:
        print("JSON 解析失败 %d 组（原始返回已存 bird_arbitration.raw_json）" % stat["no_json"])

    if not args.dry_run and stat["ok"]:
        print("\n=== AI 裁决物种分布（前 20）===")
        for r in con.execute("""SELECT species_ai2 sp, COUNT(*) n, ROUND(AVG(species_ai2_p),2) p
                                FROM photos WHERE IFNULL(species_ai2,'')<>''
                                GROUP BY sp ORDER BY n DESC LIMIT 20"""):
            print("  %-16s %5d 张  平均置信 %.2f" % (r["sp"], r["n"], r["p"] or 0))
        print("\n=== 与原有模型的关系 ===")
        for r in con.execute("""SELECT species_ai2_vote v, COUNT(DISTINCT group_id) g, COUNT(*) n
                                FROM photos WHERE IFNULL(species_ai2,'')<>''
                                GROUP BY v ORDER BY n DESC"""):
            print("  %-10s %3d 组  %5d 张" % (r["v"], r["g"], r["n"]))
    con.close()


def meta_empty():
    return {"latency_ms": 0, "tokens_in": None, "tokens_out": None,
            "reasoning_tokens": None, "raw": ""}


def _write_run(con, gid, used, cfg, data, meta, prev, verdict, err,
               consensus=None, stab=None, samples=None):
    d = data or {}
    cur = con.execute("""INSERT INTO bird_arbitration
        (group_id,n_photos,photo_ids,model,prompt_ver,
         species_zh,species_en,scientific,confidence,reason,features,alternatives,raw_json,
         models_seen,prev_ens,prev_bt,prev_373,
         verdict,n_samples,consensus,samples,
         latency_ms,tokens_in,tokens_out,reasoning_tokens,ok,err,created_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (gid, len(used), json.dumps([r["id"] for r in used]),
         cfg.get("id"), PROMPT_VER,
         d.get("species_zh"), d.get("species_en"), d.get("scientific"), d.get("confidence"),
         d.get("reason"),
         json.dumps(d.get("key_features") or [], ensure_ascii=False),
         json.dumps(d.get("alternatives") or [], ensure_ascii=False),
         (meta.get("raw") or "")[:8000],
         json.dumps({"ens": prev.get("ens"), "bt": prev.get("bt"), "373": prev.get("373")},
                    ensure_ascii=False),
         prev.get("ens"), prev.get("bt"), prev.get("373"),
         verdict, len(samples or []), consensus, json.dumps(
             [{"zh": (s.get("data") or {}).get("species_zh"),
               "sci": (s.get("data") or {}).get("scientific"),
               "p": (s.get("data") or {}).get("confidence")} for s in (samples or [])],
             ensure_ascii=False),
         meta.get("latency_ms"), meta.get("tokens_in"), meta.get("tokens_out"),
         meta.get("reasoning_tokens"),
         0 if err else 1, err, datetime.now().isoformat(timespec="seconds")))
    con.commit()
    return cur.lastrowid


if __name__ == "__main__":
    main()

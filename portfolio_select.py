# -*- coding: utf-8 -*-
"""
portfolio_select.py —— 作品集选片（只保留「明确」的鸟种与照片）

一张照片要进作品集，必须同时满足：

  A. AI 组级裁决（species_ai2）可信
     - 置信度 >= 0.80，多次采样自洽率 >= 0.90
     - 画质评级不为「差」
     - 裁决理由不含「模糊/失焦/遮挡/剪影/逆光/过曝/噪点/科普牌」等勉强定种的词
     - 备选物种最高置信度 < 0.30
  B. 独立模型互证
     - 只统计「标签空间里有这个物种」的模型家族：BirdTrace(10480 类)、
       firefly373(373 类)、Birder(欧洲/以色列 2 个模型)。标签空间里没有该物种的
       模型，它的不同答案不算反证（例如 Birder 没有红耳鹎/鹊鸲/暗绿绣眼鸟）。
     - 至少 2 个家族与裁决同种
     - 任一家族给出「已知易混种」且置信度 >= 0.50，或给出其它物种且 >= 0.60 → 剔除
     - CLIP-b32 只有 60 个候选种、已知易混近缘种，只作参考，不否决
  C. 特征自洽：裁决理由里的特征描述必须命中该物种的关键鉴别特征，
     且不得出现与鉴别要点矛盾的描述（例如白鹭写「喙黄色」、黑水鸡写「白色额甲」）。

选片：只在分数最高的 40% 里挑，按 姿态 > 生境 > 构图 > 画面位置 > 羽色 的新颖度贪心，
同一相似帧簇只留 1 张，同一连拍组最多 2 张（不够再逐级放宽）。
输出 _portfolio/selection.json（每种一个有序列表，页面按导出数量取前 N 张）。
"""
import os
import re
import csv
import sys
import json
import sqlite3
import collections

sys.stdout.reconfigure(encoding="utf-8")

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
SP = os.path.join(HERE, "_external", "SuperPicky-master")
OUT = os.path.join(HERE, "_portfolio")
os.makedirs(OUT, exist_ok=True)

MAX_PER = int(os.environ.get("MAX_PER", "10"))
TOP_PCT = float(os.environ.get("TOP_PCT", "0.40"))
MIN_P, MIN_STAB, MIN_FAMS = 0.80, 0.90, 2
VETO_CONFUSABLE, VETO_OTHER = 0.50, 0.60
MIN_BOX = 300          # 鸟框长边至少 300 px（5760 宽的原图上）
BAD_WORDS = ("模糊", "失焦", "遮挡", "剪影", "逆光", "过曝", "噪点", "欠曝",
             "无法辨认", "不可辨", "不确定", "疑似", "科普牌", "说明牌", "文字标注")

# 同一物种的异名 / 异体字 → 规范名
ALIAS = {
    "白骨顶": "白骨顶", "骨顶鸡": "白骨顶",
    "小鸊鷉": "小䴙䴘",
    "东亚石䳭": "东亚石䳭", "黑喉石䳭": "东亚石䳭", "黑喉石鵖": "东亚石䳭",
    "小白鹭": "白鹭",
    "暗绿绣眼鸟(斯氏)": "暗绿绣眼鸟",
}
# 模型家族 -> (物种列, 置信度列, 是否强模型)
FAMILY = {
    "BirdTrace": ("species_bt", "species_bt_p", True),
    "firefly373": ("species_alt", "species_alt_p", True),
    "Birder": ("species_bd_zh", "species_bd_p", True),
    "CLIP-b32": ("species_ai", "species_p", False),
}

# 已知易混种（低阈值否决）
CONFUSABLE = {
    "池鹭": ["白翅黄池鹭", "印度池鹭", "爪哇池鹭", "绿鹭", "夜鹭", "黄斑苇鳽", "栗苇鳽", "黄苇鳽"],
    "黑水鸡": ["白骨顶", "紫水鸡", "白胸苦恶鸟", "董鸡"],
    "白骨顶": ["黑水鸡", "紫水鸡", "白胸苦恶鸟"],
    "红耳鹎": ["白头鹎", "白喉红臀鹎", "红臀鹎", "黑短脚鹎", "黑冠黄鹎", "白耳鹎"],
    "普通翠鸟": ["蓝耳翠鸟", "斑头大翠鸟", "蓝翡翠", "白胸翡翠", "冠鱼狗", "三趾翠鸟"],
    "东亚石䳭": ["灰林䳭", "白喉石䳭", "白斑黑石䳭", "北红尾鸲", "白尾石䳭"],
    "白鹭": ["大白鹭", "中白鹭", "黄嘴白鹭", "雪鹭", "牛背鹭", "岩鹭"],
    "白鹡鸰": ["日本鹡鸰", "灰鹡鸰", "黑背鹡鸰", "山鹡鸰", "鹊鸲", "大斑鹡鸰"],
    "小䴙䴘": ["黑颈䴙䴘", "凤头䴙䴘", "赤颈䴙䴘", "角䴙䴘"],
    "暗绿绣眼鸟": ["日本绣眼鸟", "红胁绣眼鸟", "灰腹绣眼鸟"],
    "鹊鸲": ["白腰鹊鸲", "白斑黑石䳭", "白斑黑石鵖", "黑白林鹊", "喜鹊"],
}

# 物种级鉴别特征：理由/特征里必须命中 MUST 每一组，且不得出现 CONFLICT
RULES = {
    "池鹭": {"must": [[r"褐", r"纵纹", r"栗红"], [r"喙", r"嘴"]],
             "conflict": [r"全身白", r"全白", r"通体白"]},
    "黑水鸡": {"must": [[r"红.{0,3}额甲", r"额甲.{0,3}红", r"红额甲", r"嘴红", r"喙红", r"红嘴"]],
               "conflict": [r"白色额甲", r"白额甲", r"额甲.{0,3}白"]},
    "白骨顶": {"must": [[r"白色?额甲", r"额甲.{0,3}白", r"白.{0,2}喙", r"白嘴"]],
               "conflict": [r"红色额甲", r"红额甲", r"额甲.{0,3}红", r"胁.{0,4}白"]},
    "红耳鹎": {"must": [[r"冠羽", r"尖冠", r"羽冠"], [r"耳斑", r"红斑", r"红色耳", r"耳后红"]],
               "conflict": [r"尾下覆羽白", r"后头白", r"头顶白"]},
    "普通翠鸟": {"must": [[r"蓝绿", r"蓝色", r"翠"], [r"橙", r"锈", r"栗"]],
                 "conflict": [r"胸.{0,3}白", r"白色胸", r"体型大"]},
    "东亚石䳭": {"must": [[r"橙", r"栗"], [r"黑.{0,3}头", r"头.{0,3}黑", r"黑喉", r"喉.{0,3}黑"]],
                 "conflict": [r"腰.{0,3}白", r"白色腰"]},
    "白鹭": {"must": [[r"白"]],
             "conflict": [r"黄色.{0,2}喙", r"喙.{0,3}黄", r"嘴.{0,3}黄", r"黄喙", r"黄嘴",
                          r"趾.{0,2}黑", r"脚.{0,2}黑"]},
    "白鹡鸰": {"must": [[r"黑"], [r"白"]],
               "conflict": [r"尾下覆羽.{0,3}黄", r"黄色尾下"]},
    "小䴙䴘": {"must": [[r"圆", r"小", r"短"]],
               "conflict": [r"冠羽", r"凤头", r"颈细长"]},
    "暗绿绣眼鸟": {"must": [[r"眼圈", r"白环", r"眼周"]],
                   "conflict": [r"胁.{0,4}栗红", r"栗色胁", r"红胁", r"胸腹中线.{0,4}黄"]},
    "鹊鸲": {"must": [[r"白斑", r"翼斑"], [r"尾"]],
             "conflict": [r"腰.{0,3}白", r"栗红", r"体型大"]},
}


def norm(sp):
    return ALIAS.get(sp or "", sp or "")


# ----------------------------- 标签空间 -----------------------------

def label_spaces():
    """每个模型家族的标签空间（规范名集合）

    注意：SQLite 里 `WHERE 中文列` 会把文本转成数值（结果恒为假），
    必须写 `IS NOT NULL AND <> ''`。
    """
    ref = sqlite3.connect(os.path.join(SP, "birdid", "data", "bird_reference.sqlite"))
    zh = {norm(r[0]) for r in ref.execute(
        "SELECT chinese_simplified FROM BirdCountInfo "
        "WHERE chinese_simplified IS NOT NULL AND chinese_simplified <> ''")}
    en2zh = {r[0].strip().lower(): norm(r[1]) for r in ref.execute(
        "SELECT english_name, chinese_simplified FROM BirdCountInfo "
        "WHERE english_name IS NOT NULL AND english_name <> '' "
        "AND chinese_simplified IS NOT NULL AND chinese_simplified <> ''")}
    ref.close()
    space = {"BirdTrace": zh}
    # CLIP-b32 用的是 species.py 里手写的 60 个候选种
    try:
        import species as SP_CLIP
        space["CLIP-b32"] = {norm(z) for _, z in SP_CLIP.SPECIES}
    except Exception as e:
        print("! CLIP 标签空间读取失败：%s" % e)
        space["CLIP-b32"] = zh
    f373 = os.path.join(HERE, "_external", "firefly373", "species_list.csv")
    space["firefly373"] = {norm(r["common_name"]) for r in csv.DictReader(
        open(f373, encoding="utf-8-sig"))}
    bd = set()
    try:
        import torch
        for f in ("convnext_v2_tiny_eu-common.pt", "davit_tiny_il-all.pt"):
            ck = torch.load(os.path.join(HERE, "_external", "birder", f),
                            map_location="cpu", weights_only=False)
            for k in ck["class_to_idx"]:
                bd.add(en2zh.get(k.strip().lower(), ""))
        bd.discard("")
    except Exception as e:
        print("! Birder 标签空间读取失败：%s" % e)
    space["Birder"] = bd
    return space


# ----------------------------- 读取与过滤 -----------------------------

def load():
    con = sqlite3.connect("file:%s?mode=ro" % DB.replace("\\", "/"), uri=True)
    con.row_factory = sqlite3.Row
    rows = [dict(r) for r in con.execute("""
        SELECT id, path, ext, name, mtime, box, W, H, shot_at, shot_date, group_id,
               score, q_focus, box_long, iso, shutter, aperture, camera,
               species_ai2, species_ai2_p, species_ai2_stab, species_ai2_vote,
               species_ai2_reason, species_ai2_feat, species_ai2_alt,
               species_bt, species_bt_p, species_alt, species_alt_p,
               species_ai, species_p, species_bd_zh, species_bd_p,
               ai_pose, ai_habitat, ai_behavior, ai_comp, ai_light, ai_env,
               ai_eye_contact, ai_age, ai_sex, ai_plumage, ai_plumage_cat,
               ai_quality, ai_quality_reason, ai_aes_norm, q_head,
               dup_cluster, flight_p
        FROM photos
        WHERE status='bird' AND online=1
          AND species_ai2 IS NOT NULL AND species_ai2 <> '无法判断'
          AND species_ai2_p >= ? AND species_ai2_stab >= ?
          AND ai_quality IN ('优','良','中')
    """, (MIN_P, MIN_STAB))]
    con.close()
    return rows


def text_of(r):
    try:
        feats = " ".join(json.loads(r["species_ai2_feat"] or "[]"))
    except Exception:
        feats = ""
    return "%s %s %s" % (r["species_ai2_reason"] or "", feats, r["ai_quality_reason"] or "")


def alt_max(r):
    try:
        alts = json.loads(r["species_ai2_alt"] or "[]")
    except Exception:
        return 0.0
    return max([float(a.get("p", a.get("confidence", 0)) or 0) for a in alts] or [0.0])


def box_margin(r):
    """鸟框到画面四边的最小距离（px）"""
    try:
        x1, y1, x2, y2 = json.loads(r["box"])
    except Exception:
        return 0.0
    return float(min(x1, y1, (r["W"] or 0) - x2, (r["H"] or 0) - y2))


def votes(r, sp, space):
    """返回 (互证家族, 参考互证, 否决原因列表, 分歧列表)"""
    agree, soft, veto, dissent = [], [], [], []
    conf = set(CONFUSABLE.get(sp, []))
    for fam, (col, pcol, strong) in FAMILY.items():
        v = norm(r.get(col))
        if not v or sp not in space.get(fam, ()):
            continue                      # 没跑过，或标签空间里没这个物种
        p = float(r.get(pcol) or 0)
        if v == sp:
            (agree if strong else soft).append(fam)
        else:
            dissent.append([fam, v, round(p, 2)])
            if strong:
                if v in conf and p >= VETO_CONFUSABLE:
                    veto.append("%s 判为易混种 %s(%.2f)" % (fam, v, p))
                elif p >= VETO_OTHER:
                    veto.append("%s 判为 %s(%.2f)" % (fam, v, p))
    return agree, soft, veto, dissent


def filter_strict(rows, space):
    keep, drop = [], collections.Counter()
    for r in rows:
        sp = norm(r["species_ai2"])
        txt = text_of(r)
        if any(w in txt for w in BAD_WORDS):
            drop["理由含勉强定种词/非野外照"] += 1
            continue
        if alt_max(r) >= 0.30:
            drop["备选物种置信过高"] += 1
            continue
        if (r["box_long"] or 0) < MIN_BOX:
            drop["鸟太小"] += 1
            continue
        if box_margin(r) < 24:
            drop["鸟被画面边缘切到"] += 1
            continue
        agree, soft, veto, dissent = votes(r, sp, space)
        if veto:
            drop["强模型否决"] += 1
            continue
        if len(agree) < MIN_FAMS:
            drop["独立模型互证不足 %d 族" % MIN_FAMS] += 1
            continue
        rule = RULES.get(sp)
        if rule:
            if any(not any(re.search(p, txt) for p in grp) for grp in rule["must"]):
                drop["%s：缺少关键鉴别特征" % sp] += 1
                continue
            if any(re.search(p, txt) for p in rule["conflict"]):
                drop["%s：特征与鉴别要点矛盾" % sp] += 1
                continue
        r["_sp"], r["_agree"], r["_soft"], r["_dissent"] = sp, agree, soft, dissent
        keep.append(r)
    return keep, drop


# ----------------------------- 选片 -----------------------------

def rank_key(r):
    return (round(r["score"] or 0, 1), round(r["ai_aes_norm"] or 0, 1), r["q_head"] or 0)


def frame_pos(r):
    """画面位置：3×3 网格"""
    try:
        x1, y1, x2, y2 = json.loads(r["box"])
    except Exception:
        return ("?", "?")
    cx, cy = (x1 + x2) / 2.0 / float(r["W"] or 1), (y1 + y2) / 2.0 / float(r["H"] or 1)
    return (("左", "中", "右")[min(2, int(cx * 3))], ("上", "中", "下")[min(2, int(cy * 3))])


def facets(r):
    return {
        "pose": r["ai_pose"] or "其他",
        "hab": r["ai_habitat"] or "其他",
        "comp": r["ai_comp"] or "其他",
        "pos": frame_pos(r),
        "plum": r["ai_plumage_cat"] or "其他",
        "sex": r["ai_sex"] or "不确定",
    }


def select(rs, n):
    rs = sorted(rs, key=rank_key, reverse=True)
    hi = rs[:max(1, int(round(len(rs) * TOP_PCT)))]

    def uniq(pool_rs):
        cl = collections.defaultdict(list)
        for r in pool_rs:
            k = r["dup_cluster"] if r["dup_cluster"] is not None else ("g%d" % r["group_id"])
            cl[k].append(r)
        return sorted([max(v, key=rank_key) for v in cl.values()], key=rank_key, reverse=True)

    pool = uniq(hi)
    if not pool:
        return [], hi
    top = rank_key(pool[0])[0] or 1.0
    chosen, used_group, taken, seen = [], collections.Counter(), set(), []

    def fill(cap, use_novelty=True):
        while len(chosen) < n:
            best, best_v = None, None
            for r in pool:
                if r["id"] in taken or used_group[r["group_id"]] >= cap:
                    continue
                f = facets(r)
                novel = 0.0
                if use_novelty:
                    w = {"pose": 4.0, "hab": 3.0, "comp": 1.0, "pos": 1.0, "plum": 1.5, "sex": 1.0}
                    for k, wk in w.items():
                        if all(f[k] != s[k] for s in seen):
                            novel += wk
                kk = rank_key(r)
                v = (novel, kk[0] / top, kk[1], kk[2])
                if best_v is None or v > best_v:
                    best, best_v = r, v
            if best is None:
                break
            chosen.append(best)
            taken.add(best["id"])
            used_group[best["group_id"]] += 1
            seen.append(facets(best))

    for cap in (2, 3, 5, 10 ** 6):
        fill(cap)
        if len(chosen) >= n:
            break
    if len(chosen) < n:
        pool = uniq(rs)
        fill(10 ** 6, use_novelty=False)
    return chosen, hi


def main():
    space = label_spaces()
    print("标签空间：" + "，".join("%s %d 类" % (k, len(v)) for k, v in space.items()))
    rows = load()
    keep, drop = filter_strict(rows, space)
    print("初筛 %d 张 → 明确 %d 张" % (len(rows), len(keep)))
    for k, v in drop.most_common():
        print("   剔除 %-28s %d" % (k, v))
    by_sp = collections.defaultdict(list)
    for r in keep:
        by_sp[r["_sp"]].append(r)

    sel, stat, cand = {}, {}, {}
    for sp, rs in sorted(by_sp.items(), key=lambda kv: -len(kv[1])):
        picked, hi = select(rs, MAX_PER)
        cand[sp] = hi
        if len(picked) < 5:
            print("   ! %s 只选出 %d 张，不足 5 张" % (sp, len(picked)))
            continue
        sel[sp] = picked
        stat[sp] = {"pool": len(rs), "groups": len({r["group_id"] for r in rs}),
                    "hi": len(hi), "picked": len(picked),
                    "score_max": max((r["score"] or 0) for r in rs),
                    "score_min_picked": min((r["score"] or 0) for r in picked),
                    "votes": sorted({f for r in picked for f in r["_agree"]})}
    with open(os.path.join(OUT, "selection.json"), "w", encoding="utf-8") as f:
        json.dump({sp: [r["id"] for r in rs] for sp, rs in sel.items()},
                  f, ensure_ascii=False, indent=1)
    # 候选池（高分池）也落盘：供独立复核脚本和页面使用
    with open(os.path.join(OUT, "candidates.json"), "w", encoding="utf-8") as f:
        json.dump({sp: [r["id"] for r in rs] for sp, rs in cand.items()},
                  f, ensure_ascii=False, indent=1)
    # 全部「明确」照片（严格池）：复核通过后从中补选
    with open(os.path.join(OUT, "strict.json"), "w", encoding="utf-8") as f:
        json.dump({sp: [r["id"] for r in rs] for sp, rs in by_sp.items()},
                  f, ensure_ascii=False, indent=1)
    allrows = {str(r["id"]): r for rs in by_sp.values() for r in rs}
    with open(os.path.join(OUT, "rows.json"), "w", encoding="utf-8") as f:
        json.dump(allrows, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "pool.json"), "w", encoding="utf-8") as f:
        json.dump(stat, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, "drop.json"), "w", encoding="utf-8") as f:
        json.dump({"initial": len(rows), "kept": len(keep), "dropped": dict(drop)},
                  f, ensure_ascii=False, indent=1)
    print()
    for sp, st in stat.items():
        print("%-8s 池 %-5d 组 %-4d 高分池 %-5d 选出 %-3d 最高分 %.1f 最低 %.1f 互证 %s" %
              (sp, st["pool"], st["groups"], st["hi"], st["picked"],
               st["score_max"], st["score_min_picked"], "/".join(st["votes"])))
    print("共 %d 种 %d 张（候选池 %d 张）" % (len(sel), sum(len(v) for v in sel.values()), len(allrows)))


if __name__ == "__main__":
    main()

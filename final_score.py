# -*- coding: utf-8 -*-
"""final_score.py —— 后置综合评分 v2（late-fusion-v1，2026-12-27）

为什么要后置
------------
`birddb.py score`（旧 `photos.score`）在流水线 L2 计算，只看到
q_focus / box_long / conf / over / under——那时鸟眼姿态、AI 可辨识度、
美学、构图、TOPIQ 都还没跑。即使最后重跑一次，公式没变，结果也不会反映这些细项。

本脚本在鸟眼/姿态、美学归一化、TOPIQ 等全部完成后运行，产出**新列**，不改旧分：
    score_final      0-100 综合分 v2
    score_parts      JSON：六个维度、权重、输入值、缺失项
    score_final_ver  评分公式版本（late-fusion-v1）
    score_final_at   计算时间

六个维度（各 0-100，满分合计 100）
---------------------------------
1. clarity（清晰与细节，25%）
     30% q_focus 全库百分位 + 35% q_head 全库百分位 + 35% AI 可辨识度
     （优100 / 良80 / 中55 / 差25）
2. eye_pose（鸟眼与姿态，15%）
     40% 主眼可见度（左右眼较大值×100）+ 35% AI 视线 + 25% AI 姿态
     视线：看镜头100 / 侧视85 / 俯视55 / 背对25
     姿态：正面95 / 侧面90 / 飞行95 / 鸣叫92 / 觅食85 / 理羽80 / 静立78 / 背面45
3. aesthetic（美学·构图·环境，25%）
     25% 原始 ai_aesthetic + 30% ai_aes_norm（全库百分位）+ 15% ai_aes_in_group
     + 10% 背景净度 + 10% 光线 + 10% 构图
4. technical（客观画质与曝光，10%）
     50% TOPIQ 全库百分位 + 50% 曝光安全分（100 - 8×过曝率 - 4×欠曝率）
5. subject（主体占比，10%）
     box_long 按 log10(300)..log10(2400) 映射到 0-100（与旧分 size_score 相同）
6. species_trust（物种鉴定可信度，15%）
     100 × AI 物种置信度 × (0.7 + 0.3 × 自洽率)；无法判断/空物种 = 0
     自洽率缺失时按 0.85 处理（Agent 桥接批次没有多采样字段）。

这是**摄影筛选辅助分**，不是科学鉴定结论，也不是绝对质量真值；权重可在本文件
顶部调整后重跑。90% 以上的历史数据细项覆盖完整。未满足 ELIGIBLE_FIELDS 的在线有鸟
照片不作新分，并会清空旧的 score_final/score_parts/score_final_ver/score_final_at，
以空值明确表示“当前不具备评分资格、尚未计算”。

用法
----
    python final_score.py                       # 计算并写库
    python final_score.py --dry-run --report    # 只看分布，不写库
    python final_score.py --id 17879            # 解释某张的分数拆解（不写库）
    python final_score.py --top 20              # 看新分 Top20（算完顺手写库）
"""
import argparse
import json
import math
import os
import sqlite3
import sys
import time

import numpy as np

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")

SCORE_VERSION = "late-fusion-v1"
WEIGHTS = {
    "clarity": 0.25,
    "eye_pose": 0.15,
    "aesthetic": 0.25,
    "technical": 0.10,
    "subject": 0.10,
    "species_trust": 0.15,
}
DIM_LABELS = {
    "clarity": "清晰与细节",
    "eye_pose": "鸟眼与姿态",
    "aesthetic": "美学·构图·环境",
    "technical": "客观画质与曝光",
    "subject": "主体占比",
    "species_trust": "物种鉴定可信度",
}
AI_QUALITY = {"优": 100.0, "良": 80.0, "中": 55.0, "差": 25.0}
EYE_CONTACT = {"看镜头": 100.0, "侧视": 85.0, "俯视": 55.0, "背对": 25.0}
POSE = {"正面": 95.0, "侧面": 90.0, "飞行": 95.0, "鸣叫": 92.0,
        "觅食": 85.0, "理羽": 80.0, "静立": 78.0, "背面": 45.0}
LIGHT = {"顺光": 100.0, "侧光": 90.0, "阴天": 75.0, "逆光": 60.0,
         "弱光": 45.0, "顶光": 55.0}
COMP = {"黄金分割": 100.0, "留白充分": 95.0, "居中": 85.0, "太满": 65.0,
        "被裁切": 35.0}
NEUTRAL = 50.0

# 这些细项缺失时不出新分（等待详细指标完成后再综合）
ELIGIBLE_FIELDS = (
    "q_focus", "q_head", "topiq", "ai_quality", "ai_aesthetic",
    "ai_aes_norm", "ai_aes_in_group", "pose_at", "ai_extra_at", "ai_extra2_at",
)


def clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, float(v)))


def is_valid_species(name):
    return bool(name) and name != "无法判断"


def percentile_values(ids, values):
    """平均名次的百分位 0-100；同值取平均名次（连续分数一般无并列）。"""
    n = len(ids)
    out = {}
    if n == 0:
        return out
    a = np.asarray(values, dtype=float)
    order = np.argsort(a, kind="mergesort")
    if n == 1:
        return {ids[0]: 100.0}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and a[order[j + 1]] == a[order[i]]:
            j += 1
        avg_rank = (i + j) / 2.0 + 1.0
        pct = (avg_rank - 1.0) / (n - 1) * 100.0
        for k in range(i, j + 1):
            out[ids[order[k]]] = pct
        i = j + 1
    return out


def percentile_map(rows, field):
    ids = [r["id"] for r in rows]
    vals = [float(r.get(field) or 0.0) for r in rows]
    return percentile_values(ids, vals)


def size_score(px):
    lo, hi = math.log10(300.0), math.log10(2400.0)
    return clamp((math.log10(max(float(px or 0), 1.0)) - lo) / (hi - lo) * 100.0)


def _parts(row, pcts):
    """返回 (total, dims, inputs, missing)。row 为 dict；pcts 是已算好的三个百分位。"""
    missing = [f for f in ELIGIBLE_FIELDS if row.get(f) is None]

    qf_p = clamp(pcts["q_focus"])
    qh_p = clamp(pcts["q_head"])
    tq_p = clamp(pcts["topiq"])
    aiq_raw = row.get("ai_quality")
    aiq = AI_QUALITY.get(aiq_raw, NEUTRAL)
    clarity = clamp(0.30 * qf_p + 0.35 * qh_p + 0.35 * aiq)

    eye_vis = max(float(row.get("eye_l_vis") or 0.0), float(row.get("eye_r_vis") or 0.0))
    eye_vis *= 100.0
    ec_raw = row.get("ai_eye_contact")
    pose_raw = row.get("ai_pose")
    ec = EYE_CONTACT.get(ec_raw, NEUTRAL)
    ps = POSE.get(pose_raw, NEUTRAL)
    eye_pose = clamp(0.40 * eye_vis + 0.35 * ec + 0.25 * ps)

    aes_raw = float(row.get("ai_aesthetic") or 0.0)
    aes_norm = float(row.get("ai_aes_norm") or 0.0)
    aes_group = float(row.get("ai_aes_in_group") or 0.0)
    bg = clamp(float(row.get("ai_bg_clean") or 0.0) * 100.0)
    light = LIGHT.get(row.get("ai_light"), NEUTRAL)
    comp = COMP.get(row.get("ai_comp"), NEUTRAL)
    aesthetic = clamp(0.25 * aes_raw + 0.30 * aes_norm + 0.15 * aes_group
                      + 0.10 * bg + 0.10 * light + 0.10 * comp)

    over = float(row.get("over") or 0.0)
    under = float(row.get("under") or 0.0)
    exposure = clamp(100.0 - 8.0 * over - 4.0 * under)
    technical = clamp(0.50 * tq_p + 0.50 * exposure)

    subject = size_score(row.get("box_long"))

    if is_valid_species(row.get("species_ai2")):
        sp_p = clamp(float(row.get("species_ai2_p") or 0.0) * 100.0)
        stab = row.get("species_ai2_stab")
        stab = 0.85 if stab is None else clamp(stab, 0.0, 1.0)
        species_trust = clamp(sp_p * (0.7 + 0.3 * stab))
    else:
        sp_p, stab, species_trust = 0.0, None, 0.0

    dims = {
        "clarity": round(clarity, 1),
        "eye_pose": round(eye_pose, 1),
        "aesthetic": round(aesthetic, 1),
        "technical": round(technical, 1),
        "subject": round(subject, 1),
        "species_trust": round(species_trust, 1),
    }
    total = round(sum(dims[k] * WEIGHTS[k] for k in WEIGHTS), 1)
    inputs = {
        "q_focus": row.get("q_focus"), "q_focus_pct": round(qf_p, 2),
        "q_head": row.get("q_head"), "q_head_pct": round(qh_p, 2),
        "ai_quality": aiq_raw, "ai_quality_score": aiq,
        "topiq": row.get("topiq"), "topiq_pct": round(tq_p, 2),
        "eye_visibility": round(eye_vis, 1), "ai_eye_contact": ec_raw,
        "eye_contact_score": ec, "ai_pose": pose_raw, "pose_score": ps,
        "ai_aesthetic": aes_raw, "ai_aes_norm": aes_norm, "ai_aes_in_group": aes_group,
        "ai_bg_clean": row.get("ai_bg_clean"), "ai_light": row.get("ai_light"),
        "light_score": light, "ai_comp": row.get("ai_comp"), "comp_score": comp,
        "over": over, "under": under, "exposure_score": round(exposure, 1),
        "box_long": row.get("box_long"),
        "species": row.get("species_ai2"), "species_p": sp_p, "species_stab": stab,
    }
    return total, dims, inputs, missing


def score_one(row, pcts):
    """纯函数：给一行（dict）和三个百分位，返回 (score_final, parts dict)。"""
    total, dims, inputs, missing = _parts(row, pcts)
    parts = {"version": SCORE_VERSION, "weights": dict(WEIGHTS), "dims": dims,
             "inputs": inputs, "missing": missing}
    return total, parts


def is_eligible(row):
    """是否有资格产出新分：ELIGIBLE_FIELDS 全部非空。"""
    return all(row.get(f) is not None for f in ELIGIBLE_FIELDS)


def compute_all(rows):
    eligible = [r for r in rows if is_eligible(r)]
    p_qf = percentile_map(eligible, "q_focus")
    p_qh = percentile_map(eligible, "q_head")
    p_tq = percentile_map(eligible, "topiq")
    results = []
    for r in eligible:
        pcts = {"q_focus": p_qf[r["id"]], "q_head": p_qh[r["id"]], "topiq": p_tq[r["id"]]}
        total, parts = score_one(r, pcts)
        results.append({"id": r["id"], "total": total, "parts": parts, "row": r})
    return results, len(rows) - len(eligible)


# 只读评分所需列；v3.10.0 由 SELECT *（154 列 × 9106=1.65s）改窄查询，实测总耗时 2.2s→0.5s 级
SCORE_INPUT_COLUMNS = (
    "id", "score", "q_focus", "q_head", "topiq", "ai_quality", "eye_l_vis", "eye_r_vis",
    "ai_eye_contact", "ai_pose", "ai_aesthetic", "ai_aes_norm", "ai_aes_in_group",
    "ai_bg_clean", "ai_light", "ai_comp", "over", "under", "box_long", "species_ai2",
    "species_ai2_p", "species_ai2_stab", "pose_at", "ai_extra_at", "ai_extra2_at",
)


def _load_rows(con):
    con.row_factory = sqlite3.Row
    return [dict(r) for r in con.execute(
        "SELECT %s FROM photos WHERE online=1 AND status='bird' ORDER BY id" % ",".join(SCORE_INPUT_COLUMNS))]


def _summary_text(res, skipped):
    scores = np.array([x["total"] for x in res], dtype=float)
    print("后置综合评分 %s：参与 %d 张，未满足细项条件跳过 %d 张" % (
        SCORE_VERSION, len(res), skipped))
    if len(scores):
        print("  min %.1f / P10 %.1f / 中位 %.1f / 均值 %.1f / P90 %.1f / max %.1f / std %.1f" % (
            scores.min(), np.percentile(scores, 10), np.median(scores),
            scores.mean(), np.percentile(scores, 90), scores.max(), scores.std()))
        for k in WEIGHTS:
            vals = np.array([x["parts"]["dims"][k] for x in res], dtype=float)
            print("  %-14s 权重 %2.0f%%  均值 %5.1f  std %4.1f  范围 %.1f–%.1f" % (
                DIM_LABELS[k], WEIGHTS[k] * 100, vals.mean(), vals.std(), vals.min(), vals.max()))


def _print_top(res, n):
    for x in sorted(res, key=lambda x: (-x["total"], x["id"]))[:n]:
        r = x["row"]
        d = x["parts"]["dims"]
        print("  %5.1f 旧%5.1f  #%-5d %-8s 清晰%4.0f 眼姿%4.0f 美学%4.0f 技术%4.0f 主体%4.0f 物种%4.0f" % (
            x["total"], r.get("score") or 0, x["id"], (r.get("species_ai2") or "")[:8],
            d["clarity"], d["eye_pose"], d["aesthetic"], d["technical"], d["subject"], d["species_trust"]))


def main():
    ap = argparse.ArgumentParser(description="后置综合评分 v2：详细指标完成后才计算")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--dry-run", action="store_true", help="只计算/打印，不写数据库")
    ap.add_argument("--report", action="store_true", help="打印维度分布与 Top20")
    ap.add_argument("--top", type=int, default=0, help="打印新分 Top N")
    ap.add_argument("--id", type=int, default=None, help="打印某张的分数拆解，不写库")
    ap.add_argument("--json", action="store_true", help="只输出 JSON 摘要（用于程序/测试）")
    a = ap.parse_args()

    import birddb
    con = birddb.connect(a.db)
    rows = _load_rows(con)
    res, skipped = compute_all(rows)

    if a.id is not None:
        hit = next((x for x in res if x["id"] == a.id), None)
        if not hit:
            print("无此在线有鸟记录或细项不完整：%s" % a.id, file=sys.stderr)
            sys.exit(2)
        r = hit["row"]
        print("photo #%s %s  旧技术分 %.1f → 后置综合分 %.1f" % (
            a.id, r.get("species_ai2") or "—", r.get("score") or 0, hit["total"]))
        for k in WEIGHTS:
            v = hit["parts"]["dims"][k]
            print("  %-14s %5.1f × %.0f%% = %5.2f" % (DIM_LABELS[k], v, WEIGHTS[k] * 100, v * WEIGHTS[k]))
        print(json.dumps(hit["parts"]["inputs"], ensure_ascii=False, indent=1))
        con.close()
        return

    now = time.strftime("%Y-%m-%d %H:%M:%S")
    eligible_ids = {x["id"] for x in res}
    stale_ids = [r["id"] for r in rows if r["id"] not in eligible_ids]
    if not a.dry_run:
        # 先清掉所有当前在线有鸟但已不满足资格的行，避免旧 score_final 被继续当真。
        if stale_ids:
            con.executemany(
                "UPDATE photos SET score_final=NULL,score_parts=NULL,score_final_ver=NULL,score_final_at=NULL WHERE id=?",
                [(pid,) for pid in stale_ids])
        con.executemany(
            "UPDATE photos SET score_final=?,score_parts=?,score_final_ver=?,score_final_at=? WHERE id=?",
            [(x["total"], json.dumps(x["parts"], ensure_ascii=False, separators=(",", ":")),
              SCORE_VERSION, now, x["id"]) for x in res])
        con.commit()
    con.close()

    summary = {"version": SCORE_VERSION, "eligible": len(res), "skipped": skipped,
               "dry_run": bool(a.dry_run), "cleared": 0 if a.dry_run else len(stale_ids),
               "written": 0 if a.dry_run else len(res),
               "dims": {k: {"weight": WEIGHTS[k], "label": DIM_LABELS[k],
                            "mean": round(float(np.mean([x["parts"]["dims"][k] for x in res])), 2) if res else None}
                        for k in WEIGHTS}}
    if a.json:
        print(json.dumps(summary, ensure_ascii=False, indent=1))
        return
    _summary_text(res, skipped)
    if not a.dry_run:
        if stale_ids:
            print("已清理失格旧分 %d 张（score_final/score_parts/score_final_ver/score_final_at 置空）" % len(stale_ids))
        print("已写入 %d 张：score_final / score_parts / score_final_ver / score_final_at（旧 score 不变）" % len(res))
    else:
        print("[dry-run] 未写库")
    if a.report or a.top:
        print("\n=== 后置综合分 Top%d ===" % (a.top or 20))
        _print_top(res, a.top or 20)
    elif res:
        print("\n=== 前 5 张 ===")
        _print_top(res, 5)


if __name__ == "__main__":
    main()

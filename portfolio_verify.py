# -*- coding: utf-8 -*-
"""
portfolio_verify.py —— 独立复核：换裁切方式重跑三个强模型家族

为什么需要：库里已有的物种结论，是各模型在固定裁切（BirdTrace pad 0.40 /
firefly373 pad 0.30 / Birder pad 0.25）下得到的。如果结论对裁切方式敏感，
说明模型并不是「看到了关键特征」，而是裁切凑巧。

做法：对候选池里的每张照片，另外用「紧裁」(pad 0.12) 和「松裁」(pad 0.50)
各跑一遍 BirdTrace（限中国鸟种）、firefly373、Birder（两个区域模型），
统计它们在两种裁切下是否都给出同一个物种。

判定：
  稳定家族 = 该家族在紧裁与松裁下都给出目标物种
  否决     = 任一裁切下，标签空间里有目标物种的强模型给出
             「已知易混种且 p>=0.40」或「其它物种且 p>=0.60」
  通过     = 稳定家族 >= 2 且没有否决

输出 _portfolio/verify.json
"""
import os
import sys
import json
import csv
import sqlite3
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "_external", "firefly373"))

SP = os.path.join(HERE, "_external", "SuperPicky-master")
OUT = os.path.join(HERE, "_portfolio")

PADS = {"tight": 0.12, "loose": 0.50}
ALIAS = {
    "白骨顶": "白骨顶", "骨顶鸡": "白骨顶", "小鸊鷉": "小䴙䴘",
    "东亚石䳭": "东亚石䳭", "黑喉石䳭": "东亚石䳭", "黑喉石鵖": "东亚石䳭",
    "小白鹭": "白鹭", "暗绿绣眼鸟(斯氏)": "暗绿绣眼鸟",
}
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
VETO_CONF, VETO_OTHER = 0.40, 0.60


def norm(s):
    return ALIAS.get(s or "", s or "")


def load_ref():
    ref = sqlite3.connect(os.path.join(SP, "birdid", "data", "bird_reference.sqlite"))
    cls = {}
    for cid, zh in ref.execute(
            "SELECT model_class_id, chinese_simplified FROM BirdCountInfo "
            "WHERE chinese_simplified IS NOT NULL AND chinese_simplified <> '' "
            "AND model_class_id IS NOT NULL"):
        cls[int(cid)] = norm(zh)
    en2zh = {r[0].strip().lower(): norm(r[1]) for r in ref.execute(
        "SELECT english_name, chinese_simplified FROM BirdCountInfo "
        "WHERE english_name IS NOT NULL AND english_name <> '' "
        "AND chinese_simplified IS NOT NULL AND chinese_simplified <> ''")}
    ref.close()
    return cls, en2zh


def load_cn_ids():
    """eBird 中国鸟种的 class_id 集合（BirdTrace 地理先验）"""
    reg = sqlite3.connect(os.path.join(SP, "birdid", "data", "ebird_regions.db"))
    ids = [r[0] for r in reg.execute("SELECT class_id FROM region_species WHERE region='CN'")]
    reg.close()
    return ids


def frame(row, pad, size, load_preview):
    import numpy as np
    import cv2
    img = load_preview(row["path"], row["ext"] or "")
    if img is None:
        return None
    h, w = img.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in json.loads(row["box"])]
    sx, sy = w / float(row["W"] or w), h / float(row["H"] or h)
    x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), 64)
    X1 = max(0, min(int(cx - side / 2), w - side)) if w > side else 0
    Y1 = max(0, min(int(cy - side / 2), h - side)) if h > side else 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None
    return cv2.cvtColor(cv2.resize(sub, (size, size), interpolation=cv2.INTER_AREA),
                        cv2.COLOR_BGR2RGB)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="candidates.json")
    ap.add_argument("--ids", default="", help="逗号分隔的 photo_id；给出时只复核这些")
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--batch", type=int, default=8)
    args = ap.parse_args()

    import numpy as np
    import cv2
    import torch
    import birddb

    con = sqlite3.connect("file:%s?mode=ro" % os.path.join(HERE, "鸟片库.db").replace("\\", "/"),
                          uri=True)
    con.row_factory = sqlite3.Row
    cand = json.load(open(os.path.join(OUT, args.src), encoding="utf-8"))
    want = {int(i): sp for sp, ids in cand.items() for i in ids}
    if args.ids:
        only = {int(x) for x in args.ids.split(",") if x.strip()}
        want = {k: v for k, v in want.items() if k in only}
    rows = {}
    ids = sorted(want)
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        for r in con.execute("SELECT id,path,ext,box,W,H FROM photos WHERE id IN (%s)"
                             % ",".join(str(x) for x in part)):
            rows[r["id"]] = dict(r)
    con.close()

    vpath = os.path.join(OUT, "verify.json")
    res = {}
    if os.path.exists(vpath):
        res = json.load(open(vpath, encoding="utf-8"))
        res = {k: v for k, v in res.items() if "tight" in v and "loose" in v}
    todo = [i for i in ids if str(i) not in res]
    rows = {i: rows[i] for i in todo if i in rows}
    print("已有复核结果 %d 张，本轮待复核 %d 张" % (len(res), len(rows)), flush=True)

    torch.set_num_threads(args.threads)
    cls, en2zh = load_ref()
    cn_ids = load_cn_ids()

    # ---- BirdTrace ----
    import timm
    from safetensors.torch import load_file
    from timm.models.fastvit import checkpoint_filter_fn
    from timm.utils.model import reparameterize_model
    cm = json.load(open(os.path.join(SP, "birdid", "data", "birdtrace_class_map.json"),
                        encoding="utf-8"))["class_map"]
    st = load_file(os.path.join(SP, "models", "birdtrace_fastvit_ma36_10k.safetensors"),
                   device="cpu")
    st = {k[len("backbone."):] if k.startswith("backbone.") else k: v for k, v in st.items()}
    bt = timm.create_model("fastvit_ma36", pretrained=False, num_classes=len(cm))
    bt.load_state_dict(checkpoint_filter_fn(st, bt), strict=True)
    bt = reparameterize_model(bt.eval())
    cmarr = np.asarray(cm)
    csrc = np.flatnonzero(cmarr >= 0)
    n_cls = int(cmarr.max()) + 1
    cn_mask = np.zeros(n_cls, dtype=np.float32)
    for k in cn_ids:
        if 0 <= k < n_cls:
            cn_mask[k] = 1.0
    print("BirdTrace 就绪（中国先验 %d 类）" % int(cn_mask.sum()), flush=True)

    # ---- firefly373 ----
    from _BirdNet import BirdNet
    f373 = BirdNet(dims=(64, 128, 256, 512), layers=(3, 4, 6, 3))
    f373.load_state_dict(torch.load(
        os.path.join(HERE, "_external", "firefly373", "model_v1base.pth"),
        map_location="cpu", weights_only=True))
    f373.eval()
    f373_names = [norm(r["common_name"]) for r in csv.DictReader(open(
        os.path.join(HERE, "_external", "firefly373", "species_list.csv"), encoding="utf-8"))]
    f373_space = set(f373_names)
    print("firefly373 就绪", flush=True)

    # ---- Birder ----
    from birder.model_registry import registry
    bds = []
    for f, net_name in (("convnext_v2_tiny_eu-common.pt", "convnext_v2_tiny"),
                        ("davit_tiny_il-all.pt", "davit_tiny")):
        ck = torch.load(os.path.join(HERE, "_external", "birder", f),
                        map_location="cpu", weights_only=False)
        n = len(ck["class_to_idx"])
        net = registry.net_factory(net_name, num_classes=n)
        net.load_state_dict(ck["state"])
        net.eval()
        idx = {v: norm(en2zh.get(k.strip().lower(), "")) for k, v in ck["class_to_idx"].items()}
        stt = ck.get("rgb_stats") or {}
        bds.append({"net": net, "idx": idx, "space": set(idx.values()) - {""},
                    "mean": stt.get("mean", (0.485, 0.456, 0.406)),
                    "std": stt.get("std", (0.229, 0.224, 0.225)),
                    "name": f.split("_")[-1].replace(".pt", "")})
    print("Birder 就绪：%s" % "、".join("%s %d 类" % (m["name"], len(m["space"])) for m in bds),
          flush=True)

    MEAN = torch.tensor((0.485, 0.456, 0.406)).view(1, 3, 1, 1)
    STD = torch.tensor((0.229, 0.224, 0.225)).view(1, 3, 1, 1)
    bt_space = set(cls.values())

    def norm_t(fr, size, mean=MEAN, std=STD):
        x = cv2.resize(fr, (size, size), interpolation=cv2.INTER_AREA)
        a = np.ascontiguousarray(x.transpose(2, 0, 1))[None].astype(np.float32) / 255.0
        return (torch.from_numpy(a) - mean) / std

    def run_bt(fr):
        with torch.no_grad():
            o = bt(norm_t(fr, 384)).float().cpu().numpy()[0]
        p = np.exp(o - o.max())
        p = p / p.sum()
        agg = np.zeros(n_cls, dtype=np.float32)
        np.add.at(agg, cmarr[csrc], p[csrc])
        j_all = int(np.argmax(agg))
        a2 = agg * cn_mask
        s = a2.sum()
        if s > 0:
            a2 = a2 / s
        j_cn = int(np.argmax(a2))
        return {"cn": [cls.get(j_cn, "?"), round(float(a2[j_cn]), 3)],
                "all": [cls.get(j_all, "?"), round(float(agg[j_all]), 3)]}

    def run_f373(fr):
        with torch.no_grad():
            p = torch.softmax(f373(norm_t(fr, 224)), 1).cpu().numpy()[0]
        j = int(np.argmax(p))
        return {"top1": [f373_names[j], round(float(p[j]), 3)]}

    def run_bd(fr):
        out = {}
        for m in bds:
            mean = torch.tensor(m["mean"]).view(1, 3, 1, 1)
            std = torch.tensor(m["std"]).view(1, 3, 1, 1)
            with torch.no_grad():
                p = torch.softmax(m["net"](norm_t(fr, 384, mean, std)), 1).cpu().numpy()[0]
            j = int(np.argmax(p))
            out[m["name"]] = [m["idx"].get(j, ""), round(float(p[j]), 3)]
        return out

    ids = sorted(rows)
    if ids:
        with ThreadPoolExecutor(max_workers=4) as ex:
            for kind, pad in PADS.items():
                for i in range(0, len(ids), args.batch):
                    chunk = ids[i:i + args.batch]
                    frs = list(ex.map(lambda pid: frame(rows[pid], pad, 384, birddb.load_preview), chunk))
                    for pid, fr in zip(chunk, frs):
                        if fr is None:
                            continue
                        d = res.setdefault(str(pid), {"sp": want[pid]})
                        d[kind] = {"BirdTrace": run_bt(fr), "firefly373": run_f373(fr),
                                   "Birder": run_bd(fr)}
                    if (i // args.batch) % 5 == 0:
                        print("  %s %d/%d" % (kind, i + len(chunk), len(ids)), flush=True)

    # ---------------- 判定 ----------------
    n_pass = 0
    for pid, d in res.items():
        if "tight" not in d or "loose" not in d:
            continue
        sp = d["sp"]
        conf = set(CONFUSABLE.get(sp, []))
        stable, veto = [], []
        for fam, has in (("BirdTrace", sp in bt_space),
                         ("firefly373", sp in f373_space),
                         ("Birder", any(sp in m["space"] for m in bds))):
            if not has:
                continue
            ok_both = True
            for kind in PADS:
                blk = d[kind][fam]
                if fam == "BirdTrace":
                    name, p = blk["cn"]
                elif fam == "firefly373":
                    name, p = blk["top1"]
                else:
                    # 只看标签空间里有该物种的区域模型，取置信度高的
                    cands = [v for m in bds if sp in m["space"] for v in [blk[m["name"]]]]
                    name, p = max(cands, key=lambda v: v[1]) if cands else ("", 0.0)
                if name != sp:
                    ok_both = False
                    if name in conf and p >= VETO_CONF:
                        veto.append("%s/%s→%s(%.2f)" % (kind, fam, name, p))
                    elif p >= VETO_OTHER:
                        veto.append("%s/%s→%s(%.2f)" % (kind, fam, name, p))
            if ok_both:
                stable.append(fam)
        d["stable_fams"] = stable
        d["veto"] = veto
        d["pass"] = len(stable) >= 2 and not veto
        n_pass += 1 if d["pass"] else 0

    with open(os.path.join(OUT, "verify.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)

    by_sp = collections.defaultdict(lambda: [0, 0])
    for d in res.values():
        by_sp[d["sp"]][0] += 1
        by_sp[d["sp"]][1] += 1 if d["pass"] else 0
    print("\n通过 %d / %d" % (n_pass, len(res)))
    for sp, (n, k) in sorted(by_sp.items(), key=lambda kv: -kv[1][0]):
        print("  %-8s %d/%d" % (sp, k, n))
    print("\n未通过明细：")
    for pid, d in res.items():
        if not d["pass"]:
            print("  ✗ #%s %s 稳定=%s 否决=%s" % (pid, d["sp"], d["stable_fams"], d["veto"]))


if __name__ == "__main__":
    main()

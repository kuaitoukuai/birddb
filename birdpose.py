# -*- coding: utf-8 -*-
"""birdpose.py —— 鸟眼关键点 / 头部锐度 / 飞版动作识别

补的是库里缺的三件事（原来只有 tool_measurements 里零散 429 条，且只覆盖 30 张）：
    1) 鸟眼关键点   CUB-200 ResNet50 → 左眼/右眼/喙 的归一化坐标 + 可见度
    2) 头部锐度    以眼为圆心、眼喙距离×1.2 为半径做 Tenengrad，比整框锐度更贴近"眼睛实不实"
                   并按 ROI 尺寸做几何补偿（远拍小鸟的梯度密度会被系统性虚抬）
    3) 飞版动作    EfficientNet-B3 二分类，判断是否处于飞行

权重来源（不重新下载，直接用 SuperPicky 已有的）：
    _external/SuperPicky-master/models/cub200_keypoint_resnet50_slim.pth
    _external/SuperPicky-master/models/superFlier_efficientnet.pth

写库：
    photos.pose_at / pose_src / pose_kp / eye_l_vis / eye_r_vis / beak_vis
    photos.head_sharp / q_head / action / action_p / flight_p / roi_px
    同时写一条 tool_measurements（tool='birdpose'），保留完整指标

为什么头部锐度要单独算：
    q_focus 是**整框**归一化锐度，背景杂乱或鸟占框小时会虚高/虚低。
    头部锐度只算眼周，直接对应"鸟眼实不实"——拍鸟选片最核心的判据。

用法：
    python birdpose.py                   # 所有在线有鸟片，跳过已处理的
    python birdpose.py --redo            # 全部重跑
    python birdpose.py --only-new 2026-12-14
    python birdpose.py --limit 20        # 测速
"""
import os
import sys
import json
import time
import sqlite3
import argparse
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
SP = os.path.join(HERE, "_external", "SuperPicky-master")
KP_W = os.path.join(SP, "models", "cub200_keypoint_resnet50_slim.pth")
FL_W = os.path.join(SP, "models", "superFlier_efficientnet.pth")

KP_SIZE = 416
FL_SIZE = 384
VIS_THRESHOLD = 0.3
RADIUS_MULT = 1.2
NO_BEAK_RADIUS_RATIO = 0.15
LOW_VIS_PENALTY = 0.8
# 尺寸补偿：Tenengrad 是梯度密度，ROI 越小越虚高。实测 raw ∝ s^-0.641
SIZE_COMP_K = 87.4
SIZE_COMP_REF = 300.0
MEAN = (0.485, 0.456, 0.406)
STD = (0.229, 0.224, 0.225)


def build_keypoint_model():
    import torch
    import torch.nn as nn
    import torchvision.models as models

    class PartLocalizer(nn.Module):
        def __init__(self, num_parts=3, hidden_dim=512, dropout=0.2):
            super().__init__()
            self.num_parts = num_parts
            self.backbone = models.resnet50(weights=None)
            in_features = self.backbone.fc.in_features
            self.backbone.fc = nn.Identity()
            self.head = nn.Sequential(
                nn.Linear(in_features, hidden_dim), nn.BatchNorm1d(hidden_dim), nn.ReLU(),
                nn.Dropout(dropout), nn.Linear(hidden_dim, hidden_dim // 2),
                nn.BatchNorm1d(hidden_dim // 2), nn.ReLU(), nn.Dropout(dropout))
            self.coord_head = nn.Linear(hidden_dim // 2, num_parts * 2)
            self.vis_head = nn.Linear(hidden_dim // 2, num_parts)

        def forward(self, x):
            import torch as _t
            f = self.head(self.backbone(x))
            return (_t.sigmoid(self.coord_head(f)).view(-1, self.num_parts, 2),
                    _t.sigmoid(self.vis_head(f)))

    m = PartLocalizer()
    ck = torch.load(KP_W, map_location="cpu", weights_only=True)
    m.load_state_dict(ck["model_state_dict"] if isinstance(ck, dict) and "model_state_dict" in ck else ck)
    return m.eval()


def build_flight_model():
    import torch
    import torch.nn as nn
    import torchvision.models as models
    m = models.efficientnet_b3(weights=None)
    inf = m.classifier[1].in_features
    m.classifier = nn.Sequential(nn.Dropout(0.2), nn.Linear(inf, 1), nn.Sigmoid())
    m.load_state_dict(torch.load(FL_W, map_location="cpu", weights_only=True))
    return m.eval()


def tenengrad(rgb, mask=None):
    """Tenengrad 梯度密度。有 mask 时只在 mask 内取均值（不是整图平均后稀释）。"""
    import numpy as np
    import cv2
    g = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    m = cv2.add(cv2.multiply(gx, gx), cv2.multiply(gy, gy))
    if mask is not None:
        mu8 = mask.astype(np.uint8, copy=False)
        if cv2.countNonZero(mu8) == 0:
            return 0.0
        return float(cv2.mean(m, mask=mu8)[0])
    return float(np.mean(m))


# 对数归一化参数（与 SuperPicky V4.0 一致：锐利照片 raw 约 800-2000）
SHARP_MIN = 100.0
SHARP_MAX = 154016.0


def norm_sharp(raw):
    """raw 梯度均值 → 0-1000 分（对数归一化）"""
    import math
    if raw is None or raw <= SHARP_MIN:
        return 0.0
    if raw >= SHARP_MAX:
        return 1000.0
    return (math.log(raw) - math.log(SHARP_MIN)) / (math.log(SHARP_MAX) - math.log(SHARP_MIN)) * 1000.0


def size_comp(roi_px, score):
    """按 ROI 尺寸做几何补偿（对 0-1000 分扣分），只减不加"""
    import math
    if not roi_px or roi_px <= 0:
        return score
    if roi_px >= SIZE_COMP_REF:
        return score
    return max(0.0, score - SIZE_COMP_K * math.log(SIZE_COMP_REF / float(roi_px)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--only-new", default="", metavar="DATE")
    ap.add_argument("--min-score", type=float, default=None)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--no-flight", action="store_true", help="跳过飞版检测（省一半时间）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    import numpy as np
    import torch
    import cv2
    from PIL import Image
    from torchvision import transforms
    sys.path.insert(0, HERE)
    import birddb
    # 注入模块级，供线程池里的 work() 使用
    globals()["np"] = np
    globals()["torch"] = torch
    globals()["cv2"] = cv2
    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    add = {"pose_at": "TEXT", "pose_src": "TEXT", "pose_kp": "TEXT",
           "eye_l_vis": "REAL", "eye_r_vis": "REAL", "beak_vis": "REAL",
           "head_sharp": "REAL", "q_head": "REAL", "roi_px": "REAL",
           "action": "TEXT", "action_p": "REAL", "flight_p": "REAL"}
    for c, t in add.items():
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    q = """SELECT id,path,name,ext,box,W,H,box_long FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if args.min_score is not None:
        q += " AND score >= %f" % args.min_score
    if args.only_new:
        q += " AND processed_at > '%s'" % args.only_new.replace("'", "")
    if not args.redo:
        q += " AND IFNULL(pose_at,'')=''"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if args.limit:
        rows = rows[:args.limit]
    print("待处理 %d 张（鸟眼关键点 + 头部锐度%s）" % (len(rows), "" if args.no_flight else " + 飞版动作"))
    if not rows or args.dry_run:
        con.close()
        return

    torch.set_num_threads(args.threads)
    t0 = time.time()
    kp = build_keypoint_model()
    fl = None if args.no_flight else build_flight_model()
    print("模型就绪 %.1fs" % (time.time() - t0))

    kp_tf = transforms.Compose([transforms.Resize((KP_SIZE, KP_SIZE)), transforms.ToTensor(),
                                transforms.Normalize(MEAN, STD)])
    fl_tf = transforms.Compose([transforms.Resize((FL_SIZE, FL_SIZE)), transforms.ToTensor(),
                                transforms.Normalize(MEAN, STD)])

    def load_crop(r):
        img = birddb.load_preview(r["path"], r["ext"] or "")
        if img is None:
            return None
        h, w = img.shape[:2]
        try:
            x1, y1, x2, y2 = [float(v) for v in json.loads(r["box"])]
        except Exception:
            return None
        sx, sy = w / float(r["W"] or w), h / float(r["H"] or h)
        x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
        d = 0.10 * max(x2 - x1, y2 - y1)
        X1, Y1 = max(0, int(x1 - d)), max(0, int(y1 - d))
        X2, Y2 = min(w, int(x2 + d)), min(h, int(y2 + d))
        if X2 - X1 < 24 or Y2 - Y1 < 24:
            return None
        return cv2.cvtColor(img[Y1:Y2, X1:X2], cv2.COLOR_BGR2RGB)

    def work(r):
        try:
            im = load_crop(r)
            if im is None:
                return r["id"], None, "crop fail"
            h, w = im.shape[:2]
            roi = max(w, h)
            with torch.inference_mode():
                co, vi = kp(kp_tf(Image.fromarray(im)).unsqueeze(0))
            co = co[0].numpy()
            vi = vi[0].numpy()
            le, re_, bk = co[0], co[1], co[2]
            lv, rv, bv = float(vi[0]), float(vi[1]), float(vi[2])

            # 取可见度更高的眼；喙可见用眼喙距离定半径，否则用框比例
            eye = le if lv >= rv else re_
            eye_px = (int(eye[0] * w), int(eye[1] * h))
            beak_px = (int(bk[0] * w), int(bk[1] * h))
            if bv >= VIS_THRESHOLD:
                radius = int(np.hypot(eye_px[0] - beak_px[0], eye_px[1] - beak_px[1]) * RADIUS_MULT)
            else:
                radius = int(roi * NO_BEAK_RADIUS_RATIO)
            radius = max(10, min(radius, min(w, h) // 2))
            mask = np.zeros((h, w), np.uint8)
            cv2.circle(mask, eye_px, radius, 255, -1)
            raw = tenengrad(im, mask)
            if lv < VIS_THRESHOLD and rv < VIS_THRESHOLD:
                raw *= LOW_VIS_PENALTY
            head_sharp = size_comp(roi, norm_sharp(raw))

            flight_p = None
            action, action_p = "未知", None
            if fl is not None:
                with torch.inference_mode():
                    flight_p = float(fl(fl_tf(Image.fromarray(im)).unsqueeze(0))[0][0])
                if flight_p >= 0.5:
                    action, action_p = "飞行", flight_p
                else:
                    action, action_p = "停歇", 1.0 - flight_p

            kp_json = json.dumps({
                "left_eye": [round(float(le[0]), 4), round(float(le[1]), 4)],
                "right_eye": [round(float(re_[0]), 4), round(float(re_[1]), 4)],
                "beak": [round(float(bk[0]), 4), round(float(bk[1]), 4)],
                "vis": {"l": round(lv, 3), "r": round(rv, 3), "beak": round(bv, 3)},
                "radius_px": radius, "roi_px": roi,
                "head_raw": round(raw, 2),
            }, ensure_ascii=False)
            return r["id"], (lv, rv, bv, raw, head_sharp, kp_json, roi, action, action_p, flight_p), None
        except Exception as e:
            return r["id"], None, "%s: %s" % (type(e).__name__, e)

    done = err = 0
    t1 = time.time()
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    # 建/取 birdpose 运行记录
    cur = con.execute("""INSERT INTO tool_runs(tool,version,started,params,note)
                         VALUES('birdpose','v1 CUB200+B3',?,?,?)""",
                      (now, json.dumps({"kp": "cub200_resnet50", "flight": not args.no_flight},
                                       ensure_ascii=False), "鸟眼关键点+头部锐度+飞版"))
    run_id = cur.lastrowid
    con.commit()

    with ThreadPoolExecutor(max_workers=4) as ex:
        for i in range(0, len(rows), args.batch):
            chunk = rows[i:i + args.batch]
            out = list(ex.map(work, chunk))
            ups, tms = [], []
            for pid, v, e in out:
                if v is None:
                    err += 1
                    if err <= 5:
                        print("  ! %s" % e, flush=True)
                    continue
                lv, rv, bv, raw, hs, kp_json, roi, action, action_p, flight_p = v
                ups.append((now, "cub200+flier", kp_json, lv, rv, bv, raw, hs, roi,
                            action, action_p, flight_p, pid))
                tms.append((pid, run_id, "birdpose", hs, action, flight_p, kp_json, now))
                done += 1
            con.executemany("""UPDATE photos SET pose_at=?,pose_src=?,pose_kp=?,
                               eye_l_vis=?,eye_r_vis=?,beak_vis=?,head_sharp=?,q_head=?,
                               roi_px=?,action=?,action_p=?,flight_p=? WHERE id=?""", ups)
            con.executemany("""INSERT OR REPLACE INTO tool_measurements
                (photo_id,run_id,tool,quality,q_eye,eye_metrics,keypoints,
                 quality_label,flight,created_at)
                VALUES(?,?,'birdpose',?,?,?,?,?,?,?)""",
                            [(p, rid, hs, hs, kj, kj, ac, (1 if (fp or 0) >= 0.5 else 0), ts)
                             for (p, rid, _t, hs, ac, fp, kj, ts) in tms])
            con.commit()
            if (i // args.batch) % 20 == 0:
                el = time.time() - t1
                rate = done / el if el else 0
                eta = (len(rows) - done - err) / rate / 60 if rate else 0
                print("  %d/%d  完成 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                      % (i + len(chunk), len(rows), done, err, rate, eta), flush=True)

    con.execute("""UPDATE tool_runs SET finished=?,n_images=?,n_ok=?,note=? WHERE id=?""",
                (time.strftime("%Y-%m-%d %H:%M:%S"), len(rows), done,
                 "鸟眼+头部锐度+飞版 完成 %d 失败 %d" % (done, err), run_id))
    con.commit()
    print("完成：处理 %d，失败 %d，用时 %.1f 分钟" % (done, err, (time.time() - t1) / 60))

    print("\n=== 飞版分布 ===")
    for r in con.execute("""SELECT action, COUNT(*) n FROM photos
                            WHERE IFNULL(action,'')<>'' GROUP BY action ORDER BY n DESC"""):
        print("  %-8s %4d" % (r["action"], r["n"]))
    print("\n=== 鸟眼可见度分布（双眼都可见 = 好片）===")
    for lab, cond in (("双眼可见", "eye_l_vis>=0.3 AND eye_r_vis>=0.3"),
                      ("单眼可见", "(eye_l_vis>=0.3 AND eye_r_vis<0.3) OR (eye_l_vis<0.3 AND eye_r_vis>=0.3)"),
                      ("双眼不可见", "eye_l_vis<0.3 AND eye_r_vis<0.3")):
        n = con.execute("SELECT COUNT(*) FROM photos WHERE IFNULL(pose_at,'')<>'' AND " + cond).fetchone()[0]
        print("  %-10s %4d" % (lab, n))
    print("\n=== 头部锐度分布 ===")
    for lo, hi in ((0, 20), (20, 50), (50, 100), (100, 200), (200, 1e9)):
        n = con.execute("""SELECT COUNT(*) FROM photos WHERE q_head IS NOT NULL
                           AND q_head>=? AND q_head<?""", (lo, hi)).fetchone()[0]
        print("  %6.0f-%-8.0f %4d" % (lo, min(hi, 99999), n))
    con.close()


if __name__ == "__main__":
    main()

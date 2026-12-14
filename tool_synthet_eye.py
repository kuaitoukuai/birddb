# -*- coding: utf-8 -*-
"""synthet/eye-pose-v0 鸟眼局部锐度实测（精简复现 PIPELINE.md）。
6 点 YOLO-pose → 原生分辨率裁眼 → Laplacian/Tenengrad/对比度/噪声惩罚 → 0-4 级。
结果写 tool_measurements，回填 photos.q_eye，不碰 q_focus。
"""
import os, sys, json, time, argparse, datetime
import numpy as np
import cv2

sys.stdout.reconfigure(encoding='utf-8')
BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
import birddb
from birddb import load_preview, RAW_EXT

W = os.path.join(BASE, "_external", "synthet_eye", "eye_pose_v0.pt")
DB = os.path.join(BASE, "鸟片库.db")
KPT = ["beak", "left_eye", "right_eye", "head_top", "left_shoulder", "right_shoulder"]


def eye_metrics(gray):
    """按 synthet heuristics.py 的经典指标"""
    arr = gray.astype(np.float64)
    lap = float(cv2.Laplacian(arr, cv2.CV_64F).var())
    gx = cv2.Sobel(arr, cv2.CV_64F, 1, 0, ksize=3)
    gy = cv2.Sobel(arr, cv2.CV_64F, 0, 1, ksize=3)
    edge = float(np.hypot(gx, gy).mean())
    clarity = float(arr.std())
    # Immerkaer 噪声估计（32px 块 10 分位）
    k = np.array([[1., -2., 1.], [-2., 4., -2., ], [1., -2., 1.]])
    try:
        noise = np.abs(cv2.filter2D(arr, -1, k / 4.0)) / 6.0
        h, w = arr.shape
        sig = []
        for y in range(0, h - 31, 32):
            for x in range(0, w - 31, 32):
                sig.append(noise[y:y+32, x:x+32].std())
        sigma = float(np.percentile(sig, 10)) if sig else 0.0
    except Exception:
        sigma = 0.0
    sharp = float(np.clip(lap / 1000.0, 0, 1))
    return {"sharpness": round(sharp, 4), "clarity": round(min(1.0, clarity / 64.0), 4),
            "edge": round(min(1.0, edge / 80.0), 4), "noise_penalty": round(sigma, 3),
            "lap_var": round(lap, 2), "sigma": round(sigma, 3)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=80)
    ap.add_argument("--run-id", type=int, default=0)
    ap.add_argument("--score-min", type=float, default=80)
    ap.add_argument("--min-box", type=int, default=200)
    args = ap.parse_args()

    from ultralytics import YOLO
    torch_ok = True
    try:
        import torch
        torch.set_num_threads(4)
    except Exception:
        torch_ok = False
    model = YOLO(W)
    print("鸟眼 pose 模型加载完成（CPU）")

    c = birddb.connect(DB)
    if not args.run_id:
        cur = c.execute("""INSERT INTO tool_runs(tool,version,started,params,note)
                           VALUES('synthet_eye','eye-pose-v0',datetime('now'),?,?)""",
                        (json.dumps({"score_min": args.score_min, "min_box": args.min_box}),
                         "6 点鸟眼局部锐度，CPU"))
        c.commit()
        run_id = cur.lastrowid
    else:
        run_id = args.run_id

    rows = list(c.execute("""SELECT id,name,path,box,score FROM photos
                             WHERE online=1 AND status='bird' AND score>=?
                               AND box IS NOT NULL ORDER BY score DESC LIMIT ?""",
                          (args.score_min, args.limit)))
    print("待推理 %d 张" % len(rows))

    t0 = time.time()
    n = 0
    for r in rows:
        try:
            img = load_preview(r["path"], os.path.splitext(r["name"])[1].lower())
            if img is None:
                continue
            res = model.predict(img, imgsz=640, conf=0.25, verbose=False, device="cpu")[0]
            if res.keypoints is None or len(res.keypoints) == 0:
                continue
            kp = res.keypoints.xy[0].cpu().numpy()
            kpc = res.keypoints.conf[0].cpu().numpy()
            # 选置信最高实例
            best = 0
            if res.boxes is not None and len(res.boxes):
                best = int(res.boxes.conf.argmax())
            kp = res.keypoints.xy[best].cpu().numpy()
            kpc = res.keypoints.conf[best].cpu().numpy()
            H, W0 = img.shape[:2]
            # 头宽 = beak 到 head_top 距离
            d = float(np.linalg.norm(kp[0] - kp[3]))
            crop_px = int(np.clip(d * 0.6, 12, 300))
            eyes = []
            for idx, side in [(1, "left"), (2, "right")]:
                if kpc[idx] < 0.25:
                    continue
                x, y = kp[idx]
                x1, y1 = int(x - crop_px/2), int(y - crop_px/2)
                x2, y2 = int(x + crop_px/2), int(y + crop_px/2)
                if x2 - x1 < 12 or y2 - y1 < 12:
                    continue
                g = cv2.cvtColor(img[max(0,y1):min(H,y2), max(0,x1):min(W0,x2)], cv2.COLOR_BGR2GRAY)
                m = eye_metrics(g)
                m["side"] = side
                m["conf"] = round(float(kpc[idx]), 3)
                eyes.append(m)
            if not eyes:
                continue
            eye = max(eyes, key=lambda e: e["sharpness"] * 0.5 + e["clarity"] * 0.3 + e["edge"] * 0.2)
            score = eye["sharpness"] * 0.5 + eye["clarity"] * 0.3 + eye["edge"] * 0.2
            grade = 4 if score >= .85 else 3 if score >= .65 else 2 if score >= .45 else 1 if score >= .20 else 0
            raw = {"name": r["name"], "keypoints": [[round(float(x),1), round(float(y),1), round(float(cf),3)]
                    for (x,y), cf in zip(kp, kpc)], "eyes": eyes}
            now = datetime.datetime.now().isoformat(timespec="seconds")
            c.execute("""INSERT OR REPLACE INTO tool_measurements
                (photo_id,run_id,tool,q_eye,q_eye_grade,eye_metrics,keypoints,raw,created_at)
                VALUES(?,?,'synthet_eye',?,?,?,?,?,?)""",
                      (r["id"], run_id, round(score,4), grade,
                       json.dumps(eyes, ensure_ascii=False),
                       json.dumps([KPT, raw["keypoints"]], ensure_ascii=False),
                       json.dumps(raw, ensure_ascii=False), now))
            n += 1
            if n % 10 == 0:
                c.commit()
                print("  %d/%d %.0fs" % (n, len(rows), time.time()-t0), flush=True)
        except Exception as e:
            continue
    c.commit()
    c.execute("UPDATE tool_runs SET finished=datetime('now'), n_images=?, n_ok=?, note=? WHERE id=?",
              (len(rows), n, "鸟眼 pose 评分，用时 %.0fs" % (time.time()-t0), run_id))
    c.execute("""UPDATE photos SET q_eye=(SELECT q_eye FROM tool_measurements m
                 WHERE m.photo_id=photos.id AND m.run_id=?), q_eye_src='synthet_eye'
                 WHERE id IN (SELECT photo_id FROM tool_measurements WHERE run_id=?)""", (run_id, run_id))
    c.commit()
    print("\n完成 %d 张，用时 %.0fs" % (n, time.time()-t0))
    for x in c.execute("""SELECT q_eye_grade, COUNT(*) n FROM tool_measurements WHERE run_id=? GROUP BY 1""", (run_id,)):
        print("  等级 %d: %d 张" % (x["q_eye_grade"], x["n"]))
    c.close()


if __name__ == "__main__":
    main()

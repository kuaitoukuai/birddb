# -*- coding: utf-8 -*-
"""对库内所有在线鸟片做 CLIP 物种识别，写回 photos.species_ai / species_p / species_top3

用法：
    python species.py                 # 全量（跳过已识别的）
    python species.py --limit 50      # 只跑 50 张（测速）
    python species.py --redo          # 全部重跑
"""
import os, sys, json, time, sqlite3, argparse
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import cv2
import torch
from PIL import Image
from transformers import CLIPModel, CLIPProcessor

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")
MODELS = {
    "b32": r"C:\Users\admin\.cache\modelscope\models\openai-mirror--clip-vit-base-patch32\snapshots\master",
    "l14": r"C:\Users\admin\.cache\modelscope\models\AI-ModelScope--clip-vit-large-patch14-336\snapshots\master",
}

# 华南常见种（含水鸟/林鸟/猛禽），中文名做输出
SPECIES = [
    ("Chinese Pond Heron", "池鹭"), ("Little Egret", "白鹭"), ("Great Egret", "大白鹭"),
    ("Intermediate Egret", "中白鹭"), ("Grey Heron", "苍鹭"), ("Purple Heron", "草鹭"),
    ("Black-crowned Night Heron", "夜鹭"), ("Striated Heron", "绿鹭"),
    ("Yellow Bittern", "黄苇鳽"), ("Cinnamon Bittern", "栗苇鳽"),
    ("Little Grebe", "小鸊鷉"), ("Common Moorhen", "黑水鸡"),
    ("White-breasted Waterhen", "白胸苦恶鸟"), ("Common Snipe", "扇尾沙锥"),
    ("Wood Sandpiper", "林鹬"), ("Common Sandpiper", "矶鹬"),
    ("Common Kingfisher", "普通翠鸟"), ("White-throated Kingfisher", "白胸翡翠"),
    ("Spotted Dove", "珠颈斑鸠"), ("Oriental Turtle Dove", "山斑鸠"),
    ("White Wagtail", "白鹡鸰"), ("Grey Wagtail", "灰鹡鸰"),
    ("Olive-backed Pipit", "树鹨"), ("Barn Swallow", "家燕"),
    ("Light-vented Bulbul", "白头鹎"), ("Red-whiskered Bulbul", "红耳鹎"),
    ("Sooty-headed Bulbul", "白喉红臀鹎"), ("Chinese Blackbird", "乌鸫"),
    ("Oriental Magpie-Robin", "鹊鸲"), ("Daurian Redstart", "北红尾鸲"),
    ("Plumbeous Water Redstart", "红尾水鸲"), ("Long-tailed Shrike", "棕背伯劳"),
    ("Black-collared Starling", "黑领椋鸟"), ("Crested Myna", "八哥"),
    ("Red-billed Starling", "丝光椋鸟"), ("White-cheeked Starling", "灰椋鸟"),
    ("Oriental Magpie", "喜鹊"), ("Azure-winged Magpie", "灰喜鹊"),
    ("Red-billed Blue Magpie", "红嘴蓝鹊"), ("Greater Coucal", "褐翅鸦鹃"),
    ("Japanese Tit", "远东山雀"), ("Common Tailorbird", "长尾缝叶莺"),
    ("Yellow-bellied Prinia", "黄腹山鹪莺"), ("Plain Prinia", "纯色山鹪莺"),
    ("Siberian Stonechat", "黑喉石䳭"), ("Eurasian Tree Sparrow", "树麻雀"),
    ("Oriental Greenfinch", "金翅雀"), ("Eurasian Hoopoe", "戴胜"),
    ("Yellow-browed Warbler", "黄眉柳莺"), ("Dusky Warbler", "褐柳莺"),
    ("Taiga Flycatcher", "红喉姬鹟"), ("Black-faced Bunting", "灰头鹀"),
    ("Japanese White-eye", "暗绿绣眼鸟"), ("Swinhoe's White-eye", "暗绿绣眼鸟(斯氏)"),
    ("Black Kite", "黑鸢"), ("Crested Goshawk", "凤头鹰"), ("Common Buzzard", "普通鵟"),
    ("White-breasted Kingfisher", "白胸翡翠"),
]
# 兜底类：认不出具体种时用它接住
FALLBACK = ("a bird", "鸟类(未细分)")

def _feat(o):
    """transformers 5.x 的 get_*_features 返回 BaseModelOutputWithPooling"""
    if isinstance(o, torch.Tensor):
        return o
    if getattr(o, "pooler_output", None) is not None:
        return o.pooler_output
    return o.last_hidden_state[:, 0]


LABELS = [en for en, zh in SPECIES] + [FALLBACK[0]]
ZH = [zh for en, zh in SPECIES] + [FALLBACK[1]]


def load_crop(path, box, ext, W, H):
    """裁出鸟框（外扩 12%），返回 RGB PIL。RAW 用内嵌 JPEG，快 7 倍。"""
    if ext == ".cr2":
        import rawpy
        with rawpy.imread(path) as rw:
            th = rw.extract_thumb()
        if th.format == rawpy.ThumbFormat.JPEG:
            img = cv2.imdecode(np.frombuffer(th.data, np.uint8), cv2.IMREAD_COLOR)
        else:
            img = cv2.cvtColor(th.data, cv2.COLOR_RGB2BGR)
    else:
        img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("decode failed")
    h, w = img.shape[:2]
    sx, sy = w / float(W or w), h / float(H or h)
    x1, y1, x2, y2 = [float(v) for v in box]
    x1, x2 = x1 * sx, x2 * sx
    y1, y2 = y1 * sy, y2 * sy
    bw, bh = x2 - x1, y2 - y1
    pad = int(0.12 * max(bw, bh))
    x1, y1 = max(0, int(x1) - pad), max(0, int(y1) - pad)
    x2, y2 = min(w, int(x2) + pad), min(h, int(y2) + pad)
    if x2 - x1 < 8 or y2 - y1 < 8:
        raise ValueError("box too small")
    c = img[y1:y2, x1:x2]
    return Image.fromarray(cv2.cvtColor(c, cv2.COLOR_BGR2RGB))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=DB)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--redo", action="store_true", help="重跑已识别的")
    ap.add_argument("--model", default="b32", choices=list(MODELS), help="b32 快 / l14 准")
    ap.add_argument("--min-score", type=float, default=None, help="只跑总分 >= 此值的")
    ap.add_argument("--out-col", default="", help="写到独立列（如 species_l14），默认写 species_ai")
    ap.add_argument("--only-new", default="", metavar="DATE",
                    help="只处理 processed_at > DATE 的新批次（如 2026-12-14）")
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--threads", type=int, default=6)
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=60)
    con.row_factory = sqlite3.Row

    # --out-col 支持写独立列，绝不覆盖 species_ai（追溯数据）
    out_col = args.out_col or "species_ai"
    if out_col not in ("species_ai", "species_ai2", "species_l14", "species_alt"):
        print("! 非法列名 %s（只允许 species_ai / species_ai2 / species_l14 / species_alt）" % out_col)
        sys.exit(2)
    p_col = "species_p" if out_col == "species_ai" else out_col + "_p"
    t3_col = "species_top3" if out_col == "species_ai" else out_col + "_top3"
    at_col = "species_at" if out_col == "species_ai" else out_col + "_at"
    for col in (out_col, p_col, t3_col, at_col):
        if col not in {r[1] for r in con.execute("PRAGMA table_info(photos)")}:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" %
                        (col, "TEXT" if col in (out_col, t3_col, at_col) else "REAL"))
    con.commit()

    q = """SELECT id,path,name,dir,ext,box,W,H FROM photos
           WHERE online=1 AND status='bird' AND box IS NOT NULL"""
    if args.min_score is not None:
        q += " AND score >= %f" % args.min_score
    if args.only_new:
        q += " AND processed_at > '%s'" % args.only_new.replace("'", "")
    if not args.redo:
        q += " AND (%s IS NULL OR %s='')" % (out_col, out_col)
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if args.limit:
        rows = rows[:args.limit]
    total = len(rows)
    print("待识别 %d 张" % total)
    if not total:
        return

    # RAW+JPG 同名时优先读 JPG（快）
    bystem = {}
    for r in rows:
        bystem.setdefault(os.path.splitext(r["name"])[0], []).append(r)
    jpgmap = {}
    for stem, grp in bystem.items():
        jp = [x for x in grp if x["ext"] in (".jpg", ".jpeg")]
        if jp:
            for x in grp:
                jpgmap[x["id"]] = jp[0]["path"]

    torch.set_num_threads(args.threads)
    dev = "cpu"
    t0 = time.time()
    MP = MODELS[args.model]
    print("模型 %s" % args.model)
    model = CLIPModel.from_pretrained(MP).to(dev).eval()
    proc = CLIPProcessor.from_pretrained(MP)
    with torch.no_grad():
        tin = proc(text=LABELS, return_tensors="pt", padding=True).to(dev)
        tf = _feat(model.get_text_features(**tin))
        tf = tf / tf.norm(dim=-1, keepdim=True)
    print("模型就绪 %.1fs" % (time.time() - t0))

    def fetch(r):
        p = jpgmap.get(r["id"], r["path"])
        ext = os.path.splitext(p)[1].lower()
        try:
            return r["id"], load_crop(p, json.loads(r["box"]), ext, r["W"], r["H"]), None
        except Exception as e:
            return r["id"], None, str(e)

    done = err = 0
    t1 = time.time()
    with ThreadPoolExecutor(max_workers=4) as ex:
        for i in range(0, total, args.batch):
            chunk = rows[i:i + args.batch]
            out = list(ex.map(fetch, chunk))
            imgs, keep = [], []
            for pid, img, e in out:
                if img is not None:
                    imgs.append(img)
                    keep.append(pid)
                else:
                    err += 1
                    con.execute("UPDATE photos SET %s='识别失败', %s=? WHERE id=?" % (out_col, at_col),
                                (time.strftime("%Y-%m-%d %H:%M:%S"), pid))
            if imgs:
                with torch.no_grad():
                    pin = proc(images=imgs, return_tensors="pt").to(dev)
                    fe = _feat(model.get_image_features(**pin))
                    fe = fe / fe.norm(dim=-1, keepdim=True)
                    sim = (fe @ tf.transpose(-2, -1)).cpu().numpy()
                upd = []
                now = time.strftime("%Y-%m-%d %H:%M:%S")
                for pid, s in zip(keep, sim):
                    p = np.exp(s * 100.0)
                    p = p / p.sum()
                    order = np.argsort(-p)
                    top1, top2 = order[0], order[1]
                    top3 = [{"zh": ZH[j], "p": round(float(p[j]), 4)} for j in order[:3]]
                    upd.append((ZH[top1], round(float(p[top1]), 4),
                                json.dumps(top3, ensure_ascii=False), now, pid))
                con.executemany("UPDATE photos SET %s=?, %s=?, %s=?, %s=? WHERE id=?" %
                                (out_col, p_col, t3_col, at_col), upd)
                done += len(upd)
            con.commit()
            if (i // args.batch) % 20 == 0:
                el = time.time() - t1
                rate = done / el if el else 0
                eta = (total - done) / rate / 60 if rate else 0
                print("  %d/%d  已完成 %d  错误 %d  %.2f 张/s  剩余 %.1f 分钟"
                      % (i + len(chunk), total, done, err, rate, eta), flush=True)

    print("完成：识别 %d，失败 %d，用时 %.1f 分钟" % (done, err, (time.time() - t1) / 60))
    con.close()


if __name__ == "__main__":
    main()

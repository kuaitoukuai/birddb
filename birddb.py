# -*- coding: utf-8 -*-
"""
birddb.py —— 鸟片数据库（单文件 SQLite）

一次建库，之后所有照片只处理一次；再导入新卡只跑增量。

用法：
    python birddb.py init
    python birddb.py import  I:/DCIM/102EOS5D  --jobs 8
    python birddb.py import  D:/照片/2026-12-15  --jobs 8 --recursive
    python birddb.py stats
    python birddb.py export  --ratio 0.10 --out ./精华_20261215
    python birddb.py sql     "select name,score from v_bird order by score desc limit 20"
    python birddb.py label   labels.csv

阶段（每步幂等，可单独重跑）：
    scan     扫描文件入库（秒级，只写 path/size/mtime）
    process  抽预览 → YOLO 检测 → 质量指标（耗 CPU，可中断续跑）
    group    按拍摄时间重新连拍分组
    score    重算旧技术分 v1（只看早期质量字段；真正的后置综合分见 final_score.py）
"""
import os
import sys
import json
import time
import math
import sqlite3
import argparse
import hashlib
import shutil
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

from _version import VERSION as __version__, SCHEMA_VERSION, SCHEMA_HISTORY
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB = os.path.join(HERE, "鸟片库.db")
MODEL = r"C:\Users\admin\.cache\modelscope\models\AI-ModelScope--YOLO11\snapshots\master\yolo11n.pt"
MODEL_X = r"C:\Users\admin\.cache\modelscope\models\AI-ModelScope--YOLO11\snapshots\master\yolo11x.pt"

RAW_EXT = {".cr2", ".cr3", ".nef", ".arw", ".dng", ".raf", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".erf"}
IMG_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
ALL_EXT = RAW_EXT | IMG_EXT

# ============================== 表结构 ==============================

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS imports (
    id          INTEGER PRIMARY KEY,
    src         TEXT,
    started     TEXT,
    finished    TEXT,
    n_seen      INTEGER DEFAULT 0,
    n_new       INTEGER DEFAULT 0,
    n_bird      INTEGER DEFAULT 0,
    n_fail      INTEGER DEFAULT 0,
    note        TEXT
);

CREATE TABLE IF NOT EXISTS groups (
    id      INTEGER PRIMARY KEY,
    dir     TEXT,
    t0      TEXT,
    t1      TEXT,
    n       INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS photos (
    id          INTEGER PRIMARY KEY,
    path        TEXT UNIQUE NOT NULL,
    dir         TEXT,
    name        TEXT,
    ext         TEXT,
    size        INTEGER,
    mtime       REAL,
    -- EXIF
    shot_at     TEXT,
    shot_date   TEXT GENERATED ALWAYS AS (substr(shot_at,1,10)) STORED,
    iso         REAL,
    fnum        REAL,                     -- 光圈 F 值
    focal       REAL,                     -- 焦距 mm
    shutter     TEXT,                     -- 快门原样 '1/2000'
    shutter_s   REAL,                     -- 快门秒数（可排序/可平均）
    lens        TEXT,                     -- 镜头型号
    camera      TEXT,                     -- 机身型号
    ev          REAL,                     -- 曝光补偿
    meter       TEXT,                     -- 测光模式
    wb          TEXT,                     -- 白平衡
    prog        TEXT,                     -- 曝光模式 Manual/Aperture priority…
    body_sn     TEXT,                     -- 机身序列号（区分多机身）
    -- 外部工具汇总（各工具完整原始输出在 tool_measurements 表）
    q_eye       REAL,                     -- 鸟眼局部锐度（synthet/SuperPicky/PlumeLens）
    q_eye_src   TEXT,                     -- 来源工具名
    species_alt TEXT,                     -- 第二意见物种（Firefly-ZJ 等）
    species_alt_p REAL,
    species_alt_src TEXT,
    -- 尺寸
    W           INTEGER,
    H           INTEGER,
    -- 检测
    status      TEXT DEFAULT 'pending',   -- pending | bird | nobird | failed
    n_bird      INTEGER DEFAULT 0,
    conf        REAL,
    box         TEXT,                     -- JSON [x1,y1,x2,y2] 最优框
    box_long    REAL,
    box_frac    REAL,
    -- 质量
    q_focus     REAL,
    q_lap       REAL,
    roi_std     REAL,
    center_ratio REAL,
    over        REAL,
    under       REAL,
    -- 结果
    group_id    INTEGER,
    score       REAL,                     -- 旧技术分 v1（L2：对焦/占比/检测置信/曝光）
    score_final REAL,                     -- 后置综合分 v2（L7：全部细项完成后；final_score.py）
    score_parts TEXT,                     -- v2 拆解 JSON：6 维分数/权重/输入
    score_final_ver TEXT,                 -- 评分版本（late-fusion-v1）
    score_final_at TEXT,                  -- 重算时间
    err         TEXT,
    online      INTEGER DEFAULT 1,   -- 1 源文件在 / 0 已失效（换卡、删除、搬移）
    last_seen   TEXT,
    import_id   INTEGER,
    created_at  TEXT,
    processed_at TEXT
);

CREATE TABLE IF NOT EXISTS detections (
    id       INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    conf     REAL,
    x1 REAL, y1 REAL, x2 REAL, y2 REAL,
    box_long REAL,
    box_frac REAL,
    ok       INTEGER
);

CREATE TABLE IF NOT EXISTS labels (
    photo_id  INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    species   TEXT,
    verdict   TEXT,          -- pick | reject | unsure
    reason    TEXT,
    note      TEXT,
    by        TEXT,
    at        TEXT
);

-- v11 · 非破坏性后期增强成片（原件与识别/评分字段永不被覆盖；见 photo_enhance.py）
CREATE TABLE IF NOT EXISTS enhancements (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    photo_id      INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    engine_version TEXT NOT NULL,
    mode          TEXT NOT NULL,          -- finish | finish+sr | sr
    profile       TEXT,                   -- natural | detail | none
    kind          TEXT NOT NULL,          -- crop | full
    pad           REAL,
    sr_model      TEXT,
    sr_scale      INTEGER DEFAULT 1,
    sr_max_input  INTEGER,
    sr_was_downscaled INTEGER DEFAULT 0,
    src_sha256    TEXT,
    src_path      TEXT,
    width_before  INTEGER,
    height_before INTEGER,
    out_path      TEXT NOT NULL,
    width         INTEGER NOT NULL,
    height        INTEGER NOT NULL,
    bytes         INTEGER NOT NULL,
    cache_key     TEXT NOT NULL UNIQUE,
    params_json   TEXT,
    metrics_json  TEXT,
    elapsed_ms    INTEGER,
    created_by    TEXT DEFAULT 'cli',
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_enh_photo ON enhancements(photo_id, id DESC);
CREATE INDEX IF NOT EXISTS ix_enh_created ON enhancements(created_at);

-- 外部工具：一次运行 = 一行；每工具每照片 = tool_measurements 一行
CREATE TABLE IF NOT EXISTS tool_runs (
    id        INTEGER PRIMARY KEY,
    tool      TEXT NOT NULL,          -- plumelens | superpicky | synthet_eye | kestrel | firefly373
    version   TEXT,
    started   TEXT,
    finished  TEXT,
    n_images  INTEGER DEFAULT 0,
    n_ok      INTEGER DEFAULT 0,
    params    TEXT,                   -- JSON：阈值/模型/候选表等
    note      TEXT
);

CREATE TABLE IF NOT EXISTS tool_measurements (
    id INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    run_id INTEGER NOT NULL REFERENCES tool_runs(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    quality REAL, quality_label TEXT,
    q_eye REAL, q_eye_grade INTEGER,
    eye_metrics TEXT, keypoints TEXT,
    species TEXT, species_p REAL, species_top3 TEXT,
    aesthetics REAL, flight INTEGER, af_point TEXT,
    over REAL, under REAL, raw TEXT, created_at TEXT,
    UNIQUE(photo_id, run_id)
);

CREATE INDEX IF NOT EXISTS ix_tm_photo ON tool_measurements(photo_id);
CREATE INDEX IF NOT EXISTS ix_tm_run   ON tool_measurements(run_id);
CREATE INDEX IF NOT EXISTS ix_tm_tool  ON tool_measurements(tool);

CREATE INDEX IF NOT EXISTS ix_photos_path     ON photos(path);
CREATE INDEX IF NOT EXISTS ix_photos_status   ON photos(status);
CREATE INDEX IF NOT EXISTS ix_photos_shotat   ON photos(shot_at);
CREATE INDEX IF NOT EXISTS ix_photos_group    ON photos(group_id);
CREATE INDEX IF NOT EXISTS ix_photos_score    ON photos(score);
CREATE INDEX IF NOT EXISTS ix_det_photo       ON detections(photo_id);

DROP VIEW IF EXISTS v_bird;
CREATE VIEW v_bird AS
SELECT p.*, l.species, l.verdict, l.reason, l.note
FROM photos p LEFT JOIN labels l ON l.photo_id = p.id
WHERE p.status = 'bird';

DROP VIEW IF EXISTS v_pick;
CREATE VIEW v_pick AS
SELECT * FROM v_bird WHERE verdict = 'pick' OR verdict IS NULL
ORDER BY score DESC;
"""


# 老库自动补列：{列名: 类型}。以后加字段只改这里，connect() 幂等执行
MIGRATE_COLS = {
    "online": "INTEGER DEFAULT 1",
    "last_seen": "TEXT",
    "shutter_s": "REAL",
    "ev": "REAL",
    "meter": "TEXT",
    "wb": "TEXT",
    "prog": "TEXT",
    "body_sn": "TEXT",
    # 外部工具汇总列（详细测量在 tool_measurements 表）
    "q_eye": "REAL",
    "q_eye_src": "TEXT",
    "species_alt": "TEXT",
    "species_alt_p": "REAL",
    "species_alt_src": "TEXT",
    # v5 · BirdTrace 10480 类识别（独立列，绝不覆盖 species_ai）
    "species_bt": "TEXT",
    "species_bt_p": "REAL",
    "species_bt_top3": "TEXT",
    "species_bt_at": "TEXT",
    # v5 · 多模型融合结论（可追溯：来源与参与模型）
    "species_ens": "TEXT",
    "species_ens_p": "REAL",
    "species_ens_src": "TEXT",
    "species_ens_agree": "INTEGER",
    # v5 · 姿态 / 鸟眼 / 动作
    "pose_at": "TEXT",
    "pose_src": "TEXT",
    "eye_l_vis": "REAL",
    "eye_r_vis": "REAL",
    "beak_vis": "REAL",
    "head_sharp": "REAL",
    "q_head": "REAL",
    "pose_kp": "TEXT",
    "action": "TEXT",
    "action_p": "REAL",
    "flight_p": "REAL",
    # v5 · 主体裁剪参考尺寸（头部锐度的尺寸补偿要用）
    "roi_px": "REAL",
    # v6 · AI 连拍组裁决（把同组多张一起发给视觉大模型，回填到每张）
    "species_ai2": "TEXT",        # AI 裁决的中文名（刻意与 CLIP 的 species_ai 区分）
    "species_ai2_p": "REAL",      # AI 给的置信度
    "species_ai2_sci": "TEXT",    # 学名（跨模型对齐最可靠的键）
    "species_ai2_en": "TEXT",     # 英文名
    "species_ai2_alt": "TEXT",    # 备选物种 JSON
    "species_ai2_reason": "TEXT", # 判断依据
    "species_ai2_feat": "TEXT",   # 关键特征 JSON
    "species_ai2_at": "TEXT",     # 裁决时间
    "species_ai2_run": "INTEGER", # 对应 bird_arbitration.id
    "species_ai2_vote": "TEXT",   # AI 裁决相对原有模型的结论：confirm|correct|new|unsure
    "species_ai2_stab": "REAL",   # 自洽率 0-1（多次采样里投给最终结论的比例）
    # v8 · birder 开源框架（eu-common 707类 / il-all 550类 两个模型）
    "species_bd": "TEXT",         # birder 英文名
    "species_bd_p": "REAL",
    "species_bd_zh": "TEXT",      # 映射回中文（能对上才填）
    "species_bd_top3": "TEXT",
    "species_bd_src": "TEXT",     # 哪个权重（eu-common / il-all）
    "species_bd_at": "TEXT",
    # v8 · AI 扩展判断：年龄/性别/姿态/生境/羽色/行为/画质
    "ai_age": "TEXT",             # 成鸟|亚成鸟|幼鸟|雏鸟|不确定
    "ai_sex": "TEXT",             # 雄|雌|不确定（雌雄异色种才有意义）
    "ai_pose": "TEXT",            # 正面|侧面|背面|飞行|觅食|理羽|鸣叫|求偶
    "ai_habitat": "TEXT",         # 生境：芦苇丛|水面|树枝|草地|岩壁|空中...
    "ai_plumage": "TEXT",         # 羽色/羽饰描述
    "ai_behavior": "TEXT",        # 行为
    "ai_quality": "TEXT",         # 可辨识度：优|良|中|差
    "ai_quality_reason": "TEXT",  # 为什么
    "ai_sex_conf": "REAL",        # 性别判断置信
    "ai_age_conf": "REAL",        # 年龄判断置信
    "ai_extra_at": "TEXT",
    "ai_extra_run": "INTEGER",
    "ai_age_sex_reason": "TEXT",  # 年龄/性别判断依据（引用第几张的什么特征）
    "ai_extra_imgs": "INTEGER",   # 本次判断送了几张图
    # v9 · AI 第三批维度：居留型/保护级别/构图环境/美学/羽色类别
    "ai_resident": "TEXT",        # 留鸟|夏候鸟|冬候鸟|旅鸟|迷鸟|不确定
    "ai_protect": "TEXT",         # 国家一级|国家二级|三有名录|无|不确定
    "ai_rarity": "TEXT",          # 常见|一般|少见|罕见|不确定
    "ai_env": "TEXT",             # 环境元素：纯背景|杂乱背景|有水|有植被|有建筑|人工设施
    "ai_bg_clean": "REAL",        # 背景干净度 0-1（主体突出程度）
    "ai_aesthetic": "REAL",       # 美学评分 0-100
    "ai_comp": "TEXT",            # 构图：居中|黄金分割|留白充分|太满|被裁切
    "ai_eye_contact": "TEXT",     # 视线：看镜头|侧视|俯视|背对
    "ai_light": "TEXT",           # 光线：顺光|侧光|逆光|顶光|阴天|弱光
    "ai_plumage_cat": "TEXT",     # 羽色类别：白|黑|灰褐|棕褐|橄榄绿|黄|红|蓝|杂色
    "ai_extra2_at": "TEXT",
    "ai_extra_ver": "TEXT",       # 七维判断用的提示词版本（B9）
    "ai_extra2_ver": "TEXT",      # 生态美学用的提示词版本（B9）
    "ai_protect_src": "TEXT",     # 保护级别数据来源（china_protection = 查表）
    "ai_rarity_src": "TEXT",      # 少见度数据来源（gbif = 查表）
    "ai_species_meta_at": "TEXT", # 查表回填时间
    # v10 · 内容哈希 + 感知哈希 + 缺失 EXIF（v3.4.0）
    "sha256": "TEXT",            # 文件内容 SHA-256（64 hex）
    "md5": "TEXT",               # 文件内容 MD5（32 hex）
    "phash": "TEXT",             # 感知哈希 64 bit（十六进制）
    "aperture": "REAL",          # 光圈 f 值（原 EXIF 缺）
    "file_type": "TEXT",         # 文件类型：raw/jpg/video/sidecar/other
    "hash_at": "TEXT",           # 哈希计算时间
    "exif_fixed_at": "TEXT",     # 补 EXIF 时间
    # v12 · 后置综合评分 v2（v3.8.0；全部细项后才算，旧 score 保留）
    "score_final": "REAL",
    "score_parts": "TEXT",
    "score_final_ver": "TEXT",
    "score_final_at": "TEXT",
    # v3.10.0 · 空库 init 补齐：原先这些列靠各脚本临时 ALTER，fresh DB 缺 29 列
    "species_ai": "TEXT", "species_p": "REAL", "species_top3": "TEXT",
    "species_at": "TEXT", "species_src": "TEXT",
    "species_final": "TEXT", "species_final_src": "TEXT",
    "species_l14": "TEXT", "species_l14_p": "REAL",
    "species_l14_top3": "TEXT", "species_l14_at": "TEXT", "species_alt_top3": "TEXT",
    "ai_aes_norm": "REAL", "ai_aes_in_group": "REAL",
    "dhash": "INTEGER", "dup_cluster": "INTEGER", "dup_dist": "INTEGER",
    "group_id_orig": "INTEGER", "is_dup_best": "INTEGER",
    "topiq": "REAL", "topiq_at": "TEXT",
    "q_bright": "REAL", "q_clip_hi": "REAL", "q_clip_lo": "REAL",
    "q_contrast": "REAL", "q_noise": "REAL", "q_sharp": "REAL", "q_at": "TEXT",
    # 人工星级（1-5 星，0=未标星）：用于人工精选与导出 PDF 精选集
    "stars": "INTEGER NOT NULL DEFAULT 0",
    "star_at": "TEXT",
}
def connect(db):
    con = sqlite3.connect(db, timeout=60)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    # 老库自动补列（幂等）
    try:
        cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
        if cols:
            added = []
            for c, t in MIGRATE_COLS.items():
                if c not in cols:
                    con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
                    added.append(c)
            if added:
                con.commit()
                cols.update(added)
                print("[schema] 补列: %s" % ", ".join(added))
            # v12：综合分 v2 排序索引；v13：主列表过滤+排序复合索引
            # （online,status 定位 + score_final DESC 顺序取前 N，不再对 9106 行临时排序：
            #  实测 110ms→1.04ms ≈106×；UI `/api/list?status=bird&online=1` 核心查询）
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_score_final ON photos(score_final)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_online_status_final "
                        "ON photos(online,status,score_final DESC,score DESC,id)")
            # v3.11.1：其余常用排序/星级筛选覆盖索引（消除 1.2 万行 TEMP B-TREE：
            # time/box/group SQL 实测 160–200ms → 0.03ms；星级 200–550ms → <0.5ms）
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_sort_time "
                        "ON photos(online,status,shot_at DESC,id DESC)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_sort_box "
                        "ON photos(online,status,box_long DESC,id)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_sort_score "
                        "ON photos(online,status,score DESC,id)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_photos_sort_group "
                        "ON photos(online,status,group_id,score_final DESC,score DESC,id)")
            if "stars" in cols:
                con.execute("CREATE INDEX IF NOT EXISTS idx_photos_stars_order "
                            "ON photos(online,status,stars DESC,score_final DESC,id)")
            # 旧版曾试建的小部分索引清理（统一用上面覆盖复合索引 + likelihood 提示）
            con.execute("DROP INDEX IF EXISTS ix_photos_stars_pos")
        # 外部工具测量表（老库也能自动建）
        con.executescript("""
        CREATE TABLE IF NOT EXISTS tool_runs (
            id INTEGER PRIMARY KEY, tool TEXT NOT NULL, version TEXT,
            started TEXT, finished TEXT, n_images INTEGER DEFAULT 0,
            n_ok INTEGER DEFAULT 0, params TEXT, note TEXT);
        CREATE TABLE IF NOT EXISTS tool_measurements (
            id INTEGER PRIMARY KEY,
            photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
            run_id INTEGER NOT NULL REFERENCES tool_runs(id) ON DELETE CASCADE,
            tool TEXT NOT NULL,
            quality REAL, quality_label TEXT,
            q_eye REAL, q_eye_grade INTEGER,
            eye_metrics TEXT, keypoints TEXT,
            species TEXT, species_p REAL, species_top3 TEXT,
            aesthetics REAL, flight INTEGER, af_point TEXT,
            over REAL, under REAL, raw TEXT, created_at TEXT,
            UNIQUE(photo_id, run_id));
        CREATE INDEX IF NOT EXISTS ix_tm_photo ON tool_measurements(photo_id);
        CREATE INDEX IF NOT EXISTS ix_tm_run ON tool_measurements(run_id);
        """)
        # v6 · AI 连拍组裁决：一次裁决一行（以「组」为粒度，不是以「张」为粒度）
        con.executescript("""
        CREATE TABLE IF NOT EXISTS bird_arbitration (
            id          INTEGER PRIMARY KEY,
            group_id    INTEGER,
            n_photos    INTEGER DEFAULT 0,
            photo_ids   TEXT,
            model       TEXT,
            prompt_ver  TEXT,
            -- AI 返回
            species_zh  TEXT,
            species_en  TEXT,
            scientific  TEXT,
            confidence  REAL,
            reason      TEXT,
            features    TEXT,
            alternatives TEXT,
            raw_json    TEXT,
            -- 上下文：裁决前的模型分歧情况
            models_seen TEXT,
            prev_ens    TEXT,
            prev_bt     TEXT,
            prev_373    TEXT,
            -- 结论标记
            verdict     TEXT,
            -- 自洽性采样（单次调用有方差，实测 G52 三次出现两种答案）
            n_samples   INTEGER DEFAULT 1,
            consensus   TEXT,
            samples     TEXT,
            -- 运行信息
            latency_ms  INTEGER,
            tokens_in   INTEGER,
            tokens_out  INTEGER,
            reasoning_tokens INTEGER,
            ok          INTEGER DEFAULT 1,
            err         TEXT,
            created_at  TEXT
        );
        CREATE INDEX IF NOT EXISTS ix_arb_group ON bird_arbitration(group_id);
        CREATE INDEX IF NOT EXISTS ix_arb_verdict ON bird_arbitration(verdict);
        CREATE INDEX IF NOT EXISTS ix_arb_created ON bird_arbitration(created_at);
        """)
        # 老表补列（v6 后续加过 n_samples/consensus/samples，幂等补齐）
        _arb_cols = {r[1] for r in con.execute("PRAGMA table_info(bird_arbitration)")}
        _arb_need = {"n_samples": "INTEGER DEFAULT 1", "consensus": "TEXT", "samples": "TEXT"}
        _arb_added = []
        for _c, _t in _arb_need.items():
            if _arb_cols and _c not in _arb_cols:
                con.execute("ALTER TABLE bird_arbitration ADD COLUMN %s %s" % (_c, _t))
                _arb_added.append(_c)
        if _arb_added:
            con.commit()
            print("[schema] bird_arbitration 补列: %s" % ", ".join(_arb_added))
        # v11 · 非破坏性增强成片表（v3.7.0）；老库此时已有 photos，可以安全建外键表
        if con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='photos'").fetchone():
            from photo_enhance import ensure_schema as _ensure_enhance_schema
            _ensure_enhance_schema(con)
        # 标记数据库 schema 版本（与代码版本解耦）
        if con.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
            con.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
        con.commit()
    except sqlite3.Error as e:
        print("[schema] 补列/建表失败: %s" % e)
    return con


# 扫描时跳过的目录（相机生成物、系统目录、回收站）
SKIP_DIRS = {"System Volume Information", "$RECYCLE.BIN", "resources",
             "__pycache__", ".git", ".thumbnails", "@eaDir"}
MIN_BYTES = 30 * 1024      # 小于 30KB 的当缩略图/图标，不入库


# ============================== 图像 / 检测 worker ==============================

_m = None
_cfg = {}


def _worker_init(cfg):
    """每个子进程初始化：加载模型、限制线程

    cfg["onnx"] 为 None 时走原 ultralytics PyTorch 路径；给出时（"" 表示默认产物）
    走 onnx_models.YoloOnnx（ONNX Runtime, 每 worker 1 个 intra-op 线程）。
    """
    global _m, _cfg
    _cfg = cfg
    import torch
    torch.set_num_threads(1)
    if cfg.get("onnx") is not None:
        import onnx_models
        _m = onnx_models.YoloOnnx(cfg.get("onnx") or None, threads=1)
    else:
        from ultralytics import YOLO
        _m = YOLO(cfg.get("model") or MODEL)


def load_preview(path, ext):
    """抽可检测的预览图：RAW 取内嵌 JPEG（快 7 倍），位图直接读

    注意：ext 统一转小写比较。
    曾经踩过坑：调用方传 '.CR2'（大写）时 `ext in RAW_EXT` 为 False，
    会落到 np.fromfile 分支把 RAW 当普通图片解 → 返回 None → 照片被误判「无鸟」。
    """
    import numpy as np
    import cv2
    if (ext or "").lower() in RAW_EXT:
        import rawpy
        try:
            with rawpy.imread(path) as r:
                th = r.extract_thumb()
            if th.format == rawpy.ThumbFormat.JPEG:
                img = cv2.imdecode(np.frombuffer(th.data, np.uint8), cv2.IMREAD_COLOR)
            else:
                img = cv2.cvtColor(th.data, cv2.COLOR_RGB2BGR)
            if img is not None and img.size:
                return img
        except Exception:
            pass
        # 退化：半尺寸解码
        with rawpy.imread(path) as r:
            rgb = r.postprocess(half_size=True, use_camera_wb=True, no_auto_bright=False)
        return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    buf = np.fromfile(path, dtype=np.uint8)      # 支持中文路径
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def shutter_to_sec(s):
    """'1/2000' -> 0.0005；'0.6' -> 0.6；'2' -> 2.0"""
    if not s:
        return None
    s = str(s).strip()
    try:
        if "/" in s:
            a, b = s.split("/")[:2]
            a, b = float(a), float(b)
            return a / b if b else None
        return float(s)
    except Exception:
        return None


def read_exif(path):
    """读关键 EXIF，失败返回空字典"""
    out = {}
    try:
        import exifread
        with open(path, 'rb') as f:
            tags = exifread.process_file(f, details=False)

        def num(k):
            v = tags.get(k)
            if v is None:
                return None
            s = str(v).strip()
            if '/' in s:
                a, b = s.split('/')[:2]
                try:
                    return float(a) / float(b) if float(b) else None
                except Exception:
                    return None
            try:
                return float(s)
            except Exception:
                return None

        out["shot_at"] = str(tags.get('EXIF DateTimeOriginal') or tags.get('Image DateTime') or '')
        out["iso"] = num('EXIF ISOSpeedRatings')
        # 望远镜直焦（无电子触点）机身记 FNumber/FocalLength = 0，语义上算缺失
        fn = num('EXIF FNumber')
        out["fnum"] = fn if fn and fn > 0 else None
        fo = num('EXIF FocalLength')
        out["focal"] = fo if fo and fo > 0 else None
        out["shutter"] = str(tags.get('EXIF ExposureTime') or '')
        out["shutter_s"] = shutter_to_sec(out["shutter"])
        out["lens"] = str(tags.get('EXIF LensModel') or tags.get('MakerNote LensType') or '')
        out["camera"] = str(tags.get('Image Model') or '')
        out["ev"] = num('EXIF ExposureBiasValue')
        out["meter"] = str(tags.get('EXIF MeteringMode') or '')
        out["wb"] = str(tags.get('EXIF WhiteBalance') or '')
        out["prog"] = str(tags.get('EXIF ExposureProgram') or '')
        out["body_sn"] = str(tags.get('EXIF BodySerialNumber') or '')
        if not out["shot_at"]:
            out["shot_at"] = None
    except Exception:
        pass
    return out


def plausible(box, W, H):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    if w < 12 or h < 12:
        return False
    if not (0.25 <= w / max(1e-6, h) <= 4.0):
        return False
    frac = w * h / max(1.0, W * H)
    return 0.0002 <= frac <= 0.25


def _qf(g):
    import numpy as np
    import cv2
    gx = cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3)
    mag = np.hypot(gx, gy)
    std = float(g.std()) + 1e-6
    return float(np.percentile(mag, 99.9)) / std


def quality(gray, box, target=512):
    """框内归一化锐度（框内缩 8% 避边）+ 中心锐度比"""
    import numpy as np
    import cv2
    H, W = gray.shape
    x1, y1, x2, y2 = [float(v) for v in box]
    dx, dy = (x2 - x1) * 0.08, (y2 - y1) * 0.08
    x1, y1, x2, y2 = int(x1 + dx), int(y1 + dy), int(x2 - dx), int(y2 - dy)
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(W, x2), min(H, y2)
    if x2 - x1 < 16 or y2 - y1 < 16:
        return {}
    roi = gray[y1:y2, x1:x2].astype(np.float32)
    h, w = roi.shape
    sc = target / max(h, w)
    ip = cv2.INTER_AREA if sc < 1 else cv2.INTER_CUBIC
    full = cv2.resize(roi, (max(8, int(w * sc)), max(8, int(h * sc))), interpolation=ip)
    lap = cv2.Laplacian(full, cv2.CV_32F, ksize=3)
    std = float(roi.std()) + 1e-6
    # 中心 50%
    ch, cw = int(h * 0.5), int(w * 0.5)
    cy0, cx0 = (h - ch) // 2, (w - cw) // 2
    croi = roi[cy0:cy0 + ch, cx0:cx0 + cw]
    csc = 384 / max(1, max(ch, cw))
    cip = cv2.INTER_AREA if csc < 1 else cv2.INTER_CUBIC
    cen = cv2.resize(croi, (max(8, int(cw * csc)), max(8, int(ch * csc))), interpolation=cip)
    q_full = _qf(full)
    q_cen = _qf(cen)
    return {
        "q_focus": q_full,
        "q_lap": float(lap.var()) / (std * std),
        "roi_std": std,
        "center_ratio": q_cen / max(1e-6, q_full),
        "over": float((gray >= 245).mean() * 100),
        "under": float((gray <= 12).mean() * 100),
    }


def process_one(path):
    """单张：EXIF + 预览 + 检测 + 质量，返回入库字典"""
    import numpy as np
    import cv2
    name = os.path.basename(path)
    ext = os.path.splitext(name)[1].lower()
    out = {"path": path, "name": name, "ext": ext, "ok": False}
    out.update(read_exif(path))
    try:
        img = load_preview(path, ext)
    except Exception as e:
        out["err"] = "preview: %s" % e
        return out
    if img is None or not getattr(img, "size", 0):
        out["err"] = "decode"
        return out
    H, W = img.shape[:2]
    out.update({"W": W, "H": H})
    conf_th = _cfg.get("conf", 0.30)
    imgsz = _cfg.get("imgsz", 1280)
    dets = []
    if _cfg.get("onnx") is not None:
        # ONNX Runtime 后端：与 ultralytics 完全相同的 letterbox / argmax / 阈值 / NMS 语义
        try:
            pred = _m.detect(img, imgsz=imgsz, conf=conf_th)
        except Exception as e:
            out["err"] = "predict: %s" % e
            return out
        for b in pred:
            x1, y1, x2, y2 = b["box"]
            ok = plausible((x1, y1, x2, y2), W, H)
            dets.append({"conf": b["conf"], "box": [x1, y1, x2, y2], "ok": int(ok),
                         "box_long": max(x2 - x1, y2 - y1),
                         "box_frac": (x2 - x1) * (y2 - y1) / max(1.0, W * H)})
    else:
        try:
            res = _m.predict(img, imgsz=imgsz, conf=conf_th, verbose=False, device="cpu")[0]
        except Exception as e:
            out["err"] = "predict: %s" % e
            return out
        if res.boxes is not None and len(res.boxes):
            for b in res.boxes:
                c = float(b.conf[0])
                cls = int(b.cls[0])
                nm = str(res.names.get(cls, cls)).lower()
                if "bird" not in nm:
                    continue
                x1, y1, x2, y2 = [float(v) for v in b.xyxy[0].tolist()]
                ok = plausible((x1, y1, x2, y2), W, H)
                dets.append({"conf": c, "box": [x1, y1, x2, y2], "ok": int(ok),
                             "box_long": max(x2 - x1, y2 - y1),
                             "box_frac": (x2 - x1) * (y2 - y1) / max(1.0, W * H)})
    good = [d for d in dets if d["ok"]]
    out["dets"] = dets
    if not good:
        out["status"] = "nobird"
        out["ok"] = True
        return out
    best = max(good, key=lambda d: d["conf"])
    out["status"] = "bird"
    out["conf"] = best["conf"]
    out["box"] = best["box"]
    out["box_long"] = best["box_long"]
    out["box_frac"] = best["box_frac"]
    out["n_bird"] = len(good)
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    try:
        out.update(quality(gray, best["box"]))
    except Exception as e:
        out["err"] = "quality: %s" % e
    out["ok"] = True
    return out


# ============================== scan / process ==============================

def iter_file_entries(root, recursive):
    """产出 (path, stat)，用 os.scandir 的 Windows 缓存元数据，仅一次目录往返。

    v3.10.0：旧 iter_files 先 os.path.getsize（网络盘一次往返），cmd_scan 又 os.stat 一次，
    Z 盘 3623 文件实测 8.59s；scandir stat 命中目录枚举缓存，可把扫描降到亚秒级。
    """
    try:
        if os.path.isfile(root):
            st = os.stat(root)
            if st.st_size >= MIN_BYTES and os.path.splitext(root)[1].lower() in ALL_EXT:
                yield root, st
            return
        if not os.path.isdir(root):
            return
    except OSError:
        return

    def scan_dir(d):
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if recursive and e.name not in SKIP_DIRS:
                                yield from scan_dir(e.path)
                        elif e.is_file(follow_symlinks=False):
                            if os.path.splitext(e.name)[1].lower() in ALL_EXT:
                                st = e.stat(follow_symlinks=False)   # cached find-data, 不再 syscall
                                if st.st_size >= MIN_BYTES:
                                    yield e.path, st
                    except OSError:
                        continue
        except OSError:
            return

    yield from scan_dir(root)


def iter_files(root, recursive):
    """兼容旧调用：只产路径；需要 size/mtime 时请用 iter_file_entries 避免重复 stat。"""
    for p, _st in iter_file_entries(root, recursive):
        yield p


def iter_file_entries_parallel(root, workers=8):
    """递归扫描目录：顶层子目录用线程并行，Windows SMB 目录枚举的延迟可重叠。

    仅用于目录根（文件根直接走 iter_file_entries）。结果不保证排序；cmd_scan 不依赖顺序。
    同一棵树 16,396 文件：单线程 scandir 1.36s，8 线程 0.85s（旧双 stat 80.8s）。
    """
    if not os.path.isdir(root):
        yield from iter_file_entries(root, False)
        return
    from concurrent.futures import ThreadPoolExecutor

    def collect(d):
        out = []
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name not in SKIP_DIRS:
                                out.extend(collect(e.path))
                        elif e.is_file(follow_symlinks=False):
                            if os.path.splitext(e.name)[1].lower() in ALL_EXT:
                                st = e.stat(follow_symlinks=False)
                                if st.st_size >= MIN_BYTES:
                                    out.append((e.path, st))
                    except OSError:
                        continue
        except OSError:
            pass
        return out

    try:
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        return
    tops, root_files = [], []
    for e in entries:
        try:
            if e.is_dir(follow_symlinks=False):
                if e.name not in SKIP_DIRS:
                    tops.append(e.path)
            elif e.is_file(follow_symlinks=False):
                if os.path.splitext(e.name)[1].lower() in ALL_EXT:
                    st = e.stat(follow_symlinks=False)
                    if st.st_size >= MIN_BYTES:
                        root_files.append((e.path, st))
        except OSError:
            continue
    for x in root_files:
        yield x
    if not tops:
        return
    n = max(1, min(int(workers or 1), len(tops)))
    if n == 1:
        for d in tops:
            for x in collect(d):
                yield x
    else:
        with ThreadPoolExecutor(max_workers=n) as ex:
            for part in ex.map(collect, tops):
                for x in part:
                    yield x


def cmd_scan(args):
    con = connect(args.db)
    t0 = time.time()
    cur = con.execute("INSERT INTO imports(src,started,note) VALUES(?,?,?)",
                      (args.src, datetime.now().isoformat(timespec='seconds'), "scan"))
    iid = cur.lastrowid
    con.commit()

    # 已存在的 (path -> size,mtime,id,group_id,online)
    have = {r[0]: (r[1], r[2], r[3], r[4], r[5]) for r in con.execute(
        "SELECT path,size,mtime,id,group_id,online FROM photos")}
    seen = new = upd = restored = 0
    batch = []
    now = datetime.now().isoformat(timespec='seconds')
    workers = getattr(args, "scan_workers", 0)
    if workers == 0:
        workers = min(8, max(1, os.cpu_count() or 4))
    entries = (iter_file_entries_parallel(args.src, workers=workers)
               if args.recursive and workers > 1 else iter_file_entries(args.src, args.recursive))
    for p, st in entries:
        seen += 1
        key = os.path.abspath(p)
        old = have.get(key)
        if old and int(old[0] or 0) == st.st_size and abs((old[1] or 0) - st.st_mtime) < 1:
            if not old[4]:   # v3.10.0：曾在盘上消失的文件回来了，恢复在线
                con.execute("UPDATE photos SET online=1, last_seen=? WHERE id=?", (now, old[2]))
                restored += 1
            continue
        if old:
            # 内容变了（size/mtime）：旧记录不能把旧物种/评分/标注套到新内容。
            # 保留旧记录为 offline/replaced（人工标注随旧 id 保留），同路径新建一条 pending 记录。
            _retire_replaced_photo(con, old[2], old[3], key, now)
        batch.append((key, os.path.dirname(key), os.path.basename(key),
                      os.path.splitext(key)[1].lower(), st.st_size, st.st_mtime, iid, now))
        if len(batch) >= 2000:
            _upsert_batch(con, batch)
            new += len(batch)
            batch = []
    if batch:
        _upsert_batch(con, batch)
        new += len(batch)

    con.execute("UPDATE imports SET finished=?, n_seen=?, n_new=? WHERE id=?",
                (datetime.now().isoformat(timespec='seconds'), seen, new, iid))
    con.commit()
    tot = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    con.close()
    print("扫描 %d 个文件，新增/更新 %d%s，库内共 %d 张，用时 %.1fs" % (
        seen, new, ("（另有 %d 张离线文件恢复在线）" % restored) if restored else "", tot, time.time() - t0))
    return new


def _retire_replaced_photo(con, pid, group_id, path, now):
    """源文件内容变化：旧记录保留为 offline/replaced，同路径新内容作为全新 pending 记录入库。

    不删除旧 labels/tool_measurements：它们属于旧内容，只挂在新记录之外，人工结论不会污染新片。
    若旧记录在组内，把该组 AI 仲裁标为失效，待新成员重分组后重判。
    """
    stamp = time.time_ns()
    marker = "%s #replaced#%d@%d" % (path, int(pid), stamp)
    if group_id is not None:
        con.execute("""UPDATE bird_arbitration SET ok=0,
                       err=CASE WHEN IFNULL(err,'')='' THEN 'source_replaced' ELSE err||';source_replaced' END
                       WHERE group_id=? AND ok=1""", (group_id,))
    con.execute("UPDATE photos SET path=?, online=0, status='replaced', err='source_replaced', last_seen=? WHERE id=?",
                (marker, now, pid))


def _upsert_batch(con, batch):
    con.executemany("""
        INSERT INTO photos(path,dir,name,ext,size,mtime,import_id,created_at,status,online)
        VALUES(?,?,?,?,?,?,?,?,'pending',1)
        ON CONFLICT(path) DO UPDATE SET
            size=excluded.size, mtime=excluded.mtime, online=1, last_seen=excluded.created_at,
            status=CASE WHEN photos.size<>excluded.size OR abs(photos.mtime-excluded.mtime)>1
                        THEN 'pending' ELSE photos.status END
    """, batch)
    con.commit()


def cmd_relocate(args):
    """换盘/搬移后，把旧记录的 path 改写到新位置（按 文件名+大小 匹配）。
    检测结果、质量指标、评分、组号、人工标注全部保留，不重算。"""
    con = connect(args.db)
    root = os.path.abspath(args.src)
    idx = {}
    for r in con.execute("SELECT id,path,name,size,online,status FROM photos"):
        idx.setdefault(r["name"], []).append(r)

    now = datetime.now().isoformat(timespec='seconds')
    moved, dup, nomatch, gone = [], [], [], []
    for fp, st in iter_file_entries(root, True):
        fn = os.path.basename(fp)
        sz = st.st_size
        cands = [r for r in idx.get(fn, []) if int(r["size"] or 0) == sz]
        if not cands:
            nomatch.append(fp)
            continue
        if len(cands) > 1:
            dup.append((fp, "同名同大小多条记录"))
            continue
        r = cands[0]
        if os.path.abspath(r["path"]) == os.path.abspath(fp):
            continue
        if r["online"] and os.path.exists(r["path"]):
            dup.append((fp, "原位仍存在：" + r["path"]))
            continue
        moved.append((fp, os.path.dirname(fp), os.path.splitext(fp)[1].lower(),
                      os.stat(fp).st_mtime, now, r["id"]))

    if args.dry_run:
        print("[dry-run] 可恢复 %d，重复副本 %d，无匹配 %d" % (len(moved), len(dup), len(nomatch)))
        for x in moved[:5]:
            print("   ", x[0])
        con.close()
        return

    con.executemany("""UPDATE photos SET path=?, dir=?, ext=?, mtime=?, online=1, last_seen=?
                       WHERE id=?""", moved)
    con.commit()
    print("重定位 %d 条（检测/评分/标注保留）" % len(moved))
    if dup:
        print("  跳过重复副本 %d（原位文件仍在）" % len(dup))
        for x in dup[:3]:
            print("    ", x[0], "|", x[1])
    if nomatch:
        print("  无匹配 %d（需 scan 新增）" % len(nomatch))
    con.close()


def cmd_verify(args):
    """核对源文件是否还在：换卡/搬移/删除后标记 online=0，历史标注保留"""
    con = connect(args.db)
    rows = list(con.execute("SELECT id,path FROM photos"))
    now = datetime.now().isoformat(timespec='seconds')
    on, off = [], []
    for pid, p in rows:
        try:
            os.stat(p)
            on.append((now, pid))
        except OSError:
            off.append((pid,))
    con.executemany("UPDATE photos SET online=1, last_seen=? WHERE id=?", on)
    con.executemany("UPDATE photos SET online=0 WHERE id=?", off)
    con.commit()
    con.close()
    print("核对 %d 条：在线 %d，失效 %d" % (len(rows), len(on), len(off)))
    if off:
        print("  失效记录保留在库里（online=0），查询时加 WHERE online=1 过滤")


def cmd_process(args):
    from multiprocessing import Pool
    con = connect(args.db)
    q = "SELECT id,path,ext FROM photos WHERE status='pending'"
    if args.retry:
        q = "SELECT id,path,ext FROM photos WHERE status IN ('pending','failed')"
    if args.limit:
        q += " LIMIT %d" % args.limit
    rows = [tuple(r) for r in con.execute(q)]
    total = len(rows)
    if not total:
        print("没有待处理照片（全部已完成）")
        con.close()
        return
    cfg = {"model": args.model, "conf": args.conf, "imgsz": args.imgsz,
           "onnx": getattr(args, "onnx", None)}
    if cfg["onnx"] is not None:
        shown = "ONNX:" + (os.path.basename(cfg["onnx"]) if cfg["onnx"] else "yolo11n_1280.onnx")
    else:
        shown = os.path.basename(cfg["model"])
    print("待处理 %d 张，%d 进程，模型 %s" % (total, args.jobs, shown))
    t0 = time.time()
    done = nb = nf = 0
    buf = []
    with Pool(args.jobs, initializer=_worker_init, initargs=(cfg,)) as pool:
        for r in pool.imap_unordered(process_one, [x[1] for x in rows], chunksize=4):
            done += 1
            buf.append(r)
            if r.get("status") == "bird":
                nb += 1
            elif not r.get("ok"):
                nf += 1
            if len(buf) >= 50:
                _write_results(con, buf)
                buf = []
            if done % 100 == 0 or done == total:
                el = time.time() - t0
                eta = el / done * (total - done)
                print("  %d/%d  鸟 %d  失败 %d  %.0fs  ETA %.0fs"
                      % (done, total, nb, nf, el, eta), flush=True)
    if buf:
        _write_results(con, buf)
    print("完成 %d 张：有鸟 %d (%.1f%%)，无鸟 %d，失败 %d，用时 %.1f 分钟"
          % (total, nb, 100.0 * nb / max(1, total), total - nb - nf, nf, (time.time() - t0) / 60))
    con.close()


def _write_results(con, buf):
    now = datetime.now().isoformat(timespec='seconds')
    for r in buf:
        row = con.execute("SELECT id FROM photos WHERE path=?", (r["path"],)).fetchone()
        if not row:
            continue
        pid = row[0]
        if not r.get("ok"):
            con.execute("UPDATE photos SET status='failed', err=?, processed_at=? WHERE id=?",
                        (r.get("err", "?")[:300], now, pid))
            continue
        con.execute("""UPDATE photos SET
            status=?, n_bird=?, conf=?, box=?, box_long=?, box_frac=?,
            q_focus=?, q_lap=?, roi_std=?, center_ratio=?, over=?, under=?,
            W=COALESCE(?,W), H=COALESCE(?,H),
            shot_at=COALESCE(?,shot_at), iso=COALESCE(?,iso), fnum=COALESCE(?,fnum),
            focal=COALESCE(?,focal), shutter=COALESCE(NULLIF(?,''),shutter),
            shutter_s=COALESCE(?,shutter_s),
            lens=COALESCE(NULLIF(?,''),lens), camera=COALESCE(NULLIF(?,''),camera),
            ev=COALESCE(?,ev), meter=COALESCE(NULLIF(?,''),meter),
            wb=COALESCE(NULLIF(?,''),wb), prog=COALESCE(NULLIF(?,''),prog),
            body_sn=COALESCE(NULLIF(?,''),body_sn),
            err=NULL, processed_at=?
            WHERE id=?""",
                    (r.get("status", "nobird"), r.get("n_bird", 0), r.get("conf"),
                     json.dumps(r["box"]) if r.get("box") else None,
                     r.get("box_long"), r.get("box_frac"),
                     r.get("q_focus"), r.get("q_lap"), r.get("roi_std"),
                     r.get("center_ratio"), r.get("over"), r.get("under"),
                     r.get("W"), r.get("H"),
                     r.get("shot_at"), r.get("iso"), r.get("fnum"), r.get("focal"),
                     r.get("shutter"), r.get("shutter_s"),
                     r.get("lens"), r.get("camera"),
                     r.get("ev"), r.get("meter"), r.get("wb"), r.get("prog"),
                     r.get("body_sn"),
                     now, pid))
        con.execute("DELETE FROM detections WHERE photo_id=?", (pid,))
        for d in r.get("dets", []):
            con.execute("""INSERT INTO detections(photo_id,conf,x1,y1,x2,y2,box_long,box_frac,ok)
                           VALUES(?,?,?,?,?,?,?,?,?)""",
                        (pid, d["conf"], d["box"][0], d["box"][1], d["box"][2], d["box"][3],
                         d["box_long"], d["box_frac"], d["ok"]))
    con.commit()


# ============================== group / score ==============================

# 一组连拍的最大时间跨度（秒）。超过就不是同一轮连拍了。
# 实测有组跨了 68 分钟（G439）、60 分钟（G507），那是把多次独立拍摄并进一组。
# 一轮连拍按快门通常 < 60 秒，上限取 120 秒留余量。
MAX_GROUP_SPAN_S = 120.0


def _try_rust_engine(args, command):
    """group/score 可选走纯 Rust birddb-rs；auto 仅在二进制存在且库为当前 schema 时启用。

    显式 --engine rust 缺少二进制或 schema 落后时报错退出（不静默切换）。
    Python 路径保持完全不变；golden 对拍见 ops_p1234_1227/p2_rust_report.md。
    """
    engine = getattr(args, "engine", "auto")
    if engine == "python":
        return False
    from rust_accel import find_binary, group as rust_group, score as rust_score
    exe = find_binary()
    if not exe:
        if engine == "rust":
            print("找不到 birddb-rs.exe；先构建 rust-birddb 或改用 --engine python", file=sys.stderr)
            raise SystemExit(2)
        return False
    try:
        c = sqlite3.connect(args.db, timeout=30)
        uv = c.execute("PRAGMA user_version").fetchone()[0]
        c.close()
    except sqlite3.Error:
        uv = None
    if uv != SCHEMA_VERSION:
        if engine == "rust":
            print("Rust %s 需要 schema v%s，当前库为 v%s；先运行 python birddb.py version 迁移"
                  % (command, SCHEMA_VERSION, uv), file=sys.stderr)
            raise SystemExit(2)
        return False
    print("[engine] %s → birddb-rs（纯 Rust，%s）" % (command, os.path.basename(exe)), flush=True)
    if command == "group":
        rc, _ = rust_group(args.db, rebuild=getattr(args, "rebuild", False), gap=args.gap)
    else:
        rc, _ = rust_score(args.db)
    if rc != 0:
        raise SystemExit(rc)
    return True


def cmd_group(args):
    """连拍分组。默认增量：只处理尚未分组的帧，已有组号永不变动。
    --rebuild 才全量重排（组号会变，慎用）。"""
    if _try_rust_engine(args, "group"):
        return
    con = connect(args.db)
    gap = args.gap

    if args.rebuild:
        con.execute("DELETE FROM groups")
        con.execute("UPDATE photos SET group_id=NULL")
        con.commit()

    rows = [tuple(r) for r in con.execute("""
        SELECT id, dir, shot_at FROM photos
        WHERE status='bird' AND shot_at IS NOT NULL AND group_id IS NULL
          AND online=1
        ORDER BY shot_at, dir, id""")]

    if not rows:
        con.close()
        print("没有待分组的有鸟照片（全部已分组）")
        return

    # 1. 新帧自己先按 gap 连成临时组
    tmp = []
    cur = []
    last_t = last_dir = None
    for pid, d, t in rows:
        tt = _parse_dt(t)
        if cur and (d != last_dir or (tt and last_t and (tt - last_t).total_seconds() > gap)):
            tmp.append(cur)
            cur = []
        cur.append((pid, d, t, tt))
        last_dir, last_t = d, tt
    if cur:
        tmp.append(cur)

    # 2. 每个临时组尝试并入已有组（同 dir、端点差 <= gap、且**同一天**）
    nid = con.execute("SELECT COALESCE(MAX(id),0) FROM groups").fetchone()[0]
    new_cnt = merge_cnt = 0
    for g in tmp:
        d = g[0][1]
        t_first, t_last = g[0][3], g[-1][3]
        hit = None
        if t_first and t_last:
            for r in con.execute("SELECT id,t0,t1 FROM groups WHERE dir=?", (d,)):
                a, b = _parse_dt(r["t0"]), _parse_dt(r["t1"])
                if not a or not b:
                    continue
                # 修复（v3.2.1）：原来只比较端点时间差，没校验是否同一天。
                # 后果：12-11 12:42 和 12-13 16:10 两次不同拍摄会因端点接近而被
                # 合并进同一组（实测 G402/G407/G409 就有跨 2 天的成员）。
                if a.date() != t_first.date():
                    continue
                # 第二轮修复：即使同一天，也要限制「并组后的总跨度」。
                # 连拍一轮通常 < 60 秒；实测有组跨了 68 分钟（G439），
                # 那是把多次独立拍摄并进了一组。上限取 120 秒留余量。
                merged_span = (max(b, t_last) - min(a, t_first)).total_seconds()
                if merged_span > MAX_GROUP_SPAN_S:
                    continue
                if abs((t_first - b).total_seconds()) <= gap or abs((t_last - a).total_seconds()) <= gap:
                    hit = r["id"]
                    break
        if hit:
            con.execute("""UPDATE groups SET
                t0=MIN(t0,?), t1=MAX(t1,?),
                n=(SELECT COUNT(*) FROM photos WHERE group_id=?) WHERE id=?""",
                        (g[0][2], g[-1][2], hit, hit))
            gid = hit
            merge_cnt += 1
        else:
            nid += 1
            gid = nid
            con.execute("INSERT INTO groups(id,dir,t0,t1,n) VALUES(?,?,?,?,?)",
                        (gid, d, g[0][2], g[-1][2], len(g)))
            new_cnt += 1
        con.executemany("UPDATE photos SET group_id=? WHERE id=?", [(gid, x[0]) for x in g])

    # 修 n
    con.execute("UPDATE groups SET n=(SELECT COUNT(*) FROM photos WHERE photos.group_id=groups.id)")
    con.commit()
    tot = con.execute("SELECT COUNT(*) FROM groups").fetchone()[0]
    con.close()
    print("增量分组：处理 %d 帧 → 新建 %d 组，并入已有 %d 组；库内共 %d 组"
          % (len(rows), new_cnt, merge_cnt, tot))


def _parse_dt(s):
    if not s:
        return None
    for f in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M:%S.%f"):
        try:
            return datetime.strptime(s, f)
        except Exception:
            pass
    try:
        return datetime.fromisoformat(s)
    except Exception:
        return None


def pct_rank(a):
    """百分位 0-100。v3.9.0：用稳定排序，保证并列名次不依赖 numpy/CPU 的 quicksort 实现。

    旧写法 np.argsort(a).argsort() 的并列顺序随 numpy 版本/CPU SIMD 变；纯 Rust score
    按同一稳定名次复算，可跨机器逐位一致（9,106 张里仅 2 张 0.1 分级差异）。
    """
    import numpy as np
    a = np.asarray(a, float)
    if len(a) == 0:
        return a
    if len(a) == 1:
        return np.array([100.0])
    order = np.argsort(a, kind="stable")
    ranks = np.empty(len(a), dtype=float)
    ranks[order] = np.arange(len(a), dtype=float)
    return ranks / (len(a) - 1) * 100


def cmd_score(args):
    if _try_rust_engine(args, "score"):
        return
    import numpy as np
    con = connect(args.db)
    rows = list(con.execute("""
        SELECT id, group_id, q_focus, conf, box_long, W, over, under
        FROM photos WHERE status='bird' AND online=1 ORDER BY id"""))
    if not rows:
        print("没有有鸟照片可评分")
        con.close()
        return
    qf = [r["q_focus"] or 0 for r in rows]
    cf = [r["conf"] or 0 for r in rows]
    gq = dict(zip([r["id"] for r in rows], pct_rank(qf)))
    gc = dict(zip([r["id"] for r in rows], pct_rank(cf)))

    by_group = {}
    for r in rows:
        by_group.setdefault(r["group_id"], []).append(r)
    lp = {}
    for g, rs in by_group.items():
        pr = pct_rank([r["q_focus"] or 0 for r in rs])
        for r, v in zip(rs, pr):
            lp[r["id"]] = float(v)

    def size_score(px):
        lo, hi = math.log10(300), math.log10(2400)
        return float(np.clip((math.log10(max(px or 1, 1)) - lo) / (hi - lo), 0, 1) * 100)

    upd = []
    for r in rows:
        s_focus = 0.6 * lp[r["id"]] + 0.4 * gq[r["id"]]
        s_size = size_score(r["box_long"])
        s_conf = gc[r["id"]]
        s_exp = float(np.clip(100 - (r["over"] or 0) * 8 - (r["under"] or 0) * 4, 0, 100))
        total = s_focus * 0.50 + s_size * 0.25 + s_conf * 0.15 + s_exp * 0.10
        upd.append((round(total, 1), r["id"]))
    con.executemany("UPDATE photos SET score=? WHERE id=?", upd)
    con.commit()
    s = np.array([u[0] for u in upd])
    print("旧技术分 v1 完成 %d 张：最高 %.1f，中位 %.1f，最低 %.1f" % (len(upd), s.max(), np.median(s), s.min()))
    print("  ↑ 只含对焦/占比/检测置信/曝光；完整综合分请跑 python final_score.py（写 score_final）")
    con.close()


# ============================== stats ==============================

def cmd_stats(args):
    con = connect(args.db)
    g = lambda q: con.execute(q).fetchone()[0]
    print("=" * 62)
    print("鸟片库  %s" % os.path.abspath(args.db))
    print("=" * 62)
    print("照片总数      %6d" % g("SELECT COUNT(*) FROM photos"))
    for st in ("pending", "bird", "nobird", "failed"):
        print("  %-10s  %6d" % (st, g("SELECT COUNT(*) FROM photos WHERE status='%s'" % st)))
    n_off = g("SELECT COUNT(*) FROM photos WHERE online=0")
    if n_off:
        print("  %-10s  %6d  (换卡/搬移/删除，记录保留)" % ("失效", n_off))
        print("  %-10s  %6d" % ("当前可用", g("SELECT COUNT(*) FROM photos WHERE online=1")))
    nb = g("SELECT COUNT(*) FROM photos WHERE status='bird'")
    tot = g("SELECT COUNT(*) FROM photos")
    if tot:
        print("检出率        %6.1f%%" % (100.0 * nb / tot))
    print("连拍组        %6d" % g("SELECT COUNT(*) FROM groups"))
    print("人工标注      %6d" % g("SELECT COUNT(*) FROM labels"))
    print("导入批次      %6d" % g("SELECT COUNT(*) FROM imports"))
    print()
    rows = list(con.execute("""
        SELECT substr(shot_at,1,10) d, COUNT(*) n,
               SUM(CASE WHEN status='bird' THEN 1 ELSE 0 END) nb
        FROM photos WHERE shot_at IS NOT NULL GROUP BY d ORDER BY d"""))
    if rows:
        print("按拍摄日：")
        print("  %-12s %6s %6s %7s" % ("日期", "张数", "有鸟", "检出率"))
        for r in rows:
            print("  %-12s %6d %6d %6.1f%%" % (r["d"], r["n"], r["nb"], 100.0 * r["nb"] / max(1, r["n"])))
        print()
    rows = list(con.execute("""
        SELECT species, COUNT(*) n FROM labels
        WHERE species IS NOT NULL AND species<>'' GROUP BY species ORDER BY n DESC"""))
    if rows:
        print("已标注物种：")
        for r in rows:
            print("  %-16s %4d" % (r["species"], r["n"]))
        print()
    r = con.execute("""SELECT COUNT(*) n, AVG(box_long) bl, AVG(score) sc
                       FROM photos WHERE status='bird'""").fetchone()
    if r["n"]:
        print("有鸟帧鸟框长边均值 %.0f px，评分均值 %.1f" % (r["bl"] or 0, r["sc"] or 0))
    con.close()


# ============================== export ==============================

def cmd_export(args):
    import numpy as np
    con = connect(args.db)
    rows = list(con.execute("""
        SELECT * FROM v_bird WHERE box IS NOT NULL AND score IS NOT NULL AND online=1
        ORDER BY score DESC"""))
    if not rows:
        print("没有可导出的照片")
        con.close()
        return
    # 剔除人工 reject
    rows = [r for r in rows if r["verdict"] != "reject"]
    if args.exclude:
        bad = [x.strip() for x in args.exclude.split(",") if x.strip()]
        before = len(rows)
        rows = [r for r in rows if (r["species_final"] or "") not in bad]
        print("排除物种 %s：%d → %d 张" % ("/".join(bad), before, len(rows)))
    if args.exclude:
        bad = [x.strip() for x in args.exclude.split(",") if x.strip()]
        before = len(rows)
        rows = [r for r in rows if (r["species_final"] or "") not in bad]
        print("排除物种 %s：%d → %d 张" % ("/".join(bad), before, len(rows)))

    # 已有 pick 标注时可直接按标注导出（忠实还原人工决策，不重算）
    if args.use_labels:
        picked = [r for r in rows if r["verdict"] == "pick"]
        if not picked:
            print("库里没有 pick 标注，退回按分数选")
        else:
            rows = picked
            print("按人工标注导出：%d 张 pick" % len(picked))
            _do_export(con, rows, args)
            return

    n_target = max(1, int(round(len(rows) * args.ratio)))
    print("有鸟 %d 张，目标 %d 张（%.0f%%），每组上限 %d"
          % (len(rows), n_target, args.ratio * 100, args.max_per_group))

    pool = [r for r in rows if (r["box_long"] or 0) >= args.min_box]
    if args.min_score is not None:
        pool = [r for r in pool if (r["score"] or 0) >= args.min_score]
    print("达标池 %d 张（鸟框>=%d）" % (len(pool), args.min_box))
    if len(pool) < n_target:
        print("  达标池不足，放宽为全部有鸟帧")
        pool = rows

    picks, cnt = [], {}
    for r in pool:
        if len(picks) >= n_target:
            break
        gid = r["group_id"]
        if cnt.get(gid, 0) >= args.max_per_group:
            continue
        cnt[gid] = cnt.get(gid, 0) + 1
        picks.append(r)
    if len(picks) < n_target:
        for r in pool:
            if len(picks) >= n_target:
                break
            if r in picks:
                continue
            if cnt.get(r["group_id"], 0) >= args.max_per_group + 1:
                continue
            cnt[r["group_id"]] = cnt.get(r["group_id"], 0) + 1
            picks.append(r)
    picks.sort(key=lambda r: -(r["score"] or 0))
    _do_export(con, picks, args)


def _do_export(con, picks, args):
    out = os.path.abspath(args.out)
    d_full = os.path.join(out, "01_全幅")
    d_crop = os.path.join(out, "02_裁切")
    os.makedirs(d_full, exist_ok=True)
    os.makedirs(d_crop, exist_ok=True)
    if args.clean:
        for d in (d_full, d_crop):
            for f in os.listdir(d):
                if f.lower().endswith(".jpg"):
                    os.remove(os.path.join(d, f))

    index = []
    ok = 0
    for rank, r in enumerate(picks, 1):
        sp = r["species_final"] or r["species"] or "待定"
        base = "%03d_G%03d_%s_%s" % (rank, r["group_id"] or 0,
                                     os.path.splitext(r["name"])[0], _safe(sp))
        try:
            full, crop = _export_one(r, base, d_full, d_crop, args.jpeg_quality)
        except Exception as e:
            print("  ! %s 导出失败：%s" % (r["name"], e))
            continue
        ok += 1
        index.append({
            "排名": rank, "组": r["group_id"], "文件": r["name"], "目录": r["dir"],
            "路径": r["path"], "时间": r["shot_at"], "总分": r["score"],
            "检测置信度": r["conf"], "鸟框px": r["box_long"],
            "画面占比%": round((r["box_frac"] or 0) * 100, 2),
            "物种": sp,
            "物种置信度": None if r["species_final_src"] == "human_label" else r["species_p"],
            "物种来源": {"human_label": "人工确认", "human_global": "人工改正",
                        "human_group": "人工改正", "clip": "CLIP"}.get(r["species_final_src"], r["species_final_src"]),
            "对焦评分": r["q_focus"],
            "快门": r["shutter"], "ISO": int(r["iso"]) if r["iso"] else None,
            "光圈": r["fnum"],
            "焦距mm": r["focal"], "EV": r["ev"], "测光": r["meter"],
            "白平衡": r["wb"], "曝光模式": r["prog"], "镜头": r["lens"],
            "机身": r["camera"],
            "全幅": full, "裁切": crop,
        })
        if rank % 20 == 0:
            print("  导出 %d/%d" % (rank, len(picks)), flush=True)

    jp = os.path.join(out, "export_index.json")
    json.dump(index, open(jp, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    _write_csv(index, os.path.join(out, "清单.csv"))
    print("\n导出 %d 张 → %s" % (ok, out))
    print("  01_全幅/  02_裁切/  清单.csv  export_index.json")
    con.close()


def _safe(s):
    for ch in '\\/:*?"<>|':
        s = s.replace(ch, "_")
    return s


def _export_one(r, base, d_full, d_crop, q=95):
    import numpy as np
    import cv2
    path = r["path"]
    ext = r["ext"] or os.path.splitext(path)[1].lower()
    # 全幅：RAW 用内嵌 JPEG 原样写；位图直接复制
    full_img = None
    if ext in RAW_EXT:
        try:
            import rawpy
            with rawpy.imread(path) as rw:
                th = rw.extract_thumb()
            if th.format == rawpy.ThumbFormat.JPEG:
                full_img = cv2.imdecode(np.frombuffer(th.data, np.uint8), cv2.IMREAD_COLOR)
            else:
                full_img = cv2.cvtColor(th.data, cv2.COLOR_RGB2BGR)
        except Exception:
            full_img = None
    else:
        full_img = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
    if full_img is None:
        raise RuntimeError("无法读取图像")
    fp = os.path.join(d_full, base + ".jpg")
    cv2.imencode(".jpg", full_img, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(fp)

    # 裁切：框外扩 12%，不放大
    box = json.loads(r["box"])
    H, W = full_img.shape[:2]
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    px, py = bw * 0.12, bh * 0.12
    X1, Y1 = max(0, int(x1 - px)), max(0, int(y1 - py))
    X2, Y2 = min(W, int(x2 + px)), min(H, int(y2 + py))
    if X2 - X1 < 8 or Y2 - Y1 < 8:
        raise RuntimeError("裁切区域过小")
    crop = full_img[Y1:Y2, X1:X2]
    cp = os.path.join(d_crop, base + "_裁切.jpg")
    cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, q])[1].tofile(cp)
    return os.path.basename(fp), os.path.basename(cp)


def _write_csv(index, path):
    import csv
    cols = ["排名", "组", "文件", "目录", "时间", "总分", "对焦评分", "检测置信度",
            "鸟框px", "画面占比%", "物种", "物种置信度", "物种来源",
            "快门", "ISO", "光圈", "焦距mm", "EV", "测光", "白平衡", "曝光模式",
            "镜头", "机身", "全幅", "裁切", "路径"]
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in index:
            w.writerow([r.get(c, "") for c in cols])


# ============================== sql / label ==============================

def cmd_sql(args):
    con = connect(args.db)
    cur = con.execute(args.query)
    if cur.description:
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
        print(" | ".join(cols))
        print("-" * 60)
        for r in rows[:args.limit]:
            print(" | ".join("" if v is None else str(v) for v in r))
        if len(rows) > args.limit:
            print("... 共 %d 行（--limit 调整）" % len(rows))
    else:
        con.commit()
        print("影响 %d 行" % cur.rowcount)
    con.close()


def cmd_backup(args):
    """备份数据库，文件名带 schema 版本与时间戳

    为什么必须做（P3-4）：
        connect() 里的 MIGRATE_COLS 靠 ALTER TABLE ADD COLUMN 自动补列，
        只能前进不能回退。一旦迁移出错，没有备份就没法恢复。
    """
    import shutil
    from datetime import datetime as _dt
    db = args.db
    if not os.path.isfile(db):
        print("数据库不存在：%s" % db)
        return
    uv = 0
    try:
        c = sqlite3.connect(db, timeout=30)
        uv = c.execute("PRAGMA user_version").fetchone()[0]
        # 迁移前先 checkpoint，保证 -wal 内容合并进主库
        try:
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass
        c.close()
    except sqlite3.Error:
        pass
    stamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    out = args.out or ("%s.bak_v%d_%s" % (db, uv, stamp))
    shutil.copy2(db, out)
    size = os.path.getsize(out) / 1048576
    print("已备份：%s" % out)
    print("  schema v%d  %.1f MB" % (uv, size))

    # 清理旧备份
    d = os.path.dirname(db) or "."
    base = os.path.basename(db)
    baks = sorted([os.path.join(d, f) for f in os.listdir(d) if f.startswith(base + ".bak")])
    if args.keep and len(baks) > args.keep:
        for p in baks[:len(baks) - args.keep]:
            try:
                os.remove(p)
                print("  清理旧备份：%s" % os.path.basename(p))
            except OSError:
                pass


def cmd_restore(args):
    """从备份恢复（会先把当前库备份一次，避免误操作）"""
    import shutil
    db = args.db
    f = args.file
    if not os.path.isfile(f):
        print("备份文件不存在：%s" % f)
        return
    if not args.yes:
        print("这会覆盖当前数据库：%s" % db)
        print("确认请加 --yes")
        return
    if os.path.isfile(db):
        stamp = __import__("datetime").datetime.now().strftime("%Y%m%d_%H%M%S")
        safety = "%s.bak_before_restore_%s" % (db, stamp)
        shutil.copy2(db, safety)
        print("已先把当前库备份到：%s" % os.path.basename(safety))
    for suf in ("-wal", "-shm"):
        p = db + suf
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError:
                pass
    shutil.copy2(f, db)
    c = sqlite3.connect(db, timeout=30)
    uv = c.execute("PRAGMA user_version").fetchone()[0]
    n = c.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
    c.close()
    print("已恢复：schema v%d，照片 %d 张" % (uv, n))


def cmd_backups(args):
    db = args.db
    d = os.path.dirname(db) or "."
    base = os.path.basename(db)
    items = []
    for f in os.listdir(d):
        if f.startswith(base + ".bak"):
            p = os.path.join(d, f)
            st = os.stat(p)
            items.append((st.st_mtime, f, st.st_size))
    if not items:
        print("没有备份")
        return
    items.sort(reverse=True)
    print("=== 数据库备份（%d 个）===" % len(items))
    from datetime import datetime as _dt
    for mt, name, sz in items:
        print("  %s  %8.1f MB  %s"
              % (_dt.fromtimestamp(mt).strftime("%Y-%m-%d %H:%M"), sz / 1048576, name))


def cmd_label(args):
    """从 CSV 回写标注：优先用 id / path 唯一定位；仅有 file 时重名必须报错不猜。

    列：id 或 path（推荐）/ file,species,verdict,reason,note。
    v3.10.0 修：旧 SQL 按 name LIMIT 1，9L5A0001.CR2 等 4 个同名文件会写错 nobird 旧记录。
    """
    import csv
    con = connect(args.db)
    n = skipped = 0
    with open(args.csv, encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            rid = (row.get("id") or row.get("ID") or "").strip()
            path = (row.get("path") or row.get("路径") or row.get("完整路径") or "").strip()
            fn = (row.get("file") or row.get("文件名") or row.get("文件") or "").strip()
            pid = None
            if rid:
                try:
                    rid_i = int(rid)
                except ValueError:
                    print("  ! id 不是整数：%r，跳过" % rid)
                    skipped += 1
                    continue
                hit = con.execute("SELECT id FROM photos WHERE id=?", (rid_i,)).fetchone()
                if hit:
                    pid = hit[0]
            elif path:
                hit = con.execute("SELECT id FROM photos WHERE path=?", (path,)).fetchone()
                if not hit:
                    hit = con.execute("SELECT id FROM photos WHERE path=?", (os.path.abspath(path),)).fetchone()
                if hit:
                    pid = hit[0]
            elif fn:
                cands = [r[0] for r in con.execute(
                    "SELECT id FROM photos WHERE name=? ORDER BY online DESC, id LIMIT 20", (fn,))]
                if len(cands) == 1:
                    pid = cands[0]
                elif len(cands) > 1:
                    print("  ! 文件名 %s 有 %d 条同名记录（id=%s），请用 id 或 path 列；跳过"
                          % (fn, len(cands), ",".join(str(x) for x in cands[:8]) + ("…" if len(cands) > 8 else "")))
                    skipped += 1
                    continue
            if pid is None:
                print("  ? 找不到 %s" % (rid or path or fn or "(空行)"))
                skipped += 1
                continue
            con.execute("""INSERT INTO labels(photo_id,species,verdict,reason,note,by,at)
                           VALUES(?,?,?,?,?,?,?)
                           ON CONFLICT(photo_id) DO UPDATE SET
                             species=excluded.species, verdict=excluded.verdict,
                             reason=excluded.reason, note=excluded.note,
                             by=excluded.by, at=excluded.at""",
                        (pid, row.get("species") or row.get("物种"),
                         row.get("verdict") or row.get("判定"),
                         row.get("reason") or row.get("原因"),
                         row.get("note") or row.get("备注"),
                         args.by, datetime.now().isoformat(timespec='seconds')))
            n += 1
    con.commit()
    print("写入标注 %d 条，跳过 %d 条（重名/找不到）" % (n, skipped))
    con.close()


def cmd_exif(args):
    """只回填 EXIF（快门/ISO/光圈/焦距/EV/测光/白平衡/镜头/机身SN）。
    不读像素、不跑检测 —— 4600 张约 1 分钟。默认只补缺失字段。"""
    from concurrent.futures import ThreadPoolExecutor
    con = connect(args.db)
    t0 = time.time()

    sql = "SELECT id,path,ext FROM photos"
    cond = []
    if not args.force:
        # 只挑有明显缺口的记录，避免全量重读网络盘
        cond.append("(iso IS NULL OR shutter IS NULL OR shutter_s IS NULL "
                    "OR lens IS NULL OR lens='' OR ev IS NULL)")
    if args.online_only:
        cond.append("online=1")
    if args.where:
        cond.append("(%s)" % args.where)
    if cond:
        sql += " WHERE " + " AND ".join(cond)
    if args.limit:
        sql += " LIMIT %d" % args.limit
    rows = con.execute(sql).fetchall()
    if not rows:
        print("没有需要回填的记录")
        con.close()
        return
    print("待回填 %d 张，%d 线程…" % (len(rows), args.jobs))

    def work(r):
        try:
            return r[0], read_exif(r[1])
        except Exception:
            return r[0], {}

    buf, done, ok_n = [], 0, 0
    with ThreadPoolExecutor(max_workers=args.jobs) as ex:
        for pid, ex_d in ex.map(work, rows, chunksize=32):
            done += 1
            if ex_d:
                ok_n += 1
                buf.append((ex_d, pid))
            if len(buf) >= 500:
                _write_exif(con, buf, overwrite=args.force)
                buf = []
            if done % 500 == 0:
                el = time.time() - t0
                print("  %d/%d  %.0fs  ETA %.0fs"
                      % (done, len(rows), el, el / done * (len(rows) - done)), flush=True)
    if buf:
        _write_exif(con, buf, overwrite=args.force)
    con.commit()

    print("回填完成：成功 %d / %d，用时 %.1f 秒" % (ok_n, len(rows), time.time() - t0))
    print("字段覆盖：")
    for c in ["iso", "fnum", "focal", "shutter", "shutter_s", "ev",
              "meter", "wb", "prog", "lens", "camera", "body_sn"]:
        n = con.execute("SELECT COUNT(*) FROM photos WHERE %s IS NOT NULL AND %s!=''" % (c, c)).fetchone()[0]
        tot = con.execute("SELECT COUNT(*) FROM photos").fetchone()[0]
        print("  %-10s %5d / %d  (%.0f%%)" % (c, n, tot, 100.0 * n / max(1, tot)))
    con.close()


def _write_exif(con, buf, overwrite=False):
    """默认 COALESCE 保留已有非空值；--force 时新读到的非空值覆盖旧值（修 v3.9.0 无法纠正错 EXIF）。"""
    if overwrite:
        sql = """UPDATE photos SET
            shot_at=COALESCE(NULLIF(?,''),shot_at), iso=COALESCE(?,iso), fnum=COALESCE(?,fnum),
            focal=COALESCE(?,focal), shutter=COALESCE(NULLIF(?,''),shutter),
            shutter_s=COALESCE(?,shutter_s),
            lens=COALESCE(NULLIF(?,''),lens), camera=COALESCE(NULLIF(?,''),camera),
            ev=COALESCE(?,ev), meter=COALESCE(NULLIF(?,''),meter),
            wb=COALESCE(NULLIF(?,''),wb), prog=COALESCE(NULLIF(?,''),prog),
            body_sn=COALESCE(NULLIF(?,''),body_sn)
            WHERE id=?"""
    else:
        sql = """UPDATE photos SET
            shot_at=COALESCE(shot_at,?), iso=COALESCE(iso,?), fnum=COALESCE(fnum,?),
            focal=COALESCE(focal,?), shutter=COALESCE(NULLIF(shutter,''),?),
            shutter_s=COALESCE(shutter_s,?),
            lens=COALESCE(NULLIF(lens,''),?), camera=COALESCE(NULLIF(camera,''),?),
            ev=COALESCE(ev,?), meter=COALESCE(NULLIF(meter,''),?),
            wb=COALESCE(NULLIF(wb,''),?), prog=COALESCE(NULLIF(prog,''),?),
            body_sn=COALESCE(NULLIF(body_sn,''),?)
            WHERE id=?"""
    con.executemany(sql,
                     [(d.get("shot_at"), d.get("iso"), d.get("fnum"), d.get("focal"),
                       d.get("shutter"), d.get("shutter_s"), d.get("lens"), d.get("camera"),
                       d.get("ev"), d.get("meter"), d.get("wb"), d.get("prog"),
                       d.get("body_sn"), pid) for d, pid in buf])
    con.commit()


def cmd_init(args):
    # 第一次 connect 确保核心表存在（此时 photos 可能尚不存在）；
    # SCHEMA 建完基础表后必须再 connect 一次，才会把 MIGRATE_COLS 全量补齐
    # （v3.10.0 修：旧实现空库 init 后缺 28 个物种/美学/评分列，viewer 直接 500）。
    con = connect(args.db)
    con.executescript(SCHEMA)
    con.execute("PRAGMA user_version=%d" % SCHEMA_VERSION)
    con.commit()
    con.close()
    con = connect(args.db)       # photos 已存在 → 补全部迁移列 + 索引 + enhancements
    con.close()
    print("数据库已就绪：%s（完整 schema v%d）" % (os.path.abspath(args.db), SCHEMA_VERSION))


def cmd_version(args):
    from _version import COMPONENTS, RELEASE_DATE, STATUS, describe
    print(describe())
    print("数据库：%s" % os.path.abspath(args.db))
    if os.path.exists(args.db):
        c = connect(args.db)
        sv = c.execute("PRAGMA user_version").fetchone()[0]
        print("schema 版本：%d（代码期望 %d）%s" %
              (sv, SCHEMA_VERSION, "OK" if sv == SCHEMA_VERSION else "⚠ 需迁移"))
        for k, v in SCHEMA_HISTORY.items():
            print("  v%d %s%s" % (k, v, "  ← 当前" if k == sv else ""))
        print("\n数据：")
        for label, sql in [
            ("照片总数", "SELECT COUNT(*) FROM photos"),
            ("在线", "SELECT COUNT(*) FROM photos WHERE online=1"),
            ("有鸟", "SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'"),
            ("连拍组", "SELECT COUNT(DISTINCT group_id) FROM photos WHERE group_id IS NOT NULL"),
            ("物种", "SELECT COUNT(DISTINCT species_final) FROM photos WHERE species_final IS NOT NULL"),
            ("工具测量", "SELECT COUNT(*) FROM tool_measurements"),
            ("工具运行", "SELECT COUNT(*) FROM tool_runs"),
        ]:
            print("  %-8s %s" % (label, c.execute(sql).fetchone()[0]))
        c.close()
    print("\n组件版本：")
    for k, v in COMPONENTS.items():
        print("  %-22s %s" % (k, v))
    print("\n发布日期：%s   状态：%s" % (RELEASE_DATE, STATUS))
    print("变更日志：CHANGELOG.md")


# ============================== CLI ==============================

def main():
    ap = argparse.ArgumentParser(description="鸟片数据库")
    ap.add_argument("--db", default=DEFAULT_DB, help="数据库路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="建库")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("version", help="查看版本与数据库状态")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("scan", help="扫描文件入库")
    p.add_argument("src")
    p.add_argument("--recursive", action="store_true")
    p.add_argument("--scan-workers", type=int, default=0,
                   help="递归扫描的目录枚举线程数；0=自动(最多8)，1=单线程")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("process", help="检测+质量（耗 CPU）")
    p.add_argument("--jobs", type=int, default=max(2, (os.cpu_count() or 4) - 1))
    p.add_argument("--conf", type=float, default=0.30)
    p.add_argument("--imgsz", type=int, default=1280)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--retry", action="store_true", help="含之前失败的")
    p.add_argument("--onnx", nargs="?", const="", default=None, metavar="MODEL",
                   help="用 ONNX Runtime 后端做 YOLO 检测（可选给 .onnx 路径；默认 "
                        "_external/onnx/yolo11n_1280.onnx）；不给则走原 PyTorch")
    p.set_defaults(func=cmd_process)

    p = sub.add_parser("import", help="scan + process 一条龙")
    p.add_argument("src")
    p.add_argument("--recursive", action="store_true")
    p.add_argument("--jobs", type=int, default=max(2, (os.cpu_count() or 4) - 1))
    p.add_argument("--conf", type=float, default=0.30)
    p.add_argument("--imgsz", type=int, default=1280)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--onnx", nargs="?", const="", default=None, metavar="MODEL",
                   help="用 ONNX Runtime 后端（同 process --onnx）")
    p.set_defaults(func=None)   # 在 main 里特殊处理

    p = sub.add_parser("group", help="连拍分组（默认增量，组号不变）")
    p.add_argument("--gap", type=float, default=3.0, help="秒")
    p.add_argument("--rebuild", action="store_true", help="全量重排，组号会变")
    p.add_argument("--engine", choices=("auto", "python", "rust"), default="auto",
                   help="auto=有 birddb-rs 且 schema 匹配则用纯 Rust，否则原 Python（默认）")
    p.set_defaults(func=cmd_group)

    p = sub.add_parser("score", help="重算旧技术分 v1（细项后综合分用 final_score.py）")
    p.add_argument("--engine", choices=("auto", "python", "rust"), default="auto",
                   help="auto=有 birddb-rs 且 schema 匹配则用纯 Rust，否则原 Python（默认）")
    p.set_defaults(func=cmd_score)

    p = sub.add_parser("exif", help="回填 EXIF（快门/ISO/光圈/焦距/EV…）")
    p.add_argument("--jobs", type=int, default=8)
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--force", action="store_true", help="全部重读，不只补缺失")
    p.add_argument("--online-only", action="store_true", help="只处理源文件还在的")
    p.add_argument("--where", default="", help="自定义 SQL 条件")
    p.set_defaults(func=cmd_exif)

    p = sub.add_parser("relocate", help="换盘/搬移后重新指向源文件")
    p.add_argument("src", help="新的根目录")
    p.add_argument("--dry-run", action="store_true", help="只预览不动库")
    p.set_defaults(func=cmd_relocate)

    p = sub.add_parser("verify", help="核对源文件是否还在")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("stats", help="统计")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("export", help="导出精华")
    p.add_argument("--out", required=True)
    p.add_argument("--ratio", type=float, default=0.10)
    p.add_argument("--max-per-group", type=int, default=3)
    p.add_argument("--min-box", type=int, default=400)
    p.add_argument("--min-score", type=float, default=None)
    p.add_argument("--jpeg-quality", type=int, default=95)
    p.add_argument("--clean", action="store_true", help="先清空目标目录旧 jpg")
    p.add_argument("--use-labels", action="store_true", help="只用人工 pick 标注导出")
    p.add_argument("--exclude", default="", help="排除的物种，逗号分隔")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("sql", help="直接查库")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=50)
    p.set_defaults(func=cmd_sql)

    p = sub.add_parser("backup", help="备份数据库（带版本号，迁移前必做）")
    p.add_argument("--out", default="", help="备份路径，默认 鸟片库.db.bak_<schema>_<时间>")
    p.add_argument("--keep", type=int, default=10, help="最多保留几个备份")
    p.set_defaults(func=cmd_backup)

    p = sub.add_parser("restore", help="从备份恢复（会先备份当前库）")
    p.add_argument("file")
    p.add_argument("--yes", action="store_true", help="确认覆盖")
    p.set_defaults(func=cmd_restore)

    p = sub.add_parser("backups", help="列出所有备份")
    p.set_defaults(func=cmd_backups)

    p = sub.add_parser("label", help="CSV 回写标注")
    p.add_argument("csv")
    p.add_argument("--by", default="manual")
    p.set_defaults(func=cmd_label)

    args = ap.parse_args()
    if args.cmd == "init" or not os.path.exists(args.db):
        os.makedirs(os.path.dirname(os.path.abspath(args.db)), exist_ok=True)
        con = connect(args.db)
        con.executescript(SCHEMA)
        con.commit()
        con.close()

    if args.cmd == "import":
        a1 = argparse.Namespace(db=args.db, src=args.src, recursive=args.recursive)
        n = cmd_scan(a1)
        a2 = argparse.Namespace(db=args.db, jobs=args.jobs, conf=args.conf,
                                imgsz=args.imgsz, model=args.model, limit=0, retry=False,
                                onnx=getattr(args, "onnx", None))
        cmd_process(a2)
        cmd_group(argparse.Namespace(db=args.db, gap=3.0, rebuild=False))
        cmd_score(argparse.Namespace(db=args.db))
        cmd_stats(argparse.Namespace(db=args.db))
        return

    args.func(args)


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    main()

# -*- coding: utf-8 -*-
"""鸟片库项目版本单一真相源。
所有脚本从此处读版本号；改版本只改这一个文件。
版本号规则见 CHANGELOG.md 第一节。
"""
PROJECT = "鸟片库 · 拍鸟照片整理流水线"
VERSION = "3.9.0"
RELEASE_DATE = "2026-12-28"
SCHEMA_VERSION = 12         # v3.9.0 未改 schema；仍是 v3.8.0 后置综合评分字段
STATUS = "stable"

# 组件版本（各脚本独立演进时在这里登记）
COMPONENTS = {
    # ---- 核心 ----
    "birddb.py": "2.6.0",          # ONNX YOLO 可选后端 + Rust group/score 自动派发 + 稳定百分位（v3.9.0）
    "viewer.py": "3.3.0",          # 默认综合分 v2 + 分数拆解 + 旧技术分对照（v3.8.0）
    "photo_enhance.py": "1.1.0",   # GPU/auto 设备选择 + 重点片 x4plus showcase（v3.9.0）
    "final_score.py": "1.0.0",     # 新增：全部细项完成后的后置综合评分 v2（late-fusion-v1）
    "onnx_models.py": "1.0.0",     # ONNX Runtime 三模型封装（YOLO/BirdTrace/TOPIQ，v3.9.0）
    "onnx_export.py": "1.0.0",     # 三模型 ONNX 导出 + 校验（v3.9.0）
    "rust_accel.py": "1.0.0",      # birddb.py → birddb-rs group/score 可选桥（v3.9.0）
    "raw_develop.py": "1.0.0",     # RawTherapee 真 RAW 开发包装（v3.9.0）
    "superres_bench.py": "1.0.0",  # x4v3/x4plus/SwinIR/SPAN 同输入 CPU/GPU 基准（v3.9.0）
    "species_calendar.py": "1.0.0", # 新增：物种×日期时间表 + SQL 视图 + CSV/XLSX/HTML 导出
    "release.py": "1.1.0",         # 组件版本漂移检查
    "pipeline.py": "1.3.0",         # 完成判据修正 + retry-failed + failures + 后置评分（v3.8.0）
    # ---- AI 判断 ----
    "ai_common.py": "1.0.0",       # 新增：重试/退避/解码缓存/失败记账
    "ai_arbitrate.py": "2.0.0",    # B1 修复：ok 判定 + 截断识别
    "ai_extra.py": "1.2.0",        # B2 修复 + 走公共模块
    "ai_extra2.py": "1.2.0",       # 走公共模块
    "ai_group.py": "1.0.0",        # 新增：合并三脚本 + 幂等缓存
    "aesthetic_norm.py": "1.0.0",
    "knowledge_build.py": "1.0.0",
    "clear_labels.py": "1.0.0",
    # ---- 物种识别 ----
    "species.py": "1.3.0",
    "species_bt.py": "1.2.0",      # 可选 ONNX Runtime 后端（v3.9.0）
    "species_373.py": "1.0.0",
    "species_birder.py": "1.0.0",
    "species_meta.py": "1.0.0",    # 新增：查表替代 AI 猜（B4/B7）
    "birdbench.py": "1.0.0",       # 新增：真值基准（P2-1）
    "group_audit.py": "1.0.0",     # 新增：连拍分组质量审计与拆分
    "ai_agent_bridge.py": "1.2.0", # Agent 视觉判断桥接（已判完 1174 张）
    "hash_fill.py": "1.1.0",       # 新增：SHA256/MD5 内容哈希
    "exif_fill.py": "1.1.0",       # 新增：补 focal/aperture/lens/W/H
    "topiq_score.py": "1.2.0",     # 可选 ONNX Runtime 后端（v3.9.0）
    "quality_scan.py": "1.1.0",    # 新增：曝光/噪点/对比度体检
    "register_all.py": "1.1.0",    # 新增：非照片文件登记
    "intake.py": "1.1.0",          # 新增：新批次入库（I盘优先，掉盘切Z盘）
    "dup_analyze.py": "1.0.0",      # 新增：重复照片分析（字节级/同名同大）
    "reorganize.py": "1.0.0",       # 新增：按拍摄日期整理 + 清理重复
    "ensemble_species.py": "1.1.0",
    "birdpose.py": "1.0.0",
    # ---- 数据与导出 ----
    "db_optimize.py": "1.0.0",     # 新增：索引/生成列/ANALYZE（P1-4）
    "dedupe.py": "1.0.0",          # 新增：相似帧聚类（P4-3）
    "export_best.py": "1.0.0",     # 新增：每组最佳帧导出（P4-1）
    "make_guide.py": "1.0.0",      # 新增：物种图鉴（P4-2）
    "protect_check.py": "1.0.0",   # 新增：保护物种预警（P4-4）
    "timeline.py": "1.0.0",        # 新增：时间线分析（P4-5）
    "make_xlsx.py": "1.2.0",
    "make_tool_report.py": "1.0.0",
    "species_exposure.py": "1.0.0",
    "backup_by_date.py": "1.0.0",
    # ---- 外部工具桥接 ----
    "tools_bridge.py": "1.1.0",
    "tool_firefly373.py": "1.0.0",
    "tool_synthet_eye.py": "1.0.0",
    "tool_gui_import.py": "1.0.0",
}

# schema 版本演进（与 PRAGMA user_version 对应）
SCHEMA_HISTORY = {
    1: "2026-12-10 初始建库：photos/detections/groups/labels/imports 五表",
    2: "2026-12-11 online + last_seen（源文件可消失）",
    3: "2026-12-11 EXIF 扩展：shutter_s/ev/meter/wb/prog/body_sn",
    4: "2026-12-11 外部工具：q_eye/species_alt 等 5 列 + tool_runs/tool_measurements",
    5: "2026-12-14 BirdTrace + 姿态动作：species_bt/ens、eye_*/head_sharp/q_head、action/flight_p、roi_px",
    6: "2026-12-14 AI 连拍组裁决：photos.species_ai2* 11 列 + bird_arbitration 表",
    7: "2026-12-14 识别知识库：bird_knowledge / _feat / _case 三表（沉淀 AI 判断依据与特征）",
    8: "2026-12-14 AI 扩展判断 + birder：ai_age/sex/pose/habitat/plumage/behavior/quality 等 20 列",
    9: "2026-12-14 AI 生态属性 + 摄影美学：ai_resident/protect/rarity/aesthetic/comp/light/env 等 11 列",
    10: "2026-12-15 内容哈希 + 感知哈希 + 缺失 EXIF：sha256/md5/phash/aperture/file_type/hash_at/exif_fixed_at（v3.4.0 已加列，但当时误把 SCHEMA_VERSION 留在 9；v3.7.0 补记）",
    11: "2026-12-27 非破坏性后期成片表 enhancements（photo_enhance.py v3.7.0；独立于 photos，不覆盖原件与识别评分）",
    12: "2026-12-27 后置综合评分 v2：photos.score_final / score_parts / score_final_ver / score_final_at（final_score.py v3.8.0；旧 score 保留为早期技术分）",
}


def describe():
    return "%s v%s (%s, %s)" % (PROJECT, VERSION, RELEASE_DATE, STATUS)

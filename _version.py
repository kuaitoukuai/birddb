# -*- coding: utf-8 -*-
"""鸟片库项目版本单一真相源。
所有脚本从此处读版本号；改版本只改这一个文件。
版本号规则见 CHANGELOG.md 第一节。
"""
PROJECT = "鸟片库 · 拍鸟照片整理流水线"
VERSION = "2.1.0"
RELEASE_DATE = "2026-12-14"
SCHEMA_VERSION = 9          # 见 CHANGELOG.md「数据库 schema 版本对照」
STATUS = "stable"           # stable | rc | dev

# 组件版本（各脚本独立演进时在这里登记）
COMPONENTS = {
    "birddb.py": "2.0.0",
    "viewer.py": "2.5.0",
    "release.py": "1.0.0",
    "pipeline.py": "1.0.0",
    "species.py": "1.3.0",
    "species_bt.py": "1.1.0",
    "species_373.py": "1.0.0",
    "species_birder.py": "1.0.0",
    "birdpose.py": "1.0.0",
    "ensemble_species.py": "1.1.0",
    "ai_arbitrate.py": "1.1.0",
    "ai_extra.py": "1.1.0",
    "ai_extra2.py": "1.1.0",
    "aesthetic_norm.py": "1.0.0",
    "knowledge_build.py": "1.0.0",
    "clear_labels.py": "1.0.0",
    "tools_bridge.py": "1.1.0",
    "tool_firefly373.py": "1.0.0",
    "tool_synthet_eye.py": "1.0.0",
    "tool_gui_import.py": "1.0.0",
    "make_xlsx.py": "1.2.0",
    "make_tool_report.py": "1.0.0",
    "species_exposure.py": "1.0.0",
    "backfill_final.py": "1.0.0",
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
}


def describe():
    return "%s v%s (%s, %s)" % (PROJECT, VERSION, RELEASE_DATE, STATUS)

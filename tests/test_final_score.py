# -*- coding: utf-8 -*-
"""v3.8.0 后置综合评分单元测试：百分位、六维/权重、缺失跳过、真实库覆盖。"""
import json
import os
import sqlite3
import sys

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import final_score as FS

DB = os.path.join(HERE, "鸟片库.db")


def _row(**kw):
    base = {
        "id": 1, "score": 80.0, "q_focus": 10.0, "q_head": 400.0, "topiq": 5.0,
        "ai_quality": "优", "eye_l_vis": 0.8, "eye_r_vis": 0.1,
        "ai_eye_contact": "看镜头", "ai_pose": "正面",
        "ai_aesthetic": 80.0, "ai_aes_norm": 80.0, "ai_aes_in_group": 100.0,
        "ai_bg_clean": 0.8, "ai_light": "顺光", "ai_comp": "黄金分割",
        "over": 0.0, "under": 0.0, "box_long": 2400.0,
        "species_ai2": "池鹭", "species_ai2_p": 0.9, "species_ai2_stab": 0.9,
        "pose_at": "2026-12-25 10:00:00", "ai_extra_at": "x", "ai_extra2_at": "x",
    }
    base.update(kw)
    return base


def test_percentile_average_rank_ties():
    p = FS.percentile_values(["a", "b", "c", "d"], [10, 20, 20, 40])
    assert p["a"] == 0.0
    assert p["b"] == p["c"] == pytest.approx(50.0)
    assert p["d"] == 100.0
    assert FS.percentile_values([], []) == {}


def test_score_one_dimensions_and_total():
    total, parts = FS.score_one(_row(), {"q_focus": 100, "q_head": 100, "topiq": 90})
    d = parts["dims"]
    assert d["clarity"] == 100.0
    assert d["eye_pose"] == 90.8          # 0.4*80 + 0.35*100 + 0.25*95
    assert d["aesthetic"] == 87.0         # 20+24+15+8+10+10
    assert d["technical"] == 95.0         # 0.5*90 + 0.5*100
    assert d["subject"] == 100.0
    assert d["species_trust"] == 87.3     # 90 * (0.7 + 0.3*0.9)
    assert total == 93.0                  # 25 + 13.62 + 21.75 + 9.5 + 10 + 13.095
    assert parts["version"] == "late-fusion-v1"
    assert sum(parts["weights"].values()) == pytest.approx(1.0)
    assert parts["missing"] == []


def test_unknown_species_gets_zero_trust_and_missing_stability_default():
    total, parts = FS.score_one(_row(species_ai2="无法判断", species_ai2_p=0.9),
                                {"q_focus": 50, "q_head": 50, "topiq": 50})
    assert parts["dims"]["species_trust"] == 0.0
    assert total < FS.score_one(_row(), {"q_focus": 50, "q_head": 50, "topiq": 50})[0]

    total2, parts2 = FS.score_one(_row(species_ai2_stab=None),
                                  {"q_focus": 50, "q_head": 50, "topiq": 50})
    # 自洽率缺失按 0.85：90*(0.7+0.3*0.85)=85.95
    assert parts2["dims"]["species_trust"] == 86.0
    assert parts2["inputs"]["species_stab"] == 0.85


def test_compute_all_skips_incomplete_rows():
    good = _row(id=1); bad = _row(id=2, topiq=None)
    res, skipped = FS.compute_all([good, bad])
    assert len(res) == 1 and skipped == 1
    assert res[0]["id"] == 1
    assert len(res[0]["parts"]["dims"]) == 6


@pytest.mark.skipif(not os.path.isfile(DB), reason="数据库不存在")
def test_overall_scores_populated_for_all_online_birds():
    c = sqlite3.connect(DB, timeout=30)
    n = c.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'").fetchone()[0]
    nf = c.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' "
                   "AND score_final IS NOT NULL AND score_parts IS NOT NULL").fetchone()[0]
    assert n == nf > 0
    lo, hi = c.execute("SELECT MIN(score_final),MAX(score_final) FROM photos "
                       "WHERE online=1 AND status='bird'").fetchone()
    assert 0.0 <= lo <= hi <= 100.0
    raw = c.execute("SELECT score_parts FROM photos WHERE id=17879").fetchone()[0]
    p = json.loads(raw)
    assert set(p["dims"]) == set(FS.WEIGHTS)
    assert sum(p["weights"].values()) == pytest.approx(1.0)
    c.close()

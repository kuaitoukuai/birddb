# -*- coding: utf-8 -*-
"""v3.10 审计修复的隔离回归测试：不读不写生产 鸟片库.db。"""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import aesthetic_norm as AN
import final_score as FS
import intake
import pipeline
import species_calendar as SC


def _pipe_args(db, **kw):
    base = dict(db=str(db), scan="", jobs=6, ai_jobs=8, samples=3, limit=0,
                retry_failed=False, only="", start="", force=False, dry_run=False)
    base.update(kw)
    return argparse.Namespace(**base)


def _intake_args(db, **kw):
    base = dict(db=str(db), jobs=6, limit=0, force=False, dry_run=False)
    base.update(kw)
    return argparse.Namespace(**base)


# ---------------------------------------------------------------- A. --db

def test_pipeline_every_command_passes_db_before_subcommand(tmp_path):
    db = os.path.abspath(tmp_path / "pipeline.db")
    a = _pipe_args(db)
    for step in pipeline.STEPS:
        cmd = pipeline.build_cmd(step, a)
        assert cmd[0] == pipeline.PY
        assert cmd[1] == step[3][0]
        assert cmd[2:4] == ["--db", db], (step[0], cmd)
        assert cmd.count("--db") == 1


def test_pipeline_process_and_ai_retry_flags(tmp_path):
    a = _pipe_args(tmp_path / "p.db", retry_failed=True)
    steps = {s[0]: s for s in pipeline.STEPS}
    proc = pipeline.build_cmd(steps["process"], a)
    arb = pipeline.build_cmd(steps["ai_arbitrate"], a)
    assert "--retry" in proc and "--retry-failed" not in proc
    assert "--retry-failed" in arb and "--retry" not in arb


def test_pipeline_refuses_unknown_script_for_nondefault_db(tmp_path):
    with pytest.raises(ValueError, match="不支持 --db"):
        pipeline._with_db(["unknown_script.py"], str(tmp_path / "x.db"))
    assert pipeline._with_db(["unknown_script.py"], pipeline.DEFAULT_DB) == ["unknown_script.py"]


def test_pipeline_main_normalizes_and_uses_db(tmp_path, monkeypatch):
    db = str(tmp_path / "p.db")
    seen = {}

    def fake_status(a):
        seen["a"] = a.db
        seen["global"] = pipeline.DB

    monkeypatch.setattr(pipeline, "DB", pipeline.DEFAULT_DB)
    monkeypatch.setattr(pipeline, "cmd_status", fake_status)
    monkeypatch.setattr(sys, "argv", ["pipeline.py", "status", "--db", db])
    pipeline.main()
    assert seen == {"a": os.path.abspath(db), "global": os.path.abspath(db)}


def test_pipeline_pending_of_uses_passed_db_not_global(tmp_path, monkeypatch):
    db = tmp_path / "pending.db"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE photos(
        id INTEGER PRIMARY KEY, status TEXT, online INTEGER, score_final REAL,
        ai_aesthetic REAL, ai_aes_norm REAL, ai_aes_in_group REAL, group_id INTEGER)""")
    c.executemany("INSERT INTO photos VALUES(?,?,?,?,?,?,?,?)", [
        (1, "pending", 1, None, None, None, None, None),
        (2, "failed", 1, None, None, None, None, None),
        (3, "bird", 1, 50.0, 50.0, 50.0, 100.0, 1),
        (4, "bird", 1, None, 50.0, 50.0, None, 1),
        (5, "bird", 0, None, 50.0, 50.0, None, 1),
        (6, "nobird", 1, None, None, None, None, None),
    ])
    c.commit()
    c.close()
    monkeypatch.setattr(pipeline, "DB", str(tmp_path / "does_not_exist.db"))
    steps = {s[0]: s for s in pipeline.STEPS}
    assert pipeline.pending_of("process", steps["process"][4], str(db)) == 2
    assert pipeline.pending_of("final_score", steps["final_score"][4], str(db)) == 1
    # 组内缺归一只算 grouped 行；无组照片不归 aesthetic_norm 管。
    assert pipeline.pending_of("aesthetic_norm", steps["aesthetic_norm"][4], str(db)) == 1


def test_intake_every_step_passes_db_before_subcommand(tmp_path, monkeypatch):
    db = os.path.abspath(tmp_path / "intake.db")
    a = _intake_args(db)
    seen = []

    def fake_pending(sql, db=None):
        return 1

    def fake_run(cmd, **kwargs):
        seen.append(cmd)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(intake, "pending_of", fake_pending)
    monkeypatch.setattr(intake.subprocess, "run", fake_run)
    for step in intake.STEPS:
        ok, _ = intake.run_step(step, a, "X:/src")
        assert ok
    assert len(seen) == len(intake.STEPS)
    for step, cmd in zip(intake.STEPS, seen):
        assert cmd[0] == intake.PY
        assert cmd[1] == step[2][0]
        assert cmd[2:4] == ["--db", db], (step[0], cmd)
        assert cmd.count("--db") == 1


def test_intake_main_uses_db_and_dry_run_skips_source_io(tmp_path, monkeypatch):
    db = str(tmp_path / "i.db")
    seen = {}

    monkeypatch.setattr(intake, "DB", intake.DEFAULT_DB)
    monkeypatch.setattr(intake, "pick_source", lambda **kw: ("X:/src", "fake"))
    monkeypatch.setattr(intake, "run_step", lambda step, a, src: (seen.update(a=a.db, g=intake.DB) or True, 0.0))
    monkeypatch.setattr(sys, "argv", ["intake.py", "--db", db, "--steps", "process", "--dry-run"])
    intake.main()
    assert seen == {"a": os.path.abspath(db), "g": os.path.abspath(db)}


# ---------------------------------------------------------------- C. 美学并列

def test_pct_rank_uses_average_rank_not_max_rank():
    got = AN.pct_rank([("a", 10), ("b", 20), ("c", 20), ("d", 40)])
    assert got == {"a": 0.0, "b": 50.0, "c": 50.0, "d": 100.0}
    all_same = AN.pct_rank([(i, 50) for i in range(1, 5)])
    assert all(v == 50.0 for v in all_same.values())


def test_group_pct_rank_is_unique_deterministic_and_id_tiebreak():
    rows = [{"id": i, "ai_aesthetic": 50, "score_final": 60, "score": 70, "q_head": 80}
            for i in (4, 2, 3, 1)]
    got = AN.group_pct_rank(rows)
    assert sum(v == 100.0 for v in got.values()) == 1
    assert len(set(got.values())) == 4
    assert got[1] == 100.0       # 全同分：较小 id 取 100
    assert got[2] == 66.7 and got[3] == 33.3 and got[4] == 0.0
    # 次级键 score_final 更高者胜出
    rows2 = [
        {"id": 10, "ai_aesthetic": 50, "score_final": 70, "score": 1, "q_head": 1},
        {"id": 11, "ai_aesthetic": 50, "score_final": 60, "score": 999, "q_head": 999},
    ]
    assert AN.group_pct_rank(rows2)[10] == 100.0


def test_aesthetic_norm_main_all_tied_group_has_one_best(tmp_path, monkeypatch):
    db = tmp_path / "aes.db"
    c = sqlite3.connect(db)
    c.execute("""CREATE TABLE photos(
        id INTEGER PRIMARY KEY, group_id INTEGER, ai_aesthetic REAL, score REAL,
        score_final REAL, q_head REAL, online INTEGER, status TEXT)""")
    rows = [
        (1, 1, 50.0, 80, 60, 100, 1, "bird"),
        (2, 1, 50.0, 80, 60, 100, 1, "bird"),
        (3, 1, 50.0, 80, 60, 100, 1, "bird"),
        (4, 1, 50.0, 80, 60, 100, 1, "bird"),
        (5, 2, 10.0, 10, 10, 10, 1, "bird"),
        (6, 2, 20.0, 10, 10, 10, 1, "bird"),
        (7, 2, 30.0, 10, 10, 10, 1, "bird"),
        (8, None, 50.0, 80, 60, 100, 1, "bird"),
    ]
    c.executemany("INSERT INTO photos VALUES(?,?,?,?,?,?,?,?)", rows)
    c.commit()
    c.close()
    monkeypatch.setattr(sys, "argv", ["aesthetic_norm.py", "--db", str(db)])
    AN.main()
    c = sqlite3.connect(db)
    out = {r[0]: r[1:] for r in c.execute(
        "SELECT id,ai_aes_norm,ai_aes_in_group FROM photos ORDER BY id")}
    assert out[1][1] == 100.0
    assert sum(1 for i in (1, 2, 3, 4) if out[i][1] == 100.0) == 1
    assert sorted(out[i][1] for i in (5, 6, 7)) == [0.0, 50.0, 100.0]
    assert out[8][0] == 71.4 and out[8][1] is None
    assert all(out[i][0] < 100.0 for i in (1, 2, 3, 4))
    c.close()
    steps = {s[0]: s for s in pipeline.STEPS}
    assert pipeline.pending_of("aesthetic_norm", steps["aesthetic_norm"][4], str(db)) == 0


# ---------------------------------------------------------------- D. 失格清理

SCORE_COLS = (
    "id", "online", "status", "score", "q_focus", "q_head", "topiq", "ai_quality",
    "ai_aesthetic", "ai_aes_norm", "ai_aes_in_group", "pose_at", "ai_extra_at",
    "ai_extra2_at", "score_final", "score_parts", "score_final_ver", "score_final_at",
    "species_ai2", "species_ai2_p", "species_ai2_stab", "eye_l_vis", "eye_r_vis",
    "ai_eye_contact", "ai_pose", "ai_bg_clean", "ai_light", "ai_comp", "over", "under",
    "box_long",
)


def _score_row(pid, online=1, score_final=12.0, **kw):
    d = {
        "id": pid, "online": online, "status": "bird", "score": 70.0,
        "q_focus": 10.0, "q_head": 400.0, "topiq": 5.0, "ai_quality": "优",
        "ai_aesthetic": 80.0, "ai_aes_norm": 80.0, "ai_aes_in_group": 100.0,
        "pose_at": "p", "ai_extra_at": "x", "ai_extra2_at": "x",
        "score_final": score_final, "score_parts": "old", "score_final_ver": "old",
        "score_final_at": "old", "species_ai2": "池鹭", "species_ai2_p": 0.9,
        "species_ai2_stab": 0.9, "eye_l_vis": 0.8, "eye_r_vis": 0.1,
        "ai_eye_contact": "看镜头", "ai_pose": "正面", "ai_bg_clean": 0.8,
        "ai_light": "顺光", "ai_comp": "黄金分割", "over": 0.0, "under": 0.0,
        "box_long": 2400.0,
    }
    d.update(kw)
    return d


def _create_score_db(path):
    c = sqlite3.connect(path)
    defs = {
        "id": "INTEGER PRIMARY KEY", "online": "INTEGER", "status": "TEXT",
        "score": "REAL", "q_focus": "REAL", "q_head": "REAL", "topiq": "REAL",
        "ai_quality": "TEXT", "ai_aesthetic": "REAL", "ai_aes_norm": "REAL",
        "ai_aes_in_group": "REAL", "pose_at": "TEXT", "ai_extra_at": "TEXT",
        "ai_extra2_at": "TEXT", "score_final": "REAL", "score_parts": "TEXT",
        "score_final_ver": "TEXT", "score_final_at": "TEXT", "species_ai2": "TEXT",
        "species_ai2_p": "REAL", "species_ai2_stab": "REAL", "eye_l_vis": "REAL",
        "eye_r_vis": "REAL", "ai_eye_contact": "TEXT", "ai_pose": "TEXT",
        "ai_bg_clean": "REAL", "ai_light": "TEXT", "ai_comp": "TEXT",
        "over": "REAL", "under": "REAL", "box_long": "REAL",
    }
    c.execute("CREATE TABLE photos(%s)" % ",".join("%s %s" % (k, defs[k]) for k in SCORE_COLS))
    return c


def _insert_score_row(c, row):
    cols = list(SCORE_COLS)
    c.execute("INSERT INTO photos(%s) VALUES(%s)" % (",".join(cols), ",".join("?" * len(cols))),
              [row[k] for k in cols])


def test_final_score_clears_stale_rows_and_all_eligible_counts(tmp_path, monkeypatch, capsys):
    import birddb
    db = tmp_path / "scores.db"
    c = _create_score_db(db)
    _insert_score_row(c, _score_row(1, score_final=12.0))
    _insert_score_row(c, _score_row(2, score_final=34.0, topiq=None))
    _insert_score_row(c, _score_row(3, online=0, score_final=56.0, topiq=None))
    c.commit()
    c.close()

    # 全部细项齐全时，compute_all 必须一个不漏。
    rows = [_score_row(1), _score_row(2)]
    res, skipped = FS.compute_all(rows)
    assert len(res) == len(rows) == 2 and skipped == 0

    seen = {}
    def fake_connect(path):
        seen["db"] = os.path.abspath(path)
        return sqlite3.connect(path)

    monkeypatch.setattr(birddb, "connect", fake_connect)
    monkeypatch.setattr(sys, "argv", ["final_score.py", "--db", str(db), "--json"])
    FS.main()
    out = json.loads(capsys.readouterr().out)
    assert seen["db"] == os.path.abspath(str(db))
    assert out["eligible"] == 1 and out["skipped"] == 1 and out["cleared"] == 1

    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    r1 = c.execute("SELECT * FROM photos WHERE id=1").fetchone()
    r2 = c.execute("SELECT * FROM photos WHERE id=2").fetchone()
    r3 = c.execute("SELECT * FROM photos WHERE id=3").fetchone()
    assert r1["score_final"] is not None and r1["score_final"] != 12.0
    assert r1["score_final_ver"] == FS.SCORE_VERSION and r1["score_final_at"] != "old"
    assert all(r2[k] is None for k in ("score_final", "score_parts", "score_final_ver", "score_final_at"))
    assert r3["score_final"] == 56.0 and r3["score_final_ver"] == "old"  # 离线行不动
    c.close()


def test_final_score_dry_run_does_not_clear_or_write(tmp_path, monkeypatch):
    import birddb
    db = tmp_path / "scores_dry.db"
    c = _create_score_db(db)
    _insert_score_row(c, _score_row(1, score_final=34.0, topiq=None))
    c.commit(); c.close()
    monkeypatch.setattr(birddb, "connect", lambda path: sqlite3.connect(path))
    monkeypatch.setattr(sys, "argv", ["final_score.py", "--db", str(db), "--dry-run", "--json"])
    FS.main()
    c = sqlite3.connect(db)
    assert c.execute("SELECT score_final FROM photos WHERE id=1").fetchone()[0] == 34.0
    c.close()


# ---------------------------------------------------------------- E. XLSX 动态说明

def _calendar_data_for_tips():
    return {
        "generated_at": "2026-01-03 00:00:00", "db": "x.db", "db_path": "X:/x.db",
        "summary": {
            "total_online": 10, "dated_online": 10, "undated_online": 0,
            "bird_photos": 6, "valid_photos": 5, "unresolved_photos": 1,
            "n_species": 2, "n_dates": 2, "n_bird_dates": 1, "n_valid_dates": 1,
            "first_date": "2026-01-01", "last_date": "2026-01-02",
            "first_bird_date": "2026-01-02", "last_bird_date": "2026-01-02",
        },
        "dates": ["2026-01-02"], "bird_dates": ["2026-01-02"],
        "all_dates": ["2026-01-01", "2026-01-02"],
        "species": [
            {"name": "池鹭", "total": 4, "n_dates": 1, "first": "2026-01-02", "last": "2026-01-02", "counts": [4]},
            {"name": "白鹭", "total": 1, "n_dates": 1, "first": "2026-01-02", "last": "2026-01-02", "counts": [1]},
        ],
        "by_date": [
            {"date": "2026-01-01", "photos": 4, "birds": 0, "valid": 0, "unresolved": 0, "n_species": 0, "species": []},
            {"date": "2026-01-02", "photos": 6, "birds": 6, "valid": 5, "unresolved": 1, "n_species": 2,
             "species": [{"name": "池鹭", "count": 4}, {"name": "白鹭", "count": 1}]},
        ],
    }


def test_workbook_tips_are_derived_from_data_and_empty_safe(tmp_path):
    data = _calendar_data_for_tips()
    text = "\n".join(SC.workbook_tips(data))
    assert "最近有鸟日期 2026-01-02" in text
    assert "有鸟 6 张" in text and "池鹭 4张" in text and "白鹭 1张" in text
    assert "红耳鹎 30" not in text and "35 张有鸟" not in text

    empty_data = dict(data)
    empty_data["summary"] = {k: 0 for k in data["summary"] if not k.startswith(("first_", "last_"))}
    empty_data["summary"].update({"first_date": None, "last_date": None,
                                  "first_bird_date": None, "last_bird_date": None})
    empty_data["dates"] = []; empty_data["bird_dates"] = []; empty_data["all_dates"] = []
    empty_data["species"] = []; empty_data["by_date"] = []
    empty_text = "\n".join(SC.workbook_tips(empty_data))
    assert "当前没有有鸟记录" in empty_text
    out = tmp_path / "empty.xlsx"
    SC.write_workbook(empty_data, str(out))
    assert out.is_file()

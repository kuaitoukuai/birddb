# -*- coding: utf-8 -*-
"""tests/test_core.py —— 冒烟测试（P3-3）

为什么用 pytest 而不是继续堆 verify_*.py：
    已有 10+ 个 verify_*.py，每个都是手写 check() + 全局计数，
    跑完只知道「几个通过」，不能只跑单个、不能参数化、CI 里没法挑测试。
    pytest 可以：`pytest -q` 全跑、`pytest -k meta` 只跑相关、失败有 traceback。

这个文件只测**纯本地逻辑**（不需要 API、不需要浏览器），所以能进 CI。
浏览器测试仍留给 verify_v21_ui.py（需要 playwright + 运行中的 viewer）。

运行：
    pytest tests/ -q
    pytest tests/ -q -k "species or meta"
"""
import os
import sys
import json
import sqlite3
import subprocess

import pytest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
DB = os.path.join(HERE, "鸟片库.db")
PY = sys.executable


def have_db():
    return os.path.isfile(DB)


def run(mod, *args, timeout=120):
    """跑项目里的脚本，返回 (returncode, stdout+stderr)"""
    p = subprocess.run([PY, os.path.join(HERE, mod)] + list(args),
                       cwd=HERE, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


# ---------------------------------------------------------------- 版本

class TestVersion:
    def test_version_file_parses(self):
        from _version import VERSION, SCHEMA_VERSION, COMPONENTS
        assert VERSION.count(".") == 2, "版本号应为 主.次.修订"
        assert isinstance(SCHEMA_VERSION, int) and SCHEMA_VERSION > 0
        assert len(COMPONENTS) > 10

    def test_release_check_passes(self):
        """release.py check 必须全绿（版本/schema/文档/tag 一致性）"""
        rc, out = run("release.py", "check")
        assert rc == 0, "release.py check 失败：\n%s" % out

    def test_all_registered_scripts_exist(self):
        from _version import COMPONENTS
        missing = [n for n in COMPONENTS
                   if n.endswith(".py") and not os.path.isfile(os.path.join(HERE, n))]
        assert not missing, "登记的脚本不存在：%s" % missing


# ---------------------------------------------------------------- 数据库

@pytest.mark.skipif(not have_db(), reason="数据库不存在")
class TestDatabase:
    def test_schema_matches_code(self):
        from _version import SCHEMA_VERSION
        c = sqlite3.connect(DB, timeout=30)
        uv = c.execute("PRAGMA user_version").fetchone()[0]
        c.close()
        assert uv == SCHEMA_VERSION, "数据库 schema v%s ≠ 代码 v%s" % (uv, SCHEMA_VERSION)

    def test_no_missing_files_marked_online(self):
        """online=1 的照片文件必须真实存在（防换卡后仍标在线）"""
        c = sqlite3.connect(DB, timeout=30)
        bad = [(r[0], r[1]) for r in
               c.execute("SELECT id,path FROM photos WHERE online=1 LIMIT 500")]
        c.close()
        missing = [p for _i, p in bad if not os.path.exists(p)]
        assert not missing, "%d 个 online=1 的文件不存在，例：%s" % (
            len(missing), missing[:3])

    def test_no_duplicate_species_aliases(self):
        """同一物种不应被拆成两个名字（小䴙䴘/小鸊鷉 这类）"""
        import species_meta
        c = sqlite3.connect(DB, timeout=30)
        names = [r[0] for r in c.execute(
            "SELECT DISTINCT species_ai2 FROM photos WHERE IFNULL(species_ai2,'')<>'' "
            "AND species_ai2<>'无法判断'")]
        c.close()
        from collections import defaultdict
        g = defaultdict(list)
        for n in names:
            g[species_meta.canonical(n)].append(n)
        dup = {k: v for k, v in g.items() if len(v) > 1}
        # 归一后应该没有剩余异名（库里已跑过 fix-alias）
        assert not dup, "仍有异名组：%s（跑 species_meta.py fix-alias）" % dup

    def test_protection_level_consistent_per_species(self):
        """同一物种的保护级别在全库必须唯一（B4 的核心验收）"""
        c = sqlite3.connect(DB, timeout=30)
        bad = list(c.execute("""
            SELECT species_ai2, COUNT(DISTINCT ai_protect) k
            FROM photos WHERE IFNULL(ai_protect,'')<>''
              AND IFNULL(species_ai2,'')<>'' AND species_ai2<>'无法判断'
            GROUP BY species_ai2 HAVING k>1"""))
        c.close()
        assert not bad, "保护级别不一致：%s" % bad[:5]


# ---------------------------------------------------------------- 物种元数据

class TestSpeciesMeta:
    def test_alias_table_covers_known_dups(self):
        import species_meta
        # 实测发现的两个真实重复
        assert species_meta.canonical("小鸊鷉") == "小䴙䴘"
        assert species_meta.canonical("黑喉石鵖") == "黑喉石䳭"

    def test_canonical_is_idempotent(self):
        import species_meta
        for n in ("池鹭", "小鸊鷉", "黑喉石鵖", "骨顶鸡"):
            once = species_meta.canonical(n)
            twice = species_meta.canonical(once)
            assert once == twice, "%s 归一不幂等" % n

    @pytest.mark.skipif(not have_db(), reason="数据库不存在")
    def test_meta_table_exists_and_populated(self):
        c = sqlite3.connect(DB, timeout=30)
        try:
            n = c.execute("SELECT COUNT(*) FROM bird_species_meta").fetchone()[0]
            n_cn = c.execute("SELECT COUNT(*) FROM bird_species_meta WHERE in_cn=1").fetchone()[0]
        except sqlite3.Error:
            pytest.skip("bird_species_meta 未建，跑 species_meta.py build")
        finally:
            c.close()
        assert n > 10000, "元数据表只有 %d 条，应 >10000" % n
        assert n_cn > 1000, "中国鸟种只有 %d 个，应 >1000" % n_cn


# ---------------------------------------------------------------- AI 公共模块

class TestAiCommon:
    def test_retry_policy_classification(self):
        import ai_common as AC
        import urllib.error
        # 429 应重试
        e429 = urllib.error.HTTPError("u", 429, "rate", {}, None)
        assert AC._is_retryable(e429) is True
        # 500 应重试
        e500 = urllib.error.HTTPError("u", 500, "err", {}, None)
        assert AC._is_retryable(e500) is True
        # 401 不应重试（key 错了重试也没用）
        e401 = urllib.error.HTTPError("u", 401, "auth", {}, None)
        assert AC._is_retryable(e401) is False
        # 400 不应重试
        e400 = urllib.error.HTTPError("u", 400, "bad", {}, None)
        assert AC._is_retryable(e400) is False

    def test_parse_json_handles_fences(self):
        import ai_common as AC
        assert AC.parse_json('{"a":1}') == {"a": 1}
        assert AC.parse_json('```json\n{"a":1}\n```') == {"a": 1}
        assert AC.parse_json('前面废话 {"a":1} 后面废话') == {"a": 1}
        assert AC.parse_json("") is None
        assert AC.parse_json("完全不是json") is None

    def test_cache_key_changes_with_inputs(self):
        import ai_common as AC
        r1 = {"path": "/a.cr2", "mtime": "1", "box": "[1,2,3,4]", "W": 100, "H": 100}
        r2 = dict(r1, box="[1,2,3,5]")   # 框变了
        r3 = dict(r1, W=200)             # 原图尺寸变了
        k1 = AC._cache_key(r1, 448, 0.3)
        k2 = AC._cache_key(r2, 448, 0.3)
        k3 = AC._cache_key(r3, 448, 0.3)
        assert k1 != k2, "框变了缓存键应不同"
        assert k1 != k3, "尺寸变了缓存键应不同"
        assert k1 == AC._cache_key(r1, 448, 0.3), "同样输入应稳定"


# ---------------------------------------------------------------- 流水线

class TestPipeline:
    def test_status_runs(self):
        rc, out = run("pipeline.py", "status")
        assert rc == 0, out
        assert "L5" in out and "L6" in out

    def test_all_steps_have_progress_criteria(self):
        import pipeline
        for key, layer, desc, tmpl, sql in pipeline.STEPS:
            assert layer.startswith("L"), "%s 层级异常" % key
            assert callable(str)  # tmpl 是 list
            assert isinstance(tmpl, list) and tmpl, "%s 命令模板为空" % key

    @pytest.mark.skipif(not have_db(), reason="数据库不存在")
    def test_arbitrate_criteria_matches_writer(self):
        """pipeline 的仲裁完成判据必须和 ai_arbitrate 的 pick_groups 口径一致"""
        import pipeline
        step = [s for s in pipeline.STEPS if s[0] == "ai_arbitrate"][0]
        sql = step[4]
        # 判据里必须要求 species_zh 非空（B1 那个 bug 的根源就是只看 photos 表）
        assert "species_zh" in sql, "仲裁判据必须检查 species_zh 非空"
        assert "ok=1" in sql, "仲裁判据必须要求 ok=1"


# ---------------------------------------------------------------- 导出与工具

class TestExport:
    def test_export_best_dry_run(self):
        rc, out = run("export_best.py", "--dry-run", timeout=180)
        assert rc == 0, out
        assert "选中" in out

    def test_export_best_excludes_unknown(self):
        """导出精选集不应包含「无法判断」"""
        rc, out = run("export_best.py", "--dry-run", timeout=180)
        assert rc == 0, out
        assert "无法判断" not in out, "导出结果里出现了「无法判断」"


# ---------------------------------------------------------------- 文档

class TestDocs:
    def test_changelog_mentions_current_version(self):
        from _version import VERSION
        txt = open(os.path.join(HERE, "CHANGELOG.md"), encoding="utf-8").read()
        assert "v" + VERSION in txt

    def test_schema_history_covers_all_versions(self):
        from _version import SCHEMA_VERSION, SCHEMA_HISTORY
        for v in range(1, SCHEMA_VERSION + 1):
            assert v in SCHEMA_HISTORY, "SCHEMA_HISTORY 缺 v%d 说明" % v

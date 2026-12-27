# -*- coding: utf-8 -*-
"""raw_develop.py —— 用 RawTherapee CLI 从真 RAW 生成独立成片（v1）。

与 photo_enhance.py 的分工
--------------------------
* photo_enhance.py 读 RAW 内嵌的 8-bit JPEG 预览，再走保真后期；
* 本模块走真实 RAW demosaic，使用 RawTherapee 5.13 自带的
  “Auto-Matched Curve - ISO Medium.pp3” 作为可复现的自动起点，输出 JPEG/TIFF。
* 只写输出目录，不写数据库、不改原片、不覆盖已有输出（除非显式 --overwrite）。

依赖与安装
----------
需要本机已有 RawTherapee 5.x 的 rawtherapee-cli.exe。项目约定把官方 Windows
便携包解压到 ``_external/rawtherapee/``（该目录被 .gitignore 忽略），或者通过
``--exe`` / 环境变量 ``RAWTHERAPEE_CLI`` 指定。官方发布：
https://github.com/RawTherapee/RawTherapee/releases

示例
----
    python raw_develop.py --id 15597 --id 17879
    python raw_develop.py --ids 17163,2867 --format jpeg --quality 95
    python raw_develop.py --raw "Z:/.../9L5A1695.CR2" --out-dir E:/tmp/rt_out
    python raw_develop.py --all-raw --limit 20 --dry-run --json

输出时若不加 --no-manifest，会在输出目录写 raw_develop_manifest.json；里面有
逐张命令、耗时、返回码、输出哈希与 PP3 profile 哈希，供复查/重放。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
DEFAULT_DB = HERE / "鸟片库.db"
DEFAULT_OUT = HERE / "enhanced" / "raw"
PORTABLE_ROOT = HERE / "_external" / "rawtherapee"
DEFAULT_EXE_NAME = "rawtherapee-cli.exe"
DEFAULT_PROFILE_NAME = "Auto-Matched Curve - ISO Medium.pp3"
RAW_EXTENSIONS = {
    ".3fr", ".arw", ".cr2", ".cr3", ".dng", ".erf", ".nef", ".orf",
    ".pef", ".raf", ".raw", ".rw2", ".srw",
}
MANIFEST_NAME = "raw_develop_manifest.json"
CDN_URL = "https://github.com/RawTherapee/RawTherapee/releases"
DOC_URL = "https://rawpedia.pixls.us/command-line_options/"

# 只做设置/计划层面的错误（参数、依赖、输入）；区别于 RawTherapee 单张失败。
class UsageError(Exception):
    pass


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256(path, limit_bytes=None):
    h = hashlib.sha256()
    left = limit_bytes
    with open(path, "rb") as f:
        while True:
            n = 1024 * 1024 if left is None else min(1024 * 1024, left)
            if n <= 0:
                break
            b = f.read(n)
            if not b:
                break
            h.update(b)
            if left is not None:
                left -= len(b)
    return h.hexdigest()


def _path_key(path):
    return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))


def _is_raw_path(path, ext=None):
    e = str(ext or "").strip().lower()
    if e and not e.startswith("."):
        e = "." + e
    if not e:
        e = Path(str(path)).suffix.lower()
    return e in RAW_EXTENSIONS


# ============================== 依赖：CLI 与 PP3 ==============================

def _exe_help(explicit=None):
    expected = PORTABLE_ROOT / DEFAULT_EXE_NAME
    return (
        "找不到可用的 RawTherapee CLI。请将官方 Windows 便携包解压到 "
        f"{PORTABLE_ROOT}（例如 {expected}），"
        "或通过 --exe 指定 rawtherapee-cli.exe，或设置环境变量 RAWTHERAPEE_CLI。"
        f"官方下载：{CDN_URL}\n"
        "本工具不会自动下载/安装，也不会启动 RawTherapee GUI。"
    )


def resolve_exe(explicit=None):
    """返回 (绝对路径, 来源)；找不到时抛 UsageError 并给出放置位置/下载链接。"""
    raw = explicit if explicit is not None else os.environ.get("RAWTHERAPEE_CLI", "")
    if raw:
        p = Path(raw).expanduser()
        if p.is_file():
            return p.resolve(), "explicit or RAWTHERAPEE_CLI"
        found = shutil.which(raw)
        if found:
            return Path(found).resolve(), "explicit on PATH"
        raise UsageError(f"指定的 RawTherapee CLI 不存在或不可执行：{raw}\n{_exe_help()}")

    root = PORTABLE_ROOT
    direct = root / DEFAULT_EXE_NAME
    if direct.is_file():
        return direct.resolve(), "portable default"
    if root.is_dir():
        # 有些解压工具会额外包一层目录；只在这个被忽略的 _external 子目录里找。
        hits = sorted(root.rglob(DEFAULT_EXE_NAME))
        if hits:
            return hits[0].resolve(), "portable recursive"
    for name in (DEFAULT_EXE_NAME, "rawtherapee-cli"):
        found = shutil.which(name)
        if found:
            return Path(found).resolve(), "PATH"
    raise UsageError(_exe_help())


def resolve_profile(exe, explicit=None):
    """解析待传给 ``-p`` 的 PP3；默认用便携包自带的可复现自动曲线。"""
    exe = Path(exe)
    raw = explicit if explicit is not None else DEFAULT_PROFILE_NAME
    p = Path(raw).expanduser()
    candidates = [p]
    if not p.is_absolute():
        candidates += [exe.parent / p, exe.parent / "profiles" / p]
        if not str(raw).lower().endswith(".pp3"):
            name = str(raw) + ("" if str(raw).lower().endswith(".pp3") else ".pp3")
            candidates += [exe.parent / name, exe.parent / "profiles" / name]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    if explicit is None:
        nearby = exe.parent / "profiles" / DEFAULT_PROFILE_NAME
        hits = sorted(exe.parent.rglob(DEFAULT_PROFILE_NAME)) if exe.parent.is_dir() else []
        if hits and not nearby.exists():
            return hits[0].resolve()
    raise UsageError(
        f"找不到 RawTherapee 处理 profile：{raw}\n"
        "默认需要便携包 profiles 目录中的 "
        f"“{DEFAULT_PROFILE_NAME}”；也可用 --profile 指定一个存在的 .pp3。"
    )


def get_tool_version(exe, timeout=20):
    """尽力取得 ``rawtherapee-cli -v`` 的版本行；失败返回 None，不阻塞成片。"""
    try:
        cp = subprocess.run(
            [str(exe), "-v"], capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    text = ((cp.stdout or "") + "\n" + (cp.stderr or "")).strip()
    if not text:
        return None
    return text.splitlines()[0].strip()[:240]


# ============================== 输入解析（只读 DB） ==============================

def _readonly_connect(db):
    db = Path(db).resolve()
    if not db.is_file():
        raise UsageError(f"数据库不存在：{db}（--raw 模式可不依赖数据库）")
    try:
        # as_uri() 会转义 '#'/'%'/'空格'；直接拼 "file:"+路径 时 '#' 会被当 fragment
        # （静默打开错误/空的库），'%' 会被当转义序列。
        return sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.Error as e:
        raise UsageError(f"无法只读打开数据库 {db}：{e}") from e


def _row_job(row, base_dir=None):
    pid = int(row["id"])
    path = Path(row["path"])
    if not path.is_absolute():
        path = Path(base_dir or DEFAULT_DB.parent) / path
    path = path.resolve()
    ext = row["ext"] or path.suffix
    if not _is_raw_path(path, ext):
        raise UsageError(f"photo id={pid} 不是 RAW（ext={ext!r}）：{path}")
    if row["online"] == 0:
        raise UsageError(f"photo id={pid} 的源文件已标记 offline=0：{path}")
    if not path.is_file():
        raise UsageError(f"photo id={pid} 的源文件不存在：{path}")
    return {
        "input_kind": "photo_id", "photo_id": pid,
        "source": str(path), "iso": row["iso"], "name": row["name"] or path.name,
    }


def _raw_job(raw):
    path = Path(raw).expanduser().resolve()
    if not path.is_file():
        raise UsageError(f"RAW 文件不存在：{path}")
    if not _is_raw_path(path):
        raise UsageError(f"不支持的文件后缀（需要 RAW）：{path}")
    return {
        "input_kind": "raw_path", "photo_id": None,
        "source": str(path), "iso": None, "name": path.name,
    }


def _safe_stem(name, fallback="raw"):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name or ""))
    s = s.strip(" .")
    return s or fallback


def output_filename(job, fmt="jpeg", quality=95, profile_sha256=""):
    """确定性的独立输出名；绝不沿用输入的 RAW 后缀。

    文件名带配置指纹（format + quality + profile sha256）：改 --quality/--profile 会产生新名字，
    不会静默复用旧参数的成片（旧版 output_filename 只含 id+stem，换了 profile 也 skipped）。
    """
    src = Path(job["source"])
    suffix = ".jpg" if fmt == "jpeg" else ".tif"
    stem = _safe_stem(src.stem)
    cfg = hashlib.sha1(("%s|%d|%s" % (fmt, int(quality), profile_sha256 or "")).encode("utf-8")).hexdigest()[:8]
    if job.get("photo_id") is not None:
        return f"{int(job['photo_id'])}_{stem}_rt_{cfg}{suffix}"
    h = hashlib.sha1(_path_key(src).encode("utf-8")).hexdigest()[:8]
    return f"{stem}_{h}_rt_{cfg}{suffix}"


def resolve_jobs(ids=(), raws=(), all_raw=False, db=DEFAULT_DB, limit=None, out_dir=DEFAULT_OUT,
                 fmt="jpeg", quality=95, profile_sha256=""):
    """按 --id/--ids（ids）、--raw、--all-raw 解析成带 out_path 的作业列表。

    - DB 一律 mode=ro，只 SELECT；没有 UPDATE/INSERT。
    - 同一源文件只留第一项；--limit 在去重后统一截断。
    - 每个 out_path 都落在 out_dir 内，并检查不会等于任何源 RAW。
    - out 文件名含 (format, quality, profile sha256) 指纹，等于“输出缓存键”。
    """
    if fmt not in ("jpeg", "tiff16"):
        raise ValueError("fmt must be jpeg or tiff16")
    if limit is not None and limit <= 0:
        raise UsageError("--limit 必须是正整数")
    if not ids and not raws and not all_raw:
        raise UsageError("请至少指定 --id/--ids、--raw 或 --all-raw 之一。")
    jobs = []
    seen = set()
    db_dir = Path(db).resolve().parent
    con = None
    try:
        if ids or all_raw:
            con = _readonly_connect(db)
            con.row_factory = sqlite3.Row
            if ids:
                for pid in ids:
                    try:
                        pid = int(pid)
                    except (TypeError, ValueError) as e:
                        raise UsageError(f"photo id 必须是整数：{pid!r}") from e
                    row = con.execute(
                        "SELECT id,path,ext,iso,W,H,name,online FROM photos WHERE id=?", (pid,)
                    ).fetchone()
                    if row is None:
                        raise UsageError(f"photo id 不存在：{pid}")
                    job = _row_job(row, db_dir)
                    key = _path_key(job["source"])
                    if key not in seen:
                        seen.add(key)
                        jobs.append(job)
            if all_raw:
                placeholders = ",".join("?" for _ in sorted(RAW_EXTENSIONS))
                sql = (
                    "SELECT id,path,ext,iso,W,H,name,online FROM photos "
                    "WHERE COALESCE(online,1)!=0 AND lower(ext) IN (%s) ORDER BY id DESC"
                    % placeholders
                )
                for row in con.execute(sql, tuple(sorted(RAW_EXTENSIONS))):
                    if limit is not None and len(jobs) >= limit:
                        break
                    try:
                        job = _row_job(row, db_dir)
                    except UsageError:
                        # 全库模式遇到个别失效行不应掩盖其余可用 RAW；显式 ID 仍严格报错。
                        continue
                    key = _path_key(job["source"])
                    if key not in seen:
                        seen.add(key)
                        jobs.append(job)
        for raw in raws:
            job = _raw_job(raw)
            key = _path_key(job["source"])
            if key not in seen:
                seen.add(key)
                jobs.append(job)
    except sqlite3.Error as e:
        raise UsageError(f"读取 photos 失败：{e}") from e
    finally:
        if con is not None:
            con.close()

    if limit is not None:
        jobs = jobs[:limit]
    if not jobs:
        raise UsageError("没有可处理的 RAW 输入。")
    out = Path(out_dir).expanduser().resolve()
    sources = {_path_key(j["source"]) for j in jobs}
    for job in jobs:
        job["out_dir"] = str(out)
        job["output"] = str(out / output_filename(job, fmt, quality, profile_sha256))
        if _path_key(job["output"]) in sources:
            raise UsageError(f"输出路径与源 RAW 冲突，拒绝覆盖：{job['output']}")
        job["format"] = fmt
    return jobs


# ============================== RawTherapee 命令与运行 ==============================

def build_command(exe, profile, source, output, fmt="jpeg", quality=95, overwrite=False):
    """构建实测过的 RawTherapee 5.13 CLI 参数（-c 必须最后）。

    文档：rawpedia.pixls.us/command-line_options/。内部 neutral → 显式 -p 的
    自动匹配曲线 → （无默认 profile/无 sidecar）；-O 让 RT 把最终 PP3 放输出旁。
    """
    if fmt not in ("jpeg", "tiff16"):
        raise ValueError("fmt must be jpeg or tiff16")
    cmd = [str(exe), "-O", str(output), "-p", str(profile)]
    if fmt == "jpeg":
        if not (1 <= int(quality) <= 100):
            raise ValueError("quality must be 1..100")
        cmd += ["-j%d" % int(quality), "-js3"]  # 4:4:4，避免中间 JPEG 再丢色度
    else:
        cmd += ["-tz", "-b16"]  # 16-bit ZIP-compressed TIFF
    if overwrite:
        cmd.append("-Y")
    cmd += ["-c", str(source)]
    return cmd


def _tail(text, n=2400):
    text = (text or "").strip()
    return text if len(text) <= n else text[-n:]


def _output_sidecar(output):
    """-O 生成的最终 PP3 名（RT 版本不同可能 .pp3/.out.pp3；只做存在检查）。"""
    p = Path(str(output) + ".pp3")
    return str(p) if p.is_file() else None


def _cleanup_tmp(tmp):
    """删掉失败/超时留下的临时输出与同名 pp3。"""
    for p in (tmp, Path(str(tmp) + ".pp3")):
        try:
            if p.is_file():
                p.unlink()
        except OSError:
            pass


def _prior_ok_index(prior_manifest):
    """{normcase(output): rec}，只看上次 manifest 里成功（或已确认 skipped）的记录。"""
    idx = {}
    if isinstance(prior_manifest, dict):
        for rec in prior_manifest.get("jobs", []) or []:
            if rec.get("status") in ("ok", "skipped") and rec.get("output"):
                idx[_path_key(rec["output"])] = rec
    return idx


def _prior_record_valid(rec, out, config):
    """只有“上次 manifest 成功 + 配置一致 + 文件大小/哈希仍对得上”才允许 skip。"""
    if not isinstance(rec, dict) or rec.get("status") not in ("ok", "skipped"):
        return False
    if rec.get("config") != config:      # 旧 manifest 无 config → 视为无效，重新生成
        return False
    try:
        st = out.stat()
    except OSError:
        return False
    if st.st_size <= 0:
        return False
    if rec.get("bytes") is not None and int(rec["bytes"]) != st.st_size:
        return False
    want = rec.get("output_sha256")
    if want and _sha256(out) != want:
        return False
    return True


def run_jobs(jobs, exe, profile, *, quality=95, overwrite=False, timeout=300,
             formatter=print, dry_run=False, profile_sha256=None, prior_manifest=None):
    """逐张调用 CLI。返回 (results, exit_code)；单张失败不吞异常，记录为 failed。

    非 dry-run 时这里不写 manifest；调用方在 main() 统一写 JSON。
    formatter 一般打印到 stderr（--json 模式下 stdout 留给 JSON）。

    输出先写同目录临时文件（<stem>.part<ext>），返回码 0 且非空才 os.replace 到目标名；
    失败/超时删临时文件。skip 只认上次 manifest 中 ok/skipped 且 config+大小/哈希匹配的记录；
    没有有效记录的旧文件视为可疑残留，重新生成（即使没给 --overwrite）。
    """
    if profile_sha256 is None:
        profile_sha256 = _sha256(profile)
    prior_ok = _prior_ok_index(prior_manifest)
    results = []
    for job in jobs:
        out = Path(job["output"])
        fmt = job.get("format", "jpeg")
        tmp = out.with_name(out.stem + ".part" + out.suffix)
        config = {"format": fmt, "quality": int(quality),
                  "profile_sha256": profile_sha256}
        rec = {
            "input_kind": job["input_kind"], "photo_id": job.get("photo_id"),
            "source": job["source"], "iso": job.get("iso"), "name": job.get("name"),
            "output": str(out), "format": fmt,
            "config": config, "status": "planned",
        }
        cmd = build_command(exe, profile, job["source"], tmp, fmt,
                            quality=quality, overwrite=overwrite)
        rec["command"] = cmd
        rec["tmp_output"] = str(tmp)
        if dry_run:
            results.append(rec)
            formatter("[dry-run] #%s -> %s" % (job.get("photo_id") or Path(job["source"]).stem, out))
            continue
        if not overwrite and out.is_file():
            pr = prior_ok.get(_path_key(str(out)))
            if _prior_record_valid(pr, out, config):
                rec.update({"status": "skipped", "reason": "output_exists",
                            "bytes": pr.get("bytes", out.stat().st_size),
                            "output_sha256": pr.get("output_sha256") or _sha256(out),
                            "pp3_sidecar": _output_sidecar(out)})
                results.append(rec)
                formatter("[skip] 已存在且校验通过，未覆盖：%s" % out)
                continue
            formatter("[stale] 已有输出但没有有效的成功记录/配置或大小变了，重新生成：%s" % out)
        out.parent.mkdir(parents=True, exist_ok=True)
        _cleanup_tmp(tmp)  # 上次中断可能留下的 .part / .part.pp3
        t0 = time.perf_counter()
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=float(timeout))
            elapsed = time.perf_counter() - t0
            rec["elapsed_seconds"] = round(elapsed, 3)
            rec["returncode"] = cp.returncode
            rec["stdout_tail"] = _tail(cp.stdout)
            rec["stderr_tail"] = _tail(cp.stderr)
            if cp.returncode == 0 and tmp.is_file() and tmp.stat().st_size > 0:
                os.replace(tmp, out)
                tmp_side = Path(str(tmp) + ".pp3")
                if tmp_side.is_file():
                    os.replace(tmp_side, str(out) + ".pp3")
                rec.update({
                    "status": "ok", "bytes": out.stat().st_size,
                    "output_sha256": _sha256(out),
                    "pp3_sidecar": _output_sidecar(out),
                })
                formatter("[ok] #%s %.2fs -> %s" % (
                    job.get("photo_id") or Path(job["source"]).stem, elapsed, out))
            else:
                _cleanup_tmp(tmp)
                rec.update({
                    "status": "failed",
                    "error": "RawTherapee 返回码 %s，临时输出有效=%s" % (
                        cp.returncode, tmp.is_file()),
                })
                formatter("[fail] #%s 返回码=%s：%s" % (
                    job.get("photo_id") or Path(job["source"]).stem, cp.returncode,
                    _tail(cp.stderr, 500) or "无 stderr"))
        except subprocess.TimeoutExpired as e:
            _cleanup_tmp(tmp)
            rec.update({
                "status": "failed", "elapsed_seconds": round(time.perf_counter() - t0, 3),
                "error": "RawTherapee 超时（--timeout %ss）" % timeout,
                "stdout_tail": _tail((e.stdout or b"").decode("utf-8", "replace") if isinstance(e.stdout, bytes) else (e.stdout or "")),
                "stderr_tail": _tail((e.stderr or b"").decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or "")),
            })
            formatter("[fail] 超时 %ss：%s" % (timeout, out))
        except OSError as e:
            _cleanup_tmp(tmp)
            rec.update({"status": "failed", "elapsed_seconds": round(time.perf_counter() - t0, 3),
                        "error": "无法启动 RawTherapee CLI：%s" % e})
            formatter("[fail] 无法启动 CLI：%s" % e)
        results.append(rec)
    bad = sum(1 for r in results if r.get("status") == "failed")
    return results, (1 if bad else 0)


# ============================== CLI 与 manifest ==============================

def _write_json_atomic(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def _write_log(path, lines):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _split_csv(value):
    return [x.strip() for x in str(value).replace("，", ",").split(",") if x.strip()]


def _positive_int(value):
    n = int(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("需要正整数")
    return n


def _positive_number(value):
    n = float(value)
    if n <= 0:
        raise argparse.ArgumentTypeError("需要正数")
    return n


def make_parser():
    ap = argparse.ArgumentParser(
        description="用 RawTherapee CLI 开发真 RAW 到独立目录（不改原片/数据库；可重复 dry-run）。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--id", dest="ids", action="append", type=_positive_int, metavar="ID",
                    help="照片 id，可重复；也可用 --ids 逗号分隔")
    ap.add_argument("--ids", dest="id_csv", help="逗号分隔的照片 id，例如 15597,17879")
    ap.add_argument("--raw", action="append", metavar="PATH", help="直接指定 RAW 路径，可重复")
    ap.add_argument("--all-raw", action="store_true", help="从数据库按 id 倒序取全部在线 RAW（可配 --limit）")
    ap.add_argument("--limit", type=_positive_int, default=None, help="去重后最多处理多少张")
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT), help="独立输出目录（默认 enhanced/raw）")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="只读照片库路径（默认项目鸟片库.db）")
    ap.add_argument("--exe", help="rawtherapee-cli.exe 路径；默认 _external/rawtherapee 或 PATH")
    ap.add_argument("--profile", help="传给 RawTherapee -p 的 PP3；默认内置 Auto-Matched Curve - ISO Medium.pp3")
    ap.add_argument("--format", choices=("jpeg", "tiff16"), default="jpeg",
                    help="输出 jpeg（默认，8-bit）或 tiff16（16-bit ZIP TIFF）")
    ap.add_argument("--quality", type=int, default=95, help="JPEG 质量 1..100（默认95；TIFF 忽略）")
    ap.add_argument("--overwrite", action="store_true", help="允许覆盖输出目录内同名输出（绝不覆盖源 RAW）")
    ap.add_argument("--timeout", type=_positive_number, default=300.0, help="单张超时秒（默认300）")
    ap.add_argument("--dry-run", action="store_true", help="只解析输入并打印命令，不启动 CLI、不创建目录/manifest")
    ap.add_argument("--json", dest="as_json", action="store_true", help="stdout 只输出机器可读 JSON manifest")
    ap.add_argument("--manifest", default=None, help="manifest 路径（默认 <out-dir>/raw_develop_manifest.json）")
    ap.add_argument("--no-manifest", action="store_true",
                    help="不写 manifest（同时没有成功记录可校验，已有输出会重新生成）")
    ap.add_argument("--log", default=None, help="另写一份纯文本运行日志（每行带时间）")
    return ap


def main(argv=None):
    ap = make_parser()
    args = ap.parse_args(argv)
    if not (1 <= args.quality <= 100):
        ap.error("--quality 必须在 1..100")
    ids = list(args.ids or [])
    if args.id_csv:
        for x in _split_csv(args.id_csv):
            try:
                ids.append(int(x))
            except ValueError:
                ap.error("--ids 含非整数：%r" % x)
    if any(i <= 0 for i in ids):
        ap.error("照片 id 必须为正整数")
    started_at = _now()
    started = time.perf_counter()
    try:
        exe, exe_source = resolve_exe(args.exe)
        profile = resolve_profile(exe, args.profile)
        profile_sha256 = _sha256(profile)
        jobs = resolve_jobs(ids=ids, raws=args.raw or [], all_raw=args.all_raw,
                            db=args.db, limit=args.limit, out_dir=args.out_dir, fmt=args.format,
                            quality=args.quality, profile_sha256=profile_sha256)
        out_dir = Path(args.out_dir).expanduser().resolve()
        if not args.dry_run and out_dir.exists() and not out_dir.is_dir():
            raise UsageError(f"--out-dir 不是目录：{out_dir}")
        manifest_path = None if args.no_manifest else (
            Path(args.manifest).expanduser() if args.manifest else out_dir / MANIFEST_NAME)
        prior_manifest = None
        if manifest_path is not None and not args.dry_run and manifest_path.is_file():
            try:
                with open(manifest_path, "r", encoding="utf-8") as fp:
                    prior_manifest = json.load(fp)
            except (OSError, ValueError):
                prior_manifest = None
        # --dry-run 也绝不启动 CLI（包括 -v 探测），只做静态依赖/输入校验。
        tool_version = None if args.dry_run else get_tool_version(exe)
        log_lines = []
        def emit(s):
            line = "[%s] %s" % (datetime.now().strftime("%H:%M:%S"), s)
            log_lines.append(line)
            print(s, file=sys.stderr)
        if args.dry_run:
            results, rc = run_jobs(jobs, exe, profile, quality=args.quality,
                                   overwrite=args.overwrite, timeout=args.timeout,
                                   formatter=emit, dry_run=True, profile_sha256=profile_sha256,
                                   prior_manifest=prior_manifest)
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            results, rc = run_jobs(jobs, exe, profile, quality=args.quality,
                                   overwrite=args.overwrite, timeout=args.timeout,
                                   formatter=emit, dry_run=False, profile_sha256=profile_sha256,
                                   prior_manifest=prior_manifest)
        manifest = {
            "schema": 1, "engine": "rawtherapee-cli", "started_at": started_at,
            "finished_at": _now(), "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "dry_run": bool(args.dry_run),
            "executable": str(exe), "executable_source": exe_source,
            "executable_sha256": _sha256(exe) if exe.is_file() else None,
            "tool_version": tool_version,
            "profile": str(profile), "profile_sha256": profile_sha256,
            "settings": {
                "format": args.format, "quality": args.quality, "overwrite": bool(args.overwrite),
                "timeout_seconds": args.timeout, "limit": args.limit,
                "profile_default": DEFAULT_PROFILE_NAME,
                "real_raw": True, "database_written": False,
                "command_style": "-O <out>.part<ext> -p profile [-jQ -js3 | -tz -b16] [-Y] -c raw",
            },
            "total": len(results), "ok": sum(r["status"] == "ok" for r in results),
            "skipped": sum(r["status"] == "skipped" for r in results),
            "planned": sum(r["status"] == "planned" for r in results),
            "failed": sum(r["status"] == "failed" for r in results),
            "jobs": results,
        }
        if args.dry_run:
            # dry-run 不落盘：不创建目录、不写 manifest/log；--json 仍可从 stdout 消费计划。
            if args.as_json:
                print(json.dumps(manifest, ensure_ascii=False, indent=2))
            else:
                for r in results:
                    print("[dry-run] #%s: %s" % (r.get("photo_id") or Path(r["source"]).stem,
                                                " ".join(r["command"])))
            return rc
        if not args.no_manifest and manifest_path is not None:
            _write_json_atomic(manifest_path, manifest)
        if args.log:
            emit("日志：%s" % args.log)
            _write_log(args.log, log_lines)
        if args.as_json:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
        else:
            print("完成：ok=%d skipped=%d failed=%d，耗时 %.2fs，输出目录 %s" % (
                manifest["ok"], manifest["skipped"], manifest["failed"],
                manifest["elapsed_ms"] / 1000.0, out_dir))
            if not args.no_manifest:
                print("manifest：%s" % manifest_path)
        return rc
    except UsageError as e:
        print("错误：%s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

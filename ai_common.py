# -*- coding: utf-8 -*-
"""ai_common.py —— AI 调用公共模块（重试、解码缓存、解析、落库约定）

为什么要有这个文件（解决三个实测问题）：

  B3  原三个 AI 脚本（ai_arbitrate / ai_extra / ai_extra2）都用裸
      urllib.request.urlopen()，没有重试。一次 429/连接重置/超时就被整组丢弃。
      实测证据：ai_extra 有 985 次「无图」、17 次 JSON 失败，全是这种静默丢失。

  P1-1 原每张送图都是现场 birddb.load_preview() 解 RAW（100-400 ms/张）。
      三套脚本合计约 24,000 张次送图 → 大量重复解码。
      本模块加磁盘缓存 _thumbs/ai/<hash>.jpg，一次解码多次复用。

  B9  原 ai_extra/ai_extra2 只落 ai_extra_at，不落提示词版本，
      改 prompt 重跑后分不清哪张是旧版跑的。

用法（一步到位）：

    import ai_common as AC

    cfg  = AC.load_model_cfg()                       # 读 models.json
    b64  = AC.bbox_jpeg_b64(row, size=448, pad=0.30) # 带缓存
    r    = AC.call_vision(cfg, SYS, [b64], "提示")    # 带重试
    data = r["data"]                                 # 已解析的 dict 或 None
    AC.note_failure(db, row["id"], "ai_extra", r["err"])   # 失败单独记账

命令行（运维用）：

    python ai_common.py cache-stat       # 看缓存体积/命中
    python ai_common.py cache-prune      # 按上限清理
"""
import os
import sys
import json
import time
import base64
import hashlib
import sqlite3
import random
import urllib.error
import urllib.request

sys.stdout.reconfigure(encoding='utf-8')

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
MODELS_JSON = os.path.join(os.path.expanduser("~"), ".workbuddy", "models.json")
CACHE_DIR = os.path.join(HERE, "_thumbs", "ai")

# 缓存算法版本：改了裁剪逻辑就 +1，会自动作废旧缓存
CACHE_VER = 2

# 缓存上限（超过就按 LRU 清理）
CACHE_MAX_FILES = 30000
CACHE_MAX_MB = 3072

# 重试策略
RETRY_MAX = 3
RETRY_BACKOFF = (2.0, 8.0, 30.0)      # 秒；第 n 次失败后等这么久
RETRY_JITTER = 0.35                   # 抖动比例，避免多线程同时重试
RETRY_ON_STATUS = (408, 429, 500, 502, 503, 504)
NO_RETRY_STATUS = (400, 401, 403, 404, 422)

DEFAULT_TIMEOUT = 300
TRUNC_RETRY_TOKENS = 16000            # 检测到 reasoning 吃光预算时，用它重试一次


# ============================== 模型配置 ==============================

def load_model_cfg(prefer="deepseek-flash", db=None):
    """从 ~/.workbuddy/models.json 取一个支持图片的模型"""
    if not os.path.isfile(MODELS_JSON):
        raise SystemExit("找不到 %s" % MODELS_JSON)
    arr = json.load(open(MODELS_JSON, encoding="utf-8"))
    cands = [x for x in arr if x.get("supportsImages") and x.get("apiKey") and x.get("url")]
    if not cands:
        raise SystemExit("models.json 里没有支持图片的模型")
    for x in cands:
        if x.get("id") == prefer:
            return x
    return cands[0]


# ============================== 解码缓存（P1-1）==============================

def _cache_path(key):
    return os.path.join(CACHE_DIR, key[:2], key + ".jpg")


def _cache_key(row, size, pad, kind="bbox"):
    """缓存键要覆盖所有影响像素的输入：路径、mtime、框、原图几何、尺寸、留白、算法版本"""
    box = row.get("box") if isinstance(row, dict) else row["box"]
    path = row.get("path") if isinstance(row, dict) else row["path"]
    mtime = row.get("mtime") if isinstance(row, dict) else (row["mtime"] if "mtime" in row.keys() else "")
    W = row.get("W") if isinstance(row, dict) else (row["W"] if "W" in row.keys() else "")
    H = row.get("H") if isinstance(row, dict) else (row["H"] if "H" in row.keys() else "")
    raw = "%s|%s|%s|%s|%s|%d|%.3f|%s|v%d" % (path, mtime, box, W, H, size, pad, kind, CACHE_VER)
    return hashlib.md5(raw.encode()).hexdigest()[:24]


def _crop_and_encode(img, box, W, H, size, pad):
    """把 box 扩一点留白，裁成方形，缩放到 size，返回 JPEG bytes"""
    import cv2
    h, w = img.shape[:2]
    try:
        x1, y1, x2, y2 = [float(v) for v in json.loads(box)]
    except Exception:
        return None
    sx, sy = w / float(W or w), h / float(H or h)
    x1, y1, x2, y2 = x1 * sx, y1 * sy, x2 * sx, y2 * sy
    cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
    side = max(int(max(x2 - x1, y2 - y1) * (1 + 2 * pad)), 64)
    X1 = max(0, min(int(cx - side / 2), w - side)) if w > side else 0
    Y1 = max(0, min(int(cy - side / 2), h - side)) if h > side else 0
    sub = img[Y1:min(h, Y1 + side), X1:min(w, X1 + side)]
    if sub.size == 0:
        return None
    if size and max(sub.shape[:2]) != size:
        sub = cv2.resize(sub, (size, size), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", sub, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return buf.tobytes() if ok else None


def bbox_jpeg_bytes(row, size=448, pad=0.30, use_cache=True):
    """取鸟框裁剪图的 JPEG bytes（优先走磁盘缓存）

    返回 (bytes|None, err|None)。err 用于把「文件读不了」和「裁剪失败」区分开。
    """
    key = _cache_key(row, size, pad)
    cp = _cache_path(key)
    if use_cache and os.path.isfile(cp):
        try:
            with open(cp, "rb") as f:
                return f.read(), None
        except OSError:
            pass                          # 缓存坏了，重新生成

    import birddb
    path = row.get("path") if isinstance(row, dict) else row["path"]
    ext = (row.get("ext") if isinstance(row, dict) else row["ext"]) or ""
    try:
        img = birddb.load_preview(path, ext)
    except Exception as e:
        # 关键：不要静默吞掉 —— 这是 422 张缺七维的直接原因
        return None, "load_preview:%s:%s" % (type(e).__name__, str(e)[:120])
    if img is None:
        return None, "load_preview:None"

    box = row.get("box") if isinstance(row, dict) else row["box"]
    W = row.get("W") if isinstance(row, dict) else (row["W"] if "W" in row.keys() else None)
    H = row.get("H") if isinstance(row, dict) else (row["H"] if "H" in row.keys() else None)
    raw = _crop_and_encode(img, box, W, H, size, pad)
    if raw is None:
        return None, "crop_failed"

    if use_cache:
        try:
            os.makedirs(os.path.dirname(cp), exist_ok=True)
            tmp = cp + ".tmp%d" % os.getpid()
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, cp)          # 原子替换，多线程安全
        except OSError:
            pass                          # 缓存写失败不影响主流程
    return raw, None


def bbox_jpeg_b64(row, size=448, pad=0.30, use_cache=True):
    """取 base64（兼容原 crop_b64 的调用方）。返回 (b64|None, err|None)"""
    raw, err = bbox_jpeg_bytes(row, size, pad, use_cache)
    if raw is None:
        return None, err
    return base64.b64encode(raw).decode(), None


def cache_stat():
    n = 0
    total = 0
    for dp, _dn, fs in os.walk(CACHE_DIR):
        for f in fs:
            if f.endswith(".jpg"):
                n += 1
                try:
                    total += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
    return {"files": n, "mb": round(total / 1048576, 1),
            "dir": CACHE_DIR, "ver": CACHE_VER}


def cache_prune(max_files=CACHE_MAX_FILES, max_mb=CACHE_MAX_MB, dry_run=False):
    """按 mtime 从旧到新删，直到文件数和体积都达标"""
    items = []
    for dp, _dn, fs in os.walk(CACHE_DIR):
        for f in fs:
            if not f.endswith(".jpg"):
                continue
            p = os.path.join(dp, f)
            try:
                st = os.stat(p)
                items.append((st.st_mtime, st.st_size, p))
            except OSError:
                pass
    items.sort()                          # 最旧在前
    n, mb = len(items), sum(x[1] for x in items) / 1048576
    if n <= max_files and mb <= max_mb:
        return {"removed": 0, "kept": n, "mb": round(mb, 1)}
    removed = 0
    for _mt, sz, p in items:
        if n <= max_files and mb <= max_mb:
            break
        if not dry_run:
            try:
                os.remove(p)
            except OSError:
                continue
        n -= 1
        mb -= sz / 1048576
        removed += 1
    return {"removed": removed, "kept": n, "mb": round(mb, 1)}


# ============================== 调用（带重试 B3）==============================

def _post(cfg, body, timeout):
    req = urllib.request.Request(
        cfg["url"], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + cfg["apiKey"]})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def _is_retryable(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in RETRY_ON_STATUS
    if isinstance(exc, urllib.error.URLError):
        return True                       # DNS/连接重置/超时
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    return False


def call_vision(cfg, sys_prompt, images_b64, user_text="", max_tokens=8000,
                temperature=0.1, timeout=DEFAULT_TIMEOUT, retry_max=RETRY_MAX,
                verbose=True, tag=""):
    """调用视觉模型，带指数退避重试 + 截断识别

    返回 dict：
        data     解析出的 JSON（可能 None）
        content  模型原文
        err      错误描述（None 表示这次调用在传输层是成功的）
        meta     {latency_ms, tokens_in, tokens_out, reasoning_tokens, raw, attempts, truncated}
    """
    content = [{"type": "text", "text": user_text or "请按系统提示输出 JSON。"}]
    for b in images_b64:
        content.append({"type": "image_url",
                        "image_url": {"url": "data:image/jpeg;base64," + b}})
    body = {"model": cfg.get("id") or "deepseek-flash",
            "messages": [{"role": "system", "content": sys_prompt},
                         {"role": "user", "content": content}],
            "max_tokens": max_tokens, "temperature": temperature}

    meta = {"latency_ms": 0, "tokens_in": None, "tokens_out": None,
            "reasoning_tokens": None, "raw": "", "attempts": 0, "truncated": False}
    last_err = None

    for attempt in range(retry_max):
        meta["attempts"] = attempt + 1
        t0 = time.time()
        try:
            out = _post(cfg, body, timeout)
        except Exception as e:
            last_err = "%s: %s" % (type(e).__name__, str(e)[:160])
            meta["latency_ms"] += int((time.time() - t0) * 1000)
            if not _is_retryable(e) or attempt == retry_max - 1:
                break
            wait = RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)]
            wait *= 1.0 + random.uniform(-RETRY_JITTER, RETRY_JITTER)
            if verbose:
                print("    %s重试 %d/%d：%s 等 %.1fs"
                      % (("[%s] " % tag) if tag else "", attempt + 1, retry_max - 1,
                         last_err[:80], wait), flush=True)
            time.sleep(wait)
            continue

        meta["latency_ms"] += int((time.time() - t0) * 1000)
        u = out.get("usage") or {}
        try:
            txt = (out["choices"][0]["message"].get("content") or "").strip()
        except (KeyError, IndexError):
            txt = ""
        meta["tokens_in"] = u.get("prompt_tokens")
        meta["tokens_out"] = u.get("completion_tokens")
        meta["reasoning_tokens"] = (u.get("completion_tokens_details") or {}).get("reasoning_tokens")
        meta["raw"] = txt

        data = parse_json(txt)
        if data is not None:
            return {"data": data, "content": txt, "err": None, "meta": meta}

        # 关键修复：区分「预算被 reasoning 吃光」和「真的给了垃圾」
        truncated = (not txt) and (meta["tokens_out"] or 0) >= max_tokens
        if truncated:
            meta["truncated"] = True
            if max_tokens < TRUNC_RETRY_TOKENS:
                if verbose:
                    print("    %s输出为空且用满 %d token（reasoning 吃光预算），提到 %d 重试"
                          % (("[%s] " % tag) if tag else "", max_tokens, TRUNC_RETRY_TOKENS),
                          flush=True)
                body["max_tokens"] = TRUNC_RETRY_TOKENS
                max_tokens = TRUNC_RETRY_TOKENS
                last_err = "truncated_reasoning"
                continue
            last_err = "truncated_reasoning_after_retry"
            break

        last_err = "no_valid_json"
        if attempt < retry_max - 1:
            wait = RETRY_BACKOFF[min(attempt, len(RETRY_BACKOFF) - 1)] * 0.5
            if verbose:
                print("    %sJSON 解析失败，等 %.1fs 重试" % (("[%s] " % tag) if tag else "", wait),
                      flush=True)
            time.sleep(wait)
            continue
        break

    return {"data": None, "content": meta["raw"], "err": last_err, "meta": meta}


def parse_json(txt):
    """容错解析：去 ```json 围栏、截首个 {...}"""
    s = (txt or "").strip()
    if not s:
        return None
    if s.startswith("```"):
        parts = s.split("```")
        s = parts[1] if len(parts) > 1 else s
        if s.lower().startswith("json"):
            s = s[4:]
    s = s.strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    i, j = s.find("{"), s.rfind("}")
    if i >= 0 and j > i:
        try:
            return json.loads(s[i:j + 1])
        except Exception:
            return None
    return None


# ============================== 失败记账（B3 配套）==============================

def ensure_failure_table(con):
    con.execute("""CREATE TABLE IF NOT EXISTS ai_failures(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        photo_id INTEGER,
        group_id INTEGER,
        step TEXT,
        prompt_ver TEXT,
        model TEXT,
        err TEXT,
        attempts INTEGER,
        created_at TEXT)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_aifail_step ON ai_failures(step, photo_id)")
    con.commit()


def note_failure(db, photo_id, step, err, prompt_ver="", model="", attempts=0, group_id=None):
    """把失败单独记账，供 --retry-failed 使用；不抛异常

    并发写优化（P1-5）：多线程同时写 sqlite 容易 database is locked。
    这里统一加 5 次重试 + 退避，而不是让异常穿透到主流程。
    """
    for k in range(5):
        try:
            con = sqlite3.connect(db, timeout=60)
            try:
                ensure_failure_table(con)
                con.execute("""INSERT INTO ai_failures
                    (photo_id,group_id,step,prompt_ver,model,err,attempts,created_at)
                    VALUES(?,?,?,?,?,?,?,?)""",
                            (photo_id, group_id, step, prompt_ver, model,
                             (err or "")[:300], attempts,
                             time.strftime("%Y-%m-%d %H:%M:%S")))
                con.commit()
            finally:
                con.close()
            return
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and k < 4:
                time.sleep(0.3 * (k + 1))
                continue
            return
        except sqlite3.Error:
            return


def clear_failure(db, photo_id, step):
    try:
        con = sqlite3.connect(db, timeout=60)
        ensure_failure_table(con)
        con.execute("DELETE FROM ai_failures WHERE photo_id=? AND step=?", (photo_id, step))
        con.commit()
        con.close()
    except sqlite3.Error:
        pass


def failed_photos(db, step):
    """返回该 step 曾失败的 photo_id 集合"""
    try:
        con = sqlite3.connect(db, timeout=60)
        ensure_failure_table(con)
        ids = {r[0] for r in con.execute(
            "SELECT DISTINCT photo_id FROM ai_failures WHERE step=? AND photo_id IS NOT NULL",
            (step,))}
        con.close()
        return ids
    except sqlite3.Error:
        return set()


# ============================== 命令行 ==============================

def main():
    import argparse
    ap = argparse.ArgumentParser(description="AI 公共模块运维工具")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("cache-stat", help="缓存统计")
    p = sub.add_parser("cache-prune", help="清理缓存")
    p.add_argument("--max-files", type=int, default=CACHE_MAX_FILES)
    p.add_argument("--max-mb", type=int, default=CACHE_MAX_MB)
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("failures", help="看失败记录")
    p.add_argument("--step", default="")
    a = ap.parse_args()

    if a.cmd == "cache-stat":
        st = cache_stat()
        print("AI 解码缓存：%d 个文件 / %.1f MB" % (st["files"], st["mb"]))
        print("目录：%s" % st["dir"])
        print("算法版本：v%d（改裁剪逻辑会作废旧缓存）" % st["ver"])
    elif a.cmd == "cache-prune":
        r = cache_prune(a.max_files, a.max_mb, a.dry_run)
        print("%s删除 %d 个，剩余 %d 个 / %.1f MB"
              % ("[dry-run] " if a.dry_run else "", r["removed"], r["kept"], r["mb"]))
    elif a.cmd == "failures":
        con = sqlite3.connect(DB, timeout=60)
        con.row_factory = sqlite3.Row
        ensure_failure_table(con)
        q = "SELECT step, COUNT(*) n, COUNT(DISTINCT photo_id) p FROM ai_failures"
        args = ()
        if a.step:
            q += " WHERE step=?"
            args = (a.step,)
        q += " GROUP BY step ORDER BY n DESC"
        rows = list(con.execute(q, args))
        if not rows:
            print("无失败记录")
        for r in rows:
            print("  %-16s %5d 条 / %4d 张" % (r["step"], r["n"], r["p"]))
        print("\n最近 10 条：")
        for r in con.execute("""SELECT step,photo_id,err,attempts,created_at
                                FROM ai_failures ORDER BY id DESC LIMIT 10"""):
            print("  %-14s #%-6s %-40s x%s  %s"
                  % (r["step"], r["photo_id"], (r["err"] or "")[:40],
                     r["attempts"], r["created_at"]))
        con.close()


if __name__ == "__main__":
    main()

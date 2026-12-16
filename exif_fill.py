# -*- coding: utf-8 -*-
"""exif_fill.py —— 补全历史缺失的 EXIF（v3.4.0）

审计发现（v3.3 结束时）：
    focal     192 / 8621 =  2.2%   <-- 严重缺失
    lens    4679 / 8621 = 54.3%
    W/H     7273 / 8621 = 84.4%
    aperture  列不存在

为什么缺：
    · focal/lens 是后加的列，早期扫描时没回填
    · W/H 来自检测阶段（YOLO 读图时的尺寸），nobird 的照片没跑检测所以为空
    实际上 EXIF 里从来没抽过 focal/aperture，所以要从 RAW 重新读

做法：
    直接读 RAW 的 EXIF 标签（用 exifread / rawpy），一次读完所有字段，
    写回 focal / aperture / lens / iso / shutter_s / ev / wb / prog / body_sn
    以及 W/H（EXIF 的像素尺寸，不是检测框）

用法：
    python exif_fill.py --report        # 看缺什么
    python exif_fill.py                 # 补全（只处理缺的）
    python exif_fill.py --redo          # 全部重读
    python exif_fill.py --limit 50
"""
import os
import sys
import sqlite3
import argparse
import time
from concurrent.futures import ThreadPoolExecutor

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")


def read_exif(path, ext):
    """一次读出所有需要的 EXIF，返回 dict（读不到返回 None）"""
    out = {}
    try:
        if ext.lower() in ('.cr2', '.cr3', '.nef', '.arw', '.raf', '.dng'):
            import exifread
            with open(path, 'rb') as f:
                tags = exifread.process_file(f, details=False)
            if not tags:
                return None

            def g(*names):
                for n in names:
                    if n in tags:
                        return tags[n]
                return None

            v = g('EXIF FNumber')
            if v:
                try:
                    out['aperture'] = float(v.values[0])
                except Exception:
                    pass
            v = g('EXIF FocalLength')
            if v:
                try:
                    out['focal'] = float(v.values[0])
                except Exception:
                    pass
            v = g('EXIF ISOSpeedRatings')
            if v and v.values:
                try:
                    out['iso'] = float(v.values[0])
                except Exception:
                    pass
            v = g('EXIF ExposureTime')
            if v:
                try:
                    out['shutter_s'] = float(v.values[0])
                except Exception:
                    pass
            v = g('Image Model')
            if v:
                out['camera'] = str(v).strip()
            v = g('EXIF LensModel', 'Image LensModel')
            if v:
                out['lens'] = str(v).strip()
            v = g('EXIF ExposureBiasValue')
            if v:
                try:
                    out['ev'] = float(v.values[0])
                except Exception:
                    pass
            v = g('EXIF WhiteBalance')
            if v:
                out['wb'] = str(v)
            v = g('EXIF ExposureProgram')
            if v:
                out['prog'] = str(v)
            # 尺寸：CR2 主图是 Image ImageWidth/Length（不是 ExifImageWidth）
            v = g('Image ImageWidth', 'EXIF ExifImageWidth', 'EXIF PixelXDimension')
            if v:
                try:
                    out['W'] = int(v.values[0])
                except Exception:
                    pass
            v = g('Image ImageLength', 'EXIF ExifImageLength', 'EXIF PixelYDimension')
            if v:
                try:
                    out['H'] = int(v.values[0])
                except Exception:
                    pass
            v = g('Image BodySerialNumber', 'EXIF BodySerialNumber')
            if v:
                out['body_sn'] = str(v).strip()
            return out if out else None
        else:
            # JPG 用 Pillow
            from PIL import Image, ExifTags
            with Image.open(path) as im:
                out['W'], out['H'] = im.size
                ex = im.getexif()
                if not ex:
                    return out
                d = {ExifTags.TAGS.get(k, k): v for k, v in ex.items()}
                if 'FNumber' in d:
                    out['aperture'] = float(d['FNumber'])
                if 'FocalLength' in d:
                    out['focal'] = float(d['FocalLength'])
                if 'ISOSpeedRatings' in d:
                    out['iso'] = float(d['ISOSpeedRatings'])
                if 'ExposureTime' in d:
                    out['shutter_s'] = float(d['ExposureTime'])
                if 'Model' in d:
                    out['camera'] = str(d['Model'])
                if 'LensModel' in d:
                    out['lens'] = str(d['LensModel'])
                if 'ExposureBiasValue' in d:
                    try:
                        out['ev'] = float(d['ExposureBiasValue'])
                    except Exception:
                        pass
                return out
    except Exception:
        return None


def cmd_report(a):
    con = sqlite3.connect(a.db, timeout=60)
    n = con.execute("SELECT COUNT(*) FROM photos WHERE online=1").fetchone()[0]
    print("=== EXIF 覆盖（在线 %d 张）===" % n)
    for col in ("focal", "aperture", "lens", "iso", "shutter_s", "ev", "wb", "prog", "body_sn", "W", "H"):
        try:
            k = con.execute("SELECT COUNT(*) FROM photos WHERE online=1 AND %s IS NOT NULL" % col).fetchone()[0]
            print("  %-10s %5d / %d = %5.1f%%" % (col, k, n, 100.0 * k / n))
        except sqlite3.Error:
            print("  %-10s 列不存在" % col)
    con.close()


def cmd_fill(a):
    con = sqlite3.connect(a.db, timeout=120)
    con.row_factory = sqlite3.Row
    q = "SELECT id,name,path,ext FROM photos WHERE online=1"
    if not a.redo:
        q += " AND (focal IS NULL OR aperture IS NULL)"
    q += " ORDER BY id"
    rows = [dict(r) for r in con.execute(q)]
    if a.limit:
        rows = rows[:a.limit]
    print("待补 EXIF %d 张" % len(rows))
    if not rows:
        con.close()
        return

    t0 = time.time()
    done = fail = 0
    BATCH = 100

    def work(r):
        return r["id"], read_exif(r["path"], r["ext"] or "")

    with ThreadPoolExecutor(max_workers=4) as ex:
        for i in range(0, len(rows), BATCH):
            chunk = rows[i:i + BATCH]
            out = list(ex.map(work, chunk))
            vals = []
            for pid, d in out:
                if not d:
                    fail += 1
                    continue
                done += 1
                vals.append((
                    d.get("focal"), d.get("aperture"), d.get("lens"),
                    d.get("iso"), d.get("shutter_s"), d.get("ev"),
                    d.get("wb"), d.get("prog"), d.get("body_sn"),
                    d.get("W"), d.get("H"), pid))
            con.executemany("""UPDATE photos SET
                focal=COALESCE(?,focal), aperture=COALESCE(?,aperture),
                lens=COALESCE(?,lens), iso=COALESCE(?,iso),
                shutter_s=COALESCE(?,shutter_s), ev=COALESCE(?,ev),
                wb=COALESCE(?,wb), prog=COALESCE(?,prog),
                body_sn=COALESCE(?,body_sn), W=COALESCE(?,W), H=COALESCE(?,H)
                WHERE id=?""", vals)
            con.commit()
            if (i // BATCH) % 5 == 0 or i + BATCH >= len(rows):
                el = time.time() - t0
                print("  %d/%d  成功 %d  失败 %d  %.1f 张/s  剩余 %.1f 分钟"
                      % (i + len(chunk), len(rows), done, fail,
                         done / max(1, el), (len(rows) - i - len(chunk)) / max(1, done / max(1, el)) / 60),
                      flush=True)

    con.execute("UPDATE photos SET exif_fixed_at=? WHERE exif_fixed_at IS NULL AND focal IS NOT NULL",
                (time.strftime("%Y-%m-%d %H:%M:%S"),))
    con.commit()
    con.close()
    print("\n完成：成功 %d，失败 %d，用时 %.1f 分钟" % (done, fail, (time.time() - t0) / 60))


def main():
    ap = argparse.ArgumentParser(description="补全 EXIF（focal/aperture/lens/W/H）")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)
    p = sub.add_parser("fill")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_fill)
    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()

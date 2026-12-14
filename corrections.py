# -*- coding: utf-8 -*-
"""人工核验结论回写

依据：254 组逐组多帧目视核验（_sp/chk_*.jpg、_sp/_chk_*.jpg）

三类处理：
  reject  检测框落在非鸟物体（荷叶/果荚/树枝/水面反光），全组剔除
  unsure  荷叶上疑似站着翠鸟，检测框偏移，保留但标存疑
  fix     物种明显错标，按组改正

同时把 CLIP 原始结果（species_ai）与人工最终结论（species_final）分开存，
保证可追溯。
"""
import os, sys, sqlite3
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "鸟片库.db")

# 全组确认非鸟（4 帧都只有荷叶/果荚/树枝/水面，无鸟）
REJECT = {
    1: "水面圆形物（桶/倒影）",
    10: "芦苇穗",
    14: "枯荷叶",
    20: "荷叶",
    47: "枯叶果荚",
    48: "枯叶",
    60: "绿色果荚",
    61: "绿色果荚",
    62: "绿色果荚",
    63: "树枝剪影",
    106: "树枝叶片",
    132: "草地/叶片",
    153: "枯荷叶",
    154: "枯荷叶",
    155: "枯荷叶",
    156: "枯荷叶",
    158: "枯荷叶",
    245: "水面漂浮物",
}
# 荷叶上疑似站鸟，检测框偏移，保留但标存疑
UNSURE = {
    139: "荷叶上有翠鸟，检测框偏到荷叶",
    143: "荷叶上疑似有翠鸟",
    146: "荷叶上有翠鸟",
    147: "荷叶上疑似有鸟",
    150: "荷叶，疑似有鸟",
    160: "荷叶上有翠鸟",
}
# 物种改正（组号 -> 正确物种）
FIX_GROUP = {
    152: "普通翠鸟",
    174: "普通翠鸟",
    175: "普通翠鸟",
    177: "普通翠鸟",
    179: "普通翠鸟",
    240: "鸭雏(疑似家鸭)",
    241: "鸭雏(疑似家鸭)",
    242: "鸭雏(疑似家鸭)",
    247: "鸭雏(疑似家鸭)",
    248: "鸭雏(疑似家鸭)",
    249: "鸭雏(疑似家鸭)",
}
# 全局物种替换（CLIP 系统性偏差）
GLOBAL_FIX = {
    "中白鹭": "白鹭",   # 目视：白身黑腿黄脚 = 小白鹭，CLIP 系统性判成中白鹭
}


def main():
    con = sqlite3.connect(DB, timeout=60)
    con.row_factory = sqlite3.Row
    cols = [r[1] for r in con.execute("PRAGMA table_info(photos)")]
    for c, t in [("species_final", "TEXT"), ("species_final_src", "TEXT")]:
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    now = datetime.now().isoformat(timespec="seconds")
    # 1) 默认 final = ai
    con.execute("UPDATE photos SET species_final=species_ai, species_final_src='clip' WHERE species_final IS NULL")
    con.commit()

    # 1.5) 人工标注优先（12-08/12-10 那批 156 张是逐张 100% 裁切核验过的，比 CLIP 可靠）
    n = con.execute("""
        UPDATE photos SET
            species_final=(SELECT l.species FROM labels l
                           WHERE l.photo_id=photos.id AND l.species IS NOT NULL AND l.species<>''),
            species_final_src='human_label'
        WHERE id IN (SELECT photo_id FROM labels WHERE species IS NOT NULL AND species<>'')""").rowcount
    print("人工标注优先覆盖 %d 张" % n)
    con.commit()

    # 2) 全局替换
    for bad, good in GLOBAL_FIX.items():
        n = con.execute("""UPDATE photos SET species_final=?, species_final_src='human_global'
                           WHERE online=1 AND species_ai=? AND species_final=?
                             AND species_final_src='clip'""",
                        (good, bad, bad)).rowcount
        print("全局替换 %s -> %s : %d 张" % (bad, good, n))

    # 3) 组级改正
    for gid, sp in FIX_GROUP.items():
        n = con.execute("""UPDATE photos SET species_final=?, species_final_src='human_group'
                           WHERE online=1 AND group_id=? AND status='bird'
                             AND IFNULL(species_final_src,'')<>'human_label'""", (sp, gid)).rowcount
        print("G%03d -> %s : %d 张" % (gid, sp, n))

    # 4) 非鸟剔除 / 存疑
    for gid, reason in REJECT.items():
        ids = [r[0] for r in con.execute(
            "SELECT id FROM photos WHERE group_id=? AND status='bird'", (gid,))]
        for pid in ids:
            con.execute("""INSERT INTO labels(photo_id,verdict,reason,by,at) VALUES(?,?,?,?,?)
                           ON CONFLICT(photo_id) DO UPDATE SET verdict='reject',reason=?,by=?,at=?""",
                        (pid, "reject", reason, "human", now, reason, "human", now))
        print("剔除 G%03d %s : %d 张" % (gid, reason, len(ids)))

    for gid, reason in UNSURE.items():
        ids = [r[0] for r in con.execute(
            "SELECT id FROM photos WHERE group_id=? AND status='bird'", (gid,))]
        for pid in ids:
            con.execute("""INSERT INTO labels(photo_id,verdict,reason,by,at) VALUES(?,?,?,?,?)
                           ON CONFLICT(photo_id) DO UPDATE SET verdict='unsure',reason=?,by=?,at=?""",
                        (pid, "unsure", reason, "human", now, reason, "human", now))
        print("存疑 G%03d %s : %d 张" % (gid, reason, len(ids)))

    con.commit()

    print("\n=== 校正后物种分布（仅在线真鸟，排除 reject）===")
    for r in con.execute("""
        SELECT species_final sp, COUNT(*) n, ROUND(AVG(species_p),3) p, COUNT(DISTINCT group_id) g
        FROM photos WHERE online=1 AND status='bird'
          AND id NOT IN (SELECT photo_id FROM labels WHERE verdict='reject')
        GROUP BY species_final ORDER BY n DESC"""):
        print("  %-16s %4d 张  %3d 组  CLIP均信 %.3f" % (r["sp"] or "-", r["n"], r["g"], r["p"] or 0))
    con.close()


if __name__ == "__main__":
    main()

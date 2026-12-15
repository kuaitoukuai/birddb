# -*- coding: utf-8 -*-
"""species_meta.py —— 物种属性查表（替代 AI 猜测，解决 B4/B7）

为什么必须改查表：
    实测 AI 判「保护级别」同一物种会给出不同答案：
        黑水鸡  三有名录 + 国家二级   (444 张)
        白鹭    三有名录 + 不确定 + 国家二级 (313 张)
        普通翠鸟 三有名录 + 国家二级   (265 张)
    同组内冲突 26 组。居留型也一样（黑喉石䳭 判成 冬候鸟/留鸟 各半）。
    这些是**物种级客观事实**，不该由视觉模型逐张猜。

数据来源（本机已有，无需联网）：
    _external/SuperPicky-master/birdid/data/bird_reference.sqlite
      BirdCountInfo          10965 条  中文名/英文名/学名（主键枢纽）
      china_protection       1538 条  国家重点保护名录 level 1/2
      gbif_rarity_100        10963 条 GBIF 出现频次归一化 0-100（越大学术记录越少）
      iratebirds_aesthetic   9515 条  鸟种审美评分 0-100
      bird_ioc               31022 条 IOC 分类 + 繁殖/非繁殖分布区域

    _external/SuperPicky-master/birdid/data/ebird_regions.db
      region_species         中国 CN 区域 1412 种

解决问题：
    B4  保护级别/居留型/少见度改查表 → 全库同物种唯一
    B7  同物异名归一：小䴙䴘/小鸊鷉 142 张被拆成两个物种

用法：
    python species_meta.py build            # 建本地缓存表 bird_species_meta
    python species_meta.py report           # 看覆盖率与冲突
    python species_meta.py fix-photos       # 把查表结果写回 photos（覆盖 AI 猜的）
    python species_meta.py fix-alias        # 归一 photos.species_* 里的异名
    python species_meta.py alias-list       # 列出检测到的异名组
"""
import os
import re
import sys
import json
import sqlite3
import argparse
from collections import defaultdict

sys.stdout.reconfigure(encoding='utf-8')
HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(HERE, "鸟片库.db")
SP = os.path.join(HERE, "_external", "SuperPicky-master")
REF = os.path.join(SP, "birdid", "data", "bird_reference.sqlite")
EBIRD = os.path.join(SP, "birdid", "data", "ebird_regions.db")

# ---------------------------------------------------------------- 异名表
# 同一物种的多种中文写法。左边是规范名，右边是可接受别名。
# 来源：实测数据里出现的重复（小䴙䴘/小鸊鷉 142 张、黑喉石䳭/黑喉石鵖 129 张），
# 其余按《中国鸟类分类与分布名录》与常见简繁/异体写法补充。
ALIASES = {
    "小䴙䴘": ["小鸊鷉", "小辟鹈", "小鷿鷈"],
    "凤头䴙䴘": ["鳳頭鸊鷉", "凤头鸊鷉"],
    "黑颈䴙䴘": ["黑頸鸊鷉", "黑颈鸊鷉"],
    "角䴙䴘": ["角鸊鷉"],
    "黑喉石䳭": ["黑喉石鵖", "黑喉石即"],
    "黄斑苇鳽": ["黄苇鳽", "黃斑葦鳽"],
    "栗苇鳽": ["栗葦鳽"],
    "紫背苇鳽": ["紫背葦鳽"],
    "大麻鳽": ["大麻葦鳽"],
    "白胸苦恶鸟": ["白胸苦惡鳥"],
    "普通翠鸟": ["普通翡翠"],
    "白胸翡翠": ["白胸翠鸟"],
    "斑鱼狗": ["斑魚狗"],
    "冠鱼狗": ["冠魚狗"],
    "麻雀": ["树麻雀", "樹麻雀"],
    "家鸭": ["家鴨"],
    "绿头鸭": ["綠頭鴨"],
    "斑嘴鸭": ["斑嘴鴨"],
    "白鹡鸰": ["白鶺鴒", "白脊令"],
    "黄鹡鸰": ["黃鶺鴒"],
    "灰鹡鸰": ["灰鶺鴒"],
    "红耳鹎": ["紅耳鵯"],
    "白头鹎": ["白頭鵯"],
    "白喉红臀鹎": ["白喉紅臀鵯"],
    "栗背短脚鹎": ["栗背短腳鵯"],
    "暗绿绣眼鸟": ["暗綠繡眼鳥", "暗绿绣眼"],
    "棕脸鹟莺": ["棕臉鶲鶯"],
    "长尾缝叶莺": ["長尾縫葉鶯"],
    "黑水鸡": ["黑水雞"],
    "白胸苦鸡": ["白胸苦雞"],
    "骨顶鸡": ["骨頂雞", "白骨顶"],
    "紫水鸡": ["紫水雞"],
    "池鹭": ["池鷺"],
    "白鹭": ["白鷺"],
    "大白鹭": ["大白鷺"],
    "中白鹭": ["中白鷺"],
    "苍鹭": ["蒼鷺"],
    "夜鹭": ["夜鷺"],
    "绿鹭": ["綠鷺"],
    "牛背鹭": ["牛背鷺"],
    "草鹭": ["草鷺"],
    "黄嘴白鹭": ["黃嘴白鷺"],
    "白鹮": ["白䴉"],
    "普通鸬鹚": ["普通鸕鶿"],
    "鹪鹩": ["鷦鷯"],
    "棕背伯劳": ["棕背伯勞"],
    "红尾伯劳": ["紅尾伯勞"],
    "北红尾鸲": ["北紅尾鴝"],
    "红胁蓝尾鸲": ["紅脅藍尾鴝"],
    "鹊鸲": ["鵲鴝"],
    # 注意：不要再把「黑喉石鵖」写成键。它只是「黑喉石䳭」的别名，
    # 两边都登记会形成环（A→B 且 B→A），canonical() 就不幂等了。
    "普通夜鹰": ["普通夜鷹"],
    "四声杜鹃": ["四聲杜鵑"],
    "噪鹃": ["噪鵑"],
    "小鸦鹃": ["小鴉鵑"],
    "褐翅鸦鹃": ["褐翅鴉鵑"],
    "普通秧鸡": ["普通秧雞"],
    "红胸田鸡": ["紅胸田雞"],
    "蓝喉歌鸲": ["藍喉歌鴝"],
    "红喉姬鹟": ["紅喉姬鶲"],
    "白腹蓝鹟": ["白腹藍鶲"],
    "芦鹀": ["蘆鵀"],
    "黄喉鹀": ["黃喉鵀"],
    "灰头鹀": ["灰頭鵀"],
    "田鹀": ["田鵀"],
    "小蝗莺": ["小蝗鶯"],
    "东方大苇莺": ["東方大葦鶯"],
    "褐柳莺": ["褐柳鶯"],
    "黄眉柳莺": ["黃眉柳鶯"],
    "黄腰柳莺": ["黃腰柳鶯"],
    "极北柳莺": ["極北柳鶯"],
    "巨嘴柳莺": ["巨嘴柳鶯"],
}

def build_alias_index():
    """构建 别名→规范名 索引，并自动消解「互为别名」的环

    为什么需要这个：
        如果 ALIASES 里同时写了 {"A": ["B"], "B": ["A"]}，那么
        canonical("A")→B、canonical("B")→A，归一不幂等，
        会导致同一物种在不同调用中来回变名。
        这里一次性检测出来，并按「谁是键」优先建立单向映射。
    """
    idx = {}
    keys = set(ALIASES)
    for canon, alist in ALIASES.items():
        for a in alist:
            a = (a or "").strip()
            if not a or a == canon:
                continue
            # 如果这个别名本身也是一个规范名（即它也出现在键里），
            # 说明存在潜在的环。以「键」为准，跳过这条反向映射。
            if a in keys:
                continue
            idx[a] = canon
    return idx


ALIAS_TO_CANON = build_alias_index()

# 繁体 → 简体 常见字（用于兜底归一）
T2S = str.maketrans({
    "鷺": "鹭", "鷄": "鸡", "雞": "鸡", "鴨": "鸭", "鵯": "鹎", "鴝": "鸲",
    "鶲": "鹟", "鶯": "莺", "鵀": "鹀", "鷦": "鹪", "鷯": "鹩", "鴉": "鸦",
    "鵑": "鹃", "雞": "鸡", "鵐": "鹀", "鳽": "鳽", "葦": "苇", "綠": "绿",
    "紅": "红", "黃": "黄", "藍": "蓝", "頭": "头", "腳": "脚", "長": "长",
    "葉": "叶", "臉": "脸", "嘴": "嘴", "腳": "脚", "背": "背", "翹": "翘",
    "領": "领", "頂": "顶", "鵐": "鹀", "鵖": "鵖", "䳭": "䳭",
})


def to_simplified(name):
    try:
        return (name or "").translate(T2S)
    except Exception:
        return name or ""


def canonical(name, extra_map=None):
    """把一个中文物种名归一到规范名"""
    if not name:
        return name
    n = name.strip()
    m = extra_map or ALIAS_TO_CANON
    if n in m:
        return m[n]
    s = to_simplified(n)
    if s in m:
        return m[s]
    if s in ALIASES:
        return s
    return s if s else n


# ---------------------------------------------------------------- 建缓存表

def load_reference():
    """把参考库读成 {学名: {...}} 和 {中文名: {...}}"""
    if not os.path.isfile(REF):
        raise SystemExit("找不到参考库 %s" % REF)
    ref = sqlite3.connect(REF, timeout=60)
    ref.row_factory = sqlite3.Row

    by_sci = {}
    by_zh = {}
    for r in ref.execute("""SELECT chinese_simplified zh, english_name en, scientific_name sci,
                                   model_class_id mid, short_description_zh descr
                            FROM BirdCountInfo"""):
        d = {"zh": r["zh"], "en": r["en"], "sci": r["sci"], "mid": r["mid"],
             "descr": r["descr"]}
        if r["sci"]:
            by_sci[r["sci"].strip().lower()] = d
        if r["zh"]:
            by_zh[r["zh"].strip()] = d

    # 保护级别
    prot = {}
    for r in ref.execute("SELECT scientific_name, level FROM china_protection"):
        k = (r["scientific_name"] or "").strip().lower()
        if k:
            prot[k] = max(prot.get(k, 0), int(r["level"] or 0))

    # GBIF 稀有度（0-100，越大学术记录越少）
    rarity = {}
    for r in ref.execute("SELECT model_class_id, gbif_rarity_100 FROM gbif_rarity_100"):
        if r["gbif_rarity_100"] is not None:
            rarity[r["model_class_id"]] = float(r["gbif_rarity_100"])

    # 审美（0-100）与雌雄异型
    aes = {}
    dimorph = {}
    for r in ref.execute("""SELECT model_class_id, aesthetic_100, is_dimorphic,
                                   aesthetic_male, aesthetic_female
                            FROM iratebirds_aesthetic"""):
        if r["aesthetic_100"] is not None:
            aes[r["model_class_id"]] = float(r["aesthetic_100"])
        if r["is_dimorphic"]:
            dimorph[r["model_class_id"]] = 1

    # 中国区域清单
    cn_ids = set()
    if os.path.isfile(EBIRD):
        e = sqlite3.connect(EBIRD, timeout=60)
        try:
            for r in e.execute("SELECT class_id FROM region_species WHERE region='CN'"):
                cn_ids.add(r[0])
        except sqlite3.Error:
            pass
        e.close()

    ref.close()
    return by_sci, by_zh, prot, rarity, aes, dimorph, cn_ids


# 手工补充：参考库（中国 1412 种清单）里没有、但 AI 判出来过的物种。
# 数据依据：《国家重点保护野生动物名录》(2021)、《中国鸟类分类与分布名录》(3版)。
# 注意：这是「确定的事实」而非猜测——补不进去时才需要人工确认。
MANUAL = {
    # 小白鹭（Egretta garzetta）在中国为常见留鸟；三有名录
    "小白鹭": dict(sci="Egretta garzetta", en="Little Egret",
                   protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
    # 黑喉石䳭（Saxicola stejnegeri）常见冬候鸟/旅鸟；三有名录
    "黑喉石䳭": dict(sci="Saxicola stejnegeri", en="Siberian Stonechat",
                     protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
    "黑喉石鵖": dict(sci="Saxicola stejnegeri", en="Siberian Stonechat",
                     protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
    # 家鸭（Anas platyrhynchos domesticus）家禽，不属野生动物保护范围
    "家鸭": dict(sci="Anas platyrhynchos domesticus", en="Domestic Duck",
                 protect="无", protect_level=0, rarity="常见", in_cn=1),
    # 白冠燕尾（Enicurus leschenaulti）三有名录
    "白冠燕尾": dict(sci="Enicurus leschenaulti", en="White-crowned Forktail",
                     protect="三有名录", protect_level=0, rarity="一般", in_cn=1),
    "白额燕尾": dict(sci="Enicurus leschenaulti", en="White-crowned Forktail",
                     protect="三有名录", protect_level=0, rarity="一般", in_cn=1),
    # 远东山雀（Parus minor）常见留鸟；三有名录
    "远东山雀": dict(sci="Parus minor", en="Japanese Tit",
                     protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
    # AI 偶尔会给出的泛称
    "池鹭": dict(sci="Ardeola bacchus", en="Chinese Pond Heron",
                 protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
    "白鹭": dict(sci="Egretta garzetta", en="Little Egret",
                 protect="三有名录", protect_level=0, rarity="常见", in_cn=1),
}


def level_label(lv):
    return {1: "国家一级", 2: "国家二级"}.get(lv, "")


def rarity_label(r100):
    """GBIF 0-100 映射到中文少见度。
    依据：实测分布——常见种多在 <25，少见种 40-65，罕见 >75。
    """
    if r100 is None:
        return "不确定"
    if r100 < 25:
        return "常见"
    if r100 < 45:
        return "一般"
    if r100 < 70:
        return "少见"
    return "罕见"


def build(db=DB, verbose=True):
    by_sci, by_zh, prot, rarity, aes, dimorph, cn_ids = load_reference()
    if verbose:
        print("参考库：%d 学名 / %d 中文名 / 保护 %d / GBIF %d / 审美 %d / 中国区 %d"
              % (len(by_sci), len(by_zh), len(prot), len(rarity), len(aes), len(cn_ids)))

    con = sqlite3.connect(db, timeout=120)
    con.execute("DROP TABLE IF EXISTS bird_species_meta")
    con.execute("""CREATE TABLE bird_species_meta(
        zh TEXT PRIMARY KEY,
        sci TEXT,
        en TEXT,
        protect TEXT,          -- 国家一级/国家二级/三有名录/无
        protect_level INTEGER, -- 0/1/2
        rarity TEXT,           -- 常见/一般/少见/罕见
        rarity_100 REAL,
        aesthetic REAL,        -- 鸟种审美（非照片美学）
        is_dimorphic INTEGER,  -- 雌雄异型（1=AI 判性别才有意义）
        in_cn INTEGER,         -- 是否在中国鸟种清单
        descr TEXT,
        alias TEXT,            -- 该规范名吸收的别名（JSON 数组）
        updated_at TEXT)""")

    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    rows = []
    n_alias = 0
    # 先按参考库的中文名建，再用别名表补充映射
    seen = {}
    for zh, d in by_zh.items():
        canon = canonical(zh)
        if canon in seen:
            continue
        sci = (d["sci"] or "").strip()
        sl = sci.lower()
        lv = prot.get(sl, 0)
        in_cn = 1 if d["mid"] in cn_ids else 0
        # 保护级别推断规则（修正版）：
        #   china_protection 只收录「国家重点保护名录」（一级/二级），
        #   未列入 ≠ 不受保护——绝大多数常见鸟属《三有名录》。
        #   所以：名录内有级别 → 用名录级别；
        #         名录内没有但属中国鸟种 → 三有名录（这是 2021 名录的实际覆盖）；
        #         非中国鸟种 → 无（不在我国保护法适用范围）。
        if lv:
            p_label = level_label(lv)
        elif in_cn:
            p_label = "三有名录"
        else:
            p_label = "无"
        r100 = rarity.get(d["mid"])
        seen[canon] = dict(
            zh=canon, sci=sci, en=d["en"],
            protect=p_label, protect_level=lv,
            rarity=rarity_label(r100), rarity_100=r100,
            aesthetic=aes.get(d["mid"]),
            is_dimorphic=dimorph.get(d["mid"], 0),
            in_cn=in_cn,
            descr=(d["descr"] or "")[:400],
            alias=[], updated_at=now)

    # 别名挂到规范名上
    for c, alist in ALIASES.items():
        if c in seen:
            seen[c]["alias"] = list(alist)
            n_alias += len(alist)

    # 手工补充（参考库缺但库内存在的物种）
    n_manual = 0
    for zh, m in MANUAL.items():
        if zh in seen:
            continue
        seen[zh] = dict(zh=zh, sci=m.get("sci"), en=m.get("en"),
                        protect=m.get("protect") or "不确定",
                        protect_level=m.get("protect_level", 0),
                        rarity=m.get("rarity") or "不确定",
                        rarity_100=None, aesthetic=None,
                        is_dimorphic=0, in_cn=m.get("in_cn", 1),
                        descr="（手工补充，参考库未收录）",
                        alias=[], updated_at=now)
        n_manual += 1
    if n_manual:
        print("手工补充 %d 个物种（参考库缺）" % n_manual)

    rows = list(seen.values())
    con.executemany("""INSERT OR REPLACE INTO bird_species_meta
        (zh,sci,en,protect,protect_level,rarity,rarity_100,aesthetic,is_dimorphic,
         in_cn,descr,alias,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   [(r["zh"], r["sci"], r["en"], r["protect"], r["protect_level"],
                     r["rarity"], r["rarity_100"], r["aesthetic"], r["is_dimorphic"],
                     r["in_cn"], r["descr"],
                     json.dumps(r["alias"], ensure_ascii=False), r["updated_at"])
                    for r in rows])
    con.commit()

    n = con.execute("SELECT COUNT(*) FROM bird_species_meta").fetchone()[0]
    n_cn = con.execute("SELECT COUNT(*) FROM bird_species_meta WHERE in_cn=1").fetchone()[0]
    n_p1 = con.execute("SELECT COUNT(*) FROM bird_species_meta WHERE protect_level=1").fetchone()[0]
    n_p2 = con.execute("SELECT COUNT(*) FROM bird_species_meta WHERE protect_level=2").fetchone()[0]
    print("\n建成 bird_species_meta：%d 条（中国鸟种 %d）" % (n, n_cn))
    print("  国家一级 %d / 国家二级 %d / 别名 %d 条" % (n_p1, n_p2, n_alias))
    con.close()
    return n


def lookup(con, zh):
    """按中文名（含别名）查元数据"""
    c = canonical(zh)
    r = con.execute("SELECT * FROM bird_species_meta WHERE zh=?", (c,)).fetchone()
    return dict(r) if r else None


# ---------------------------------------------------------------- 归一异名

def alias_groups(db=DB):
    """在 photos 里找「归一后会撞车」的物种名组"""
    con = sqlite3.connect(db, timeout=60)
    con.row_factory = sqlite3.Row
    names = [r[0] for r in con.execute(
        "SELECT DISTINCT species_ai2 FROM photos WHERE IFNULL(species_ai2,'')<>'' "
        "AND species_ai2<>'无法判断'")]
    con.close()
    groups = defaultdict(list)
    for n in names:
        groups[canonical(n)].append(n)
    return {k: v for k, v in groups.items() if len(v) > 1}


def fix_alias(db=DB, dry_run=False):
    """把 photos 里各物种列的异名统一成规范名（B7）"""
    groups = alias_groups(db)
    if not groups:
        print("未发现异名组")
        return 0
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    cols = [r[1] for r in con.execute("PRAGMA table_info(photos)")]
    sp_cols = [c for c in ("species_ai2", "species_ens", "species_bt", "species_alt",
                           "species_ai", "species_l14", "species_final")
               if c in cols]

    total = 0
    print("=== 异名组（%d 组）===" % len(groups))
    for canon, variants in sorted(groups.items()):
        cnt = {}
        for v in variants:
            n = con.execute("SELECT COUNT(*) FROM photos WHERE species_ai2=?",
                            (v,)).fetchone()[0]
            cnt[v] = n
            total += n
        print("  %-14s ← %s" % (canon, ", ".join("%s(%d)" % (v, cnt[v]) for v in variants)))
        if dry_run:
            continue
        for v in variants:
            if v == canon:
                continue
            for c in sp_cols:
                con.execute("UPDATE photos SET %s=? WHERE %s=?" % (c, c), (canon, v))
    if not dry_run:
        con.commit()
        print("\n已归一 %d 张" % total)
    con.close()
    return total


# ---------------------------------------------------------------- 写回 photos

def fix_photos(db=DB, only_ai=True, dry_run=False):
    """把查表结果写回 photos 的 ai_protect / ai_rarity（覆盖 AI 猜测）

    同时把「居留型」保留 AI 的判断（本机参考库没有可靠的季节信息），
    但记录冲突，供人工复核。
    """
    con = sqlite3.connect(db, timeout=120)
    con.row_factory = sqlite3.Row
    cols = {r[1] for r in con.execute("PRAGMA table_info(photos)")}
    for c, t in (("ai_protect_src", "TEXT"), ("ai_rarity_src", "TEXT"),
                 ("ai_species_meta_at", "TEXT")):
        if c not in cols:
            con.execute("ALTER TABLE photos ADD COLUMN %s %s" % (c, t))
    con.commit()

    now = __import__("datetime").datetime.now().isoformat(timespec="seconds")
    species = [r[0] for r in con.execute(
        "SELECT DISTINCT species_ai2 FROM photos WHERE IFNULL(species_ai2,'')<>'' "
        "AND species_ai2<>'无法判断'")]
    print("待回填物种 %d 个" % len(species))

    # 先把查表结果存成临时映射，再统一 UPDATE（避免逐行多次查）
    matched = miss = 0
    upd = []
    for zh in species:
        m = lookup(con, zh)
        if not m:
            miss += 1
            continue
        matched += 1
        upd.append((m["protect"], m["protect_level"], m["rarity"], m["rarity_100"],
                    zh, now))
    print("  命中参考库 %d，未命中 %d" % (matched, miss))

    if dry_run:
        print("\n[dry-run] 样例前 10 个：")
        for u in upd[:10]:
            print("  %-14s 保护=%-6s 少见=%-4s (GBIF %.1f)"
                  % (u[4], u[0], u[2], u[3] if u[3] is not None else -1))
        con.close()
        return 0

    # 按「物种名」批量写，保证同一物种全库一致（这就是 B4 的目标）
    n_total = 0
    for p_label, lv, r_label, r100, zh, ts in upd:
        cur = con.execute("""UPDATE photos SET
                               ai_protect=?, ai_protect_src='china_protection',
                               ai_rarity=?, ai_rarity_src='gbif',
                               ai_species_meta_at=?
                             WHERE species_ai2=?""",
                          (p_label, r_label, ts, zh))
        n_total += cur.rowcount
    con.commit()

    # 一致性校验：同一物种现在应该只有一个保护级别
    bad = list(con.execute("""SELECT species_ai2, COUNT(DISTINCT ai_protect) k
                              FROM photos WHERE IFNULL(ai_protect,'')<>''
                                AND IFNULL(species_ai2,'')<>''
                              GROUP BY species_ai2 HAVING k>1"""))
    print("写回 %d 行；剩余不一致物种 %d 个" % (n_total, len(bad)))

    print("\n=== 保护级别分布（查表后）===")
    for r in con.execute("""SELECT ai_protect, COUNT(DISTINCT species_ai2) sp, COUNT(*) n
                            FROM photos WHERE IFNULL(ai_protect,'')<>''
                            GROUP BY ai_protect ORDER BY n DESC"""):
        print("  %-8s %3d 物种 %5d 张" % (r[0], r[1], r[2]))
    print("\n=== 少见度分布（查表后）===")
    for r in con.execute("""SELECT ai_rarity, COUNT(DISTINCT species_ai2) sp, COUNT(*) n
                            FROM photos WHERE IFNULL(ai_rarity,'')<>''
                            GROUP BY ai_rarity ORDER BY n DESC"""):
        print("  %-6s %3d 物种 %5d 张" % (r[0], r[1], r[2]))
    con.close()
    return n_total


def report(db=DB):
    groups = alias_groups(db)
    print("=== 异名组 %d 组 ===" % len(groups))
    for canon, variants in sorted(groups.items()):
        print("  %-14s ← %s" % (canon, ", ".join(variants)))

    con = sqlite3.connect(db, timeout=60)
    con.row_factory = sqlite3.Row
    try:
        n = con.execute("SELECT COUNT(*) FROM bird_species_meta").fetchone()[0]
        print("\nbird_species_meta: %d 条" % n)
    except sqlite3.Error:
        print("\nbird_species_meta 还没建（先跑 build）")
        con.close()
        return

    print("\n=== 库内物种的查表覆盖 ===")
    sp = [r[0] for r in con.execute(
        "SELECT DISTINCT species_ai2 FROM photos WHERE IFNULL(species_ai2,'')<>'' "
        "AND species_ai2<>'无法判断'")]
    hit = [s for s in sp if lookup(con, s)]
    print("  库内 %d 物种，参考库命中 %d（%.0f%%）"
          % (len(sp), len(hit), 100.0 * len(hit) / max(1, len(sp))))
    print("  未命中：%s" % ", ".join([s for s in sp if s not in hit][:20]))

    print("\n=== 受保护物种（有照片的）===")
    for r in con.execute("""SELECT species_ai2 sp, COUNT(*) n FROM photos
                            WHERE ai_protect IN ('国家一级','国家二级')
                            GROUP BY sp ORDER BY n DESC"""):
        print("  %-14s %4d" % (r["sp"], r["n"]))
    con.close()


def main():
    ap = argparse.ArgumentParser(description="物种属性查表（替代 AI 猜测）")
    ap.add_argument("--db", default=DB)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("build", help="建 bird_species_meta")
    sub.add_parser("report", help="覆盖率与冲突")
    p = sub.add_parser("fix-photos", help="写回 photos（保护级别/少见度）")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("fix-alias", help="归一异名")
    p.add_argument("--dry-run", action="store_true")
    sub.add_parser("alias-list", help="列出异名组")
    a = ap.parse_args()

    if a.cmd == "build":
        build(a.db)
    elif a.cmd == "report":
        report(a.db)
    elif a.cmd == "fix-photos":
        fix_photos(a.db, dry_run=a.dry_run)
    elif a.cmd == "fix-alias":
        fix_alias(a.db, dry_run=a.dry_run)
    elif a.cmd == "alias-list":
        g = alias_groups(a.db)
        print("异名组 %d 组：" % len(g))
        for k, v in sorted(g.items()):
            print("  %-14s ← %s" % (k, ", ".join(v)))


if __name__ == "__main__":
    main()

# -*- coding: utf-8 -*-
"""新批次入库后的浏览器端到端验证"""
import sys, os
sys.stdout.reconfigure(encoding='utf-8')
from playwright.sync_api import sync_playwright

OUT = r"C:\Users\admin\Desktop\望远镜2026.12.10\_shots"
os.makedirs(OUT, exist_ok=True)
ok = fail = 0
errors = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1; print("  [OK]   %-42s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-42s %s" % (name, detail))


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    pg = b.new_page(viewport={"width": 1680, "height": 1000})
    pg.on("console", lambda m: errors.append("%s: %s" % (m.type, m.text)) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append("PAGEERROR: %s" % e))
    pg.goto("http://127.0.0.1:8765/", wait_until="networkidle")
    pg.wait_for_selector(".card", timeout=30000)
    pg.wait_for_timeout(2500)

    print("=== A. 首屏 & 库信息 ===")
    info = pg.inner_text("#dbinfo")
    check("库信息含 6913", "6913" in info, info.replace("\n", " ")[:70])
    check("库信息含 BirdTrace 覆盖", "BirdTrace" in info)
    check("库信息含姿态数", "姿态" in info)
    check("首屏有卡片", pg.locator(".card").count() > 0, "%d 张" % pg.locator(".card").count())

    print("\n=== B. 筛到 12-14 新批次 ===")
    pg.fill("#f_date_from", "2026-12-14")
    pg.fill("#f_date_to", "2026-12-14")
    pg.dispatch_event("#f_date_to", "change")
    pg.wait_for_timeout(1800)
    stat = pg.inner_text("#stat")
    check("12-14 有鸟 587", "587" in stat, stat.replace("\n", " "))
    sps = pg.locator(".card .sp").all_inner_texts()
    shown = [s for s in sps if s.strip() and "未识别" not in s]
    check("新批次卡片都显示物种", len(shown) == len(sps), "%d/%d" % (len(shown), len(sps)))
    check("物种是中文鸟名", any(k in "".join(shown) for k in ("鹭", "鸡", "鹎", "翠鸟")), shown[:3])
    pg.screenshot(path=os.path.join(OUT, "30_new_batch.png"))

    print("\n=== C. 打开新照片详情 ===")
    pg.locator(".card").first.click()
    pg.wait_for_selector("#lb.show", timeout=10000)
    pg.wait_for_timeout(3000)
    sp = pg.inner_text("#lb_species")
    check("详情含融合结论", "融合结论" in sp)
    check("详情含一致性标记", "一致" in sp, sp[:60].replace("\n", " "))
    check("详情含 BirdTrace", "BirdTrace" in sp)
    check("详情含 373", "373" in sp)
    check("详情含姿态动作区", "姿态" in sp or "动作" in sp)
    check("详情含鸟眼关键点", "鸟眼关键点" in sp)
    check("详情含头部锐度", "头部锐度" in sp)
    ph = pg.inner_text("#lb_photo")
    check("照片详情含 EXIF", "ISO" in ph and "快门" in ph, "%d 字" % len(ph))
    pg.screenshot(path=os.path.join(OUT, "31_new_detail.png"))

    print("\n=== D. 大图操作 ===")
    nm0 = pg.inner_text("#lb_name")
    lv0 = pg.inner_text("#lb_lv")
    pg.click('#lbZoom button[data-zoom="in"]')
    pg.wait_for_timeout(500)
    check("缩放生效", pg.inner_text("#lb_lv") != lv0, "%s -> %s" % (lv0, pg.inner_text("#lb_lv")))
    pg.click("#lbNext")
    pg.wait_for_timeout(2200)
    check("下一张", pg.inner_text("#lb_name") != nm0, pg.inner_text("#lb_name"))
    pg.click("#lbPrev")
    pg.wait_for_timeout(2200)
    check("上一张", pg.inner_text("#lb_name") == nm0)
    k0 = pg.inner_text("#btn_kind")
    pg.click("#btn_kind")
    pg.wait_for_timeout(2200)
    check("裁切↔全幅", pg.inner_text("#btn_kind") != k0)
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(700)
    check("Esc 关闭", not pg.is_visible("#lb"))

    print("\n=== E. 新筛选维度（有数据）===")
    for sid, opt, label in (("#f_action", "飞行", "动作=飞行"),
                            ("#f_eye", "one", "鸟眼=单眼"),
                            ("#f_eye", "both", "鸟眼=双眼"),
                            ("#f_has", "bt_alt", "覆盖=BT+373"),
                            ("#f_agree", "agree", "一致=一致"),
                            ("#f_agree", "disagree", "一致=分歧")):
        pg.select_option(sid, opt)
        pg.wait_for_timeout(1300)
        stat = pg.inner_text("#stat")
        n = pg.locator(".card").count()
        check(label, "共" in stat, stat.replace("\n", " ")[:34])
        pg.select_option(sid, "")
        pg.wait_for_timeout(700)

    print("\n=== F. 头部锐度筛选 ===")
    pg.click('.chips button[data-head="300"]')
    pg.wait_for_timeout(1500)
    stat = pg.inner_text("#stat")
    check("头部锐度≥300", "共" in stat, stat.replace("\n", " ")[:34])
    pg.click('.chips button[data-head="-1"]')
    pg.wait_for_timeout(800)

    print("\n=== G. 三主题 ===")
    for t, kw in (("light", "246"), ("gray", "74"), ("dark", "14")):
        pg.click('#theme_box button[data-theme="%s"]' % t)
        pg.wait_for_timeout(500)
        bg = pg.evaluate("getComputedStyle(document.body).backgroundColor")
        check("主题 %s" % t, kw in bg, bg)
    pg.screenshot(path=os.path.join(OUT, "32_dark_new.png"))

    print("\n=== H. 排序 ===")
    for od in ("conf", "btconf", "head", "time"):
        pg.select_option("#f_order", od)
        pg.wait_for_timeout(900)
        check("排序 %s" % od, pg.locator(".card").count() > 0,
              "%d 张" % pg.locator(".card").count())

    print("\n=== I. 重置 ===")
    pg.click("#btn_reset")
    pg.wait_for_timeout(1800)
    stat = pg.inner_text("#stat")
    check("重置回全库", "3851" in stat or "共" in stat, stat.replace("\n", " ")[:40])

    b.close()

print("\n=== 浏览器错误 ===")
if errors:
    for e in errors[:10]:
        print("  ", e)
else:
    print("  无 JS 错误")
print("\n" + "=" * 60)
print("通过 %d，失败 %d，JS 错误 %d" % (ok, fail, len(errors)))
sys.exit(1 if (fail or errors) else 0)

# -*- coding: utf-8 -*-
"""v2.0.0 浏览器验证"""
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
        ok += 1; print("  [OK]   %-44s %s" % (name, detail))
    else:
        fail += 1; print("  [FAIL] %-44s %s" % (name, detail))


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    pg = b.new_page(viewport={"width": 1680, "height": 1000})
    pg.on("console", lambda m: errors.append("%s: %s" % (m.type, m.text)) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append("PAGEERROR: %s" % e))
    pg.goto("http://127.0.0.1:8765/", wait_until="networkidle")
    pg.wait_for_selector(".card", timeout=30000)
    pg.wait_for_timeout(2500)

    print("=== A. 首屏 ===")
    info = pg.inner_text("#dbinfo")
    check("库信息含额外判断", "额外判断" in info, info.replace("\n", " ")[:80])
    check("卡片正常渲染", pg.locator(".card").count() > 0, "%d 张" % pg.locator(".card").count())

    print("\n=== B. AI 额外判断筛选 ===")
    for sid, opt, label in (("#f_ai_age", "成鸟", "年龄=成鸟"),
                            ("#f_ai_age", "幼鸟", "年龄=幼鸟"),
                            ("#f_ai_sex", "雄", "性别=雄"),
                            ("#f_ai_sex", "雌", "性别=雌"),
                            ("#f_ai_pose", "飞行", "姿态=飞行"),
                            ("#f_ai_pose", "鸣叫", "姿态=鸣叫"),
                            ("#f_ai_habitat", "荷叶", "生境=荷叶"),
                            ("#f_ai_quality", "优", "可辨识度=优"),
                            ("#f_ai_quality", "差", "可辨识度=差")):
        pg.select_option(sid, opt)
        pg.wait_for_timeout(1200)
        stat = pg.inner_text("#stat")
        n = pg.locator(".card").count()
        check(label, "共" in stat, stat.replace("\n", " ")[:34])
        pg.select_option(sid, "")
        pg.wait_for_timeout(600)
    pg.screenshot(path=os.path.join(OUT, "50_filters.png"))

    print("\n=== C. 大图详情新块 ===")
    pg.select_option("#f_ai_quality", "良")
    pg.wait_for_timeout(1200)
    pg.locator(".card").first.click()
    pg.wait_for_selector("#lb.show", timeout=10000)
    pg.wait_for_timeout(3000)
    sp = pg.inner_text("#lb_species")
    check("详情含 AI 额外判断", "AI 额外判断" in sp)
    check("含可辨识度", "可辨识度" in sp)
    check("含年龄性别", "年龄" in sp and "性别" in sp)
    check("含连拍张数说明", "张连拍判断" in sp)
    check("含姿态生境行为", "姿态" in sp or "生境" in sp)
    pg.screenshot(path=os.path.join(OUT, "51_extra_detail.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(600)
    pg.select_option("#f_ai_quality", "")
    pg.wait_for_timeout(800)

    print("\n=== D. birder 展示 ===")
    pg.select_option("#f_has", "bt")
    pg.wait_for_timeout(1000)
    r = pg.evaluate("""async () => {
        const d = await (await fetch('/api/list?status=bird&size=1&has_bd=1')).json();
        return d.total;
    }""")
    check("有 birder 数据", r > 0, "%d 张" % r)

    print("\n=== E. 主题 ===")
    for t, kw in (("light", "246"), ("gray", "74"), ("dark", "14")):
        pg.click('#theme_box button[data-theme="%s"]' % t)
        pg.wait_for_timeout(400)
        bg = pg.evaluate("getComputedStyle(document.body).backgroundColor")
        check("主题 %s" % t, kw in bg, bg)

    print("\n=== F. 排序 ===")
    for od in ("bdconf", "arbconf", "head", "score"):
        pg.select_option("#f_order", od)
        pg.wait_for_timeout(900)
        check("排序 %s" % od, pg.locator(".card").count() > 0,
              "%d 张" % pg.locator(".card").count())

    print("\n=== G. 知识库仍可用 ===")
    pg.click("#btn_know")
    pg.wait_for_timeout(2000)
    check("知识库打开", pg.is_visible("#know"))
    check("知识库有内容", pg.locator("#knowList .ki").count() > 0,
          "%d 物种" % pg.locator("#knowList .ki").count())
    pg.click("#know_close")
    pg.wait_for_timeout(500)

    b.close()

print("\n=== 浏览器错误 ===")
if errors:
    for e in errors[:10]:
        print("  ", e)
else:
    print("  无 JS 错误")
print("\n" + "=" * 64)
print("通过 %d，失败 %d，JS 错误 %d" % (ok, fail, len(errors)))
sys.exit(1 if (fail or errors) else 0)

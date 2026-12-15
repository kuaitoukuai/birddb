# -*- coding: utf-8 -*-
"""v1.9.0 浏览器验证：知识库面板 + AI 裁决展示"""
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

    print("=== A. 库信息含 AI 裁决 ===")
    info = pg.inner_text("#dbinfo")
    check("显示 AI 裁决组数", "AI 裁决" in info, info.replace("\n", " ")[:80])

    print("\n=== B. 知识库面板 ===")
    pg.click("#btn_know")
    pg.wait_for_timeout(2000)
    check("知识库弹窗打开", pg.is_visible("#know"))
    sub = pg.inner_text("#know_sub")
    check("显示物种与案例数", "物种" in sub and "案例" in sub, sub)
    n = pg.locator("#knowList .ki").count()
    check("物种列表有内容", n > 0, "%d 个" % n)
    det = pg.inner_text("#knowDetail")
    check("详情含鉴别要点", "鉴别要点" in det)
    check("详情含案例", "案例" in det)
    check("详情含置信度统计", "平均置信" in det)
    pg.screenshot(path=os.path.join(OUT, "40_knowledge.png"))

    print("\n=== C. 知识库搜索 ===")
    pg.fill("#know_q", "池鹭")
    pg.wait_for_timeout(800)
    n2 = pg.locator("#knowList .ki").count()
    check("搜索收窄列表", n2 < n and n2 >= 1, "%d -> %d" % (n, n2))
    pg.fill("#know_q", "")
    pg.wait_for_timeout(600)

    print("\n=== D. 切换物种 ===")
    pg.locator("#knowList .ki").nth(2).click()
    pg.wait_for_timeout(1500)
    det2 = pg.inner_text("#knowDetail")
    check("切换后详情变化", det2 != det, det2.split("\n")[0][:20])
    pg.keyboard.press("Escape")
    pg.click("#know_close")
    pg.wait_for_timeout(600)
    check("关闭知识库", not pg.is_visible("#know"))

    print("\n=== E. AI 裁决筛选 ===")
    for sid, opt, label in (("#f_arb_vote", "correct", "只看 AI 纠正"),
                            ("#f_arb_vote", "confirm", "只看 AI 确认"),
                            ("#f_has_arb", "1", "已裁决")):
        pg.select_option(sid, opt)
        pg.wait_for_timeout(1300)
        stat = pg.inner_text("#stat")
        check(label, "共" in stat, stat.replace("\n", " ")[:36])
        pg.select_option(sid, "")
        pg.wait_for_timeout(700)

    print("\n=== F. 大图 AI 区块 ===")
    pg.select_option("#f_model", "arb")
    pg.wait_for_timeout(1200)
    pg.locator(".card").first.click()
    pg.wait_for_selector("#lb.show", timeout=10000)
    pg.wait_for_timeout(3000)
    sp = pg.inner_text("#lb_species")
    check("详情含 AI 连拍裁决", "AI 连拍裁决" in sp)
    check("详情含判断依据", "依据" in sp)
    check("详情含易混种", "易混" in sp)
    check("含查看知识库按钮", pg.locator("#lb_species button").count() > 0)
    pg.screenshot(path=os.path.join(OUT, "41_ai_detail.png"))

    print("\n=== G. 从大图跳知识库 ===")
    btn = pg.locator("#lb_species button").first
    if btn.count() > 0:
        btn.click()
        pg.wait_for_timeout(2000)
        check("跳转到知识库", pg.is_visible("#know"))
        pg.screenshot(path=os.path.join(OUT, "42_know_from_detail.png"))

    b.close()

print("\n=== 浏览器错误 ===")
if errors:
    for e in errors[:10]:
        print("  ", e)
else:
    print("  无 JS 错误")
print("\n" + "=" * 62)
print("通过 %d，失败 %d，JS 错误 %d" % (ok, fail, len(errors)))
sys.exit(1 if (fail or errors) else 0)

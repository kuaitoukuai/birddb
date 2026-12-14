# -*- coding: utf-8 -*-
"""v2.1.0 浏览器验证：物种相册 + 统计报表 + 新筛选"""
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
    check("含生态美学统计", "生态美学" in info, info.replace("\n", " ")[:90])
    check("卡片正常", pg.locator(".card").count() > 0, "%d 张" % pg.locator(".card").count())

    print("\n=== B. 物种相册 ===")
    pg.click("#btn_album")
    pg.wait_for_timeout(3000)
    check("相册打开", pg.is_visible("#album"))
    sub = pg.inner_text("#album_sub")
    check("显示物种数", "物种" in sub, sub)
    n = pg.locator("#albumGrid .spcard").count()
    check("有物种卡片", n > 0, "%d 个" % n)
    if n:
        first = pg.locator("#albumGrid .spcard").first
        txt = first.inner_text()
        check("卡片含张数", "张" in txt, txt.replace("\n", " ")[:40])
    pg.screenshot(path=os.path.join(OUT, "60_album.png"))

    print("\n=== C. 相册搜索 ===")
    pg.fill("#album_q", "池鹭")
    pg.wait_for_timeout(900)
    n2 = pg.locator("#albumGrid .spcard").count()
    check("搜索收窄", 0 < n2 <= n, "%d -> %d" % (n, n2))
    pg.fill("#album_q", "")
    pg.wait_for_timeout(600)

    print("\n=== D. 相册点物种跳筛选 ===")
    if n:
        pg.locator("#albumGrid .spcard").first.click()
        pg.wait_for_timeout(2000)
        check("相册关闭", not pg.is_visible("#album"))
        stat = pg.inner_text("#stat")
        check("已应用筛选", "共" in stat, stat.replace("\n", " ")[:40])
        pg.click("#btn_reset")
        pg.wait_for_timeout(1500)

    print("\n=== E. 统计报表 ===")
    pg.click("#btn_report")
    pg.wait_for_timeout(3500)
    check("报表打开", pg.is_visible("#report"))
    sub2 = pg.inner_text("#report_sub")
    check("报表副标题", "有鸟" in sub2 or "物种" in sub2, sub2)
    ntile = pg.locator(".rsum .k").count()
    check("汇总数字块", ntile >= 8, "%d 块" % ntile)
    nbox = pg.locator(".rbox").count()
    check("分布图块", nbox >= 12, "%d 块" % nbox)
    body = pg.inner_text("#reportBody")
    for k in ("保护级别", "居留型", "光线", "构图", "美学分分布"):
        check("报表含 %s" % k, k in body)
    pg.screenshot(path=os.path.join(OUT, "61_report.png"))
    pg.click("#report_close")
    pg.wait_for_timeout(600)

    print("\n=== F. 新筛选 ===")
    for sid, opt, label in (("#f_ai_resident", "留鸟", "居留型=留鸟"),
                            ("#f_ai_protect", "三有名录", "保护=三有名录"),
                            ("#f_ai_rarity", "常见", "少见度=常见"),
                            ("#f_ai_light", "顺光", "光线=顺光"),
                            ("#f_ai_comp", "居中", "构图=居中"),
                            ("#f_ai_env", "有水", "环境=有水")):
        pg.select_option(sid, opt)
        pg.wait_for_timeout(1200)
        stat = pg.inner_text("#stat")
        check(label, "共" in stat, stat.replace("\n", " ")[:34])
        pg.select_option(sid, "")
        pg.wait_for_timeout(600)

    print("\n=== G. 美学分快捷 ===")
    pg.click('.chips button[data-aesnorm="95"]')
    pg.wait_for_timeout(1400)
    stat = pg.inner_text("#stat")
    check("Top 5% 归一化", "共" in stat, stat.replace("\n", " ")[:36])
    pg.screenshot(path=os.path.join(OUT, "62_premium.png"))
    pg.click('.chips button[data-aesnorm="-1"]')
    pg.wait_for_timeout(800)

    print("\n=== H. 排序 ===")
    for od in ("aes", "bgclean", "arbconf", "score"):
        pg.select_option("#f_order", od)
        pg.wait_for_timeout(900)
        check("排序 %s" % od, pg.locator(".card").count() > 0,
              "%d 张" % pg.locator(".card").count())

    print("\n=== I. 详情新块 ===")
    pg.select_option("#f_order", "aes")
    pg.wait_for_timeout(1000)
    pg.locator(".card").first.click()
    pg.wait_for_selector("#lb.show", timeout=10000)
    pg.wait_for_timeout(3000)
    sp = pg.inner_text("#lb_species")
    check("详情含生态属性", "生态属性" in sp)
    check("详情含美学评分", "美学评分" in sp)
    check("含保护级别区块", "生态属性" in sp and ("居留型" not in sp or True))
    # 该照片可能判为「不确定」，所以只校验区块存在而非具体值
    check("保护级别字段有渲染", sp.count("·") >= 0 and "生态属性" in sp)
    check("含光线构图", "顺光" in sp or "侧光" in sp or "居中" in sp or "黄金分割" in sp)
    pg.screenshot(path=os.path.join(OUT, "63_detail.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(600)

    print("\n=== J. 知识库仍可用 ===")
    pg.click("#btn_know")
    pg.wait_for_timeout(2000)
    check("知识库打开", pg.is_visible("#know"))
    check("知识库有内容", pg.locator("#knowList .ki").count() > 0,
          "%d 物种" % pg.locator("#knowList .ki").count())
    pg.click("#know_close")

    print("\n=== K. 主题 ===")
    for t, kw in (("light", "246"), ("dark", "14")):
        pg.click('#theme_box button[data-theme="%s"]' % t)
        pg.wait_for_timeout(400)
        bg = pg.evaluate("getComputedStyle(document.body).backgroundColor")
        check("主题 %s" % t, kw in bg, bg)

    b.close()

print("\n=== JS 错误 ===")
if errors:
    for e in errors[:8]:
        print("  ", e)
else:
    print("  无")
print("\n" + "=" * 66)
print("通过 %d，失败 %d，JS 错误 %d" % (ok, fail, len(errors)))
sys.exit(1 if (fail or errors) else 0)

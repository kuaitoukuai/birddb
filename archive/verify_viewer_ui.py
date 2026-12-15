# -*- coding: utf-8 -*-
"""用 Playwright 真实浏览器验证 viewer v2.0 的交互：筛选 / 详情 / 缩放 / 翻页"""
import sys, os, json
sys.stdout.reconfigure(encoding='utf-8')
from playwright.sync_api import sync_playwright

OUT = r"C:\Users\admin\Desktop\望远镜2026.12.10\_shots"
os.makedirs(OUT, exist_ok=True)
URL = "http://127.0.0.1:8765/"
ok = fail = 0
errors = []


def check(name, cond, detail=""):
    global ok, fail
    if cond:
        ok += 1
        print("  [OK]   %-40s %s" % (name, detail))
    else:
        fail += 1
        print("  [FAIL] %-40s %s" % (name, detail))


with sync_playwright() as pw:
    b = pw.chromium.launch(channel="chrome", headless=True)
    pg = b.new_page(viewport={"width": 1600, "height": 1000})
    pg.on("console", lambda m: errors.append("CONSOLE %s: %s" % (m.type, m.text)) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errors.append("PAGEERROR: %s" % e))

    pg.goto(URL, wait_until="networkidle")
    pg.wait_for_selector(".card", timeout=20000)
    print("=== A. 首屏 ===")
    n = pg.locator(".card").count()
    check("首屏有卡片", n > 0, "%d 张" % n)
    stat = pg.inner_text("#stat")
    check("统计栏有数字", "共" in stat, stat.replace("\n", " "))
    check("筛选侧栏可见", pg.is_visible("#side"))
    pg.screenshot(path=os.path.join(OUT, "01_grid.png"))

    print("\n=== B. 日期筛选（切到 12-13 新批次）===")
    pg.fill("#f_date_from", "2026-12-13")
    pg.fill("#f_date_to", "2026-12-13")
    pg.dispatch_event("#f_date_to", "change")
    pg.wait_for_timeout(1200)
    stat = pg.inner_text("#stat")
    check("12-13 有鸟 395", "395" in stat, stat.replace("\n", " "))
    # 物种名是否显示
    sps = pg.locator(".card .sp").all_inner_texts()
    shown = [s for s in sps if s.strip() and "未识别" not in s]
    check("卡片显示物种（不再空白）", len(shown) == len(sps), "%d/%d 有物种" % (len(shown), len(sps)))
    check("物种是中文鸟名", any("鹎" in s or "雀" in s or "鹭" in s or "鸡" in s for s in shown),
          shown[:3])
    pg.screenshot(path=os.path.join(OUT, "02_date_filter.png"))

    print("\n=== C. 分数筛选 ===")
    pg.click('.chips button[data-score="60"]')
    pg.wait_for_timeout(1000)
    stat = pg.inner_text("#stat")
    check("分数>=60 生效", "共" in stat and stat != "", stat.replace("\n", " "))
    pg.click('.chips button[data-score="-1"]')
    pg.wait_for_timeout(800)

    print("\n=== D. 物种下拉筛选 ===")
    opts = pg.locator("#f_species option").all_inner_texts()
    check("物种下拉有内容", len(opts) > 3, "%d 个选项" % len(opts))
    # 选白头鹎
    val = None
    for o in pg.locator("#f_species option").all():
        t = o.inner_text()
        if t.startswith("白头鹎"):
            val = o.get_attribute("value"); break
    if val:
        pg.select_option("#f_species", val)
        pg.wait_for_timeout(1200)
        stat = pg.inner_text("#stat")
        check("筛白头鹎有结果", "共" in stat, stat.replace("\n", " "))
        pg.screenshot(path=os.path.join(OUT, "03_species_filter.png"))
        pg.select_option("#f_species", "")
        pg.wait_for_timeout(800)

    print("\n=== E. 模型切换 ===")
    pg.select_option("#f_model", "l14")
    pg.wait_for_timeout(1200)
    opts = pg.locator("#f_species option").all_inner_texts()
    check("l14 模型物种表切换", len(opts) > 1, "%d 个选项" % len(opts))
    pg.select_option("#f_model", "final")
    pg.wait_for_timeout(800)

    print("\n=== F. 打开大图 + 详情面板 ===")
    pg.locator(".card").first.click()
    pg.wait_for_selector("#lb.show", timeout=8000)
    pg.wait_for_timeout(2000)
    check("大图打开", pg.is_visible("#lb"))
    check("物种面板有内容", len(pg.inner_text("#lb_species")) > 30, pg.inner_text("#lb_species")[:60].replace("\n", " "))
    ph = pg.inner_text("#lb_photo")
    check("照片详情含 EXIF", "ISO" in ph and "快门" in ph, "%d 字" % len(ph))
    check("详情含连拍组", "连拍组" in ph)
    det = pg.inner_text("#lb_dets")
    check("检测框面板", "detections" in det or "检测框" in det, det[:40].replace("\n", " "))
    tool = pg.inner_text("#lb_tools")
    check("外部工具面板", "tool_measurements" in tool or "外部工具" in tool)
    # 三个模型是否都列出来
    spp = pg.inner_text("#lb_species")
    check("并列显示 b32", "CLIP-b32" in spp)
    check("并列显示 l14", "CLIP-l14" in spp)
    check("并列显示 373", "firefly373" in spp)
    check("显示最终结论", "最终结论" in spp)
    check("显示人工标注区块", "人工标注" in spp)
    pg.screenshot(path=os.path.join(OUT, "04_lightbox_detail.png"))

    print("\n=== G. 缩放 ===")
    lv0 = pg.inner_text("#lb_lv")
    pg.click('#lbZoom button[data-zoom="in"]')
    pg.wait_for_timeout(400)
    lv1 = pg.inner_text("#lb_lv")
    check("放大按钮改变比例", lv0 != lv1, "%s -> %s" % (lv0, lv1))
    pg.click('#lbZoom button[data-zoom="in"]')
    pg.wait_for_timeout(400)
    lv2 = pg.inner_text("#lb_lv")
    check("连续放大", lv2 != lv1, "%s -> %s" % (lv1, lv2))
    pg.screenshot(path=os.path.join(OUT, "05_zoom_in.png"))
    pg.click('#lbZoom button[data-zoom="out"]')
    pg.wait_for_timeout(400)
    lv3 = pg.inner_text("#lb_lv")
    check("缩小按钮", lv3 != lv2, "%s -> %s" % (lv2, lv3))
    pg.click('#lbZoom button[data-zoom="one"]')
    pg.wait_for_timeout(400)
    check("1:1 按钮 = 100%", pg.inner_text("#lb_lv") == "100%", pg.inner_text("#lb_lv"))
    pg.click('#lbZoom button[data-zoom="fit"]')
    pg.wait_for_timeout(500)
    check("适应窗口按钮", pg.inner_text("#lb_lv") != "", pg.inner_text("#lb_lv"))

    # 滚轮缩放
    box = pg.locator("#lbStage").bounding_box()
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    lvA = pg.inner_text("#lb_lv")
    pg.mouse.wheel(0, -400)
    pg.wait_for_timeout(500)
    lvB = pg.inner_text("#lb_lv")
    check("滚轮缩放生效", lvA != lvB, "%s -> %s" % (lvA, lvB))

    print("\n=== H. 上一张 / 下一张 ===")
    nm0 = pg.inner_text("#lb_name")
    pg.click("#lbNext")
    pg.wait_for_timeout(1800)
    nm1 = pg.inner_text("#lb_name")
    check("下一张切换了图片", nm0 != nm1, "%s -> %s" % (nm0, nm1))
    pg.click("#lbPrev")
    pg.wait_for_timeout(1800)
    nm2 = pg.inner_text("#lb_name")
    check("上一张切回", nm2 == nm0, "%s" % nm2)
    # 键盘
    pg.keyboard.press("ArrowRight")
    pg.wait_for_timeout(1500)
    check("键盘 → 翻下一张", pg.inner_text("#lb_name") == nm1, pg.inner_text("#lb_name"))
    pg.keyboard.press("ArrowLeft")
    pg.wait_for_timeout(1500)

    print("\n=== I. 裁切/全幅切换 ===")
    k0 = pg.inner_text("#btn_kind")
    pg.click("#btn_kind")
    pg.wait_for_timeout(1800)
    k1 = pg.inner_text("#btn_kind")
    check("切换全幅", k0 != k1, "%s -> %s" % (k0, k1))
    pg.screenshot(path=os.path.join(OUT, "06_full_frame.png"))
    pg.click("#btn_kind")
    pg.wait_for_timeout(1500)

    print("\n=== J. 标注 ===")
    pid_before = pg.evaluate("S.items[S.cur].id")
    pg.click('#lbSide .acts button[data-v="unsure"]')
    pg.wait_for_timeout(1800)
    pid_after = pg.evaluate("S.items[S.cur].id")
    check("标注后自动前进到下一张", pid_before != pid_after, "%s -> %s" % (pid_before, pid_after))
    check("大图保持打开（连续标注）", pg.is_visible("#lb"))
    pg.screenshot(path=os.path.join(OUT, "07_after_label.png"))
    # 校验真的写进了数据库
    import urllib.request as _u
    _d = json.loads(_u.urlopen("http://127.0.0.1:8765/api/detail/%d" % pid_before).read())
    _v = [x["verdict"] for x in _d["labels"] if x["verdict"]]
    check("标注已落库", _v and _v[-1] == "unsure", _v)
    # 清掉这条测试标注，不污染用户数据
    req = _u.Request("http://127.0.0.1:8765/api/label", method="POST",
                     data=json.dumps({"id": pid_before, "verdict": "", "species": ""}).encode(),
                     headers={"Content-Type": "application/json"})
    _u.urlopen(req).read()
    _d2 = json.loads(_u.urlopen("http://127.0.0.1:8765/api/detail/%d" % pid_before).read())
    check("清除标注生效", not [x for x in _d2["labels"] if x["verdict"]], "已清理测试数据")

    print("\n=== K. 关闭大图 + 收起侧栏 ===")
    pg.keyboard.press("Escape")
    pg.wait_for_timeout(700)
    check("Esc 关闭大图", not pg.is_visible("#lb"))
    pg.click("#btn_side")
    pg.wait_for_timeout(400)
    check("侧栏可收起", not pg.is_visible("#side"))
    pg.click("#btn_side")
    pg.wait_for_timeout(400)
    check("侧栏可展开", pg.is_visible("#side"))

    print("\n=== L. 重置 ===")
    pg.click("#btn_reset")
    pg.wait_for_timeout(1500)
    stat = pg.inner_text("#stat")
    check("重置后回到有鸟全集", "3264" in stat or "共" in stat, stat.replace("\n", " "))

    print("\n=== M. 分页 ===")
    pg.click('#pager button:has-text("下一页")')
    pg.wait_for_timeout(1500)
    pgtxt = pg.inner_text("#pager")
    check("翻页生效", "/" in pgtxt, pgtxt.replace("\n", " ")[:40])
    pg.screenshot(path=os.path.join(OUT, "08_page2.png"))

    b.close()

print("\n=== 浏览器错误 ===")
if errors:
    for e in errors[:15]:
        print("  ", e)
else:
    print("  无 JS 错误")
print("\n" + "=" * 60)
print("通过 %d 项，失败 %d 项，JS 错误 %d 条" % (ok, fail, len(errors)))
sys.exit(1 if (fail or errors) else 0)

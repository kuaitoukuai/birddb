# -*- coding: utf-8 -*-
"""打开标注台，截取带新字段的真实页面"""
import sys, json, urllib.request
sys.stdout.reconfigure(encoding='utf-8')
from playwright.sync_api import sync_playwright

errs = []
with sync_playwright() as p:
    b = p.chromium.launch(channel="msedge")
    pg = b.new_page(viewport={"width": 1500, "height": 1000}, device_scale_factor=1)
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto("http://127.0.0.1:8765/", wait_until="networkidle")
    pg.wait_for_timeout(2000)

    print("标题:", pg.locator("h1").inner_text())
    print("卡片数:", pg.locator(".card").count())

    # 找一张同时有鸟眼 + 第二意见的卡片
    d = json.load(urllib.request.urlopen(
        "http://127.0.0.1:8765/api/list?page=1&size=60&status=bird&order=score"))
    idx = next((i for i, x in enumerate(d["items"])
                if x.get("q_eye") is not None and x.get("species_alt")), None)
    print("双字段卡片序号:", idx)

    pg.screenshot(path="_show_grid.png", full_page=False)
    if idx is not None:
        pg.locator(".card").nth(idx).click()
        pg.wait_for_timeout(1200)
        print("详情栏:")
        for line in pg.locator("#lb_info").inner_text().split("\n"):
            print("  ", line)
        pg.screenshot(path="_show_detail.png", full_page=False)
    print("console 错误:", errs if errs else "无")
    b.close()

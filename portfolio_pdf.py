# -*- coding: utf-8 -*-
"""
portfolio_pdf.py —— 把作品集页面导出成 PDF

流程：
  1. 无头浏览器打开 作品集.html，按 --n / --species 设置版面
  2. 强制加载全部图片，等版面稳定
  3. 量出目录页每一行在页面上的毫米位置
  4. 打印成 PDF（@page A4 无边距）
  5. 用 PyMuPDF 读回 PDF，找到每个物种页的页码，盖回目录页

浏览器：Playwright 自带的那份不存在，改用 ms-playwright 里的 chromium-1243，
再不行退到系统 Chrome / Edge。

用法：
    python portfolio_pdf.py                     # 默认每种 5 张
    python portfolio_pdf.py --n 8               # 每种最多 8 张
    python portfolio_pdf.py --species 池鹭,白鹭
"""
import os
import sys
import json
import argparse

sys.stdout.reconfigure(encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "_portfolio")

BROWSERS = [
    os.path.expandvars(r"%LOCALAPPDATA%\ms-playwright\chromium-1243\chrome-win64\chrome.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]
MM = 72.0 / 25.4          # 1 mm = 多少 pt
PAGE_FONT = r"C:\Windows\Fonts\georgiai.ttf"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--per", type=int, default=2, choices=(1, 2), help="每页图片数")
    ap.add_argument("--anno", type=int, default=1, choices=(0, 1), help="是否附标注页")
    ap.add_argument("--species", default="")
    ap.add_argument("--out", default=os.path.join(HERE, "作品集.pdf"))
    ap.add_argument("--html", default=os.path.join(HERE, "作品集.html"))
    ap.add_argument("--no-stamp", action="store_true", help="不在目录页盖页码")
    args = ap.parse_args()

    from playwright.sync_api import sync_playwright
    exe = next((p for p in BROWSERS if os.path.exists(p)), None)
    if not exe:
        raise SystemExit("找不到可用的 Chromium / Chrome / Edge")
    print("浏览器：%s" % exe)

    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
        pg = b.new_page(viewport={"width": 1180, "height": 900})
        errs = []
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
        pg.goto("file:///" + args.html.replace("\\", "/"))
        pg.wait_for_load_state("networkidle")

        pg.evaluate("n => { document.getElementById('nSel').value = String(n); }", args.n)
        pg.evaluate("p => { document.getElementById('perSel').value = String(p); }", args.per)
        pg.evaluate("""a => {
            const c = document.getElementById('annoChk');
            if (c) c.checked = !!a;
        }""", args.anno)
        if args.species:
            want = {s.strip() for s in args.species.split(",") if s.strip()}
            pg.evaluate("""(want) => {
                document.querySelectorAll('.spchk').forEach(c => {
                    c.checked = want.includes(c.dataset.sp);
                });
            }""", sorted(want))
        pg.evaluate("layout()")
        pg.evaluate("() => document.querySelectorAll('img').forEach(i => { i.loading = 'eager'; i.src = i.src; })")
        pg.wait_for_function("""() => {
            const v = [...document.images].filter(i => i.offsetParent !== null);
            return v.length > 0 && v.every(i => i.complete);
        }""", timeout=180000)
        pg.wait_for_timeout(400)

        summary = pg.inner_text("#summary")
        n_img = pg.evaluate("""() => {
            const v = [...document.images].filter(i => i.offsetParent !== null);
            return v.filter(i => i.naturalWidth > 0).length + '/' + v.length;
        }""")
        print("页面：%s；图片 %s" % (summary, n_img))
        if errs:
            print("JS 报错：%s" % errs[:5])

        # 目录行在页面上的位置（mm），页码盖在这里
        toc = pg.evaluate("""() => {
            const page = document.querySelector('.toc');
            if (!page) return null;
            const pb = page.getBoundingClientRect();
            return [...page.querySelectorAll('.trow')].map(r => {
                const box = r.querySelector('.pg').getBoundingClientRect();
                return {sp: r.dataset.sp,
                        x: (box.left - pb.left) / pb.width * 210,
                        y: (box.top - pb.top) / pb.width * 210};
            });
        }""")
        sps = pg.evaluate("() => [...document.querySelectorAll('.sp:not(.hide)')].map(s => s.dataset.sp)")

        # 目录页在文档里的顺序位置（页码要从它开始数）
        order = pg.evaluate("""() => [...document.querySelectorAll('.page')]
            .filter(p => p.offsetParent !== null)
            .map(p => p.className.includes('toc') ? 'TOC'
                     : (p.closest('.sp') ? p.closest('.sp').dataset.sp : 'OTHER'))""")
        pg.emulate_media(media="print")
        pg.pdf(path=args.out, format="A4", print_background=True, prefer_css_page_size=True)
        b.close()

    import pymupdf
    d = pymupdf.open(args.out)
    print("PDF：%d 页  %.1f MB" % (d.page_count, os.path.getsize(args.out) / 1048576.0))

    if toc and not args.no_stamp and os.path.exists(PAGE_FONT):
        toc_idx = order.index("TOC") if "TOC" in order else 1
        # 物种页 = 该物种第一张 page 的页码（封面算第 1 页）
        starts = {}
        for i, name in enumerate(order):
            if name in sps and name not in starts:
                starts[name] = i + 1
        page = d[toc_idx]
        for row in toc:
            n = starts.get(row["sp"])
            if not n:
                continue
            x, y = row["x"] * MM, row["y"] * MM
            page.insert_text((x, y + 10.5 * MM), str(n), fontname="F0",
                             fontfile=PAGE_FONT, fontsize=11.5,
                             color=(0.18, 0.36, 0.31))
        print("目录页码：%s" % "  ".join("%s→%d" % (k, v) for k, v in starts.items()))
    d.save(args.out + ".tmp")
    d.close()
    os.replace(args.out + ".tmp", args.out)

    d = pymupdf.open(args.out)
    print("最终：%d 页  %.1f MB" % (d.page_count, os.path.getsize(args.out) / 1048576.0))
    d.close()


if __name__ == "__main__":
    main()

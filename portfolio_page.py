# -*- coding: utf-8 -*-
"""
portfolio_page.py —— 渲染作品集页面（单文件 HTML，按 A4 排版）

版式：
  封面      满版大图 + 标题
  目录      每种一行：序号 / 缩略图 / 中文名 + 拼音 + 学名 / 张数 / 起始页码
  物种页    满版主图（210×165 mm）+ 中文名 + 拼音 + 学名 + 辨识要点 + 易混种 + 野外提示
  照片页    每页 1 张或 2 张大图（可选）
            · 1 张：210×140 mm 满宽，图注排在图下方
            · 2 张：186×124 mm × 2，图注叠在图上
  说明页    这些「明确」是怎么定的 + 来源

页面能力：
  · 顶部选「每种导出数量」和「每页图片数」，版面实时重排
  · 勾选要导出的物种
  · 「导出 PDF」调起打印（已配 A4 无边距）
  · 网址参数 ?n=8&per=1&sp=池鹭,白鹭&print=1 可收藏
"""
import os
import json
import html

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "_portfolio")

CSS = """
:root{--paper:#f7f4ee;--ink:#1f2328;--sub:#5c5a54;--muted:#8d897d;
      --accent:#2f5d50;--line:#ded8cb}
*{box-sizing:border-box}
html{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#e7e3da;color:var(--ink);
     font:10pt/1.62 "Microsoft YaHei","PingFang SC",sans-serif}
a{color:var(--accent)}
.serif{font-family:"SimSun","Songti SC",serif}
.lat{font-family:Georgia,"Times New Roman",serif;font-style:italic}
.py{font-family:"Microsoft YaHei",sans-serif;letter-spacing:.6px}
.bar{position:sticky;top:0;z-index:20;background:#f7f4eef2;backdrop-filter:blur(8px);
     border-bottom:1px solid var(--line);padding:9px 18px;display:flex;flex-wrap:wrap;
     gap:8px 16px;align-items:center}
.bar label{font-size:13px;color:var(--sub)}
.bar select,.bar button{font:inherit;font-size:13px;padding:5px 11px;border-radius:7px;
     border:1px solid #c3bca9;background:#fff;color:var(--ink);cursor:pointer}
.bar button.primary{background:var(--accent);border-color:var(--accent);color:#fff}
.chk{display:flex;flex-wrap:wrap;gap:3px 12px;width:100%;font-size:12.5px;color:var(--sub)}
.chk span{white-space:nowrap}
.chk input{vertical-align:-1px;margin-right:3px}
.hint{font-size:12px;color:var(--muted);width:100%}
#summary{font-size:13px;color:var(--accent);font-weight:600}

.page{width:210mm;height:297mm;margin:0 auto 22px;background:var(--paper);
      position:relative;overflow:hidden;box-shadow:0 3px 20px rgba(0,0,0,.13)}
.hide{display:none !important}

/* ---------- 封面 ---------- */
.cover img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.cover .shade{position:absolute;inset:0;background:linear-gradient(180deg,
     rgba(0,0,0,.42) 0%,rgba(0,0,0,0) 26%,rgba(0,0,0,0) 50%,rgba(0,0,0,.78) 100%)}
.cover .kick{position:absolute;left:16mm;top:16mm;color:#ecebe5;letter-spacing:3.2px;
     font-size:9pt}
.cover .txt{position:absolute;left:16mm;right:16mm;bottom:20mm;color:#fff}
.cover h1{margin:0;font-size:46pt;font-weight:400;letter-spacing:6px;line-height:1.15}
.cover .rule{width:34mm;height:1.4px;background:#fff;margin:7mm 0 5mm}
.cover .sub{font-size:11pt;color:#f3f1ea;letter-spacing:.6px}
.cover .sub .lat{font-size:10.5pt}

/* ---------- 目录 ---------- */
.toc{padding:22mm 16mm 0}
.toc h2{margin:0;font-size:26pt;font-weight:400;letter-spacing:4px}
.toc .lead{margin:3mm 0 0;color:var(--sub);font-size:10pt}
.toc .rows{margin-top:8mm}
.trow{height:21mm;display:flex;align-items:center;border-top:1px solid var(--line)}
.trow:last-child{border-bottom:1px solid var(--line)}
.trow .no{width:12mm;font-size:15pt;color:var(--accent)}
.trow img{width:30mm;height:20mm;object-fit:cover;display:block}
.trow .nm{margin-left:8mm;flex:1;min-width:0}
.trow .nm b{font-size:14.5pt;font-weight:400;letter-spacing:1px}
.trow .nm .py{font-size:9.5pt;color:var(--sub);margin-left:3mm}
.trow .nm span.d{color:var(--muted);font-size:9.5pt}
.trow .ct{width:22mm;text-align:right;color:var(--sub);font-size:10pt}
.trow .pg{width:14mm;text-align:right;font-size:13pt;color:var(--accent)}

/* ---------- 物种页 ---------- */
.hero{position:relative;width:210mm;height:165mm;overflow:hidden;background:#111}
.hero img{width:100%;height:100%;object-fit:cover;display:block}
.hero .shade{position:absolute;inset:0;background:linear-gradient(180deg,
     rgba(0,0,0,.30) 0%,rgba(0,0,0,0) 22%,rgba(0,0,0,0) 50%,rgba(0,0,0,.76) 100%)}
.hero .no{position:absolute;left:14mm;top:11mm;color:#fff;font-size:12pt;letter-spacing:1px}
.hero .cap{position:absolute;left:14mm;right:14mm;bottom:8mm;color:#fff}
.hero h2{margin:0;font-size:30pt;font-weight:400;letter-spacing:4px;line-height:1.2}
.hero .pinyin{margin-top:1.5mm;font-size:11pt;letter-spacing:1.5px;color:#ecebe5}
.hero .sci{margin-top:1.5mm;font-size:11pt;color:#ecebe5}
.hero .tags{position:absolute;right:14mm;top:11mm;color:#f0eee8;font-size:9pt;text-align:right;
     line-height:1.7}
.hero .tags i{font-style:normal;border:1px solid #f0eee8;border-radius:20px;
     padding:1px 8px;margin-left:4px}
.body{padding:6mm 16mm 0}
.capline{color:var(--sub);font-size:9.5pt;padding-bottom:2.5mm;border-bottom:1px solid var(--line)}
.capline b{color:var(--ink);font-weight:600}
.why{margin:2.5mm 0 0;color:var(--sub);font-size:9.5pt;line-height:1.6}
.why b{color:var(--accent);font-weight:600}
.kb{display:grid;grid-template-columns:1.12fr 1fr;gap:9mm;margin-top:4.5mm}
.box h3{margin:0 0 2.5mm;font-size:9.5pt;color:var(--accent);letter-spacing:2px;font-weight:600}
.box ul{margin:0;padding-left:4.2mm}
.box li{margin:0 0 1.4mm;font-size:9.5pt;line-height:1.55}
.box table{width:100%;border-collapse:collapse;font-size:9.2pt}
.box td{padding:1.6mm 0;vertical-align:top;border-bottom:1px solid var(--line);line-height:1.5}
.box tr:last-child td{border-bottom:none}
.box td:first-child{white-space:nowrap;padding-right:5mm;font-weight:600;width:1%;color:var(--ink)}
.box td:last-child{color:var(--sub)}
.tip{margin:4.5mm 0 0;padding:3.5mm 5mm;background:#eef2ec;border-left:2.4px solid var(--accent);
     font-size:9.5pt;line-height:1.6}
.tip b{color:var(--accent)}
.foot{margin:4mm 0 0;color:var(--muted);font-size:8.6pt}

/* ---------- 照片页 ---------- */
.photos .head{position:absolute;left:12mm;right:12mm;top:9mm;display:flex;align-items:baseline;
     gap:4mm;padding-bottom:2.5mm;border-bottom:1px solid var(--line)}
.photos .head b{font-size:15pt;font-weight:400;letter-spacing:2px}
.photos .head .py{font-size:9pt;color:var(--sub)}
.photos .head .lat{font-size:9.5pt;color:var(--muted)}
.photos .head .idx{margin-left:auto;font-size:9pt;color:var(--muted)}
.ppool{display:none}
.slot{position:absolute;overflow:hidden;background:#ddd8cb}
.slot figure{position:absolute;inset:0;margin:0}
.slot figure img{width:100%;height:100%;object-fit:cover;display:block}
.cap-one,.cap-two{position:absolute;left:0;right:0}

/* 每页 2 张：186×124 大图，图注排在图片下方的纸面上。
   图注不再压在图里——原来白色文字叠在透明渐变上，整块被 PDF 放进了
   透明组（/Transparency），部分阅读器在 100% 缩放时按低分辨率栅格化，
   放大到 200% 才清晰。现在文字是实色深字、纸面底色，不进透明组。 */
.photos.two .head{top:8mm}
.photos.two .slot{left:12mm;width:186mm;height:auto;background:transparent;overflow:visible}
.photos.two .s1{top:19mm}
.photos.two .s2{top:154mm}
.photos.two .slot figure{position:static}
.photos.two .slot figure img{width:186mm;height:121mm;object-fit:cover}
.photos.two .cap-one{display:none}
.photos.two .cap-two{position:static;padding:1.8mm 0 0;color:var(--ink);font-size:9.2pt;line-height:1.5;
     background:none}
.photos.two .cap-two b{font-weight:600;font-size:9.8pt}
.photos.two .cap-two .x{color:var(--sub)}
.photos.two .cap-two .f{display:block;margin-top:.3mm;color:var(--sub)}

/* 每页 1 张：210×150 满宽，图注排在图下方（图注在图框之外，所以图框不能裁切） */
.photos.one .slot{left:0;top:24mm;width:210mm;height:150mm;overflow:visible}
.photos.one .cap-two{display:none}
.photos.one .cap-one{top:156mm;left:16mm;right:16mm;font-size:10.5pt;line-height:1.8}
.photos.one .cap-one .k{font-size:15pt;letter-spacing:.5px}
.photos.one .cap-one .x{margin-top:2mm;color:var(--sub);font-size:10pt}
.photos.one .cap-one h4{margin:6mm 0 2mm;font-size:9.5pt;color:var(--accent);letter-spacing:2px;font-weight:600}
.photos.one .cap-one ul{margin:0;padding-left:5mm;font-size:10.5pt}
.photos.one .cap-one li{margin:0 0 1.2mm}
.photos.one .cap-one .r{margin-top:5mm;padding-top:3.5mm;border-top:1px solid var(--line);
     color:var(--sub);font-size:10pt;line-height:1.7}
.photos.one .cap-one .r b{color:var(--accent)}

/* ---------- 标注页 ---------- */
.anno{padding:16mm 12mm 0}
.anno .head{display:flex;align-items:baseline;gap:4mm;padding-bottom:2.5mm;
     border-bottom:1px solid var(--line)}
.anno .head b{font-size:16pt;font-weight:400;letter-spacing:2px}
.anno .head .py{font-size:9.5pt;color:var(--sub)}
.anno .head .lat{font-size:10pt;color:var(--muted)}
.anno .head .t{margin-left:auto;font-size:9.5pt;color:var(--accent);letter-spacing:1px}
.anno img{width:100%;display:block;margin-top:6mm;background:#f7f4ee}
.anno .legend{margin-top:5mm;display:grid;grid-template-columns:repeat(3,1fr);gap:4mm 8mm;
     font-size:9.2pt;line-height:1.6;color:var(--sub)}
.anno .legend div b{display:block;color:var(--ink);font-weight:600;margin-bottom:.5mm}
.anno .note{margin-top:5mm;padding-top:3mm;border-top:1px solid var(--line);
     font-size:9pt;line-height:1.65;color:var(--sub)}
.anno .note b{color:var(--accent)}

/* ---------- 说明页 ---------- */
.method{padding:22mm 18mm 0}
.method h2{margin:0;font-size:24pt;font-weight:400;letter-spacing:3px}
.method .lead{margin:4mm 0 0;color:var(--sub);font-size:10pt;line-height:1.7}
.funnel{display:flex;align-items:stretch;gap:0;margin:7mm 0 6mm}
.funnel div{flex:1;padding:4mm 3mm;text-align:center;border-left:1px solid var(--line)}
.funnel div:first-child{border-left:none}
.funnel b{display:block;font-size:19pt;font-weight:400;color:var(--accent);line-height:1.2}
.funnel span{font-size:8.6pt;color:var(--sub)}
.method ol{margin:0;padding-left:5mm}
.method li{margin:0 0 2.4mm;font-size:9.5pt;line-height:1.62}
.method li b{color:var(--ink)}
.src{margin-top:6mm;padding-top:4mm;border-top:1px solid var(--line);font-size:8.8pt;color:var(--sub);line-height:1.75}
.colophon{margin-top:5mm;color:var(--muted);font-size:8.6pt;line-height:1.7}

@media print{
  @page{size:A4;margin:0}
  body{background:#fff}
  .bar,.noprint{display:none !important}
  .page{margin:0;box-shadow:none;
        break-after:page;page-break-after:always;break-inside:avoid;page-break-inside:avoid}
  .page:last-of-type{break-after:auto;page-break-after:auto}
}
"""

JS = """
function layout(){
  var n = parseInt(document.getElementById('nSel').value, 10);
  var per = parseInt(document.getElementById('perSel').value, 10);
  var annoChk = document.getElementById('annoChk');
  var showAnno = !annoChk || annoChk.checked;
  var total = 0, sps = 0;
  document.querySelectorAll('.sp').forEach(function(sec){
    var sp = sec.dataset.sp;
    var chk = document.querySelector('.spchk[data-sp="' + sp + '"]');
    var on = !chk || chk.checked;
    sec.classList.toggle('hide', !on);
    var row = document.querySelector('.trow[data-sp="' + sp + '"]');
    if (row) row.classList.toggle('hide', !on);
    sec.querySelectorAll('.anno').forEach(function(a){
      a.classList.toggle('hide', !showAnno);
    });

    // 照片池里的 figure 会被搬进照片页；重排前先搬回来，否则下一轮就找不到图了
    var pool = sec.querySelector('.ppool');
    sec.querySelectorAll('.photos').forEach(function(p){
      p.querySelectorAll('figure').forEach(function(f){ pool.appendChild(f); });
      p.remove();
    });

    // 主图之外的 n-1 张
    var figs = [].slice.call(pool.querySelectorAll('figure'));
    figs.forEach(function(f, i){ f.classList.toggle('hide', i >= n - 1); });
    var shown = figs.filter(function(f){ return !f.classList.contains('hide'); });
    var pages = Math.ceil(shown.length / per);
    for (var k = 0; k < pages; k++){
      var pg = document.createElement('section');
      pg.className = 'page photos ' + (per === 1 ? 'one' : 'two');
      pg.innerHTML = '<div class="head"><b class="serif">' + sec.dataset.zh + '</b>' +
        '<span class="py">' + sec.dataset.py + '</span>' +
        '<span class="lat">' + sec.dataset.sci + '</span>' +
        '<span class="idx">' + (k + 1) + ' / ' + pages + '</span></div>';
      shown.slice(k * per, (k + 1) * per).forEach(function(f, i){
        var slot = document.createElement('div');
        slot.className = 'slot s' + (i + 1);
        slot.appendChild(f);
        pg.appendChild(slot);
      });
      sec.appendChild(pg);
    }

    var cnt = shown.length + 1;
    sec.querySelectorAll('.cnt').forEach(function(el){ el.textContent = cnt; });
    if (row) row.querySelector('.cnt').textContent = cnt + ' 张';
    if (on){ sps++; total += cnt; }
  });
  document.getElementById('summary').textContent =
    '当前导出：' + sps + ' 种 / ' + total + ' 张';
}
document.addEventListener('DOMContentLoaded', function(){
  var nSel = document.getElementById('nSel'), perSel = document.getElementById('perSel');
  var annoChk = document.getElementById('annoChk');
  nSel.addEventListener('change', layout);
  perSel.addEventListener('change', layout);
  if (annoChk) annoChk.addEventListener('change', layout);
  document.querySelectorAll('.spchk').forEach(function(c){ c.addEventListener('change', layout); });
  document.getElementById('btnAll').onclick = function(){
    document.querySelectorAll('.spchk').forEach(function(c){ c.checked = true; }); layout();
  };
  document.getElementById('btnNone').onclick = function(){
    document.querySelectorAll('.spchk').forEach(function(c){ c.checked = false; }); layout();
  };
  document.getElementById('btnPdf').onclick = function(){ window.print(); };
  var q = new URLSearchParams(location.search);
  if (q.get('n')) nSel.value = q.get('n');
  if (q.get('per')) perSel.value = q.get('per');
  if (annoChk && q.get('anno') === '0') annoChk.checked = false;
  if (q.get('sp')) {
    var want = q.get('sp').split(',');
    document.querySelectorAll('.spchk').forEach(function(c){
      c.checked = want.indexOf(c.dataset.sp) >= 0;
    });
  }
  layout();
  if (q.get('print') === '1') setTimeout(function(){ window.print(); }, 500);
});
"""


def e(s):
    return html.escape(str(s or ""))


def exif_line(p, full=False):
    bits = []
    if p["date"]:
        bits.append("%s %s" % (p["date"], p["time"]))
    if p["shutter"]:
        bits.append("快门 %s" % p["shutter"])
    if p["iso"]:
        bits.append("ISO %d" % p["iso"])
    if full and p["size"]:
        bits.append("鸟框 %d px" % p["size"])
    if full:
        bits.append("综合分 %.1f" % p["score"])
    return " · ".join(bits)


def figure_html(p):
    feats = p["see"][:4]
    out = ['<figure><img src="_portfolio/img/%d.jpg" alt="" loading="lazy">' % p["id"]]
    out.append('<figcaption class="cap-two"><b>%s</b>　<span class="x">%s</span>'
               '<span class="f">%s</span></figcaption>'
               % (e(p["cap"]), e(exif_line(p)), e("、".join(feats))))
    out.append('<figcaption class="cap-one">'
               '<div class="k">%s</div><div class="x">%s</div>'
               '<h4>本张看什么</h4><ul>%s</ul>'
               '<div class="r"><b>判定依据　</b>%s</div></figcaption>'
               % (e(p["cap"]), e(exif_line(p, full=True)),
                  "".join("<li>%s</li>" % e(x) for x in feats), e(p["reason"])))
    out.append('</figure>')
    return "".join(out)


def render(data, path=None):
    path = path or os.path.join(HERE, "作品集.html")
    sps = data["species"]
    st = data["stats"]
    maxn = data["max_per"]
    total = sum(len(s["photos"]) for s in sps)

    anno_path = os.path.join(OUT, "anno.json")
    anno = json.load(open(anno_path, encoding="utf-8")) if os.path.exists(anno_path) else {}
    has_anno = all(str(s["photos"][0]["id"]) in anno for s in sps)

    P = []
    # ---------- 控制条 ----------
    P.append('<div class="bar noprint">')
    P.append('<label>每种导出数量 <select id="nSel">%s</select></label>'
             % "".join('<option value="%d"%s>%d 张</option>'
                       % (i, " selected" if i == data["min_per"] else "", i)
                       for i in range(1, maxn + 1)))
    P.append('<label>每页图片数 <select id="perSel">'
             '<option value="2" selected>2 张（大图）</option>'
             '<option value="1">1 张（特大图）</option></select></label>')
    P.append('<button class="primary" id="btnPdf">导出 PDF</button>')
    if has_anno:
        P.append('<label><input type="checkbox" id="annoChk" checked> '
                 '附标注页（箭头与判别特征）</label>')
    P.append('<button id="btnAll">全选</button><button id="btnNone">清空</button>')
    P.append('<span id="summary"></span>')
    P.append('<div class="chk">')
    for s in sps:
        P.append('<span><label><input type="checkbox" class="spchk" data-sp="%s" checked>'
                 '%s</label></span>' % (e(s["sp"]), e(s["sp"])))
    P.append('</div>')
    P.append('<div class="hint">页面按 A4 排版，屏幕上看到的就是导出的样子。'
             '「导出 PDF」会调起打印面板，纸张 A4、边距「无」、勾选「背景图形」。</div>')
    P.append('</div>')

    # ---------- 封面 ----------
    cover = next(p for s in sps for p in s["photos"] if p["id"] == data["cover_id"])
    sci_line = ", ".join(s["k"]["sci"] for s in sps[:5]) + " …"
    P.append('<section class="page cover">'
             '<img src="_portfolio/cover_txt.jpg" alt="">'
             '<div class="kick lat">BIRD PORTFOLIO · 2026</div>'
             '<div class="txt"><h1 class="serif">鸟片作品集</h1><div class="rule"></div>'
             '<div class="sub">%d 种 · %d 张 · <span class="lat">%s</span></div>'
             '<div class="sub" style="margin-top:2mm">'
             '2026 年 12 月 · 华东湿地与城市公园 · Canon EOS 5D Mark III</div></div></section>'
             % (len(sps), total, e(sci_line)))

    # ---------- 目录 ----------
    P.append('<section class="page toc"><h2 class="serif">目录</h2>'
             '<div class="lead">每种一页主图，照片页每页 1 张或 2 张。'
             '照片按姿态、生境、构图尽量错开，只保留多模型交叉验证后仍一致的。</div>'
             '<div class="rows">')
    for i, s in enumerate(sps):
        k = s["k"]
        P.append('<div class="trow" data-sp="%s"><div class="no lat">%02d</div>'
                 '<img src="_portfolio/img/%d.jpg" alt="" loading="lazy">'
                 '<div class="nm"><b class="serif">%s</b><span class="py">%s</span>'
                 '<br><span class="d lat">%s</span>'
                 '<span class="d"> · %s</span></div>'
                 '<div class="ct"><span class="cnt">%d 张</span></div>'
                 '<div class="pg lat"></div></div>'
                 % (e(s["sp"]), i + 1, s["photos"][0]["id"], e(k["zh"]), e(k.get("py", "")),
                    e(k["sci"]), e(k["en"].split("（")[0]), len(s["photos"])))
    P.append('</div></section>')

    # ---------- 物种 ----------
    for i, s in enumerate(sps):
        k = s["k"]
        hero = s["photos"][0]
        P.append('<div class="sp" data-sp="%s" data-zh="%s" data-py="%s" data-sci="%s">'
                 % (e(s["sp"]), e(k["zh"]), e(k.get("py", "")), e(k["sci"])))
        P.append('<section class="page">'
                 '<div class="hero"><img src="_portfolio/hero/%d.jpg" alt="%s">'
                 '<div class="no lat">%02d</div>'
                 '<div class="tags">%s<i>%s</i><i>入选 <span class="cnt">%d</span> 张</i></div>'
                 '<div class="cap"><h2 class="serif">%s</h2>'
                 '<div class="pinyin py">%s</div>'
                 '<div class="sci lat">%s &nbsp;·&nbsp; %s</div></div></div>'
                 % (hero["id"], e(s["sp"]), i + 1, e(k["protect"]), e(k["rarity"]),
                    len(s["photos"]), e(k["zh"]), e(k.get("py", "")), e(k["sci"]), e(k["en"])))
        P.append('<div class="body">')
        P.append('<div class="capline"><b>%s</b>　%s</div>'
                 % (e(hero["cap"]), e(exif_line(hero))))
        P.append('<div class="why"><b>判定依据　</b>%s</div>' % e(hero["reason"]))
        P.append('<div class="kb">')
        P.append('<div class="box"><h3>辨识要点</h3><ul>%s</ul>'
                 '<div class="foot">别名：%s<br>典型生境：%s</div></div>'
                 % ("".join("<li>%s</li>" % e(x) for x in k["id_points"]),
                    e(k["alias"]), e(k["habitat"])))
        P.append('<div class="box"><h3>易混种 · 关键区分点</h3><table>%s</table></div>'
                 % "".join('<tr><td>%s</td><td>%s</td></tr>' % (e(a), e(b))
                           for a, b in k["confusable"]))
        P.append('</div>')
        P.append('<div class="tip"><b>野外提示　</b>%s</div>' % e(k["field_tip"]))
        P.append('</div></section>')

        # 标注页：箭头 + 判别特征
        an = anno.get(str(hero["id"]))
        if an and an.get("calls"):
            P.append('<section class="page anno">'
                     '<div class="head"><b class="serif">%s</b><span class="py">%s</span>'
                     '<span class="lat">%s</span>'
                     '<span class="t">识别位置与判别特征</span></div>'
                     '<img src="_portfolio/anno/%d.jpg" alt="%s 标注图" loading="lazy">'
                     % (e(k["zh"]), e(k.get("py", "")), e(k["sci"]), hero["id"], e(k["zh"])))
            P.append('<div class="legend">')
            P.append('<div><b>四角折线</b>识别位置：鸟的检测框</div>')
            P.append('<div><b>黄圈 / 蓝圈</b>识别位置：眼与喙（关键点模型）</div>')
            P.append('<div><b>引线与标签</b>判别关键特征：AI 裁决依据</div>')
            P.append('</div>')
            P.append('<div class="note">')
            P.append('<b>读图　</b>箭头落点先按「头→尾」轴的几何比例推算，'
                     '再吸附到图上真正符合该颜色的羽色区域，所以标签写「白色胁斑」，'
                     '箭头就落在胁部那块白斑上。')
            miss = [c["text"] for c in an["calls"]
                    if c.get("color_check") and not c["color_check"]["ok"]]
            if miss:
                P.append('本张有 %d 条引线的落点颜色与文字不完全一致（%s），'
                         '属细窄或逆光特征，位置仅供参考。'
                         % (len(miss), "、".join(miss)))
            if an.get("skipped"):
                P.append('未画箭头的特征（行为、生境或体型描述）：%s。'
                         % "、".join(an["skipped"]))
            P.append('</div></section>')

        # 照片池：照片页由 JS 按「每页图片数」现场拼
        P.append('<div class="ppool">%s</div>'
                 % "".join(figure_html(p) for p in s["photos"][1:]))
        P.append('</div>')

    # ---------- 说明 ----------
    P.append('<section class="page method"><h2 class="serif">这些「明确」是怎么定的</h2>')
    P.append('<div class="lead">当前模型不能直接看图，所以「明确」不靠肉眼，而是靠多模型交叉验证。'
             '下面每一关都会淘汰一批照片。</div>')
    P.append('<div class="funnel">'
             '<div><b>%d</b><span>初筛<br>高置信度鸟片</span></div>'
             '<div><b>%d</b><span>严格池<br>互证 + 特征自洽</span></div>'
             '<div><b>%d</b><span>换裁切复核<br>紧裁 / 松裁各一遍</span></div>'
             '<div><b>%d</b><span>复核通过</span></div>'
             '<div><b>%d</b><span>候选<br>最高 %d 张 / 种</span></div></div>'
             % (st["initial"], st["kept"], st["verified"], st["verified_pass"], total, maxn))
    P.append('<ol>'
             '<li><b>AI 裁决可信。</b>置信度 ≥ 0.80，多次采样自洽率 ≥ 0.90，'
             '备选物种最高置信度 &lt; 0.30，画质评级不为「差」。</li>'
             '<li><b>不是勉强定种。</b>裁决理由里出现「模糊 / 失焦 / 遮挡 / 剪影 / 逆光 / 过曝」'
             '等词的，一律不要。</li>'
             '<li><b>独立模型互证。</b>BirdTrace（10480 类）、firefly373（373 类）、'
             'Birder（欧洲 / 以色列两个模型）至少两个家族给出同一种；'
             '标签空间里根本没有这个物种的模型，它说的别的答案不算反证。</li>'
             '<li><b>特征自洽。</b>裁决理由必须命中该物种的关键鉴别特征，'
             '且不得出现矛盾描述（例如白鹭写「喙黄色」、黑水鸡写「白色额甲」）。</li>'
             '<li><b>换裁切复核。</b>紧裁（外扩 12%）和松裁（外扩 50%）各跑一遍上述模型，'
             '至少两个家族在两种裁切下都给出同一物种，且没有任何一次落在已知易混种上。</li>'
             '<li><b>只挑拍得好的。</b>每种只在综合分最高的 40% 里选，'
             '鸟框长边 ≥ 300 px，且鸟没有被画面边缘切到。</li>'
             '<li><b>姿态与生境错开。</b>同一个文件、同一相似帧都只留 1 张，'
             '同一连拍组最多 2 张，优先覆盖不同姿态、生境、构图和画面位置。</li>'
             '<li><b>图片统一裁成 3:2。</b>鸟框外扩 25%，不足处用真实背景补齐，鸟不会被切到。</li>'
             '</ol>')
    P.append('<div class="src">名称与辨识要点核对来源：<br>'
             + "<br>".join('· <a href="%s">%s</a>' % (e(u), e(n)) for n, u in data["sources"])
             + '</div>')
    P.append('<div class="colophon">数据来自鸟片库（鸟片库.db）。物种判断是多模型交叉验证的结果，'
             '不是人工鉴定；如需出版级定种，建议再由人逐张复核。<br>'
             '全部照片为同一机身（Canon EOS 5D Mark III）于 2026 年 12 月拍摄。</div>')
    P.append('</section>')

    doc = ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width,initial-scale=1">'
           '<title>鸟片作品集</title><style>%s</style></head><body>%s'
           '<script>%s</script></body></html>' % (CSS, "".join(P), JS))
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
    print("页面已生成：%s" % path)
    return path


if __name__ == "__main__":
    d = json.load(open(os.path.join(OUT, "data.json"), encoding="utf-8"))
    render(d)

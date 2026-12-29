"use strict";
const $ = id => document.getElementById(id);
const S = {page:1, size:60, total:0, items:[], cur:-1, kind:'crop', scale:1, tx:0, ty:0,
           meta:null, fitScale:1, natW:0, natH:0, dragging:false, lastReq:0, t:null,
           loadedMax:0, loading:false, theme:'dark',
           enhList:[], enh:null, showingEnhanced:false, enhBusy:false};

/* ---------------- 工具 ---------------- */
const esc = s => (s==null?'':String(s)).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmtP = p => p==null ? '—' : (p*100).toFixed(1)+'%';
const fmtN = (v,d=1) => v==null ? '—' : Number(v).toFixed(d);
function toast(msg){ const t=$('toast'); t.textContent=msg; t.classList.add('show');
  clearTimeout(S.t); S.t=setTimeout(()=>t.classList.remove('show'), 1400); }
function val(id){ const e=$(id); return e ? (e.value||'').trim() : ''; }
function num(id){ const v=val(id); return v==='' ? '' : v; }

/* ---------------- 筛选参数 ---------------- */
const FILTERS = ['f_status','f_verdict','f_date_from','f_date_to','f_final_min','f_final_max','f_score_min','f_score_max',
  'f_model','f_species','f_conf_min','f_conf_max','f_has','f_agree','f_box_min','f_box_max',
  'f_iso_min','f_iso_max','f_shutter','f_group','f_q','f_online','f_order','f_size',
  'f_action','f_eye','f_head_min','f_head_max','f_has_pose',
  'f_has_arb','f_arb_vote','f_arb_conf_min','f_arb_stab_min',
  'f_ai_age','f_ai_sex','f_ai_pose','f_ai_habitat','f_ai_quality',
  'f_ai_resident','f_ai_protect','f_ai_rarity','f_ai_light','f_ai_comp','f_ai_env',
  'f_aesthetic_min','f_bgclean_min','f_stars'];
// has_extra / has_extra2 / 美学归一化 / 组内最佳帧 都由 chips 按钮设置，无下拉框
let HAS_EXTRA = '', HAS_EXTRA2 = '', AESNORM = '', BEST_FRAME = '';

function params(extra){
  const p = new URLSearchParams();
  p.set('page', S.page); p.set('size', S.size);
  const map = {f_status:'status', f_verdict:'verdict', f_date_from:'date_from', f_date_to:'date_to',
    f_final_min:'final_min', f_final_max:'final_max', f_score_min:'score_min', f_score_max:'score_max', f_model:'model', f_species:'species',
    f_conf_min:'conf_min', f_conf_max:'conf_max', f_has:'has', f_agree:'agree',
    f_box_min:'box_min', f_box_max:'box_max', f_iso_min:'iso_min', f_iso_max:'iso_max',
    f_shutter:'shutter_max', f_group:'group', f_q:'q', f_online:'online', f_order:'order',
    f_action:'action', f_eye:'eye', f_head_min:'head_min', f_head_max:'head_max',
    f_has_pose:'has_pose', f_has_arb:'has_arb', f_arb_vote:'arb_vote',
    f_arb_conf_min:'arb_conf_min', f_arb_stab_min:'arb_stab_min',
    f_ai_age:'ai_age', f_ai_sex:'ai_sex', f_ai_pose:'ai_pose',
    f_ai_habitat:'ai_habitat', f_ai_quality:'ai_quality',
    f_ai_resident:'ai_resident', f_ai_protect:'ai_protect', f_ai_rarity:'ai_rarity',
    f_ai_light:'ai_light', f_ai_comp:'ai_comp', f_ai_env:'ai_env',
    f_aesthetic_min:'aesthetic_min', f_bgclean_min:'bgclean_min'};
  for(const id in map){ const v=val(id); if(v!=='') p.set(map[id], v); }
  const sv = val('f_stars');
  if(sv === 'any') p.set('star_min', '1');
  else if(sv.indexOf('ge') === 0) p.set('star_min', sv.slice(2));
  else if(sv !== '') p.set('stars', sv);
  if(HAS_EXTRA) p.set('has_extra', HAS_EXTRA);
  if(HAS_EXTRA2) p.set('has_extra2', HAS_EXTRA2);
  if(AESNORM) p.set('aesnorm_min', AESNORM);
  if(BEST_FRAME) p.set('best_frame', BEST_FRAME);
  if(extra) for(const k in extra) p.set(k, extra[k]);
  return p;
}

/* ---------------- 物种下拉（随模型切换） ---------------- */
function fillSpecies(){
  const m = val('f_model') || 'arb';
  const sel = $('f_species');
  const keep = sel.value;
  const list = (S.meta && S.meta.species && S.meta.species[m]) || [];
  const tot = list.reduce((a,x)=>a+x[1],0);
  const names = {arb:'AI 连拍裁决', ens:'融合结论', bt:'BirdTrace', alt:'firefly373',
                 ai:'CLIP-b32', l14:'CLIP-l14', final:'旧最终结论'};
  if(!list.length){
    sel.innerHTML = '<option value="">'+(names[m]||m)+' 暂无结果，先跑识别</option>';
    return;
  }
  sel.innerHTML = '<option value="">全部物种（'+tot+' 张）</option>';
  for(const [name, n] of list){
    const o = document.createElement('option');
    o.value = name; o.textContent = name + ' (' + n + ')';
    sel.appendChild(o);
  }
  if(keep && [...sel.options].some(o=>o.value===keep)) sel.value = keep;
}

/* ---------------- 列表 ---------------- */
let LIST_SEQ = 0, LIST_AC = null, THUMB_AC = null, DETAIL_AC = null;
const THUMB_CACHE = new Map();   // photo id -> objectURL（LRU 600 张，重复翻页/筛选 0 网络请求）

const PH_PLACEHOLDER = "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='4' height='3'%3E%3Crect width='100%25' height='100%25' fill='%2322262c'/%3E%3C/svg%3E";

function thumbCacheGet(pid){
  const u = THUMB_CACHE.get(pid);
  if(u){ THUMB_CACHE.delete(pid); THUMB_CACHE.set(pid, u); }
  return u || null;
}
function thumbCacheSet(pid, url){
  if(THUMB_CACHE.has(pid)) return THUMB_CACHE.get(pid);
  THUMB_CACHE.set(pid, url);
  while(THUMB_CACHE.size > 600){
    const k = THUMB_CACHE.keys().next().value;
    const u = THUMB_CACHE.get(k); THUMB_CACHE.delete(k);
    try{ URL.revokeObjectURL(u); }catch(e){}
  }
  return url;
}

async function loadThumbsForGrid(){
  if(THUMB_AC){ THUMB_AC.abort(); THUMB_AC = null; }
  const ac = new AbortController(); THUMB_AC = ac;
  const need = [];
  S.items.forEach(x=>{ if(x.online && !thumbCacheGet(x.id) && need.indexOf(x.id)<0) need.push(x.id); });
  if(!need.length) return;   // 全部命中前端缓存：零请求
  try{
    const r = await fetch('/api/thumbs_batch', {method:'POST',
      headers:{'Content-Type':'application/json'}, body: JSON.stringify({ids:need}), signal:ac.signal});
    if(!r.ok) throw new Error('batch http '+r.status);
    const buf = await r.arrayBuffer();
    if(ac.signal.aborted || ac !== THUMB_AC) return;
    const dv = new DataView(buf);
    const n = dv.getUint32(0, true);
    let off = 4;
    for(let i=0; i<n; i++){
      const pid = dv.getUint32(off, true), len = dv.getUint32(off+4, true);
      off += 8;
      if(len > 0){
        const u = thumbCacheSet(pid, URL.createObjectURL(new Blob([buf.slice(off, off+len)], {type:'image/jpeg'})));
        document.querySelectorAll('img.ph[data-pid="'+pid+'"]').forEach(el=>{ el.src = u; });
      }
      off += len;
    }
  }catch(e){
    if(e && e.name === 'AbortError') return;
    // 批量接口异常时退回逐张接口，保证有图可看
    need.forEach(pid=>{
      document.querySelectorAll('img.ph[data-pid="'+pid+'"]').forEach(el=>{ el.src = '/thumb/'+pid; });
    });
  }
}

const PAGE_CACHE = new Map();   // query key -> 最近 20 页数据（SWR：先同步秒显缓存，后台静默比对）

function listFingerprint(d){
  return (d.total || 0) + '|' + (d.items || []).map(x =>
    x.id + ':' + (x.stars || 0) + ':' + (x.verdict || '') + ':' + (x.sp_show || '') + ':' +
    (x.score_final != null ? x.score_final : '') + ':' + (x.name || '')).join(',');
}

async function load(){
  const p = params();
  const qkey = p.toString();
  const cached = PAGE_CACHE.get(qkey);
  if(cached){
    renderListData(cached);   // 立即同步上屏（配合前端缩略图缓存，零网络、零闪烁）
  }
  const my = ++LIST_SEQ;
  if(LIST_AC) LIST_AC.abort();
  LIST_AC = new AbortController();
  let d;
  try{
    const r = await fetch('/api/list?' + qkey, {signal: LIST_AC.signal});
    d = await r.json();
    if(my !== LIST_SEQ) return;   // 已有更新的筛选/翻页请求，丢弃过期响应
  }catch(e){
    if(e && e.name === 'AbortError') return;
    if(!cached) toast('列表加载失败，请重试');
    return;
  }
  PAGE_CACHE.set(qkey, d);
  while(PAGE_CACHE.size > 20){ PAGE_CACHE.delete(PAGE_CACHE.keys().next().value); }
  // 缓存页已上屏且数据未变时不重复重绘；首次加载或数据有更新时才渲染
  if(cached && listFingerprint(cached) === listFingerprint(d)) return;
  renderListData(d);
}

function renderListData(d){
  S.items = d.items || []; S.total = d.total || 0;
  const pages = Math.max(1, Math.ceil(S.total / S.size));
  if(S.page > pages && pages >= 1){ S.page = pages; return load(); }
  const model = val('f_model') || 'final';
  $('stat').innerHTML = '共 <b>' + S.total + '</b> 张 · 第 ' + S.page + '/' + pages + ' 页 · 用时 ' + (d.ms||0) + 'ms';

  const g = $('grid');
  if(!S.items.length){
    if(THUMB_AC){ THUMB_AC.abort(); THUMB_AC = null; }
    g.innerHTML = '<div class="empty">没有匹配的照片<br><br>试试放宽日期或分数条件</div>';
    renderPager(pages); return;
  }
  g.innerHTML = S.items.map((x,i)=>{
    const v = x.verdict || '';
    const tag = v ? '<div class="tag '+v+'">'+(v==='pick'?'入选':v==='reject'?'剔除':'存疑')+'</div>' : '';
    const scv = x.score_final!=null ? x.score_final : x.score;
    const sc = scv!=null ? '<div class="badge" title="综合分 v2（细项后置；无则显示旧技术分）">'+Math.round(scv)+'</div>' : '';
    const badges = [];
    if(x.species_ai2) badges.push('<i style="color:var(--acc)">AI</i>');
    if(x.species_ens) badges.push('<i>融合</i>');
    if(x.species_bt) badges.push('<i>BT</i>');
    if(x.species_alt) badges.push('<i>373</i>');
    if(x.species_ai) badges.push('<i>b32</i>');
    if(x.action) badges.push('<i style="color:'+(x.action==='飞行'?'var(--warn)':'var(--fg2)')+'">'+esc(x.action)+'</i>');
    if(x.eye_l_vis!=null && x.eye_r_vis!=null && (x.eye_l_vis>=0.3 || x.eye_r_vis>=0.3))
      badges.push('<i style="color:var(--ok)">眼</i>');
    const mb = badges.length ? '<div class="mbadge">'+badges.join('')+'</div>' : '';
    const sp = x.sp_show ? esc(x.sp_show) + (x.sp_p_show!=null ? ' <span style="color:var(--sp)">'+Math.round(x.sp_p_show*100)+'%</span>' : '')
                         : '<span style="color:var(--fg4)">未识别</span>';
    const turl = thumbCacheGet(x.id);
    const ph = x.online
      ? '<img class="ph" data-pid="'+x.id+'" src="'+(turl || PH_PLACEHOLDER)+'">'
      : '<div class="ph miss">源文件已失效</div>';
    const starTag = (x.stars||0) > 0 ? '<div class="star-badge">★'+x.stars+'</div>' : '';
    const when = (x.shot_at||'').replace(/^(\d{4}):(\d\d):(\d\d)\s*/,'$1-$2-$3 ');
    return '<div class="card" data-i="'+i+'" onclick="openLb('+i+')">'+ph+tag+starTag+sc+
      '<div class="meta"><div class="nm">'+esc(x.name)+'</div>'+
      '<div class="sp">'+sp+'</div>'+
      '<div class="ex">G'+esc(x.group_id||0)+' · '+esc(when.slice(5,16))+'</div>'+
      '<div class="ex">'+esc(x.shutter||'—')+' · ISO '+esc(x.iso!=null?x.iso:'—')+
        (x.box_long?' · '+Math.round(x.box_long)+'px':'')+
        (x.q_head?' · 头'+Math.round(x.q_head):'')+'</div>'+
      starsRowHtml(x, i)+
      (mb || '')+'</div></div>';
  }).join('');
  renderPager(pages);
  loadThumbsForGrid();
}

function starsRowHtml(x, i){
  const st = x.stars || 0;
  let s = '';
  for(let n=1; n<=5; n++)
    s += '<span class="s'+(n<=st?' on':'')+'" data-star="'+n+'" title="标为 '+n+' 星" onclick="event.stopPropagation(); setCardStar('+i+','+n+')">★</span>';
  s += '<span class="clr" title="'+(st>0?'清除星级':'点击上方星星标 1-5 星')+'" onclick="event.stopPropagation(); setCardStar('+i+',0)">'+(st>0?'清除':'标星')+'</span>';
  return '<div class="cstars" id="cstars_'+i+'">'+s+'</div>';
}

function renderLbStars(){
  const box = $('lbStars'); if(!box) return;
  const x = S.items[S.cur]; if(!x){ box.innerHTML = ''; return; }
  const st = x.stars || 0;
  let h = '<span class="dim" style="font-size:11px;margin-right:2px">星级</span>';
  for(let n=1; n<=5; n++)
    h += '<span class="s'+(n<=st?' on':'')+'" data-star="'+n+'" title="标为 '+n+' 星（键盘 '+n+'）">★</span>';
  h += '<span class="clr" title="清除星级（键盘 0）">清除</span>';
  box.innerHTML = h;
}

function syncItemStars(pid, st){
  S.items.forEach((it, idx)=>{
    if(it.id !== pid) return;
    it.stars = st;
    const card = document.querySelector('.card[data-i="'+idx+'"]');
    if(card){
      let b = card.querySelector('.star-badge');
      if(st > 0){
        if(!b){ b = document.createElement('div'); b.className = 'star-badge'; card.appendChild(b); }
        b.textContent = '★' + st;
      } else if(b){ b.remove(); }
    }
    const row = $('cstars_' + idx);
    if(row) row.outerHTML = starsRowHtml(it, idx);
  });
  if(S.cur >= 0 && S.items[S.cur] && S.items[S.cur].id === pid) renderLbStars();
}

const STAR_SEQ = {};   // 每张照片单调递增操作序号：只接受最后一次操作的响应

async function postStar(pid, st, prev, seq){
  try{
    const r = await fetch('/api/star', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({id:pid, stars:st})});
    const d = await r.json();
    if(seq !== STAR_SEQ[pid]) return false;   // 用户已点了新的星级，丢弃乱序旧响应
    PAGE_CACHE.clear();
    if(!r.ok || !d.ok){
      syncItemStars(pid, prev);
      toast('星级保存失败，已恢复原星级' + (d.msg ? ('：' + d.msg) : ''));
      return false;
    }
    // 有星级筛选或按星级排序时，防抖刷新一次列表让结果实时准确
    if(val('f_stars') || val('f_order')==='stars'){
      clearTimeout(S.starRefT);
      S.starRefT = setTimeout(()=>load(), 350);
    }
    return true;
  }catch(e){
    if(seq === STAR_SEQ[pid]){
      syncItemStars(pid, prev);
      toast('网络异常，星级未保存，已恢复显示');
    }
    return false;
  }
}

async function setStar(st){
  if(S.cur < 0 || !S.items[S.cur]) return;
  const x = S.items[S.cur];
  const prev = x.stars || 0;
  const seq = (STAR_SEQ[x.id] || 0) + 1; STAR_SEQ[x.id] = seq;
  syncItemStars(x.id, st);   // 乐观立即更新 UI（0ms 感知延迟）
  toast(st > 0 ? ('已标 ' + st + ' 星') : '已清除星级');
  await postStar(x.id, st, prev, seq);
}

async function setCardStar(i, st){
  const x = S.items[i]; if(!x) return;
  const prev = x.stars || 0;
  const seq = (STAR_SEQ[x.id] || 0) + 1; STAR_SEQ[x.id] = seq;
  syncItemStars(x.id, st);
  toast(st > 0 ? ('#'+x.id+' 已标 '+st+' 星') : ('#'+x.id+' 已清除星级'));
  await postStar(x.id, st, prev, seq);
}

function renderPager(pages){
  const p = $('pager');
  let html = '<button onclick="goPage(1)"'+(S.page<=1?' disabled':'')+'>首页</button>'+
             '<button onclick="goPage('+(S.page-1)+')"'+(S.page<=1?' disabled':'')+'>上一页</button>'+
             '<span>'+S.page+' / '+pages+'</span>'+
             '<button onclick="goPage('+(S.page+1)+')"'+(S.page>=pages?' disabled':'')+'>下一页</button>'+
             '<button onclick="goPage('+pages+')"'+(S.page>=pages?' disabled':'')+'>末页</button>';
  p.innerHTML = html;
}
function goPage(n){ const pages=Math.max(1,Math.ceil(S.total/S.size));
  n = Math.min(Math.max(1,n), pages); if(n===S.page) return; S.page=n; load();
  $('content').scrollTop = 0; }

/* ---------------- 大图 ---------------- */
function imgUrl(maxpx){
  const x = S.items[S.cur]; if(!x) return '';
  if(S.showingEnhanced && S.enh) return '/enhanced/'+S.enh.id+'?t='+(S.enh.id||0);
  const pad = S.kind==='crop' ? 0.35 : 0;
  return '/image/'+x.id+'?kind='+S.kind+'&pad='+pad+'&max='+(maxpx||0)+'&t='+(x.mtime||0);
}

function applyTransform(){
  const im = $('lbImg');
  im.style.transform = 'translate(-50%,-50%) translate('+S.tx+'px,'+S.ty+'px) scale('+S.scale+')';
  $('lb_lv').textContent = Math.round(S.scale*100)+'%';
}

function fitImage(){
  const im = $('lbImg');
  const st = $('lbStage');
  if(!im.naturalWidth){ return; }
  const aw = st.clientWidth - 24, ah = st.clientHeight - 96;
  const s = Math.min(aw/im.naturalWidth, ah/im.naturalHeight);
  S.fitScale = s > 0 ? s : 1;
  S.scale = S.fitScale; S.tx = 0; S.ty = 0;
  im.style.width = im.naturalWidth + 'px';
  im.style.height = im.naturalHeight + 'px';
  applyTransform();
}

function loadBig(maxpx){
  const im = $('lbImg');
  const pidAt = S.cur >= 0 && S.items[S.cur] ? S.items[S.cur].id : null;
  im.onload = () => {
    if(S.cur < 0 || !S.items[S.cur] || S.items[S.cur].id !== pidAt) return;
    im.style.width = im.naturalWidth + 'px';
    im.style.height = im.naturalHeight + 'px';
    S.loadedMax = maxpx || 0;   // 图片真正加载完成后再标记分辨率，避免 upgradeIfNeeded 成死代码
    fitImage();
  };
  im.onerror = () => { if(S.items[S.cur] && S.items[S.cur].id === pidAt) toast('图片加载失败（源文件可能已被移动）'); };
  im.src = imgUrl(maxpx);
}

/* 高清替换：低清先显示，放大后无缝换更高分辨率 */
function upgradeIfNeeded(){
  if(S.showingEnhanced) return;
  if(S.loadedMax >= 2400 || S.loading) return;
  const im = $('lbImg');
  if(!im.naturalWidth) return;
  if(S.scale * Math.max(im.naturalWidth, im.naturalHeight) < 1500) return;
  const pidAt = S.items[S.cur] && S.items[S.cur].id;
  if(!pidAt) return;
  S.loading = true;
  const url = imgUrl(2400);
  const pre = new Image();
  pre.onload = () => {
    S.loading = false;
    // 期间用户已翻图/关闭/看增强片时，不得把旧图覆盖到新图上
    if(S.cur < 0 || !S.items[S.cur] || S.items[S.cur].id !== pidAt || S.showingEnhanced) return;
    const ks = S.scale, kx = S.tx, ky = S.ty;
    im.onload = () => {
      if(S.cur < 0 || !S.items[S.cur] || S.items[S.cur].id !== pidAt) return;
      im.style.width = im.naturalWidth + 'px';
      im.style.height = im.naturalHeight + 'px';
      S.scale = ks; S.tx = kx; S.ty = ky;
      S.loadedMax = 2400;
      applyTransform();
    };
    im.src = url;
  };
  pre.onerror = () => { S.loading = false; };
  pre.src = url;
}

async function openLb(i){
  // 从搜索框点击卡片进大图时主动让 input 失焦，保证 P/X/U、1-5 星级等快捷键立即可用
  if(document.activeElement && document.activeElement.blur) document.activeElement.blur();
  S.cur = i;
  const x = S.items[i];
  if(!x) return;
  $('lb').classList.add('show');
  document.querySelectorAll('.card.sel').forEach(e=>e.classList.remove('sel'));
  const card = document.querySelector('.card[data-i="'+i+'"]');
  if(card) card.classList.add('sel');

  $('lb_name').textContent = x.name || '—';
  $('lb_dim').textContent = 'G'+(x.group_id||0)+' · '+(x.shot_at||'')+' · '+(x.W||'?')+'×'+(x.H||'?');
  $('lbPrev').disabled = (i <= 0);
  $('lbNext').disabled = (i >= S.items.length-1);
  $('lb_dim').textContent += ' · ' + (i+1) + '/' + S.items.length;
  S.kind = 'crop'; $('btn_kind').textContent = '切全幅';
  S.scale = 1; S.tx = 0; S.ty = 0;
  S.loadedMax = 0; S.loading = false;
  S.enhList = []; S.enh = null; S.showingEnhanced = false;
  renderEnhancements({enhancements:[]});
  renderLbStars();
  loadBig(1200);   // 先 1200px 快速上屏（省 44% 传输与一半解码时间），放大再按需换 2400
  await loadDetail(x.id);
}

async function loadDetail(pid){
  if(DETAIL_AC) DETAIL_AC.abort();
  const ac = new AbortController(); DETAIL_AC = ac;
  let d;
  try {
    d = await (await fetch('/api/detail/'+pid, {signal: ac.signal})).json();
  }
  catch(e){ return; }
  // 只渲染仍然停在当前这张照片、且大图仍打开的结果；不再拿旧快照回写覆盖本地新星级
  if(ac.signal.aborted) return;
  if(!$('lb').classList.contains('show') || S.cur < 0 || !S.items[S.cur] || S.items[S.cur].id !== pid) return;
  if(!d.ok){ $('lb_species').innerHTML='<h3>详情</h3><div style="color:var(--bad)">'+esc(d.msg||'读取失败')+'</div>'; return; }
  S.enhList = d.enhancements || [];
  S.enh = S.enhList.length ? S.enhList[0] : null;
  S.showingEnhanced = false;
  renderSpecies(d); renderPhoto(d); renderDets(d); renderTools(d); renderEnhancements(d);
}

function spBox(title, name, p, top3, cls){
  const has = name && name !== '';
  return '<div class="spbox '+(cls||'')+'"><div class="t">'+esc(title)+'</div>'+
    '<div class="n'+(has?'':' na')+'">'+esc(has?name:'无结果')+'</div>'+
    (p!=null ? '<div class="p">置信 '+fmtP(p)+'</div><div class="bar"><i style="width:'+Math.min(100,p*100)+'%"></i></div>' : '')+
    (top3 && top3.length ? '<div class="t3">'+top3.map(t=>esc(t.zh||t.sp||'')+' '+fmtP(t.p)).join(' · ')+'</div>' : '')+
  '</div>';
}

function parseT3(s){
  if(!s) return [];
  try { const a = JSON.parse(s); return Array.isArray(a)?a.slice(0,3):[]; } catch(e){ return []; }
}

function renderSpecies(d){
  const p = d.photo;
  const lab = d.labels && d.labels.length ? d.labels[d.labels.length-1] : null;
  let h = '<h3>物种 · 多模型并列</h3>';
  h += spBox('人工标注（labels.species）', lab && lab.species ? lab.species : '', null, null, 'human');

  // AI 连拍组裁决（当前最准）
  if(p.species_ai2){
    const vm = {correct:'纠正原模型', confirm:'确认原模型', unsure:'存疑', new:'新增'};
    const vc = {correct:'var(--warn)', confirm:'var(--ok)', unsure:'var(--fg3)', new:'var(--acc)'};
    let a = '<div class="spbox ens"><div class="t">AI 连拍裁决（多图综合 · '+
      (d.arb ? d.arb.model : '')+'）</div>'+
      '<div class="n">'+esc(p.species_ai2)+'</div>'+
      (p.species_ai2_sci ? '<div class="t3">'+esc(p.species_ai2_sci)+'</div>' : '')+
      (p.species_ai2_p!=null ? '<div class="p">置信 '+fmtP(p.species_ai2_p)+'</div>'+
        '<div class="bar"><i style="width:'+Math.round(p.species_ai2_p*100)+'%"></i></div>' : '');
    if(p.species_ai2_stab!=null){
      a += '<div class="t3">自洽率 '+fmtP(p.species_ai2_stab)+
        (d.arb && d.arb.consensus ? '（'+esc(d.arb.consensus)+'）' : '')+'</div>';
    }
    if(p.species_ai2_vote){
      a += '<div class="t3" style="color:'+(vc[p.species_ai2_vote]||'var(--fg3)')+'">'+
        esc(vm[p.species_ai2_vote]||p.species_ai2_vote)+'</div>';
    }
    if(p.species_ai2_reason){
      a += '<div class="t3" style="color:var(--fg2)">依据：'+esc(p.species_ai2_reason)+'</div>';
    }
    if(d.arb && d.arb.features && d.arb.features.length){
      a += '<div class="t3">' + d.arb.features.map(f=>'<span class="pill">'+esc(f)+'</span>').join('') + '</div>';
    }
    if(d.arb && d.arb.alternatives && d.arb.alternatives.length){
      a += '<div class="t3">易混：' + d.arb.alternatives.map(x=>
        esc(x.species_zh)+' '+fmtP(x.confidence)).join(' · ') + '</div>';
    }
    if(p.species_ai2 && p.species_ai2 !== '无法判断'){
      a += '<div style="margin-top:4px"><button data-know="'+esc(p.species_ai2)+
        '" style="padding:2px 8px;font-size:11px">查看该物种知识库</button></div>';
    }
    a += '</div>';
    h += a;
  } else {
    h += '<div class="spbox"><div class="t">AI 连拍裁决</div>'+
         '<div class="n na">未裁决</div>'+
         '<div class="t3">跑 ai_arbitrate.py 可让 AI 综合整组多张给出结论</div></div>';
  }

  // 融合结论
  const ag = p.species_ens_agree;
  const agTxt = ag === 1 ? ' · 两模型一致' : ag === 0 ? ' · 两模型不一致' : (ag === -1 ? ' · 仅单模型' : '');
  h += spBox('融合结论（BirdTrace×2 + 373）' + agTxt, p.species_ens, p.species_ens_p, null, 'ens');

  h += spBox('BirdTrace 10480类（中国先验 · 实测76%）', p.species_bt, p.species_bt_p,
             parseT3(p.species_bt_top3), 'bt');
  h += spBox('firefly373 中国鸟373类', p.species_alt, p.species_alt_p, parseT3(p.species_alt_top3));
  h += spBox('CLIP-b32（旧·60类 · 实测48%）', p.species_ai, p.species_p, parseT3(p.species_top3));
  h += spBox('CLIP-l14（旧·60类）', p.species_l14, p.species_l14_p, parseT3(p.species_l14_top3));
  h += spBox('旧最终结论（species_final · '+(p.species_final_src||'未定')+'）', p.species_final, null, null, 'final');

  // AI 额外判断（年龄/性别/姿态/生境/羽色/行为/可辨识度）
  if(p.ai_extra_at){
    let e = '<h3 style="margin-top:10px">AI 额外判断</h3>';
    e += '<div class="spbox act"><div class="t">可辨识度（这张能不能用来认鸟）</div>'+
      '<div class="n'+(p.ai_quality?'':' na')+'">'+esc(p.ai_quality||'未判断')+'</div>'+
      (p.ai_quality_reason?'<div class="t3" style="color:var(--fg2)">'+esc(p.ai_quality_reason)+'</div>':'')+
      '</div>';
    e += '<div class="spbox"><div class="t">年龄 / 性别（综合 '+(p.ai_extra_imgs||1)+' 张连拍判断）</div>'+
      '<div class="t3" style="margin-top:3px">年龄：'+esc(p.ai_age||'不确定')+
      (p.ai_age_conf!=null?'（'+fmtP(p.ai_age_conf)+'）':'')+
      '　性别：'+esc(p.ai_sex||'不确定')+
      (p.ai_sex_conf!=null && p.ai_sex_conf>0?'（'+fmtP(p.ai_sex_conf)+'）':'')+'</div>'+
      (p.ai_age_sex_reason?'<div class="t3" style="color:var(--fg2)">依据：'+esc(p.ai_age_sex_reason)+'</div>':'')+
      (p.ai_plumage?'<div class="t3">羽色：'+esc(p.ai_plumage)+'</div>':'')+'</div>';
    e += '<div class="spbox"><div class="t">姿态 / 生境 / 行为</div>'+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_pose||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_habitat||'—')+'</span></div>'+
      (p.ai_behavior?'<div class="t3">'+esc(p.ai_behavior)+'</div>':'')+'</div>';
    h += e;
  }

  // AI 生态属性 + 摄影美学（v9）
  if(p.ai_extra2_at || p.ai_species_meta_at){
    let g = '<h3 style="margin-top:10px">生态属性 · 摄影美学</h3>';
    let srcTag = p.ai_protect_src==='china_protection'
      ? '<span class="t3" style="color:var(--ok)">· 查表（国家重点保护名录）</span>' : '';
    g += '<div class="spbox ens"><div class="t">生态属性（物种级'+srcTag+'）</div>'+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_resident||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_protect||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_rarity||'—')+'</span></div>'+
      (p.ai_protect && p.ai_protect!=='无' && p.ai_protect!=='不确定'
        ? '<div class="t3" style="color:var(--warn)">⚠ 受保护物种（'+esc(p.ai_protect)+'）</div>' : '')+'</div>';
    g += '<div class="spbox"><div class="t">美学评分（这张作为作品）</div>'+
      '<div class="n">'+(p.ai_aesthetic!=null?Math.round(p.ai_aesthetic)+' / 100':'无结果')+'</div>'+
      (p.ai_aesthetic!=null?'<div class="bar"><i style="width:'+Math.round(p.ai_aesthetic)+'%"></i></div>':'')+
      '<div class="t3" style="margin-top:3px">'+
      '<span class="pill">'+esc(p.ai_light||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_comp||'—')+'</span>'+
      '<span class="pill">'+esc(p.ai_eye_contact||'—')+'</span></div>'+
      '<div class="t3">环境：'+esc(p.ai_env||'—')+
      (p.ai_bg_clean!=null?' · 背景净度 '+fmtP(p.ai_bg_clean):'')+
      ' · 羽色 '+esc(p.ai_plumage_cat||'—')+'</div></div>';
    h += g;
  }

  // birder 开源框架
  if(p.species_bd){    h += spBox('birder 开源框架（'+(p.species_bd_src||'')+' · 实测对中国鸟种覆盖有限）',
               p.species_bd_zh || p.species_bd, p.species_bd_p,
               parseT3(p.species_bd_top3), '');
  }

  // 姿态 / 动作
  if(p.pose_at || p.action){
    let a = '<h3 style="margin-top:10px">姿态 · 动作 · 鸟眼</h3>';
    a += '<div class="spbox act"><div class="t">动作（EfficientNet-B3 飞版检测）</div>'+
      '<div class="n'+(p.action?'':' na')+'">'+esc(p.action || '未检测')+'</div>'+
      (p.flight_p!=null ? '<div class="p">飞版概率 '+fmtP(p.flight_p)+'</div>'+
        '<div class="bar"><i style="width:'+Math.round(p.flight_p*100)+'%"></i></div>' : '')+'</div>';
    a += '<div class="spbox"><div class="t">头部锐度（眼周 Tenengrad，已做尺寸补偿）</div>'+
      '<div class="n'+(p.q_head?'':' na')+'">'+(p.q_head!=null?Math.round(p.q_head)+' / 1000':'无结果')+'</div>'+
      (p.q_head!=null ? '<div class="bar"><i style="width:'+Math.min(100,p.q_head/10)+'%"></i></div>' : '')+
      (p.head_sharp!=null ? '<div class="t3">原始梯度 '+fmtN(p.head_sharp,1)+
        (p.roi_px?' · ROI '+Math.round(p.roi_px)+'px':'')+'</div>' : '')+'</div>';
    a += '<div class="spbox"><div class="t">鸟眼关键点（CUB-200 ResNet50）</div>'+
      '<div class="t3" style="margin-top:3px">左眼 '+fmtP(p.eye_l_vis)+' · 右眼 '+fmtP(p.eye_r_vis)+
      ' · 喙 '+fmtP(p.beak_vis)+'</div>'+
      '<div class="t3">'+(p.eye_l_vis>=0.3 && p.eye_r_vis>=0.3 ? '✓ 双眼清晰可见'
        : (p.eye_l_vis>=0.3 || p.eye_r_vis>=0.3 ? '仅单眼可见' : '双眼均不可见（侧面/背对/失焦）'))+'</div></div>';
    h += a;
  }
  $('lb_species').innerHTML = h;
}

function scoreV2Html(p){
  if(p.score_final == null){
    return '<h3 style="margin-top:10px">综合分 v2（细项后置）</h3>'+
      '<div class="spbox" style="color:var(--fg3);font-size:12px">尚未计算：需要鸟眼/姿态、美学、TOPIQ 等细项完成后运行 '+
      '<code>python final_score.py</code>。旧技术分 v1 仍保留。</div>';
  }
  let sp = {};
  try { sp = JSON.parse(p.score_parts || '{}') || {}; } catch(e){}
  const dims = sp.dims || {}, w = sp.weights || {};
  const defs = [['clarity','清晰与细节'],['eye_pose','鸟眼与姿态'],['aesthetic','美学·构图·环境'],
                ['technical','客观画质与曝光'],['subject','主体占比'],['species_trust','物种鉴定可信度']];
  let h = '<h3 style="margin-top:10px">综合分 v2 拆解（细项完成后才评分）</h3>'+
    '<div class="spbox ens"><div class="t">'+esc(p.score_final_ver||'late-fusion')+' · '+fmtN(p.score_final,1)+' / 100</div>';
  for(const [k,label] of defs){
    const v = Number(dims[k]||0), wt = Math.round(Number(w[k]||0)*100);
    h += '<div class="t3" style="margin-top:4px">'+esc(label)+'　'+fmtN(v,1)+' × '+wt+'%</div>'+
         '<div class="bar"><i style="width:'+Math.max(0,Math.min(100,v))+'%"></i></div>';
  }
  h += '<div class="t3" style="margin-top:5px;color:var(--fg3)">全部细项完成后重算；旧技术分 v1 保留用于历史对照，不是同一口径。</div></div>';
  return h;
}

function renderPhoto(d){
  const p = d.photo;
  const rows = [
    ['ID', p.id], ['文件名', p.name], ['人工星级', (p.stars||0)>0 ? ('★'.repeat(p.stars)+'（'+p.stars+' 星）') : '未标星'], ['标星时间', p.star_at || ''],
    ['状态', p.status], ['在线', p.online?'是':'否（源文件失效）'],
    ['拍摄时间', p.shot_at], ['连拍组', p.group_id],
    ['旧技术分 v1（L2 早期）', fmtN(p.score)], ['综合分 v2（全部细项后置）', fmtN(p.score_final)],
    ['综合分版本', p.score_final_ver], ['综合分计算时间', p.score_final_at],
    ['对焦锐度', fmtN(p.q_focus,3)], ['拉普拉斯', fmtN(p.q_lap,2)],
    ['检测置信', fmtN(p.conf,3)], ['鸟框长边', p.box_long?Math.round(p.box_long)+' px':'—'],
    ['鸟框占比', p.box_frac!=null?(p.box_frac*100).toFixed(2)+'%':'—'],
    ['鸟数', p.n_bird], ['尺寸', (p.W||'?')+' × '+(p.H||'?')],
    ['ISO', p.iso], ['快门', p.shutter], ['光圈', p.fnum], ['焦距', p.focal?p.focal+'mm':'—'],
    ['曝光补偿', p.ev], ['测光', p.meter], ['白平衡', p.wb], ['模式', p.prog],
    ['镜头', p.lens], ['机身', p.camera], ['过曝', fmtN(p.over,2)], ['欠曝', fmtN(p.under,2)],
    ['鸟眼分', fmtN(p.q_eye,3)], ['鸟眼来源', p.q_eye_src],
    ['导入批次', p.import_id], ['处理时间', p.processed_at], ['文件大小', p.size?(p.size/1048576).toFixed(1)+' MB':'—'],
    ['路径', p.path]
  ];
  let h = '<h3>照片记录（photos）</h3><table>';
  for(const [k,v] of rows){
    if(v==null || v==='') continue;
    h += '<tr><td class="k">'+esc(k)+'</td><td class="v">'+esc(v)+'</td></tr>';
  }
  h += '</table>';
  h += scoreV2Html(p);
  if(d.labels && d.labels.length){
    const l = d.labels[d.labels.length-1];
    h += '<h3 style="margin-top:10px">人工标注（labels）</h3><table>'+
      '<tr><td class="k">结论</td><td class="v">'+esc(l.verdict||'—')+'</td></tr>'+
      '<tr><td class="k">物种</td><td class="v">'+esc(l.species||'—')+'</td></tr>'+
      '<tr><td class="k">理由</td><td class="v">'+esc(l.reason||'—')+'</td></tr>'+
      '<tr><td class="k">标注人</td><td class="v">'+esc(l.by||'—')+'</td></tr>'+
      '<tr><td class="k">时间</td><td class="v">'+esc(l.at||'—')+'</td></tr></table>';
  }
  $('lb_photo').innerHTML = h;
}

function renderDets(d){
  const ds = d.detections || [];
  if(!ds.length){ $('lb_dets').innerHTML = '<h3>检测框（detections）</h3><div style="color:var(--fg4)">无检测记录</div>'; return; }
  let h = '<h3>检测框（detections）· '+ds.length+' 个</h3><table>';
  ds.forEach((x,i)=>{
    h += '<tr><td class="k">#'+(i+1)+'</td><td class="v">'+
      '置信 '+fmtN(x.conf,3)+' · 长边 '+Math.round(x.box_long||0)+'px · 占比 '+((x.box_frac||0)*100).toFixed(3)+'%'+
      (x.ok?'':' <span style="color:var(--bad)">(已过滤)</span>')+'</td></tr>';
  });
  h += '</table>';
  $('lb_dets').innerHTML = h;
}

function renderTools(d){
  const ts = d.tools || [];
  if(!ts.length){ $('lb_tools').innerHTML = '<h3>外部工具（tool_measurements）</h3><div style="color:var(--fg4)">无测量记录</div>'; return; }
  let h = '<h3>外部工具（tool_measurements）</h3>';
  ts.forEach(x=>{
    h += '<div class="spbox"><div class="t">'+esc(x.tool)+' · '+(x.version||'')+'</div>';
    const parts = [];
    if(x.quality!=null) parts.push('质量 '+fmtN(x.quality,1)+(x.quality_label?' ('+x.quality_label+')':''));
    if(x.q_eye!=null) parts.push('鸟眼 '+fmtN(x.q_eye,3));
    if(x.aesthetics!=null) parts.push('美学 '+fmtN(x.aesthetics,1));
    if(x.species) parts.push('物种 '+x.species+(x.species_p!=null?' '+fmtP(x.species_p):''));
    if(x.af_point) parts.push('对焦 '+x.af_point);
    if(x.flight!=null) parts.push('飞版 '+x.flight);
    h += '<div class="v" style="color:var(--fg)">'+(parts.length?esc(parts.join(' · ')):'<span style="color:var(--fg4)">无有效字段</span>')+'</div>';
    h += '</div>';
  });
  $('lb_tools').innerHTML = h;
}

function _parseJson(s){ try { return JSON.parse(s)||{}; } catch(e){ return {}; } }

function updateEnhButtons(){
  const b = $('btn_show_enh'); if(!b) return;
  if(S.enh){ b.style.display=''; b.textContent = S.showingEnhanced ? '看原图' : '看增强'; }
  else { b.style.display='none'; }
  const e = $('btn_enhance'); if(e){ e.disabled = !!S.enhBusy; e.textContent = S.enhBusy ? '增强中…' : '✨ 增强'; }
}

function renderEnhancements(d){
  const es = d.enhancements || [];
  let h = '<h3>后期成片（非破坏性）</h3>';
  if(!es.length){
    h += '<div style="color:var(--fg4);font-size:12px;line-height:1.6">'+
      '暂无增强成片。点击上方「✨ 增强」在本机自动提亮暗部、压高感噪声、温和锐化；'+
      '成片另存为新文件，<b>原图和识别评分不变</b>。Real-ESRGAN 4x 超分用命令行生成。</div>';
  } else {
    h += '<div class="t3" style="color:var(--fg3);margin-bottom:4px">共 '+es.length+' 张成片；派生文件仅供展示/打印，'+
      '不写回识别结果。点击切换查看。</div>';
    for(const e of es.slice(0,8)){
      const m = _parseJson(e.metrics_json), b = m.before || {}, a = m.after || {};
      const isSel = S.enh && S.enh.id === e.id;
      const mode = e.sr_model ? ('超分 '+esc(e.sr_model)+' ×'+e.sr_scale) : '保真后期';
      let line = esc(e.width)+'×'+esc(e.height);
      if(b.median!=null && a.median!=null) line += ' · 中位亮度 '+fmtN(b.median,0)+'→'+fmtN(a.median,0);
      if(b.noise!=null && a.noise!=null) line += ' · 噪声 '+fmtN(b.noise,1)+'→'+fmtN(a.noise,1);
      h += '<div class="spbox'+(isSel?' ens':'')+'" style="padding:5px 7px;margin:4px 0">'+
        '<div class="t">#'+e.id+' · '+mode+' · '+esc(e.profile||'')+' / '+esc(e.kind)+'</div>'+
        '<div class="t3">'+line+' · '+esc(e.elapsed_ms)+' ms · '+esc(e.created_at||'')+'</div>'+
        '<div style="margin-top:3px;display:flex;gap:8px;align-items:center">'+
          '<button style="padding:2px 8px;font-size:11px" onclick="selectEnhancement('+e.id+')">'+
            (isSel ? '当前成片' : '看这张')+'</button>'+
          '<a style="font-size:11px;color:var(--acc)" href="/enhanced/'+e.id+'?download=1" target="_blank">下载 JPG</a>'+
          '<a style="font-size:11px;color:var(--fg3)" href="/enhanced/'+e.id+'" target="_blank">原尺寸打开 ↗</a>'+
        '</div></div>';
    }
  }
  $('lb_enhance').innerHTML = h;
  updateEnhButtons();
}

function selectEnhancement(eid){
  const e = (S.enhList||[]).find(x => x.id === eid); if(!e) return;
  S.enh = e; S.showingEnhanced = true;
  S.scale = 1; S.tx = 0; S.ty = 0; S.loadedMax = 2400;
  renderEnhancements({enhancements:S.enhList});
  loadBig(2400);
}

function toggleEnhanced(){
  if(!S.enh){ toast('还没有增强成片，先点「✨ 增强」'); return; }
  S.showingEnhanced = !S.showingEnhanced;
  S.scale = 1; S.tx = 0; S.ty = 0; S.loadedMax = 2400;
  renderEnhancements({enhancements:S.enhList});
  loadBig(2400);
}

async function enhanceCurrent(){
  if(S.cur < 0 || S.enhBusy) return;
  const x = S.items[S.cur]; if(!x) return;
  S.enhBusy = true; updateEnhButtons(); toast('正在本机增强，原图不会被改动…');
  try {
    const r = await fetch('/api/enhance', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({id:x.id, kind:S.kind, profile:'natural', pad:S.kind==='crop'?0.15:0})});
    let d = {}; try { d = await r.json(); } catch(e){}
    if(!r.ok || !d.ok) throw new Error(d.msg || ('HTTP '+r.status));
    const rec = d.enhancement;
    S.enhList = (S.enhList||[]).filter(e=>e.id !== rec.id);
    S.enhList.unshift(rec);
    S.enh = rec; S.showingEnhanced = true;
    S.scale = 1; S.tx = 0; S.ty = 0; S.loadedMax = 2400;
    renderEnhancements({enhancements:S.enhList});
    loadBig(2400);
    toast(rec.cached ? '已载入同参数的成片' : '增强完成 · 原图和识别评分未改动');
  } catch(e) {
    toast('增强失败：' + (e.message || e));
  } finally {
    S.enhBusy = false; updateEnhButtons();
  }
}

function closeLb(){ if(DETAIL_AC){ DETAIL_AC.abort(); DETAIL_AC = null; } $('lb').classList.remove('show'); S.cur=-1; }
function step(d){
  const n = S.cur + d;
  if(n < 0 || n >= S.items.length){ toast(d>0?'已是本页最后一张':'已是本页第一张'); return; }
  openLb(n);
}
function toggleKind(){
  if(S.cur<0) return;
  S.kind = S.kind==='crop' ? 'full' : 'crop';
  $('btn_kind').textContent = S.kind==='crop' ? '切全幅' : '切裁切';
  S.showingEnhanced = false;
  S.scale = 1; S.tx = 0; S.ty = 0; S.loadedMax = 0;
  updateEnhButtons();
  loadBig(1200);
}
function zoom(dir){
  if(S.cur<0) return;
  if(dir==='fit'){ fitImage(); return; }
  if(dir==='reset'){ S.tx=0; S.ty=0; applyTransform(); return; }
  if(dir==='one'){
    const im=$('lbImg'); if(!im.naturalWidth) return;
    S.scale = 1; S.tx=0; S.ty=0; applyTransform(); return;
  }
  const k = dir==='in' ? 1.25 : 0.8;
  const ns = Math.min(8, Math.max(0.05, S.scale*k));
  S.scale = ns;
  if(ns > 1) upgradeIfNeeded();
  applyTransform();
}

async function setVerdict(v){
  if(S.cur<0) return;
  const x = S.items[S.cur];
  const pidAt = x.id;
  // 保留人工已改物种；清除时明确发送空物种让后端 DELETE，不能拿模型猜测冒充人工标注。
  const sp = v ? (x.label_species || x.species_final || x.species_ai || '') : '';
  const body = {id:x.id, verdict:v, species:sp};
  let r;
  try{
    r = await fetch('/api/label', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(body)});
  }catch(e){ toast('保存失败（网络异常）'); return; }
  if(!r.ok){ toast('保存失败'); return; }
  PAGE_CACHE.clear();
  x.verdict = v || null;
  x.label_species = sp || null;
  if(x.label_species) x.sp_show = x.label_species;
  toast(v==='pick'?'已标记入选':v==='reject'?'已标记剔除':v==='unsure'?'已标记存疑':'已清除标注');
  // 仅当用户仍在原照片大图时才自动前进，避免慢响应导致连跳两张或重开已关闭大图
  if(!$('lb').classList.contains('show') || S.cur < 0 || !S.items[S.cur] || S.items[S.cur].id !== pidAt) return;
  if(v && S.cur < S.items.length-1) step(1); else closeLb();
}

/* ---------------- 事件 ---------------- */
$('lbImg').addEventListener('wheel', e=>{
  e.preventDefault();
  const im = $('lbImg'), st = $('lbStage');
  const rect = st.getBoundingClientRect();
  const cx = e.clientX - rect.left - rect.width/2;
  const cy = e.clientY - rect.top - rect.height/2;
  const k = e.deltaY < 0 ? 1.12 : 0.89;
  const ns = Math.min(8, Math.max(0.05, S.scale*k));
  const f = ns / S.scale;
  S.tx = (S.tx - cx)*f + cx;
  S.ty = (S.ty - cy)*f + cy;
  S.scale = ns;
  if(ns > 1) upgradeIfNeeded();
  applyTransform();
}, {passive:false});

const stage = $('lbStage');
stage.addEventListener('mousedown', e=>{
  if(e.target.closest('button')) return;
  S.dragging = true; stage.classList.add('drag');
  S._x = e.clientX; S._y = e.clientY; S._tx = S.tx; S._ty = S.ty;
});
window.addEventListener('mousemove', e=>{
  if(!S.dragging) return;
  S.tx = S._tx + (e.clientX - S._x);
  S.ty = S._ty + (e.clientY - S._y);
  applyTransform();
});
window.addEventListener('mouseup', ()=>{ S.dragging=false; stage.classList.remove('drag'); });
stage.addEventListener('dblclick', e=>{
  if(e.target.closest('button')) return;
  if(S.scale > S.fitScale*1.05){ fitImage(); } else { S.scale = Math.max(1, S.fitScale*2.5); applyTransform(); }
});

document.addEventListener('keydown', e=>{
  // 输入法组字期间（拼音选字 1-5 / p / x）不触发任何快捷键
  if(e.isComposing || e.keyCode === 229) return;
  const tag = (e.target.tagName||'').toLowerCase();
  // 弹窗分层隔离：任何非大图弹窗打开时，Escape 只关最顶层弹窗，其它按键绝不穿透到下层大图或列表
  const MODAL_STACK = ['starmodal', 'calendar', 'report', 'album', 'know'];
  for(const mid of MODAL_STACK){
    const el = $(mid);
    if(el && el.classList.contains('show')){
      if(e.key === 'Escape'){ el.classList.remove('show'); e.preventDefault(); }
      return;
    }
  }
  if(tag==='input' || tag==='select' || tag==='textarea') return;
  // 长按自动重复只对左右方向键放行，防止连按 P/数字键瞬间改多张照片
  if(e.repeat && e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
  if(!$('lb').classList.contains('show')){
    if(e.key==='ArrowRight'){ e.preventDefault(); goPage(S.page+1); }
    if(e.key==='ArrowLeft'){ e.preventDefault(); goPage(S.page-1); }
    return;
  }
  const k = e.key;
  if(k==='p'||k==='P'){ e.preventDefault(); setVerdict('pick'); }
  else if(k==='x'||k==='X'){ e.preventDefault(); setVerdict('reject'); }
  else if(k==='u'||k==='U'){ e.preventDefault(); setVerdict('unsure'); }
  else if(k===' '){ e.preventDefault(); toggleKind(); }
  else if(k==='Escape'){ closeLb(); }
  else if(k==='ArrowRight'){ e.preventDefault(); step(1); }
  else if(k==='ArrowLeft'){ e.preventDefault(); step(-1); }
  else if(k==='+'||k==='='){ e.preventDefault(); zoom('in'); }
  else if(k==='-'){ e.preventDefault(); zoom('out'); }
  else if(k>='1' && k<='5'){ e.preventDefault(); setStar(parseInt(k,10)); }
  else if(k==='0'){ e.preventDefault(); setStar(0); }
  else if(k==='f'||k==='F'){ e.preventDefault(); zoom('fit'); }
  else if(k==='z'||k==='Z'){ e.preventDefault(); zoom('one'); }
});

$('lbPrev').onclick = ()=>step(-1);
$('lbNext').onclick = ()=>step(1);
$('btn_close').onclick = closeLb;
$('btn_kind').onclick = toggleKind;
$('btn_enhance').onclick = enhanceCurrent;
$('btn_show_enh').onclick = toggleEnhanced;
$('lbStars').addEventListener('click', e=>{
  if(e.target.dataset && e.target.dataset.star) setStar(parseInt(e.target.dataset.star, 10));
  else if(e.target.classList && e.target.classList.contains('clr')) setStar(0);
});
document.querySelectorAll('#lbZoom button').forEach(b=>b.onclick=()=>zoom(b.dataset.zoom));
document.querySelectorAll('#lbSide .acts button').forEach(b=>b.onclick=()=>setVerdict(b.dataset.v));
$('btn_side').onclick = ()=>{ $('side').classList.toggle('hide'); if(S.cur<0) setTimeout(fitImage,60); };

/* 筛选即时生效 */
['f_status','f_verdict','f_model','f_species','f_has','f_agree','f_shutter','f_online','f_order',
 'f_action','f_eye','f_has_pose','f_has_arb','f_arb_vote',
 'f_ai_age','f_ai_sex','f_ai_pose','f_ai_habitat','f_ai_quality',
 'f_ai_resident','f_ai_protect','f_ai_rarity','f_ai_light','f_ai_comp','f_ai_env','f_stars']
  .forEach(id=>$(id).addEventListener('change', ()=>{ if(id==='f_model') fillSpecies(); S.page=1; load(); }));
['f_date_from','f_date_to','f_final_min','f_final_max','f_score_min','f_score_max','f_conf_min','f_conf_max',
 'f_box_min','f_box_max','f_iso_min','f_iso_max','f_group','f_head_min','f_head_max',
 'f_arb_conf_min','f_arb_stab_min','f_aesthetic_min','f_bgclean_min']
  .forEach(id=>$(id).addEventListener('change', ()=>{ S.page=1; load(); }));
$('f_q').addEventListener('keydown', e=>{ if(e.key==='Enter'){ S.page=1; load(); } });
$('f_size').addEventListener('change', ()=>{ S.size = parseInt(val('f_size'),10)||60; S.page=1; load(); });

document.querySelectorAll('.chips button').forEach(b=>{
  b.onclick = ()=>{
    const d = b.dataset;
    if(d.days!==undefined){
      if(d.days==='-1'){ $('f_date_from').value=''; $('f_date_to').value=''; }
      else {
        const n = parseInt(d.days,10);
        const to = new Date(); const from = new Date();
        from.setDate(from.getDate() - n);
        $('f_date_from').value = isoDay(from);
        $('f_date_to').value = isoDay(to);
      }
    }
    if(d.final!==undefined){
      if(d.final==='-1'){ $('f_final_min').value=''; $('f_final_max').value=''; }
      else $('f_final_min').value = d.final;
    }
    if(d.score!==undefined){
      if(d.score==='-1'){ $('f_score_min').value=''; $('f_score_max').value=''; }
      else $('f_score_min').value = d.score;
    }
    if(d.conf!==undefined){
      if(d.conf==='-1'){ $('f_conf_min').value=''; $('f_conf_max').value=''; }
      else $('f_conf_min').value = d.conf;
    }
    if(d.box!==undefined){
      if(d.box==='-1'){ $('f_box_min').value=''; $('f_box_max').value=''; }
      else $('f_box_min').value = d.box;
    }
    if(d.iso!==undefined){
      if(d.iso==='-1'){ $('f_iso_min').value=''; $('f_iso_max').value=''; }
      else $('f_iso_min').value = d.iso;
    }
    if(d.head!==undefined){
      if(d.head==='-1'){ $('f_head_min').value=''; $('f_head_max').value=''; }
      else $('f_head_min').value = d.head;
    }
    if(d.arbvote!==undefined){
      $('f_arb_vote').value = (d.arbvote==='-1' ? '' : d.arbvote);
    }
    if(d.arbstab!==undefined){
      $('f_arb_stab_min').value = d.arbstab;
    }
    if(d['has-extra']!==undefined){
      HAS_EXTRA = (d['has-extra']==='-1' ? '' : d['has-extra']);
    }
    if(d['has-extra2']!==undefined){
      HAS_EXTRA2 = (d['has-extra2']==='-1' ? '' : d['has-extra2']);
    }
    if(d.aes!==undefined){
      $('f_aesthetic_min').value = (d.aes==='-1' ? '' : d.aes);
    }
    if(d.aesnorm!==undefined){
      AESNORM = (d.aesnorm==='-1' ? '' : d.aesnorm);
    }
    if(d.bestframe!==undefined){
      BEST_FRAME = (d.bestframe==='-1' ? '' : d.bestframe);
    }
    S.page = 1; load();
  };
});
function isoDay(dt){
  const p = n => String(n).padStart(2,'0');
  return dt.getFullYear()+'-'+p(dt.getMonth()+1)+'-'+p(dt.getDate());
}

$('btn_reset').onclick = ()=>{
  HAS_EXTRA = ''; HAS_EXTRA2 = ''; AESNORM = ''; BEST_FRAME = '';
  FILTERS.forEach(id=>{
    const e = $(id); if(!e) return;
    if(e.tagName==='INPUT') e.value='';
    else if(id==='f_status') e.value='bird';
    else if(id==='f_online') e.value='1';
    else if(id==='f_size') e.value='60';
    else if(id==='f_order') e.value='final';
    else e.selectedIndex = 0;
  });
  S.size = 60; S.page = 1; fillSpecies(); load();
};

$('btn_export').onclick = ()=>{
  const p = params(); p.set('page',1); p.set('size', 100000);
  window.open('/api/export?' + p.toString(), '_blank');
};

/* ---------------- 星标精选（统计 / 筛选 / CSV / PDF 导出） ---------------- */
function smParams(){
  const minStars = parseInt($('sm_min').value, 10) || 1;
  const order = $('sm_order').value || 'stars';
  const per = $('sm_per').value || '2';
  const p = new URLSearchParams();
  p.set('min_stars', String(minStars)); p.set('order', order); p.set('per_page', per);
  return p;
}

async function loadStarStatsInto(){
  const area = $('sm_stats_area');
  if(!area) return;
  area.innerHTML = '<div style="color:var(--fg3);font-size:12px;padding:6px 0">加载统计…</div>';
  try{
    const r = await fetch('/api/star_stats');
    const st = await r.json();
    if(!r.ok || !st.ok) throw new Error(st.msg || ('HTTP '+r.status));
    const c = st.counts || {};
    let dist = '<div class="sm-dist">';
    for(let n=5; n>=1; n--){
      dist += '<div class="sm-dc"><div class="n">'+(c[n]||0)+'</div><div class="k">'+'★'.repeat(n)+'</div></div>';
    }
    dist += '</div>';
    area.innerHTML =
      '<div style="font-size:12px;color:var(--fg2)">在线照片已标星 <b style="color:#e6a100">'+((st.total_starred||0))+'</b> 张（快捷键：大图下按 1-5 打星、0 清除；缩略图卡片可直接点星星）</div>' + dist;
  }catch(e){
    area.innerHTML = '<div style="color:var(--bad);font-size:12px;padding:8px 0">统计加载失败（'+
      esc(e.message || '网络异常')+'），不会按 0 张误报。 <button id="sm_retry_stats">重试</button></div>';
    const rb = $('sm_retry_stats'); if(rb) rb.onclick = loadStarStatsInto;
  }
}

async function openStarModal(){
  $('starmodal').classList.add('show');
  $('starModalBody').innerHTML =
    '<div id="sm_stats_area"></div>'+
    '<div class="sm-form">'+
      '<label>最低星级</label><select id="sm_min"><option value="1">≥1 星（全部星标）</option><option value="2">≥2 星</option><option value="3">≥3 星</option><option value="4">≥4 星</option><option value="5">仅 5 星</option></select>'+
      '<label>排序方式</label><select id="sm_order"><option value="stars">按星级与综合分 ↓</option><option value="species">按物种分组</option><option value="time">按拍摄时间 ↑</option></select>'+
      '<label>PDF 排版</label><select id="sm_per"><option value="2">每页 2 张（A4）</option><option value="1">每页 1 张大幅（A4）</option></select>'+
    '</div>'+
    '<div class="sm-actions">'+
      '<button class="primary" id="star_pdf_go" title="把所选星级的照片生成为 A4 排版 PDF 精选集（最多前 300 张）">导出 PDF 精选集</button>'+
      '<button id="star_preview_go" title="在浏览器新标签页秒开预览 HTML 版星标相册">预览相册</button>'+
    '</div>'+
    '<div class="sm-actions" style="margin-top:8px">'+
      '<button id="star_filter_apply" title="在主列表中只显示所选星级的照片">在主列表筛选</button>'+
      '<button id="star_csv_go" title="导出所选星级的在线照片 CSV 清单（含星级列）">导出 CSV 清单</button>'+
    '</div>'+
    '<div class="sm-note">提示：星级存在数据库 photos.stars 字段中（0=未标，1-5=星级），重启查看器不会丢失，也不会改变照片的 AI 评分。</div>';

  loadStarStatsInto();
  $('starModal_close').onclick = ()=> $('starmodal').classList.remove('show');
  $('starModal_close').style.display = '';
  $('star_filter_apply').onclick = ()=>{
    const m = parseInt($('sm_min').value, 10) || 1;
    $('f_stars').value = m===1 ? 'any' : (m===5 ? '5' : 'ge'+m);
    $('starmodal').classList.remove('show');
    S.page = 1; load();
  };
  $('star_csv_go').onclick = ()=>{
    const p = new URLSearchParams();
    p.set('star_min', $('sm_min').value || '1');
    p.set('online', '1');   // 与弹窗「在线已标星」口径一致，不混入离线照片
    const ord = $('sm_order').value || 'stars';
    p.set('order', ord==='species' ? 'species' : (ord==='time' ? 'time_asc' : 'stars'));
    window.open('/api/export?' + p.toString(), '_blank');
  };
  $('star_preview_go').onclick = ()=>{
    window.open('/starred_album.html?' + smParams().toString(), '_blank');
  };
  $('star_pdf_go').onclick = async ()=>{
    const btn = $('star_pdf_go');
    const old = btn.textContent;
    btn.disabled = true; btn.textContent = '正在生成 PDF（解码原图中）…';
    try{
      const r = await fetch('/api/starred.pdf?' + smParams().toString());
      const ct = (r.headers.get('Content-Type') || '').toLowerCase();
      if(!r.ok || ct.indexOf('application/pdf') === -1){
        let msg = '生成失败';
        try { const j = await r.json(); msg = j.msg || msg; } catch(e){}
        toast(msg); btn.disabled = false; btn.textContent = old; return;
      }
      const blob = await r.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = '星标精选集.pdf';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(()=>URL.revokeObjectURL(url), 30000);
      toast('PDF 精选集已生成并开始下载（'+(blob.size/1048576).toFixed(1)+' MB）');
    }catch(e){
      toast('生成 PDF 出错：' + (e.message || e));
    }
    btn.disabled = false; btn.textContent = old;
  };
}
$('btn_star').onclick = openStarModal;
$('starmodal').addEventListener('click', e=>{ if(e.target.id==='starmodal') $('starmodal').classList.remove('show'); });

/* ---------------- 主题 ---------------- */
const THEME_KEY = 'birdlib.theme';
function setTheme(t){
  if(!['dark','light','gray'].includes(t)) t = 'dark';
  document.documentElement.setAttribute('data-theme', t === 'dark' ? '' : t);
  document.querySelectorAll('#theme_box button').forEach(b=>{
    b.classList.toggle('on', b.dataset.theme === t);
  });
  try { localStorage.setItem(THEME_KEY, t); } catch(e){}
  S.theme = t;
  // 主题切换后图片自适应尺寸可能变，重算一次
  if(S.cur >= 0 && $('lb').classList.contains('show')) setTimeout(fitImage, 30);
}

/* ---------------- 知识库 ---------------- */
let KN = {items:[], cur:null};

async function openKnow(species){
  $('know').classList.add('show');
  if(!KN.items.length){
    const d = await (await fetch('/api/knowledge')).json();
    if(!d.ok){
      $('knowList').innerHTML = '<div class="empty2">'+esc(d.msg||'知识库为空')+'</div>';
      $('knowDetail').innerHTML = '<div class="empty2">先运行 <code>python knowledge_build.py</code> 建立知识库</div>';
      return;
    }
    KN.items = d.items || [];
    $('know_sub').textContent = d.n_species + ' 个物种 · ' + d.n_cases + ' 条案例';
    renderKnowList();
  }
  if(species) loadKnowDetail(species);
  else if(KN.items.length) loadKnowDetail(KN.items[0].species_zh);
}

function renderKnowList(){
  const q = (val('know_q')||'').toLowerCase();
  const list = KN.items.filter(x =>
    !q || x.species_zh.toLowerCase().includes(q) || (x.scientific||'').toLowerCase().includes(q));
  if(!list.length){ $('knowList').innerHTML = '<div class="empty2">无匹配</div>'; return; }
  $('knowList').innerHTML = list.map(x=>{
    const on = (KN.cur === x.species_zh) ? ' on' : '';
    return '<div class="ki'+on+'" data-sp="'+esc(x.species_zh)+'">'+
      '<div class="n">'+esc(x.species_zh)+'</div>'+
      '<div class="s">'+esc(x.scientific||'')+'</div>'+
      '<div class="m">'+x.n_cases+' 例 · '+x.n_groups+' 组 · 置信 '+
        (x.avg_conf!=null?(x.avg_conf*100).toFixed(0)+'%':'—')+
        (x.avg_stab!=null?' · 自洽 '+(x.avg_stab*100).toFixed(0)+'%':'')+'</div></div>';
  }).join('');
}

async function loadKnowDetail(sp){
  KN.cur = sp;
  renderKnowList();
  const d = await (await fetch('/api/knowledge?species='+encodeURIComponent(sp))).json();
  if(!d.ok){ $('knowDetail').innerHTML = '<div class="empty2">'+esc(d.msg||'无数据')+'</div>'; return; }
  const it = d.item;
  let h = '<h2>'+esc(it.species_zh)+'</h2>'+
    '<div class="sci">'+esc(it.scientific||'')+(it.species_en?' · '+esc(it.species_en):'')+'</div>'+
    '<div style="color:var(--fg2)">'+it.n_cases+' 条案例 / '+it.n_groups+' 组 · 平均置信 '+
      (it.avg_conf!=null?(it.avg_conf*100).toFixed(1)+'%':'—')+
      ' · 平均自洽 '+(it.avg_stab!=null?(it.avg_stab*100).toFixed(0)+'%':'—')+'</div>';

  if(d.features && d.features.length){
    const mx = Math.max(...d.features.map(f=>f.n));
    h += '<h3>鉴别要点（按支持次数）</h3>';
    h += d.features.map(f=>'<div class="frow"><span class="fname">'+esc(f.feature)+'</span>'+
      '<span class="fbar"><i style="width:'+Math.round(f.n/mx*100)+'%"></i></span>'+
      '<span class="fn">'+f.n+'×</span></div>').join('');
  }

  if(it.confusable && it.confusable.length){
    h += '<h3>易混种（AI 主动列出的备选）</h3><div>'+
      it.confusable.map(x=>'<span class="pill">'+esc(x.species)+' ×'+x.n+'</span>').join('')+'</div>';
  }

  if(d.cases && d.cases.length){
    h += '<h3>案例（'+d.cases.length+' 条，可直接人工核对）</h3>';
    const vm = {correct:'纠正', confirm:'确认', unsure:'存疑', new:'新增'};
    h += d.cases.map(c=>{
      let f = [];
      try { f = c.features || []; } catch(e){}
      let al = [];
      try { al = c.alternatives || []; } catch(e){}
      return '<div class="case"><div class="ch">'+
        '<span class="csp">'+esc(c.species_zh)+'</span>'+
        '<span class="cbadge '+(c.verdict||'')+'">'+esc(vm[c.verdict]||c.verdict||'')+'</span>'+
        '<span style="color:var(--fg3);font-size:11px">G'+c.group_id+
        ' · 置信 '+(c.confidence!=null?(c.confidence*100).toFixed(0)+'%':'—')+
        ' · '+esc((c.created_at||'').slice(0,16))+'</span></div>'+
        (c.reason?'<div class="creason">'+esc(c.reason)+'</div>':'')+
        (f.length?'<div class="creason" style="color:var(--fg3)">'+
          f.map(x=>'<span class="pill">'+esc(x)+'</span>').join('')+'</div>':'')+
        (al.length?'<div class="cprev">易混：'+al.map(x=>esc(x.species_zh)+' '+
          ((x.confidence||0)*100).toFixed(0)+'%').join('、')+'</div>':'')+
        (c.prev_bt&&c.prev_bt!==c.species_zh?'<div class="cprev">原 BirdTrace 判为 '+
          esc(c.prev_bt)+' → AI 纠正</div>':'')+
        '</div>';
    }).join('');
  }
  $('knowDetail').innerHTML = h;
  $('knowDetail').scrollTop = 0;
}

$('btn_know').onclick = ()=>openKnow();
$('know_close').onclick = ()=>{ $('know').classList.remove('show'); };
$('know_q').addEventListener('input', renderKnowList);
$('know').addEventListener('click', e=>{ if(e.target.id==='know') $('know').classList.remove('show'); });
// 事件委托：物种列表点击 + 大图里「查看知识库」按钮
$('knowList').addEventListener('click', e=>{
  const ki = e.target.closest('.ki');
  if(ki && ki.dataset.sp) loadKnowDetail(ki.dataset.sp);
});
document.addEventListener('click', e=>{
  const btn = e.target.closest('[data-know]');
  if(btn && btn.dataset.know) openKnow(btn.dataset.know);
});

/* ---------------- 物种相册 ---------------- */
let ALBUM = {items:[], model:''};

async function openAlbum(){
  $('album').classList.add('show');
  const model = val('f_model') || 'arb';
  const d = await (await fetch('/api/species?model='+encodeURIComponent(model))).json();
  if(!d.ok){ $('albumGrid').innerHTML = '<div class="empty2">无数据</div>'; return; }
  ALBUM.items = d.items || [];
  ALBUM.model = d.model;
  $('album_sub').textContent = d.n_species + ' 个物种 · ' + d.total + ' 张 · 按「'+
    ({arb:'AI裁决',ens:'融合',bt:'BirdTrace',alt:'373',ai:'b32',l14:'l14',final:'旧结论'}[d.model]||d.model)+'」';
  renderAlbum();
}

function renderAlbum(){
  const q = (val('album_q')||'').toLowerCase();
  const list = ALBUM.items.filter(x =>
    !q || x.species.toLowerCase().includes(q) ||
    (x.sp||'').toLowerCase().includes(q));
  if(!list.length){ $('albumGrid').innerHTML = '<div class="empty2">无匹配物种</div>'; return; }
  $('albumGrid').innerHTML = list.map(x=>{
    const img = x.cover_id
      ? '<img loading="lazy" src="/thumb/'+x.cover_id+'">'
      : '<div style="aspect-ratio:4/3;background:var(--imgbg)"></div>';
    return '<div class="spcard" data-sp="'+esc(x.species)+'">'+img+
      '<div class="info"><div class="nm">'+esc(x.species)+'</div>'+
      '<div class="st">'+x.n+' 张 · '+x.g+' 组'+
        (x.aes?' · 美学'+Math.round(x.aes):'')+'</div>'+
      '<div class="st">最高分 '+(x.best_final!=null?Math.round(x.best_final):(x.best!=null?Math.round(x.best):'—'))+
        ' · 置信 '+(x.ap!=null?Math.round(x.ap*100)+'%':'—')+'</div></div></div>';
  }).join('');
}

$('albumGrid').addEventListener('click', e=>{
  const card = e.target.closest('.spcard');
  if(!card || !card.dataset.sp) return;
  const sp = card.dataset.sp;
  $('album').classList.remove('show');
  const sel = $('f_species');
  const opt = [...sel.options].find(o=>o.value===sp);
  if(opt){ sel.value = sp; S.page=1; load(); toast('已筛选：'+sp); }
  else { toast('该物种不在当前模型下拉里，请切换模型'); }
});
$('btn_album').onclick = openAlbum;
$('album_close').onclick = ()=>{ $('album').classList.remove('show'); };
$('album_q').addEventListener('input', renderAlbum);
$('album').addEventListener('click', e=>{ if(e.target.id==='album') $('album').classList.remove('show'); });

/* ---------------- 统计报表 ---------------- */
function rbox(title, arr, total){
  if(!arr || !arr.length) return '';
  const mx = Math.max(...arr.map(x=>x[1])) || 1;
  const sum = total || arr.reduce((a,x)=>a+x[1],0);
  return '<div class="rbox"><h3>'+esc(title)+'</h3>'+
    arr.map(([k,n])=>
      '<div class="rbar"><span class="n">'+esc(k==null?'(空)':k)+'</span>'+
      '<span class="t"><i style="width:'+Math.round(n/mx*100)+'%"></i></span>'+
      '<span class="v">'+n+'</span></div>').join('')+'</div>';
}

async function openReport(){
  $('report').classList.add('show');
  $('reportBody').innerHTML = '<div class="empty2">加载中…</div>';
  const d = await (await fetch('/api/report')).json();
  const s = d.summary || {};
  $('report_sub').textContent = s.bird + ' 张有鸟 · ' + s.species + ' 物种 · ' + s.groups + ' 组';
  let h = '<div class="rsum">';
  const tiles = [
    ['照片总数', s.total], ['在线', s.online], ['有鸟', s.bird],
    ['连拍组', s.groups], ['物种数', s.species],
    ['AI 裁决组', s.arb_groups], ['七维判断', s.n_extra],
    ['生态美学', s.n_extra2], ['知识物种', s.n_knowledge],
  ];
  for(const [l,v] of tiles){
    h += '<div class="k"><div class="v">'+(v==null?'—':v)+'</div><div class="l">'+esc(l)+'</div></div>';
  }
  h += '</div><div class="rgrid">';
  h += rbox('物种 Top30', d.species, s.bird);
  h += rbox('保护级别', d.protect);
  h += rbox('居留型', d.resident);
  h += rbox('少见度', d.rarity);
  h += rbox('年龄', d.age);
  h += rbox('性别', d.sex);
  h += rbox('姿态', d.pose);
  h += rbox('生境', d.habitat);
  h += rbox('可辨识度', d.quality);
  h += rbox('光线', d.light);
  h += rbox('构图', d.comp);
  h += rbox('环境', d.env);
  h += rbox('羽色类别', d.plumage_cat);
  h += rbox('动作（飞版）', d.action);
  h += rbox('综合分 v2 分布（细项后置）', d.final_score_hist || d.score_hist);
  h += rbox('旧技术分 v1 分布', d.score_hist);
  h += rbox('美学分分布', d.aesthetic_hist);
  h += '</div>';
  $('reportBody').innerHTML = h;
}
$('btn_report').onclick = openReport;
$('report_close').onclick = ()=>{ $('report').classList.remove('show'); };
$('report').addEventListener('click', e=>{ if(e.target.id==='report') $('report').classList.remove('show'); });

/* ---------------- 物种拍摄时间表（v3.6 新增） ---------------- */
let CAL = null;
let CAL_STATE = {tab:'species', q:'', onlyBird:true};
const CAL_WD = ['周日','周一','周二','周三','周四','周五','周六'];
function calFmt(n){ return (n==null) ? '—' : Number(n).toLocaleString('zh-CN'); }
function calWeekday(d){
  const x = new Date(d + 'T00:00:00');
  return isNaN(x.getTime()) ? '' : CAL_WD[x.getDay()];
}

async function openCalendar(){
  $('calendar').classList.add('show');
  $('calendarBody').innerHTML = '<div class="cal-none">加载中…</div>';
  try {
    const r = await fetch('/api/calendar', {cache:'no-store'});
    const d = await r.json();
    if(!d.ok) throw new Error(d.msg || '加载失败');
    CAL = d;
    CAL_STATE.q = '';
    $('cal_q').value = '';
    renderCalendar();
  } catch(e){
    $('calendarBody').innerHTML = '<div class="cal-err">加载失败：' + esc(e.message || e) + '</div>';
  }
}

function renderCalendar(){
  if(!CAL) return;
  const d = CAL, s = d.summary;
  $('calendar_sub').textContent = s.n_species + ' 物种 · ' + calFmt(s.valid_photos) + ' 张有效物种 · ' +
    s.n_valid_dates + ' 个有效日期 · ' + calFmt(s.bird_photos) + ' 张有鸟 / ' + s.n_bird_dates + ' 天';
  document.querySelectorAll('.cal-tabs button').forEach(b=>{
    b.classList.toggle('on', b.dataset.calTab === CAL_STATE.tab);
  });
  $('cal_q').placeholder = CAL_STATE.tab === 'species' ? '搜索物种名' : '搜索物种 / 日期';
  if(CAL_STATE.tab === 'species') renderCalendarSpecies(d);
  else renderCalendarDates(d);
}

function renderCalendarSpecies(d){
  const q = (CAL_STATE.q || '').trim().toLowerCase();
  const rows = d.species.filter(x => !q || x.name.toLowerCase().includes(q));
  if(!rows.length){
    $('calendarBody').innerHTML = '<div class="cal-none">没有匹配的物种。换个关键词试试。</div>';
    $('calHint').textContent = '显示 0 / ' + d.species.length + ' 个物种';
    return;
  }
  const dates = d.dates;
  const maxCell = Math.max(1, ...d.species.flatMap(x => x.counts));
  let h = '<div class="cal-scroll"><table class="cal-matrix"><thead><tr>' +
    '<th class="sp">物种</th><th>总张数</th><th>拍摄<br>天数</th><th>首拍</th><th>末拍</th>' +
    dates.map(x => '<th><a href="#" class="cal-date-link" data-cal-date="'+esc(x)+'" title="筛选 '+esc(x)+' 的有鸟照片">'+esc(x)+'</a></th>').join('') +
    '</tr></thead><tbody>';
  rows.forEach(sp=>{
    const cells = sp.counts.map((v,i)=>{
      const dt = dates[i];
      if(!v) return '<td class="cell zero" title="'+esc(sp.name)+' · '+esc(dt)+' · 0 张">·</td>';
      const t = 0.14 + 0.82 * Math.pow(v / maxCell, 0.55);
      const fg = t > 0.55 ? '#fff' : 'var(--fg)';
      return '<td class="cell has" style="background:rgba(61,126,255,'+(t*0.9).toFixed(3)+');color:'+fg+'" ' +
        'data-cal-sp="'+esc(sp.name)+'" data-cal-date="'+esc(dt)+'" ' +
        'title="'+esc(sp.name)+' · '+esc(dt)+' · '+calFmt(v)+' 张（点击筛选）">'+v+'</td>';
    }).join('');
    h += '<tr><td class="sp"><a href="#" data-cal-sp="'+esc(sp.name)+'" title="筛选该物种全部照片">'+esc(sp.name)+'</a></td>' +
      '<td class="tot">'+calFmt(sp.total)+'</td><td>'+sp.n_dates+'</td>' +
      '<td class="cal-date">'+esc(sp.first||'')+'</td><td class="cal-date">'+esc(sp.last||'')+'</td>' + cells + '</tr>';
  });
  const totals = dates.map((_,i)=> d.species.reduce((a,sp)=>a+sp.counts[i], 0));
  h += '</tbody><tfoot><tr><td class="sp">合计</td><td>'+calFmt(d.summary.valid_photos)+'</td><td>'+dates.length+'</td>' +
    '<td class="cal-date">'+esc(dates[0]||'')+'</td><td class="cal-date">'+esc(dates[dates.length-1]||'')+'</td>' +
    totals.map(v=>'<td>'+calFmt(v)+'</td>').join('') + '</tr></tfoot></table></div>' +
    '<div class="cal-legend"><span>照片张数</span><span>少</span><span class="grad"></span><span>多</span>' +
    '<span style="margin-left:8px">点格子→主界面筛选该物种当天照片；点物种/日期→按物种/日期筛选</span></div>';
  $('calendarBody').innerHTML = h;
  $('calHint').textContent = '显示 ' + rows.length + ' / ' + d.species.length + ' 个物种 · ' + dates.length + ' 个有效物种日期 · 张数=照片';
}

function renderCalendarDates(d){
  const q = (CAL_STATE.q || '').trim().toLowerCase();
  let rows = d.by_date.slice();
  if(CAL_STATE.onlyBird) rows = rows.filter(x => x.birds > 0);
  if(q){
    rows = rows.map(dd=>{
      const hitDate = dd.date.toLowerCase().includes(q) || calWeekday(dd.date).includes(q);
      const hitSpecies = dd.species.filter(x => x.name.toLowerCase().includes(q));
      if(!hitDate && !hitSpecies.length) return null;
      const cp = Object.assign({}, dd);
      cp.species = hitDate ? dd.species : hitSpecies;
      return cp;
    }).filter(Boolean);
  }
  if(!rows.length){
    $('calendarBody').innerHTML = '<div class="cal-none">没有匹配的日期或物种。' +
      (CAL_STATE.onlyBird ? '可取消「隐藏无有鸟照片的日期」看看无鸟的拍摄日。' : '') + '</div>';
    $('calHint').textContent = '显示 0 / ' + d.by_date.length + ' 个拍摄日';
    return;
  }
  const h = '<div class="cal-days">' + rows.map(dd=>{
    const chips = dd.species.map(sp=>'<button class="cal-chip" data-cal-sp="'+esc(sp.name)+'" data-cal-date="'+esc(dd.date)+'" ' +
      'title="筛选 '+esc(sp.name)+' 在 '+esc(dd.date)+' 的照片"><b>'+esc(sp.name)+'</b><i>'+calFmt(sp.count)+'</i></button>').join('');
    const unknown = dd.unresolved > 0 ? '<span class="cal-chip unknown" title="有鸟但无法判断物种，不计入物种数"><b>无法判断</b><i>'+calFmt(dd.unresolved)+'</i></span>' : '';
    const none = (!dd.species.length && !dd.unresolved) ? '<span class="cal-empty">—（无有鸟照片）</span>'
               : (!dd.species.length ? '<span class="cal-empty">仅无法判断，未识别到物种</span>' : '');
    return '<section class="cal-day'+(dd.birds?'':' nobird')+'"><div class="cal-dayhead">' +
      '<button class="cal-date-btn" data-cal-date="'+esc(dd.date)+'" title="筛选这一天全部有鸟照片">'+esc(dd.date)+'</button>' +
      '<span class="cal-wd">'+calWeekday(dd.date)+'</span>' +
      '<span class="cal-nums"><b>'+calFmt(dd.valid)+'</b> 张有效物种 · <b>'+dd.n_species+'</b> 种' +
      '<span class="muted">有鸟 '+calFmt(dd.birds)+' 张 · 无法判断 '+calFmt(dd.unresolved)+' 张 · 当天在线 '+calFmt(dd.photos)+' 张</span></span></div>' +
      '<div class="cal-chips">'+chips+unknown+none+'</div></section>';
  }).join('') + '</div>';
  $('calendarBody').innerHTML = h;
  $('calHint').textContent = '显示 ' + rows.length + ' / ' + d.by_date.length + ' 个拍摄日 · 张数为照片数';
}

function resetMainFiltersForCalendar(){
  HAS_EXTRA = ''; HAS_EXTRA2 = ''; AESNORM = ''; BEST_FRAME = '';
  FILTERS.forEach(id=>{
    const e = $(id); if(!e) return;
    if(e.tagName === 'INPUT') e.value = '';
    else if(id === 'f_status') e.value = 'bird';
    else if(id === 'f_online') e.value = '1';
    else if(id === 'f_size') e.value = '60';
    else if(id === 'f_order') e.value = 'score';
    else e.selectedIndex = 0;
  });
  S.size = 60; S.page = 1;
}

function applyCalendarFilter(species, date){
  resetMainFiltersForCalendar();
  $('f_model').value = 'arb';
  fillSpecies();
  if(species) $('f_species').value = species;
  if(date){ $('f_date_from').value = date; $('f_date_to').value = date; }
  $('f_status').value = 'bird';
  $('f_online').value = '1';
  $('calendar').classList.remove('show');
  $('content').scrollTop = 0;
  load();
  const parts = [];
  if(species) parts.push(species);
  if(date) parts.push(date);
  toast('已筛选：' + (parts.length ? parts.join(' · ') : '有鸟照片'));
}

document.querySelectorAll('.cal-tabs button').forEach(b=>{
  b.onclick = ()=>{
    CAL_STATE.tab = b.dataset.calTab;
    CAL_STATE.q = '';
    $('cal_q').value = '';
    renderCalendar();
  };
});
$('cal_q').addEventListener('input', function(){ CAL_STATE.q = this.value || ''; renderCalendar(); });
$('cal_only_bird').addEventListener('change', function(){ CAL_STATE.onlyBird = this.checked; renderCalendar(); });
$('calendarBody').addEventListener('click', function(e){
  const a = e.target.closest('[data-cal-sp],[data-cal-date]');
  if(!a) return;
  // 未知物种徽章不可点击，避免把「无法判断」当成物种筛选
  if(a.classList.contains('unknown')) return;
  e.preventDefault();
  applyCalendarFilter(a.dataset.calSp || null, a.dataset.calDate || null);
});
$('btn_calendar').onclick = openCalendar;
$('calendar_close').onclick = ()=>{ $('calendar').classList.remove('show'); };
$('calendar').addEventListener('click', e=>{ if(e.target.id === 'calendar') $('calendar').classList.remove('show'); });
$('cal_csv_species').onclick = ()=>{ window.open('/api/calendar.csv?kind=matrix', '_blank'); };
$('cal_csv_date').onclick = ()=>{ window.open('/api/calendar.csv?kind=date_detail', '_blank'); };
$('cal_xlsx').onclick = ()=>{ window.location.href = '/api/calendar.xlsx'; };
$('cal_open').onclick = ()=>{ window.open('/api/calendar.html', '_blank'); };

/* ---------------- 启动 ---------------- */
(async ()=>{
  let saved = 'dark';
  try { saved = localStorage.getItem(THEME_KEY) || 'dark'; } catch(e){}
  setTheme(saved);
  document.querySelectorAll('#theme_box button').forEach(b=>{
    b.onclick = () => setTheme(b.dataset.theme);
  });
  // 首屏不再串行 await meta 后才 load：先发起列表+批量缩略图，meta 并行到达后只填物种下拉与左上角信息
  S.size = 60;
  const listP = load();
  fetch('/api/meta').then(r=>r.json()).then(m=>{
    S.meta = m;
    $('dbinfo').innerHTML = esc(m.db) + ' · 库内 ' + m.total_all + ' 张 · 有鸟 ' + m.total_bird +
      ' 张 · ' + m.n_dates + ' 个拍摄日<br>AI 裁决 ' + (m.n_arb_grp||0) + ' 组 / ' + (m.n_arb||0) +
      ' 张 · 七维 ' + (m.n_extra||0) + ' · 生态美学 ' + (m.n_extra2||0) +
      (m.aes_avg!=null ? ' (均分'+m.aes_avg+')' : '');
    fillSpecies();
  }).catch(()=>{});
  await listP;
})();

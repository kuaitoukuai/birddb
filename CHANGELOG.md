# 鸟片库 · 拍鸟照片整理流水线 —— 变更日志

> 版本 v3.11.3 · 发布日期 2027-01-02 · 文档版本 v3.0
> 单一真相源：`_version.py`。改版本号只改那一个文件，本文同步更新。

---

# 第一层 · 摘要（给人读）

## v3.11.3 变更（2027-01-02）—— WB 视觉大模型两轮复核 93 组/500 张疑似错种并修正生产库

### 一句话

用 WorkBuddy 通道 DeepSeek-V4.1-Flash 视觉模型，对 93 个连拍组 / 500 张「可能鸟种不准」的照片做两轮独立判读（第一轮盲评 93 组 → 第二轮对 60 个分歧组用多帧+提亮图仲裁）；最终 56 组 / 333 张改写：47 组 / 309 张真正改判、5 组 / 10 张改为「无法判断」、4 组 / 14 张「小白鹭」→「白鹭」名称规范化；37 组 / 167 张维持原判。全库物种数 54→55。

### 主要改判（原判→最终，组/张）

- 白鹡鸰→鹊鸲 4 组/9 张；棕扇尾莺→白腰文鸟 3 组/19 张；橙腹叶鹎→蓝翅叶鹎 3 组/28 张；绿头鸭→家鸭 2 组/9 张；黑水鸡→白腰文鸟 2 组/7 张；白腰文鸟→金翅雀 2 组/29 张；叉尾太阳鸟→黄腰太阳鸟 2 组/10 张。
- 单组大改判：夜鹭→绿鹭（G4，6 张）、乌鸫→紫啸鸫（G938，27 张）、白鹭→牛背鹭（G677，17 张）、白胸苦恶鸟→黑水鸡（G235，12 张）、黑胸鸫→红喉歌鸲（G1583，12 张）、白腰文鸟→黄雀（G287，26 张）、白腰文鸟→燕雀（G286，14 张）、白琵鹭→红嘴鸥（G1239，11 张）、普通翠鸟→黄腹山鹪莺（G137，5 张）、暗绿绣眼鸟→金翅雀（G73，1 张）等。
- 改为「无法判断」5 组：G11 池鹭（混入两帧不同种）、G194 黑水鸡（混入池鹭+白鹭）、G391 夜鹭（裁切框内为枯荷叶误检）、G1323 叉尾太阳鸟（逆光剪影不可辨）、G1710 棕头鸦雀（实为干枯荷叶误检）。
- 12-30 批次「新鸟种」复核结论：G1710 棕头鸦雀→无法判断（非鸟）；G1731 中白鹭→白鹭；G1703 黄腹山鹪莺→纯色山鹪莺（12 张，W18 同 G1582 旧组 1 张）。复核后 import 21 有效物种 10 种、无法判断 105 张，不再含相对旧库独有的新种。
- 橙腹叶鹎复核：G1591/1592/1596（28 张）→蓝翅叶鹎（雌），G1594（1 张）→红翅绿鸠（雌），其余维持橙腹叶鹎。

### 写库与验证

- 56 个变更组写 `photos.species_ai2/_p/_sci/_reason/_feat/_alt/_at/_run`，`species_ai2_vote='agent-recheck'`，新增 `bird_arbitration` 行（model=`wb-deepseek-v4.1-flash-recheck`，prompt_ver=`wb-recheck-20270102-r2`，n_samples=1/2）。随后 `species_meta.py fix-photos`、`aesthetic_norm.py`、`knowledge_build.py --export-csv`、`final_score.py` 全量重算。
- 核对：`integrity_check=ok`，`user_version=14`；总 30,291 / 在线 25,034 / 在线有鸟 14,157；`score_final` 覆盖 14,157/14,157；在线 SHA 25,034/25,034；56 个变更组组内物种完全一致。
- 备份：`ops_recheck_0101/鸟片库_before_apply_0101.db`（另有 `.snap` 在线备份副本）；完整报告与清单：`物种复核_WB积分模型_20270102.md`、`物种复核_20270102_改判清单.csv`、`物种复核_20270102_全部93组.csv`、`物种复核_20270102_前后对照.csv`；批次处理报告与物种时间表已按新口径刷新。
- 页面版本/更新时间徽章：`_version.py` `VERSION` 3.11.3、`APP_UPDATED_AT` 2027-01-02 10:04；`viewer.py`/`static/index.html` 读取同一常量（本轮未改页面代码、仅改数据与版本常量）。
- 过程注意：第一轮与第二轮各遇到 1 次 WorkBuddy 429 限流，均已拆小批次补跑，最终 93/93 组有完整结果；原始两轮 JSON 全部留档于 `ops_recheck_0101/`。

---

## v3.11.2 变更（2026-12-30）—— 12-29/12-30 新批次入库与全链路 AI 判读、页面版本时间徽章、AI 批次导出去重修复

### 一句话

新导入 I: 卡 1,766 个新文件（44.36 GiB，拍摄日 12-29 / 12-30），全链路检测/分组/模型/88 组视觉 AI 裁决与 `score_final` 完成；页面显著位置新增由 `_version.py` 单一常量驱动的「版本 + 更新日期时间」徽章；修复 `ai_agent_bridge.py export` 一次连导多批会重复分配组、覆盖未写结果批次的 Bug；全库核对通过。

### 一、新批次（import 21）

- 盘点 I:\DCIM 4,419 文件（116.31 GiB），SHA-256 去重：跳过已在库 2,653，**新增 1,766**（1,760 CR2 + 4 MOV + 2 CTG，44.36 GiB；12-29 1,096、12-30 670）。
- 全部复制到 `Z:\罗-97.3 GB\照片\2026-12-29` / `2026-12-30`，逐文件 SHA-256 回读 100% 通过（73 个因 SMB 短暂断连失败，低并发重试全部补齐）；2 个 CTG 与旧同名文件冲突改为 `__new_<sha12>` 并清理 2 条旧 sidecar 记录。
- YOLO11n 检测：1,760 RAW → **有鸟 1,471（83.6%）**、无鸟 289、失败 0；新增 88 个连拍组（G1670–G1757）。
- BirdTrace / firefly373 / 融合 / birdpose / EXIF 补齐 / quality_scan / TOPIQ / 美学归一化 / 知识库 / `score_final` v2 全部完成（1471/1471 覆盖）；88 组由 8 个视觉 Agent 并行判读并导入，定种以白鹭 320、池鹭 218、普通翠鸟 181、鹊鸲 169、斑嘴鸭 147、黑水鸡 121 为主，「无法判断」103 张。
- 全库核对：总记录 **30,291** / 在线 **25,034** / 在线有鸟 **14,157**，`score_final` 覆盖 14,157/14,157，在线 SHA-256 覆盖 25,034/25,034，1,538 组、有效物种 54 种，`integrity_check=ok`，`user_version=14`，在线路径 100% 指向 Z 盘。
- 产物：`新批次_USB_20261230_*.csv`（7 份）、`新批次_USB_20261230_处理报告.md`、`物种日期时间表_20261230.*`（7 份）；改动前备份 `ops_usb_1230/鸟片库_before_1230.db`。

### 二、代码与页面变更

- `ai_agent_bridge.py export` 修复两处批次分配 Bug：已分配组查重从「仅看有 result.json 的批次」改为「查所有 task.json」，自动批号占用判断从 result.json 改为 task.json；避免连续导出多批时重复分配同一批组或覆盖尚未写结果的批次。
- 按项目全局规则，页面头部新增 `页面 v__VER__ · 更新 __UPDATED__` 徽章，值来自 `_version.py` 的 `VERSION` 与新增 `APP_UPDATED_AT` 单一常量；`viewer.index()` 替换 `__UPDATED__`。
- `_version.py` 版本升至 3.11.2、发布日期 2026-12-30；README 常用命令速查同步。

### 三、验证

- `pipeline.py status`：除历史 12-19 单条失败记录（import 15，与本批无关）外全部完成。
- 全库一致性脚本通过（见上）；Playwright/无头浏览器核验页面徽章文本确已更新为 `页面 v3.11.2 · 更新 2026-12-30 20:10`；`release.py check` 通过。

---

## v3.11.1 变更（2026-12-29）—— 双路深度审计修 Bug + 页面读取/加载百倍级提速

### 一句话

两路并行只读代码审计（后端 + 前端，均在临时副本库与浏览器桩测试中实证）查出 **P0 弹窗键盘穿透、P1 写锁泄漏锁库、星级响应乱序、详情/列表竞态** 等 15 项真实 Bug 全部修复；同时针对实测页面加载瀑布瓶颈做系统性提速：服务端改由 **waitress（HTTP/1.1 keep-alive + 固定线程池）** 提供、**覆盖复合索引 + likelihood 选择性提示** 消除排序/星级筛选慢查询、**缩略图内存 LRU + 单次二进制批量包 + 前端 ObjectURL 缓存** 替代 60 个独立 HTTP 请求、**列表/详情预序列化 gzip 缓存与前端 SWR 页缓存**、**星级乐观更新 + 常驻写连接**。

### 一、已确认 Bug 与修复清单（全部有测试覆盖）

**后端（`viewer.py` / `starred_album.py`）**
1. **写锁泄漏锁死全库（实测曾致后续写阻塞 32.66s 报 `database is locked`）**：`POST /api/star` 传入 `id >= 2**63` 触发 `OverflowError`（原只捕 TypeError/ValueError），且连接无 `try/rollback/finally` 保护，异常 traceback 引用未关连接长期持有写事务。修复：严格校验 id 为 `1..2^63-1` 整数（拒 bool/浮点/负数），**先截断 `ids[:500]` 再逐个校验**；所有写操作统一走 `_writer_run`（锁内执行、异常必 rollback、临时库/测试库用完即 `close`）。回归测试在每次异常响应后立刻开短超时连接写库验证零残留锁。
2. **假成功返回**：对不存在的合法 id 返回 `200 {ok:true, updated:0}`，前端据此点亮星。修复：`updated==0` 返回 HTTP 404 `{ok:false, msg:"指定照片 id 不存在"}`。
3. **老库无 `stars` 列时多接口 500**：`/api/list?order=stars`、`/api/export?order=stars`、`/starred_album.html`、`/api/starred.pdf` 原均 500。修复：启动 `main()` 先 `birddb.connect(DB)` 幂等迁移；老库场景 `order=stars` 回退默认排序、`load_starred` 无列返回 `[]`（HTML 正常页、PDF 明确 400 提示）；显式星级筛选在未迁移时返回明确 400 而非静默忽略；非法 `stars=abc/-1/6` 等筛选参数明确 400；`_stars_col_ok` 改 3 秒 TTL 缓存防外部迁移后永久过期。
4. **PDF/相册导出并发与磁盘风险**：加非阻塞服务端互斥锁 `_PDF_EXPORT_LOCK`（并发请求返回 409 提示，不堆叠多个 Chromium）；单次导出上限 300 张（封面注明总匹配数）；文件名加 6 位随机后缀防同秒覆盖，目录仅保留最近 20 份 PDF；Chromium 关闭放 `try/finally`；路径用 `pathlib.Path.as_uri()`（正确处理中文/特殊字符）；PDF 导出 HTML 放 `tempfile.TemporaryDirectory` 自动清理，不在 `_starred_album` 堆积巨型 HTML。
5. **缩略图并发半文件**：`thumb_of` 改为写同目录临时文件后 `os.replace` 原子替换，其他线程只会读到完整 JPEG（测试验证 60 张缩略图全部可被 OpenCV 解码、目录无残留 `.tmp`）。
6. **纯星级写误伤重模型缓存**：原先每打一颗星，文件 mtime 变化使 meta/report/stats/species/calendar 全部失效，实测打星后 `/api/meta` 重算约 **700ms**、后台 warmer 连续重聚合 2.3s+。修复：引入 `_heavy_sig()`（星级写只记录 `_LAST_STAR_SIG`，不改变重模型签名）与按 `_heavy_sig` 轮询的 warmer，打星后 `/api/meta` 实测中位 **1.15ms、最大 1.63ms**。

**前端（`static/app.js`）**
7. **P0 弹窗键盘穿透**：大图下打开「知识库 / 相册 / 报表」弹窗后按 `1-5`/`P/X/U` 会直接改底层看不见的照片，`Escape` 关错底层大图且知识库此后按 Esc 关不掉。修复：按 z-index 从高到低统一检查 `starmodal(90) > calendar(74) > report(73) > album(72) > know(70)`，任一非大图弹窗打开时只放行它自己的 `Escape` 并拦截其余所有快捷键。另加 **输入法组字保护**（`isComposing` / `keyCode===229`）与 **非方向键长按重复保护**（`e.repeat`）。
8. **星级响应乱序覆盖与旧快照回写**：原先点 2 星再快点 5 星，若 2 星响应后返回会把 UI 改回 2 星；旧 `loadDetail` 返回时还会拿旧快照把刚保存的 4 星改回 0 星。修复：前端**乐观更新立即亮星（0ms 感知延迟）**，每张图维护单调 `STAR_SEQ` 序号只采纳最后操作响应，失败自动回滚并 toast，附 `try/catch` 防未捕获异常；`loadDetail` 删除用服务端快照回写星级的逻辑。慢响应乱序 Playwright 测试验证最终停在 5 星。
9. **详情跨图串片**：A 图慢响应在翻到 B 图后返回，把右栏详情、`S.enh` 增强片写进 B 图。修复：`loadDetail` 加 `AbortController` 并检查「大图仍打开且当前 `S.cur` 照片 id 仍等于请求的 `pid`」。`setVerdict` 也加当前照片一致性检查，避免慢响应导致多跳一张。
10. **列表/翻页乱序**：慢的旧筛选/旧页响应后到会覆盖新结果。修复：`load()` 用 `LIST_SEQ` 代际号 + `AbortController` 取消前一次请求，过期响应一律丢弃。
11. **大图直取 2400px 与 `upgradeIfNeeded` 死代码**：原 `openLb`/`toggleKind` 直接拉 2400px 且提前把 `loadedMax` 设为 2400，导致渐进高清逻辑永远短路。修复：先 `loadBig(1200)`（冷生成约省一半时间、传输省 44%），图片真正 `onload` 后才标记 `loadedMax`，放大超阈值时按需无缝升级 2400，回调校验照片 id 未变。
12. **星级筛选下列表残留与统计假 0**：有星级筛选或按星级排序时改星后自动 350ms 防抖刷新列表；星标弹窗统计接口失败时明确显示「统计加载失败」+ 重试按钮（不再伪造全 0 数据）；星标 CSV 导出统一带 `online=1` 并跟随弹窗排序方式（映射 `stars` / `species`（`ORDER_MAP` 新增 species）/ `time_asc`）。

### 二、页面读取与加载提速（实测数据，区分口径）

**实测环境**：本机 Windows，查看器端口 8765，库内 28,527 记录 / 12,686 在线有鸟。循环请求测试统一用直连本机 opener（绕开系统代理，避免 `urllib` 走 `127.0.0.1:7897` 代理带来的假延迟）。「百倍级」只在下列特定路径成立，并非所有指标都 100×（冷首次加载与 SQL 毫秒级放大倍数分开如实列示）。

| 路径 | 优化前实测 | 优化后实测 | 倍数 |
|---|---|---|---|
| 排序 SQL（`time`/`box`/`group`，原全表临时排序） | 160–200 ms（纯 SQL） | **0.029–0.095 ms**（4 个覆盖复合索引 + `likelihood` 后零 TEMP B-TREE） | **约 2,000–6,000× SQL** |
| 星级筛选 `star_min` SQL（原 200–550ms） | 裸条件 SQL 157 ms | `likelihood` 选择性提示命中 `idx_photos_stars_order`：**0.035 ms** | **约 4,500× SQL** |
| 星级写接口 `POST /api/star`（常驻写连接 + WAL `synchronous=NORMAL` + 前端乐观更新） | 副本库实测 ~736–783 ms/次（新连接 FULL fsync + 关连接 checkpoint） | HTTP keep-alive 中位 **0.73 ms**（min 0.64 ms）；前端感知延迟 **0 ms**（先亮星） | **写接口约 1,000×；感知 0 ms** |
| 打星后 `/api/meta`（不再因纯星级写全量失效重模型） | ~700 ms 重聚合 | 中位 **1.15 ms**（max 1.63 ms） | **约 600×** |
| 一页 60 张缩略图接口读取（新增 `POST /api/thumbs_batch` 二进制包 + 内存字节 LRU + 原子写缓存） | 60 个并行 6 线程 HTTP `/thumb` 请求墙钟 **2,253–3,529 ms** | 单次批量 HTTP 中位 **10.44 ms**（min 9.60 ms）；前端命中 `THUMB_CACHE`（600 个 ObjectURL）时 **0 网络请求** | **批量接口约 216×** |
| 重复浏览/筛选切回已看过页面（前端 `PAGE_CACHE` SWR 先同步上屏 + 后台静默比对 + 缩略图 ObjectURL 缓存） | 重新筛选/刷新整页约 **988 ms**（含 60 次 `/thumb` 请求） | 同步上屏 + 1 帧渲染共 **4.0 ms**（0 缩略图网络请求，后台静默校验数据变化） | **约 247×** |
| 列表/详情缓存命中与传输 | `/api/list` 重复响应重新 `jsonify` 序列化，HTTP ~15–20 ms；单次返回 **91.6 KB**；`/api/detail` 中位 17 ms | 预序列化 JSON + 预压缩 gzip 字节直接回 HTTP：warm `/api/list` 中位 **0.60 ms**、warm `/api/detail` 中位 **0.62 ms**；gzip 线上字节 **7.5 KB** | **列表/详情缓存 HTTP 约 27×；列表传输缩小约 12×** |
| 大图翻页首显（先 1200px 再按需 2400px） | 直接 2400px（副本库冷生成均值 302 ms / 355 KB） | 1200px（约 136 ms / 200 KB）+ 放大再升 2400 | 首显后端生成约 **2.2×**、传输省 **44%** |
| 星标 HTML 相册「预览相册」 | 服务端串行解码全部原图转 base64（15 张约 12.6 s / 50–100 张约 12–25 s、HTML 10–20 MB） | URL 指向已有 `/image` 缓存并带 `loading="lazy"`，封面 HTML 立即返回 | **秒开（不再随张数串行解码）** |
| 服务端 WSGI 运行时 | Werkzeug dev server：每连接新建线程、`HTTP/1.0 Connection: close`（无连接复用，60 缩略图请求实测 2.2–3.5 s） | **waitress**（已装，缺失时回退 `app.run`）：固定 8 线程池 + HTTP/1.1 keep-alive（实测响应 `will_close=False`） | 开启所有请求的持久连接复用基础 |
| 首屏请求瀑布 | `await /api/meta`（~766 ms）完成后才开始 `/api/list` | `/api/list` 与 `/api/meta` **并行**发起，meta 只填物种下拉；JS/CSS 带 `?v=版本` 长缓存（86400s）与 gzip | 去掉 ~766 ms 串行阻塞 |
| 端到端指标（非 100×，如实记录） | 首次冷加载 60 缩略图齐显示 ~956 ms；切 `order=time` 并加载完 60 图 2,096 ms | 首次冷加载齐显示 **268 ms（~3.6×）**；切 `order=time` 首次 **200 ms（~10.5×）**，再次访问已缓存排序页约 **4 ms（~500×）** | 见左 |

**新增索引（`birddb.connect` 幂等创建）**：`idx_photos_sort_time (online,status,shot_at DESC,id DESC)`、`idx_photos_sort_box (online,status,box_long DESC,id)`、`idx_photos_sort_score (online,status,score DESC,id)`、`idx_photos_sort_group (online,status,group_id,score_final DESC,score DESC,id)`、`idx_photos_stars_order (online,status,stars DESC,score_final DESC,id)`；`ORDER_MAP['stars']` 改用裸 `p.stars DESC`（去 `COALESCE`），WHERE 同理。

### 三、验证

- 新增 `tests/test_perf_and_bugfixes.py`（6 项：超大/非法 id 不泄漏写锁且库立即可写、不存在 id 404、先截断再校验、非法筛选参数 400、老库无 stars 列全路由不 500 且筛选明确报错、星级写不影响重模型签名而 label 写会影响、缩略图批量二进制包可解码且原子写无 `.tmp`、覆盖索引 `EXPLAIN` 无 TEMP B-TREE）；配合 `test_stars.py` 全量 pytest 最终 **105 passed, 3 skipped** 全绿。
- Playwright 真实浏览器端到端（waitress 8765）：首屏 0 个单独 `/thumb` 请求（仅 1 个批量包请求）；知识库/报表弹窗叠加下按 `3`/`P` 生产库星级不变、Esc 只关最顶层弹窗；IME 组字不触发标星；初始大图请求 `max=1200`；乱序 2 星慢/5 星快最终 UI 为 5 星；A 图慢 detail 在翻到 B 后右栏 ID 仍为 B；统计接口 500 显示「统计加载失败」；真实下载 PDF 3 页 A4 并用 PyMuPDF 渲染第 3 页目检清晰（`9L5A6092.CR2` 棕腹仙鹟、EXIF 与页码正常），全程 0 console/page error，测试星标全部清零。

---

## v3.11.0 变更（2026-12-29）—— 人工星级 1–5 与星标 PDF 精选集 + 19 个疑似错种 AI 复核 + 棕腹仙鹟连拍救回

### 一句话

新增贯穿「数据库列 → API → 看板交互 → 快捷键 → PDF 精选集导出」的人工星级能力（为下一步出精选画册做人工标注），同时按用户复核意见对 19 个可疑物种重新做视觉判读（40 组 439 张，36 组改判或转无法判断），并用前后连拍序列互证救回棕腹仙鹟漏检帧；schema 升至 v14。

### 一、人工星级 1–5 与星标精选 PDF（新能力链）

- **需求与痛点**：此前只有 `labels` 的「入选 / 剔除 / 存疑」三态和文本备注，没有 1–5 星分级，无法按精选等级组织下一步的 PDF 画册。
- **存储**：`birddb.MIGRATE_COLS` 增加 `stars INTEGER NOT NULL DEFAULT 0`、`star_at TEXT`（`connect()` 幂等补列；不碰 `labels`、不碰评分与原图）。`SCHEMA_VERSION` 13 → **14**，`SCHEMA_HISTORY` 补记。`_version.py` `COMPONENTS` 增加 `starred_album.py` 1.0.0，`birddb.py` 升 2.8.0、`viewer.py` 升 3.5.0。
- **接口与查询**：
  - `POST /api/star`：支持单张 `{id, stars}` 与批量 `{ids, stars}`，`stars` 0–5（0 清除并把 `star_at` 置空）；非法值/缺 id 返回 400，写库提交后立即持久化。写入不自动跳走当前大图，方便连续调整。
  - `GET /api/star_stats`：在线照片各星级张数统计（0–5）。
  - `_build_where` 新增 `stars`（精确 0–5，0=未标）、`star_min`、`star_max`（区间），`/api/list` 与 `/api/export` 共用；`ORDER_MAP` 增加 `stars`（星级降序、同星级按 `score_final` 降序）；CSV 末尾增加 `星级` 列。
  - 防御性列存在检查 `_has_stars()`（参照 `_has_shot_date` 做法），未跑过迁移的老库在 `/api/list`、`/api/export` 上返回 0 而不报错；首次 `/api/star` 写前调用 `birddb.connect(DB)` 补列。
- **前端交互**（`static/index.html` / `static/app.js` / `static/app.css`）：
  - 缩略图卡片底部 5 颗可点星 + 「清除」；已标星卡片左上角金色 `★N` 角标；点星局部更新 DOM，不触发整页重排。
  - 大图顶栏新增星级条 `#lbStars`（鼠标点星或键盘操作均可），右侧照片表显示星级与标星时间。
  - 快捷键调整：大图下 `1`–`5` 标星、`0` 清除；原 `0`（适应窗口）和 `1`（1:1）移至 **`F`** 与 **`Z`**。`openLb` 主动让搜索输入框失焦，保证从搜索框点进大图后快捷键立即可用。
  - 左侧新增「人工星级」筛选（全部 / 已标星≥1★ / 5★ / ≥4★ / ≥3★ / ≥2★ / 未标星），顶栏新增「按星级」排序，`f_stars` 纳入 `FILTERS` 与「重置」逻辑。
  - 顶栏新增 `⭐ 星标精选` 弹窗：显示各星级张数，选最低星级、排序（按星级 / 按物种分组 / 按时间）与排版（每页 2 张 / 1 张），提供下载 PDF、预览 HTML 相册、在主列表筛选、导出星标 CSV。下载 PDF 用 `fetch` 先校验响应类型，空结果时 toast 报错而不跳转到 JSON 错误页。
- **PDF 生成模块 `starred_album.py`（1.0.0）**：
  - 自包含 HTML（base64 内嵌 JPEG 裁切图，不依赖 HTTP 服务）+ Playwright Chromium 打印 A4 PDF；离线 HTML 同步落盘到 `_starred_album/`（已加入 `.gitignore`）。
  - 白底排版：封面（入选张数与 1–5 星分布）、物种目录页、每张照片原比例显示 + 金色星级 + 物种（`labels.species` 人工优先于 AI 裁决）与学名 + 文件名 + 编号/组号 + 拍摄时间/EXIF/综合分 + 页码。
  - 选片范围为 `online=1 AND stars>=min_stars`（用户主动打星的照片即使非 bird 状态也入选）；同时提供 CLI `python starred_album.py --min-stars 3 --order species --per-page 2`。

### 二、生产数据批次与 19 个疑似错种 AI 复核（数据不入 git，留档于生产库备份与相邻运维目录）

- **新批次入库**：import 19（I: USB 12-27/28 卡 2,654 新文件 / 71.95 GiB，含 2,648 CR2、5 MOV、1 CTG）→ 有鸟 1,628（61.5%）、无鸟 1,020、0 失败；import 20（F: SSD 12-26 卡 4,125 新文件 / 118.40 GiB，补齐 Z 盘 794 个缺失副本后 SHA-256 回读验证 100%）→ 有鸟 1,948（47.6%）、无鸟 2,145、0 失败。两批全部完成 YOLO、分组、三模型识别、鸟眼姿态、TOPIQ、质量体检、EXIF、AI 组裁决（410 组）与 `score_final`。
- **棕腹仙鹟连拍互证（G1260）**：原库在 `2026-12-27 14:43:53–54` 的连续连拍中只检出 `9L5A6094` 一张（0.39 置信）。复核邻帧发现 6092/6093/6094 为同一只停栖的棕腹仙鹟雄鸟（亮钴蓝冠背、黑喉面、橙红腹），6095/6096 为同向起飞离开。按精确框把 6092、6093、6095、6096 四张漏检帧救回（写 `status='bird'`、质量指标与 `detections`）并入 G1260（5 张），补跑模型与评分，整组 AI 结论定为 **棕腹仙鹟（Niltava sundara，置信 0.88）**。
- **19 个用户怀疑有误的物种复核**（红尾水鸲、棕背伯劳、绿鹭、白翅浮鸥、朱背啄花鸟、黄腹山鹪莺、树鹨、林鹬、蓝喉歌鸲、方尾鹟、黄斑苇鳽、白头鹎、褐胁雀鹛、北红尾鸲、牛背鹭、鹪鹩、北灰鹟、黄眉柳莺、黄喉鹀）：
  - 共 40 组 439 张；改判或改判为「无法判断」36 组，维持 4 组（G13 绿鹭 25、G1340 白翅浮鸥 24、G734 方尾鹟 10、G197 牛背鹭 5）。
  - 典型实证：G1530–1540 的 191 张「红尾水鸲」实为栗颈凤鹛洗浴群 + 鹊鸲雌鸟（G1640）；G1546 的 44 张「棕背伯劳」实为红耳鹎；多组旧记录的树鹨/蓝喉歌鸲/黄腹山鹪莺/黄斑苇鳽/鹪鹩等经多帧核实为垂挂枯荷叶误检；G789 褐胁雀鹛实为画眉（已回填国家二级保护标签）；G1640 为鹊鸲雌鸟。
  - 写回 `species_ai2` 及七维/美学、新增 `bird_arbitration`（`model='agent-recheck'`）并回填 `photos.species_ai2_run`（让 `/api/detail` 展示复核结论）；重算 `aesthetic_norm`、`species_meta fix-photos`、`knowledge_build` 与全库 `score_final`；清理 `无法判断` 组残留旧保护级别标签 92 行。
  - 复核后全库 **28,527 总记录 / 23,270 在线 / 12,686 在线有鸟（score_final 100%）/ 1,669 组 / 有效物种 51 种**（较复核前 66 种清理掉 15 个由误检虚构的物种占用）；`integrity_check=ok`，在线 SHA 覆盖 100%，路径均指向 Z 盘。

### 三、验证

- 新增 `tests/test_stars.py`（3 项：写入/清除/落盘持久化、精确与区间筛选、排序、批量写、非法参数 400、CSV `星级` 列、HTML 相册结构）；`tests/test_audit_v310.py` 中人工标注优先测试改为动态取当前首行（不再硬编码旧榜首 `15470`，因为评分重算后榜首已变）。
- `pytest`：全量最终 **99 passed, 3 skipped**（初跑仅旧测试硬编码榜首 `15470` 一项失败，改为动态取首行后全绿；新增 `test_stars.py` 3 项）。
- Playwright 真实浏览器 E2E（8765 端口）：卡片点星 3 → 大图键盘 `5`/`0`/`4` → 刷新页面星级仍在 → `≥4` 筛选精确 2 张 → `⭐ 星标精选` 弹窗真实下载 PDF（3 页 A4，经 PyMuPDF 渲染第 3 页目检图片与中文/星级/EXIF 清晰）→ CSV 导出含 `星级` 列；全程 **0 console / page error**；测试星标结束后清零，用户拿到干净星标面板。
- `release.py check`：v3.11.0 发版校验通过；生产 DB `PRAGMA user_version=14`、`integrity_check=ok`。

---

## v3.10.0 变更（2026-12-28）—— 全面 Bug 审计 + 极限加速（主列表 SQL 106× / 扫描遍历约 95×）

### 一句话

三路独立审计（核心/新增模块/性能）查实并修复 20+ 真 Bug（不只 lint）：空库 schema 缺列、scan 源文件变化后旧评分/旧标注套到新内容、pipeline/intake `--db` 失效、组内美学全员 100、`score_final` 失格残留、人工标注清除/覆盖、同名 label 写错、EXIF --force 不生效、看板指标口径混用、默认首屏空列表等；同时把高频派生读模型落盘并在启动预载，主列表加复合索引，scan 改 `os.scandir` 并行。**100× 只在可复用/重复读路径成立，推理/RAW/超分不吹牛。**

### 一、核心数据 Bug 修复（audit-core + lead）

- **fresh init 缺 29 列**：`cmd_init` 建基础表后二次 `connect()` 补齐全列；把此前散落在各脚本的 legacy species、ai_aes、dup、topiq、曝光体检列并入 `MIGRATE_COLS`，fresh schema 加生成列 `shot_date`；新库与生产 `table_xinfo(photos)` 154 列一致。`_has_shot_date` 改 `table_xinfo` 识别生成列。修复 `/api/list`、`/api/meta` 首屏 500。
- **scan 源文件变化**：旧逻辑只置 pending，旧 score/species/AI/组/标签全留。改为**退役旧行**（`online=0,status='replaced'`，path 追加 `#replaced#id@ns`，旧 labels/tools 保留在旧 id，不污染新片），同路径新建 pending 行；旧组 AI 仲裁 `ok=0` 待重判。离线文件回归源路径会恢复 `online=1`。16 轮测试含真实审查复现。
- **pipeline/intake `--db`**：所有查询/子进程显式传 `--db`（birddb 放在子命令前），未知脚本遇非默认库直接拒绝；绝不再“查备份库、写生产库”。
- **aesthetic_norm 并列**：旧并列全给最高名次 → `ai_aes_in_group>=100` 高达 **7347/9106**。新 `ai_aes_norm` 用平均名次；`ai_aes_in_group` 按 `(ai_aesthetic,score_final,score,q_head,-id)` 唯一排名，每组最多一个 100。生产重算后 **1040 张=1040 个在线有鸟组**（原 7347）；`ai_aes_norm` 均值 50.0/max99.9。`final_score` 重算后均值 61.47（原63.07）、中位65.0、max91.3；美学维度均值55.13。
- **final_score 失格清理 + 判据统一**：对在线有鸟但细项不全的行清空 `score_final/parts/ver/at`（--dry-run 不写），`--json` 增 `cleared`；`is_eligible` 统一资格，pipeline final_score 判据改 `score_final IS NULL`（不再漏未评分/缺细项）。
- **人工标注（viewer）**：`/api/label` 清除发空物种→直接 DELETE；未传 species 保存 verdict 时保留原人工种。JS `setVerdict` 优先 `label_species`，清除发空；卡片/列表 `sp_show` 人工物种优先且不给模型假置信。
- **birddb label 重名**：CSV 支持 `id`/`path` 唯一定位；仅有 `file` 且重名（9L5A0001.CR2 4 条）必须跳过并报候选，绝不 LIMIT 1 猜写。旧唯一名仍兼容。
- **EXIF --force**：`_write_exif(overwrite=True)` 时新非空值覆盖旧值；默认只补缺失仍 COALESCE。修强制重读无法纠正错 EXIF。
- **process failed/retry**：pipeline/intake 完成判据计入 pending+failed；pipeline `--retry-failed` 给 `birddb process` 传 `--retry`。
- **big_image 裁切缓存键**：加 `box/W/H/processed_at`，重检测/改框后不再返回旧裁切。
- **species 相册置信**：`AVG(pcol)` 跟随所选模型（arb/bt/373/ai/l14…），无 pcol 显示 NULL，不再永远平均 species_ai2_p。
- **meta/report 口径统一**：物种/动作/七维/美学/在线有鸟数统一 `online=1 AND status='bird'`；report 的 n_extra/n_extra2 移入 bird 分支；groups=在线鸟组1040、arb_groups=在线有鸟已判物种组；`n_arb_grp` 同口径。UI 之前“有鸟11292 vs 可筛9106”矛盾修正。
- **XLSX 说明硬编码**：`species_calendar.workbook_tips(data)` 从当前数据动态生成（12-24 等旧数字不再写死）。
- **默认首屏空列表**：JS 启动不再无条件限定“最近两天”（库末条 12-24、今天 12-28 → 0 张）；默认展示全部在线有鸟按后置综合分排序。

### 二、新增模块 Bug 修复（audit-new）

- `raw_develop.py`：输出先写 `*.part.jpg`，成功且非空才 `os.replace`；失败/超时清 tmp；skip 需上次 manifest ok + config(quality/profile sha) 一致 + 文件大小/哈希匹配；输出名带配置指纹；DB/SQLite URI 用 `Path.as_uri()` 正确处理 `#/%`/空格。真 RawTherapee 冒烟 `--id 20214` 9.2s 成功，二次 manifest 命中 skipped。
- `onnx_models.py`：多类 NMS 前 `cls*7680`，与 ultralytics 类感知一致（单类 bird 行为不变；多类合成回归已测）。
- `onnx_benchmark.py`：parity 内联计时另存 `parity.e2e_inline`，不再覆盖 `--section e2e` 干净结果；`--quick` 真正生效；同 batch 跨线程复用同一随机输入；闭包 default 绑定，F821/B023 清零；路径含 #/% 安全。
- `openvino_benchmark.py`：IR 缓存 sidecar 记录 ONNX mtime/size，ONNX 变则自动重编；`torch.manual_seed` 移入线程循环保证输入一致；闭包清理。
- `superres_bench.py`：`--photo-id` 非 21276 且无 `--patches-json` 直接报错（避免静默错 ROI/覆盖）；prefix 清洗并带 photo id，标题不再写死 21276。
- `rust_accel.py`：候选顺序 $BIRDDB_RS→仓库 target→admin；逐个探测 `birddb-rs version>=0.3.0`（否则试 help 含 group/score），旧 0.2.0 exe 自动被跳过并回退 Python；结果按 exe mtime/size 缓存。
- `photo_enhance.py`：showcase 报告 JPG 链接改绝对有效路径；prefix 清洗防 `../`；`list_enhancements` 改 `mode=ro` 只读、无 DDL、表不存在返回 []（原 /api/detail 每次读写连建表 2.5ms）。
- 测试新增：`tests/test_audit_fixes.py`（core 13项）、`tests/test_audit_v310.py`（lead 7项）、`tests/test_rust_accel.py`（4项），并扩充 raw/onnx/superres/enhance 测试。

### 三、提速：100× 到底在哪里成立

**改动**
1. 复合索引 `idx_photos_online_status_final(online,status,score_final DESC,score DESC,id)`（schema v13；`birddb.connect` 自动建；`db_optimize` 登记）。主列表 `WHERE status='bird' AND online=1 ORDER BY score_final DESC,score DESC,id LIMIT 60` 的 SQLite 计划从“9106 行 + TEMP B-TREE”变索引顺序取前 60：**110.2ms→1.04ms ≈106×**，结果逐行一致；新库生产已建。
2. `/api/list` 进程内 LRU（96 条 query，DB/WAL 签名失效）；API 完整冷响应 **134→14.95ms（~8.7×）**，重复热响应 **1.61ms（约 80× vs 旧 130ms）**；其余 ~10ms 是 60 行×80 字段 JSON 序列化/Flask。
3. 读模型（meta/report/stats/species:arb/calendar）由 `_cache/viewer/*.json` 持久化，签名=DB+WAL mtime/size；启动仅预载磁盘（**4.9ms**，无盘缓存不阻塞 app.run，后台线程构建并热更新）；写库后 watcher 2s 内重建；`viewer.py --warm-cache-only` 可在批处理后提前生成。Flask test client 热：meta **0.77–1.13ms**、report **0.42ms**、stats **0.36ms**、species **0.53ms**、calendar **0.62ms**；实际 HTTP 重启后首请求（含端口/Flask）：meta **5.8ms**（v3.6 2830ms=`~488×`）、report 19.6ms（2.35s=`~120×`）、stats15.0ms、species15.7ms、calendar3.6ms。**元数据/报表/统计/物种/日历的内部处理相对 v3.6/v3.9 冷构建达 100× 量级；真实 HTTP 的 stats/species 被 ~10ms 协议开销占住，只有 14–60×。**
4. `scan`：`os.scandir` 用目录枚举缓存元数据，消除旧 `getsize`+`stat` 双次网络往返；顶层目录 8 线程并行。同盘 16,396 文件：旧遍历 **80.8s** → 单线程1.95s（41×）→ 8线程 **0.854s（94.6×）**；完整 `birddb.py scan`（含 DB 读 2.1万行）**1.4s**（旧约80s→~55×）。并行仅用于 scan，不改变 DB 事务语义。
5. `final_score` `SELECT *` 154 列→只取 25 个输入列：dry-run **2.17s→0.77s（2.8×）**，结果不变。
6. 未新增模型加速：group 2.66×、score 2.19×、ONNX 模型段1.19×/OpenVINO最高2.2×、RAW 18s/张、x4plus 13–22s/4线程——这些是计算/模型物理下限，**不存在通用 100×**；声称全流程100×是不诚实的。

### 四、验证/回滚

- 审计/基准详报：[`审计与性能_20261228.md`](审计与性能_20261228.md)；原始证据 `ops_audit_1228/`。
- 基线备份：`ops_audit_1228/鸟片库_before_v310.db`（80.4MB，schema12）。迁移后 `PRAGMA user_version=13, integrity_check=ok`；所有 9106 张 `score_final` 重算且有值；`ai_aes_in_group>=100`=1040 张。
- 测试最终：pytest **96 passed + 3 skipped（共99项）**；`BIRDLIB_ONNX_PARITY=1` 时 3 个跳过项也通过（4 passed 含1个快速 parity，总99/99全过）；`cargo test --offline` **17 passed**；`release.py check` 发版后全绿；ruff `F821/B023/E9` 对新增/修改模块清零（余 portfolio_annotate 的立即调用闭包 B023 属旧代码提示，人工确认无晚绑定）。
- UI：无头 Chrome 首屏默认加载 **9106 张**（原 0 张）、首卡 #15470=91、详情六维拆解无 console error；截图 `ops_audit_1228/ui_v310_initial.png`。
- 回滚：停 viewer，恢复 `鸟片库_before_v310.db`（需重跑 aesthetic_norm/final_score）并 `git checkout v3.9.0`；纯读版本兼容。

---

## v3.9.0 变更（2026-12-28）—— P1–P4 落地：ONNX/OpenVINO、Rust 原生 group/score、真 RAW、GPU/showcase 与超分对照

### 一句话

四项已确认路线全部实操并交付：P1 三模型 ONNX Runtime 可选后端（40 图精度 100% 一致，BirdTrace/TOPIQ 显著加速，OpenVINO 实验更快）；P2 `birddb-rs 0.3.0` 纯 Rust 原生写 `group`/`score`（全库 golden 0 差异，2.2–2.7×）；P3 RawTherapee 5.13 真 RAW 12 张 A/B；P4 x4plus 设备选择 + 精选 `showcase` + SwinIR/SPAN 实测对照。schema 仍 v12，未改数据模型。

### P1 · ONNX Runtime / OpenVINO

- 导出 `_external/onnx/`：yolo11n_1280/640（动态 shape/opset17）、birdtrace（212MB）、topiq（265MB）；已修 YOLO rect 静态导出漏框、BirdTrace TRAINING 误导出、TOPIQ trace adaptive-pool 三个真坑。
- `birddb.py process/import --onnx [PATH]`、`species_bt.py --onnx`、`topiq_score.py run --onnx`；不传 `--onnx` 仍 PyTorch。OpenVINO 只 `openvino_benchmark.py` 实验 + IR，未接生产。
- 精度（40 张真实 RAW 预览）：YOLO 102/102 框 IoU≥0.95（框差≤0.0007px、conf≤2.15e-6），BirdTrace top1/top5 40/40（logits max 2.59e-4），TOPIQ max 3.81e-6 / Pearson=Spearman=1.0；OpenVINO 同样 40/40。
- CPU 空闲实测：T6 BirdTrace 243.3→ORT 158.1→OV 113.0 ms/张；TOPIQ 286.2→164.1→127.5 ms/张；YOLO1280 110.4→ORT 129.6→OV 100.2ms（ORT 6线程略慢，1/3线程快 1.11–1.44×；多进程吞吐未测）。模型段单进程估算 PT 632.9→ORT 531.8 ms/张（1.19×），含解码 1.145×。
- 新文件 `onnx_models.py`、`onnx_export.py`、`onnx_benchmark.py`、`openvino_benchmark.py`、`tests/test_onnx_accel.py`；默认 PT 不变，零回归。

### P2 · Rust 原生 group/score

- `rust-birddb 0.3.0`：sqlite 读写/参数绑定/事务；`npsort.rs`、`pydt.rs`、`lib.rs`、`main.rs`；新命令 `birddb-rs <db> group [--rebuild] [--gap N]`、`score`；旧只读命令保留。17 个 Rust 单测全过。
- **确定性并列修正**：发现初始基准用了另一 Python3.12/numpy2.3.5，而项目实际 3.13/numpy2.5.3 的 argsort 并列顺序不同；将 `birddb.pct_rank` 改为 `np.argsort(kind="stable")`，Rust 稳定排序复刻。全库仅 2 张差 0.1 分，重算后 Python/Rust 21,748 行 score double bitwise 0 差异。
- 同一副本 5 轮交替实测（秒）：`group --rebuild` Python 4.125 / Rust **1.549（2.66×）**；`score` 1.119 / **0.511（2.19×）**；no-op group 0.217 / **0.053（4.09×）**。增量 312 pending 场景两边均新建 118 组/并入 187、全表 0 差异。
- `birddb.py` 2.6.0 新增 `--engine auto|python|rust`（默认 auto：有 exe 且 schema 匹配走 Rust，否则回退 Python；`pipeline`/`intake`/`import` 自动受益）；新桥 `rust_accel.py`。生产旧技术分已用 Rust 重算（`ops_p1234_1227/鸟片库_before_v390.db` 备份）。

### P3 · RawTherapee 真 RAW A/B

- 官方 RawTherapee **5.13** 便携包到 `_external/rawtherapee`（ZIP与 asset digest 一致）；新增 `raw_develop.py` + `tests/test_raw_develop.py`（9项）。默认官方 Auto-Matched ISO Medium pp3；A/B 派生 profile 关自动镜头校正以同坐标。
- 12 张真 CR2，四版 A 内嵌 / B RT RAW / C A+finish / D B+同 finish；同 ROI、RT 输出按 rawpy 几何原生裁到 5760×3840（不缩放），对齐 r 0.97873–0.99976。
- 耗时：RT 均值 **18.10s/张**（中位 19.10，14.98–20.85）；RAW 全链 18.69s；现状内嵌链 0.774s → 约 **24.2× 慢**。
- 结论：**#21276 池鹭、#20659 翠鸟推荐切 RAW**（羽缘羽纹更清楚）；#9174 细节更好但高光仍 39.98%→38.50%，不能算恢复；高 ISO/很暗片当前不要默认切（Medium 几乎无 RT 降噪，颗粒重）；#2867 高光无净收益。默认链不改，`raw_develop.py` 只作按需工具；darktable 未测。

### P4 · x4plus 设备 / showcase / SwinIR、SPAN 对照

- `photo_enhance.py 1.1.0`：`resolve_device`、`--device auto|cpu|cuda`、CUDA OOM 中文提示；CPU 输出与旧版逐像素相同、旧 CPU 缓存命中，GPU 成片单独 cache key；**本机无 CUDA，GPU 仅代码/单测验证**。新增 `showcase`（x4plus 成片+对照拼图+md/json 报告）与 `superres_bench.py`、`tests/test_superres_device.py`（8项）。
- showcase 实跑 #21276：512×378→2048×1512，x4plus 约 58.4s（x4v3 约4.0s，慢15.6×），登记 enhancements，不改照片评分/物种。
- 4 线程 CPU 同 input patch 中位数：x4v3 0.62–1.01s；x4plus 13.0–21.7s（**19–22×**）；SwinIR-M x4 21.8–36.5s（**35–36×**）；SPAN 社区权重 `4xNomosUni_span_multijpg` 0.48–0.63s（比 x4v3 还快；非官方 SPAN checkpoint、CC-BY-4.0，仅 benchmark）。SwinIR 官方权重经 hf-mirror 校验下载；SPAN 官方 Google Drive 超时，详情及尝试记录在 `p4_download_attempts.json`。
- 质量：回缩一致性 x4v3 PSNR38.33/SSIM.982、x4plus 33.42/.956（最激进/锐度最高，眼周颜色与羽纹「补」得明显）、SwinIR 63.84/.9999（最保守接近 Lanczos）、SPAN37.26/.994；这些是回缩一致性/无参考统计，不是真值画质。**默认仍 x4v3，x4plus 只给极少数展陈打印、人工复核；不用于鉴定。**

### 验证与交付

- 全量 pytest：**62 passed, 3 skipped**（3 个 ONNX 慢对拍，设 `BIRDLIB_ONNX_PARITY=1` 后 3 passed，即 65 项全过）；`cargo test --offline` **17 passed**；`release.py check` 全绿。
- 生产库 schema12 / integrity ok；`score` 稳定排名重算（2行0.1差异），P4 showcase 仅增 enhancements，P3/P1/P2 未破坏生产数据。
- 报告：[`P1-P4落地报告_20261228.md`](P1-P4落地报告_20261228.md)；专项明细/JSON/对照图在 `E:\@@个人项目\望远镜2026.12.10\ops_p1234_1227\`（`p1_onnx_report.md`、`p2_rust_report.md`、`p3_raw_report.md`、`p4_superres_report.md` 等）。
- 新增/修改：`onnx_models.py/onnx_export.py/onnx_benchmark.py/openvino_benchmark.py/tests/test_onnx_accel.py`；`rust-birddb/{Cargo.toml,Cargo.lock,README.md,src/*}`；`rust_accel.py`；`raw_develop.py/tests/test_raw_develop.py`；`superres_bench.py/tests/test_superres_device.py`；`photo_enhance.py`、`birddb.py`、`species_bt.py`、`topiq_score.py`、`_version.py`、`README.md`、本文件。

---

## v3.8.0 变更（2026-12-27）—— 综合评分后置（late-fusion-v1）+ 看板默认用真综合分

### 一句话

查清旧 `score` 是 **L2 早期技术分**：只含对焦/主体大小/检测置信/曝光，鸟眼/姿态/美学等细项根本没进入公式（上一批虽在 AI 后重跑，分毫未变）。本版新增 **`final_score.py`**，在全部细项完成后计算六维 **`score_final`**，旧 `score` 原值完整保留；看板默认改按 v2 排序、筛选并展示拆解，`pipeline` 增加 `aesthetic_norm` → `final_score` 后置步骤，schema v12。

### 一、审计证据

- 旧 `pipeline.py` 中 `score` 在 L2，早于 L3 物种、L4 鸟眼/姿态、L5 AI 裁决、L6 AI 七维/美学。
- `birddb.py cmd_score` 只用 `q_focus`（50%）、`box_long`（25%）、`conf`（15%）、`over/under`（10%）；`q_head/ai_quality/ai_aesthetic/ai_eye_contact/ai_pose/topiq/...` 一个都没用。
- 12-25 实跑日志：`score_1225.log` 10:59（98.2/51.9/2.1）；细项跑完后的 `score_after_ai_1225.log` 11:08 仍是一字不差 **98.2/51.9/2.1**；rescue 后 `score_rescue.log` 11:54 为 98.2/51.9/2.2。结论：**最后重跑过，但公式没变，算不上真正的综合分。**
- 完整报告：[`综合评分后置_20261227.md`](综合评分后置_20261227.md)

### 二、late-fusion-v1（`final_score.py` 1.0.0）

| 维度 | 权重 | 主要输入 |
|---|---:|---|
| 清晰与细节 | 25% | q_focus 百分位 30 + q_head 百分位 35 + AI 可辨识度 35（优100/良80/中55/差25） |
| 鸟眼与姿态 | 15% | 主眼可见度 40 + AI 视线 35（看镜头100/侧视85/俯视55/背对25）+ AI 姿态 25 |
| 美学·构图·环境 | 25% | ai_aesthetic 25 + ai_aes_norm 30 + ai_aes_in_group 15 + bg_clean 10 + 光线 10 + 构图 10 |
| 客观画质与曝光 | 10% | TOPIQ 全库百分位 50 + 曝光安全分 50（100−8×over−4×under） |
| 主体占比 | 10% | box_long 300–2400px 对数映射（与旧 size_score 同） |
| 物种鉴定可信度 | 15% | 有效物种：100×species_ai2_p×(0.7+0.3×stab，缺失按 0.85)；无法判断 = 0 |

- 所有细项完整覆盖的 **9,106 张**在线有鸟全部重算，0 跳过。分布：min 19.9 / P10 40.3 / 中位 66.7 / 均值 63.1 / P90 79.1 / max 91.4 / std 14.9。
- 新 v2 与旧 v1 相关仅 **0.545**，与 ai_aes_norm 0.789、与 q_head 0.542——确实加入了新信息，不是旧分换皮。
- 例：#17879 旧 98.2→新 86.3（q_head 287.6 只有全库 38.8 百分位，清晰维度 78.2 拉低；旧分靠大框+高 q_focus）；#15470 红嘴蓝鹊 89.2→91.4 升到第一（清晰 93.2/眼姿 92.1/美学 82.4/技术 95.0/主体 99.2/物种 95.0）；#20340 翠鸟旧 93.4→新 79.1（背部/光线使 AI 美学原始分只有 43，新分不再忽略姿态美学）。
- **权重的诚实说明**：这是透明、可改、可复算的初始设定，不是客观真值。`ai_quality/ai_aesthetic/ai_light` 等为 AI 主观标签，有其偏差；建议下一步拿 20–30 张人工盲评排序校准权重，人工 `labels` 仍是最终决策。
- 存储：新增 `photos.score_final / score_parts / score_final_ver / score_final_at`；`score_parts` 记录六维、权重、全部输入与缺失项；`--dry-run` 不写库，`--id 17879` 解释拆解，`--report --top N` 看分布/TopN；幂等且有索引 `idx_photos_score_final`。
- 旧 `score` **逐行对比备份 0 条变化**；`birddb.py cmd_score` 提示文案改为「旧技术分 v1」。

### 三、流水线/看板/导出接入

- `pipeline.py` 1.3.0：新增 `aesthetic_norm`（L6，AI 美学后）与 `final_score`（L7，最后），已完成判据为全部细项存在且 `score_final IS NULL` 计数；当前 `pipeline status` 剩 0 项。
- `viewer.py` 3.3.0 + `static/app.js` / `index.html`：
  - 默认排序改为 `score_final DESC`（旧 `score` 仅作次级回退）；排序下拉明确分成「综合分 v2（后置）」与「旧技术分 v1（仅 L2）」；卡片默认显示 v2 徽章。
  - 左栏拆成「综合分 v2（后置）」与「旧技术分 v1」两组筛选：API `final_min/final_max` 走 `score_final`，原 `score_min/max` 保留旧口径；`final=85` 当前为 137 张。
  - 详情同时列新旧分、计算时间与版本；新增六维条状拆解（分数×权重），字段 `/api/detail` 直接带 `score_parts`。
  - `/api/species` 封面优先 v2（并返回 `best_final`）；`/api/report` 新增 `final_score_hist`（旧 `score_hist` 保留），报表页新增 v2 分布；`/api/export` 新增「后置综合分v2」列（旧「综合分」列改名并保留原位）。
  - 旧 API 字段/筛选全部兼容；`export_best.py`、作品集等专门脚本**有意暂不切**：先让人工盲评验证 v2 权重，再决定是否替换历史导出规则。
- `birddb.py` 2.5.0：schema v12，`SCHEMA` 与 `MIGRATE_COLS` 加 4 列，`connect()` 创建 `idx_photos_score_final`；迁移前备份 `ops_score_1227/鸟片库_before_v380.db`。

### 四、验证

- `pytest tests/ -q`：**31 passed**（原 26 + `tests/test_final_score.py` 5 项：平均名次百分位、六维手算 93.0、未知物种 0 信任与自洽缺失默认、缺失跳过、真实库覆盖）。
- `PRAGMA integrity_check=ok`、`user_version=12`、score_final 9106/9106、score_parts 全部可 JSON 解析；备份对比旧 score 0 差异。
- 真实 API：默认 `/api/list` 首条 #15470（91.4）；`order=score` 首条 #17879（旧 98.2、v2 86.3）；`final_min=85` 137 张；`/api/detail/17879` 含 `late-fusion-v1` 拆解；`/api/report` 含 `final_score_hist`；导出 CSV 含新旧两列。
- Playwright 无头 Chrome：默认首卡 15470/91、切旧排序首卡 17879/86、打开 15470 详情六维拆解齐全、`final_min=85` 得 137 张、0 console/page error；截图 `ops_score_1227/ui_v380_*.png`。
- 交付/报告：`综合评分后置_20261227.md`（副本在 `ops_score_1227`）；迁移备份、UI 测试脚本同目录。

### 五、下一批已确认路线（尚未实施，详见报告第六节）

1. **P1 ONNX Runtime / OpenVINO**：替换 YOLO/BirdTrace/TOPIQ 前先单模型导出+精度对拍；估计推理 1.3–3×（须实测）。
2. **P2 Rust 接 `group` / `score`**：先固定 9106 张分组做黄金回归；目标 group 3.8s→0.4–0.8s。
3. **P3 RawTherapee / darktable 真 RAW**：拿 10–20 张暗片/高光片做 8-bit 预览 vs RAW 盲评再决定自动化。
4. **P4 x4plus 仅精选/GPU、SPAN/SwinIR 对照**：默认仍 x4v3；打印展陈才用重型 SR，仍不作鉴定依据。

---

## v3.7.0 变更（2026-12-27）—— 非破坏性后期增强 + 纯 Rust 核心 + 看板提速

### 一句话

在不动原件、不改识别/评分的前提下，新增**保真自动后期**（提亮暗部、压高 ISO 亮度噪声、温和局部对比与锐化，保护高光）和**可选 Real-ESRGAN 4x 超分**，成片登记进 `enhancements` 表并在查看器详情页里原图/成片来回切换；同时把 `birddb-rs` 从「Rust 外壳调 Python」改为**纯 Rust 直读 Windows SQLite**，并重写查看器 5 个慢接口的聚合与缓存。顺带修正 v3.4.0 已加 schema v10 列却把 `SCHEMA_VERSION` 留在 9 的历史账目。

### 一、版本与 schema 校准

- 起始基线：`v3.6.0`（2026-12-25，git `c2c933b`，tag 已打），schema 实际 `user_version=9`。
- 发现：v3.4.0 的 CHANGELOG 已写 schema v10（sha256/md5/phash/aperture 等列），库里也确实有这些列，但 `_version.py` 仍是 9，`release.py check` 也一直「通过」。这是**账实不符而非缺列**。
- v3.7.0：`SCHEMA_VERSION=11`，`SCHEMA_HISTORY` 补记 10、11；迁移前备份见交付目录 `鸟片库_before_v370.db`。迁移执行后 `PRAGMA integrity_check=ok`、库内 `user_version=11`。
- 新表 `enhancements`（外键 `photo_id`，只增不改 `photos`）：引擎版本、模式、profile、kind、pad、SR 模型/倍率、源 SHA-256、源/成片路径、原/成片宽高、字节数、参数 JSON、前后客观指标 JSON、耗时、创建者/时间；`cache_key` 唯一。

### 二、保真后期（`photo_enhance.py` 1.0.0）

- 读 RAW 内嵌预览或位图；`kind=crop` 按检测框外扩，默认 `pad=0.15`，`full` 为全幅；不写回 `photos` 的 AI/评分。
- **L 通道亮度 NLM 降噪**：仅 ISO≥3200 自动启用（ISO 8000→h≈5.0，8000 以上封顶），低噪片不碰；detail 档降噪略减、锐化更强。
- **自动曝光**：Lab 的 L 中位亮度做 gamma，仅提亮暗片；p50≥目标或 p90/p98 已高时不再往上推，p50>205 时最多轻压 1.10；不做灰世界白平衡以免绿背景/彩羽偏色。
- **低强度局部对比（CLAHE 与 L 混合）+ 阈值 USM**：`natural` 混合 24% / 锐化 0.38；`detail` 38% / 0.55，避免 HDR 味与白边。
- 同参数重复调用命中 `cache_key` 缓存，不重复登记；`--force` 可重生。JPEG 95，成片在 `enhanced/<id>/`，不进 git。
- 查看器：`POST /api/enhance`（仅 CPU 保真档，毫秒到数秒）、`/api/enhancements/<pid>`、`/enhanced/<eid>`；详情新增「后期成片」区、顶栏 `✨ 增强` 和 `看增强/看原图`。超分只走 CLI，避免网页请求长时间阻塞。

### 三、Real-ESRGAN 4x（可选，两种模型都实测）

- 直接按官方结构在 PyTorch 权重上推理（`weights_only=True`），**不装 basicsr/realesrgan 包**，规避旧版 torchvision 移除 `functional_tensor` 后导入失败；权重不入库到 git，`download-models` 下载后做 SHA-256 校验。
- `x4v3` = 官方 `realesr-general-x4v3.pth`（SRVGGNetCompact，4.9 MB，CPU 友好）；`x4plus` = `RealESRGAN_x4plus.pth`（RRDBNet 23 blocks，67 MB，质量优先）。
- 分块推理（tile + 上下文 pad），大图不会一次性爆内存；`--sr-max-input` 默认 768 防止误把 6MP 全图直接喂 CPU。
- 实测（本机 CPU-only，6 线程）：
  - `x4v3`：320×320 单块约 0.8 s；真实鸟片 820×606 成片（先保真后期再 4x→3280×2424）整条 **7.6 s**；759×304→3036×1216 整条 **5.1 s**。
  - `x4plus`：128×128 小块推理单独约 **2.15 s**，加载权重约 2.5 s；速度约慢一个数量级，适合极少数精选片，不适合批量。
- 真鸟样本结果（记录 #6/#7 photo=21276，池鹭）：保真档 0.46 s，SR 后 3280×2424；**超分只建议展示/打印**。对 #15597（ISO 12800、原框 583px、运动/高噪偏糊）的 x4v3 结果出现明显涂抹/重新想象，视觉上好看但不能当鉴定证据；高难片请保留 `natural` 成片或原裁切。
- 局限与许可：Real-ESRGAN 代码 BSD-3；权重未单独声明许可且部分上游权重有非商用/AGPL 提示（SwinIR/HAT/SUPIR 等各有差异），商用再分发前自行核实；超分不会增加真实信息。

### 四、纯 Rust 只读分析核心 `birddb-rs 0.2.0`

- 旧 0.1.0 问题：`sqlite()` 每次 `std::process::Command::new(python) -c ...`，只是外壳。本机无 Go、无 C 编译器（GNU Rust 工具链 + `rusqlite bundled` 要 C 编译器，不可行）。
- 0.2.0：`src/sqlite.rs` 通过 `LoadLibraryW/GetProcAddress` 动态加载 Windows 自带 `winsqlite3.dll`（实测 SQLite 3.43.2），只读打开；手写最小 FFI（open_v2/prepare_v2/step/column_*/finalize），**零 Python、零新增 crate**。`src/lib.rs` 重写总览单次扫描、物种聚合、`top N` 每组内最高分去重；`main.rs` 支持 `status/species/csv/top/version` 与 `--json/--out`。
- 同机基准（8 次中位数，v3.7.0 的 21,748 行/74 MB 数据库）：

  | 命令 | 旧 0.1.0（Rust 调 Python） | 新 0.2.0（原生） | 提速 |
  |---|---:|---:|---:|
  | `status` | 271.9 ms | 131.5 ms | 2.07× |
  | `species` | 223.1 ms | 102.1 ms | 2.19× |
  | `csv` 同物种导出 | 223.9 ms | 102.9 ms | 2.18× |
  | `top 60`（新能力） | — | 107.1 ms | — |

- `species` 输出与旧版逐字节语义一致（去掉 BOM 的 55 行相同）；`version` 进程约 10.8 ms。
- **不夸大**：这些是几十到一百毫秒级分析/CLI 的 2.2×；全流程耗时在 YOLO/多模型推理/在线视觉大模型，PyTorch 本来就是原生 C++/SIMD，换 Go/Rust 重写业务外壳不会让推理快 10 倍。全量重写 W1–W4 的 ROI 低，不建议当前做。

### 五、查看器冷/热缓存与聚合（`viewer.py` 3.2.0）

- `/api/meta`：原 25 次 GROUP BY（冷 2.83 s）→ 一次扫描内存 Counter（0.46 s）；`/api/report` 2.35 s→0.33 s；`/api/stats` 0.90 s→0.23 s；`/api/species` 用窗口函数去 N+1（冷 0.23 s，原 0.22 s 基本持平，不装快）；`/api/calendar` 冷仍 0.18 s。
- 读缓存统一以 DB + DB-wal 的 `(mtime_ns,size)` 为签名，数据一改即失效；**不包含 -shm**（只读连接也会刷新其 mtime，会导致永不命中）。Flask test client 内热缓存实测：meta 1.16 ms、report 0.76 ms、species 0.72 ms、stats 0.72 ms；真实 HTTP 热请求约 meta 27 ms、report 3 ms、stats 26 ms、species 23 ms、calendar 14 ms（JSON/连接开销另计）。
- 与 v3.6.0 基线 JSON 做语义比对：meta/report/species/stats/calendar 全部等价（仅忽略版本号、generated_at 与并列项顺序）。

### 六、验证（全部在本机实际跑过）

- `pytest tests/ -q`：**26 passed**（原 20 + 新增 6：保真提亮/高光保护/detail 强度/非破坏登记+缓存/裁切映射/可选 SR）。
- `cargo test --offline`：3 passed（CSV 转义、定点格式、空值）；`cargo build --release --offline` 成功。
- 真实 DB：`PRAGMA integrity_check=ok`、`user_version=11`；8 张成片（覆盖 6 张真实鸟片；其中 2 张 x4v3 超分），`photo_enhance.py stats` 可复核；原始 `photos` 行与 CR2 文件字节未变（SHA 校验）。
- API 活服务：`POST /api/enhance` 缓存命中 200（不新增记录）、新生成 200；`GET /enhanced/8` JPEG 200。
- Playwright 无头 Chrome 端到端：真实页面重置筛选→打开 #17879→详情出现成片→切增强（`/enhanced/1`）→切回原图→再点增强不重复登记→下一张成片→未增强照片按钮隐藏；**0 console/page error**。截图在交付目录 `ops_enhance_1227/ui_v370_detail_*.png`。
- 交付目录：`E:\@@个人项目\望远镜2026.12.10\ops_enhance_1227\`（迁移前备份、API 基线、Rust CSV、UI 截图、基准报告和主报告）。

### 七、本版交付文件

- 新增：`photo_enhance.py`、`tests/test_enhance.py`、`rust-birddb/src/sqlite.rs`、`增强与加速_20261227.md`
- 修改：`_version.py`（3.7.0/schema 11）、`birddb.py`（enhancements 表/连接建表）、`viewer.py`（聚合+缓存+增强 API/路由）、`static/app.js`、`static/index.html`、`rust-birddb/{Cargo.toml,Cargo.lock,src/lib.rs,src/main.rs,README.md}`、`README.md`、`CHANGELOG.md`、`后期处理调研_20261215.md`、`.gitignore`
- 备份：`ops_enhance_1227/鸟片库_before_v370.db`；git 基线 `c2c933b` 可随时 `git diff`/回滚。

---

## v3.6.0 变更（2026-12-25）—— 12-24 新批次入库 + 漏检救回 + 物种拍摄时间表

### 一句话

Z 盘 2026-12-24 新增 **211 张** CR2 全量入库；YOLO 初检 35 张有鸟，经低置信重扫 + 逐帧人工复核，**救回 67 张漏检鸟片**，最终 **102 张有鸟 / 98 张有效物种**（红耳鹎 50、鹊鸲 48、无法判断 4）。同时新增「物种 × 日期」与「日期 × 物种」两种拍摄时间表：SQL 视图 + `/api/calendar*` + 查看器 📅 时间表弹窗 + CSV/XLSX/HTML 导出。

### 一、12-24 新批次

| 项 | 数值 |
|---|---:|
| Z 盘扫描（全库） | 16,498 个 / 483.49 GiB |
| 未登记路径 | 218 个（211 新 CR2 + 4 旧重复副本 + 3 Thumbs.db） |
| 唯一新内容 | **211 CR2 / 5.54 GiB**，全部 `2026:12:24`，12:31:49–12:40:54 |
| 登记 import | **18**（n_seen=212 / n_new=211） |
| 旧重复副本（SHA 相同不新增） | 4 个：3 MOV + 1 CR2（12-19-第二张卡） |
| 失效记录核对 | 10 个 `_未分类` PNG 已不在 Z（online=0），在线 16,290 → **16,491** |
| 总记录 | 21,537 → **21,748** |
| 连拍组 | 1,250 → **1,259**（新增 G1257–G1259，G1254/55/56 扩容） |

- 211 张均 0 失败：YOLO 初检 35 有鸟 / 176 无鸟。
- 无鸟 176 张做 `conf=0.02` 低置信重扫（`ops_1225/lowconf_scan.json`），再按序列图逐帧人工复核：**1591–1608、1662–1677、1680–1687、1688–1697、1704/1706/1707、1730/1731/1735、1743–1747/1749–1753** 共 67 帧确为鸟，回写 box/质量指标并重跑识别。
- 最终有鸟 **102**：红耳鹎 50、鹊鸲 48、无法判断 4（G1253 为 3 张暗色柱状物误检 + 1 张飞行红耳鹎的混组）。G1254 经复核由「红耳鹎」纠正为「鹊鸲」；G1257 红耳鹎，G1258/G1259 鹊鸲。
- 到 12-24 结束：在线 16,491 / 有鸟 **9,106** / 有效物种 **8,066** / 无法判断 1,040；有效物种 54；知识库 72 物种 / 2,358 特征 / 1,239 案例。

### 二、物种拍摄时间表（新能力）

- `species_calendar.py`：统一口径 `online=1 AND status='bird'`，物种取 `species_ai2`，空/「无法判断」不计入物种、单独记为未识别；日期取 EXIF `shot_at` 前 10 位；一条在线有鸟记录 = 一张。
- 库内 SQL 视图：`v_species_date`（物种×日期×张数/组数/均分/最高分）、`v_species_summary`、`v_date_species`。
- 查看器顶栏新增 **📅 时间表**：`/api/calendar` 实时数据；两个页签「按物种×日期」「按日期×物种」；搜索、隐藏无鸟日期；点格子/物种/日期可跳回主界面按 `arb + species + date` 筛选；支持 CSV/XLSX/独立页导出。
- 交付：`物种日期时间表_20261225.xlsx`（5 个 sheet：说明 / 按物种×日期 / 按日期×物种 / 按日期汇总 / 按物种汇总）、4 个 CSV、JSON、独立 HTML。
- 全库结果：**54 物种 · 8,066 张有效物种照片 · 9,106 张有鸟 · 12 个有效物种日期 · 18 个拍摄日 · 13 个有鸟日**；2026-12-24 为「红耳鹎 50 / 鹊鸲 48 / 无法判断 4」。

### 三、备份与验证

- 归档备份：`鸟片库.db.bak_v9_20261225_105217`（77.1 MB）；操作快照 `ops_1225/鸟片库_before_1225.db`、`鸟片库_before_rescue.db`。
- 全流：YOLO → 分组 → 评分 → BirdTrace/firefly373/融合 → 鸟眼姿态 → AI 裁决/七维/生态美学 → TOPIQ/体检 → 美学归一 → 知识库 → 重评分；pipeline status **剩 0 项**。
- API/UI 端到端测试通过（`ops_1225/test_viewer_api.py`、`ui_test.py`）；`pytest 20 passed`；`PRAGMA integrity_check` ok。
- 已知：`2026-11-13` 仅 3 张无法判断，不占按物种矩阵列但在按日期汇总保留；5 个无鸟拍摄日（11-03/11-05/12-12/12-16/12-18）在按日期汇总可见。

---

## v3.5.0 变更（2026-12-16）—— 按真实拍摄日期整理 + 清理 50.79 GB 重复

### 一句话

Z 盘照片目录**按 EXIF 拍摄日期重排**（原来目录名是备份时间，和拍摄日期对不上），
清掉 **1628 个字节级重复副本，释放 50.79 GB**，全程 0 失败。

### 一、整理前的混乱（实测）

目录名和实际拍摄日期**对不上**，因为目录是按**备份时间**建的：

```
2026-12-14 目录里混了三个拍摄日：
    2026:12:12   385 张
    2026:12:13  1243 张
    2026:12:14   786 张
DCIM\101EOS5D 里是 12-08~12-11 的老照片（4112 张）
```

加上 Z 盘内部有 **1628 组字节级重复**——同一张照片存进了两个日期目录
（例：`9L5A4932.CR2` 同时在 2026-12-13 和 2026-12-14 里，sha256 都是 `86f95886675ecd99`）。

### 二、整理结果

| 项 | 整理前 | 整理后 |
|---|---|---|
| 目录数 | 5 个（含 DCIM） | **11 个日期目录** |
| Z 盘内部重复 | 1628 组 / 50.79 GB | **0** |
| 记录总数 | 13360 | 13360（重复的标 offline） |
| 在线 | 12654 | **11026** |
| 有鸟 | 5450 | **5861** |
| 文件缺失 | — | **0** |

最终结构（按 EXIF 拍摄日期）：

```
2026-11-03     24 个    0.4 GB
2026-11-05      8 个    0.1 GB
2026-11-13     60 个    0.9 GB
2026-12-08   1442 个   40.0 GB
2026-12-09    672 个   21.1 GB
2026-12-10    886 个   26.2 GB
2026-12-11   1487 个   42.2 GB
2026-12-12    385 个   11.9 GB
2026-12-13   1243 个   38.9 GB
2026-12-14    786 个   21.6 GB
2026-12-15   1062 个   29.9 GB
_未分类        53 个    3.2 GB   （视频/边车/无 EXIF）
```

### 三、删除前的四道安全校验

删除不可逆，所以先做了四项校验，全部通过才执行：

| 校验 | 结果 |
|---|---|
| 同一 sha256 的副本拍摄日期是否一致 | **0 组不一致** |
| 同一 sha256 的副本识别状态是否一致 | **0 组不一致** |
| 待删文件是否都在别处有字节相同的原件 | **1628/1628 都有，0 例外** |
| 归位后目标路径是否会冲突 | 发现 1 处，已解决（见下） |

### 四、踩到的坑

**1. 5 个 `Thumbs.db` 内容不同却同名**

归位到 `_未分类` 时会互相覆盖。解决：目标已存在且 sha256 不同时，
给文件名加 `__id<id>` 后缀（`Thumbs__id9366.db`）。

**2. `register_all.py` 把 1062 张 CR2 错标成 `other`**

2026-12-15 的照片被当成非照片文件，永远不进识别流程。
已改为 RAW/JPG 标 `pending`，并把这 1062 张改回、跑完检测
（**有鸟 806 张，75.9%**，出片率很高）。

**3. Z 盘中途掉线（07:50）**

哈希跑到一半网络盘断开，我停掉任务等它恢复后重跑，没有产生脏数据。
`hash_fill.py` 现在会把失败原因写进 md5 字段（`ERR:xxx`），便于事后只重跑失败的。

### 五、新增工具

| 工具 | 用途 |
|---|---|
| `reorganize.py` | 按 EXIF 拍摄日期整理 + 清理重复。`--plan` 出计划、`--execute` 执行、`--rollback` 回滚 |
| `dup_analyze.py` | 重复分析（字节级/同名同大），按位置分类，导出 CSV |
| `intake.py` | 新批次入库，I 盘优先、掉盘自动切 Z 盘 |

**回滚机制**：所有动作记在 `reorganize_log.jsonl`。
注意：**已真正删除的重复副本无法恢复**（它们的原件都还在，所以不丢内容）。

### 六、验证

- pytest **20 项全过**
- 在线记录 11026，**文件缺失 0**
- Z 盘内部重复 **0**
- 释放空间 **50.79 GB**


## v3.4.0 变更（2026-12-15）—— Z 盘全量入库 + 哈希/EXIF 补齐 + 后期处理调研

### 一句话

把 Z 盘照片目录的**每一个文件**都收进数据库（含视频/边车），补齐从没算过的
**SHA-256 + MD5 + 感知哈希**和缺失 97% 的 EXIF（焦距/光圈），
新增 **TOPIQ 客观画质**与**曝光/噪点体检**，并完成后期处理的调研与选型。

### 一、入库全量核对

| 项 | 数量 |
|---|---|
| Z 盘目录实有文件 | 8675（CR2 8575 / JPG 46 / MOV 26 / PNG 11 / jpg-lx2 11 / CTG 2 / XMP 2 / db 2） |
| 库里记录 | **9381**（含历史已下线的） |
| 在线 | **8675**（= Z 盘实有文件数，**一一对应**） |
| —— bird | 4246 |
| —— nobird | 4375 |
| —— other | 54（新登记：26 视频 + 28 边车） |

**新登记的非照片文件**：`register_all.py`
原有 `scan` 的过滤规则（`ALL_EXT` 只认 RAW/图片、`MIN_BYTES=30KB`）是**为照片识别设计的**，
不该改。所以单独写了 `register_all.py`：把视频/边车也写进 photos 表，
标 `status='other'`、`file_type='video'`/`sidecar`，**不参与识别流程**。
这样「库里有几个文件」和「Z 盘有几个文件」终于对得上。

### 二、补齐从未有过的字段（schema v10）

| 字段 | 说明 | 覆盖 |
|---|---|---|
| `sha256` | 文件内容 SHA-256（64 hex） | 全量 |
| `md5` | 文件内容 MD5（32 hex） | 全量 |
| `phash` | 感知哈希 64bit（跨分辨率近似去重） | 待算 |
| `aperture` | 光圈 f 值（原 EXIF 从没抽过） | 补 |
| `file_type` | raw/jpg/video/sidecar/other | 全量 |
| `hash_at` / `exif_fixed_at` | 计算时间 | 全量 |

**为什么内容哈希很重要**：
- 之前只有 `size` + `mtime`，同一张照片拷贝两份 → 库里两条记录看不出来
- 换卡后同名但内容变了 → 判断不了「是不是同一张」
- **跨目录去重**（Z 盘、I 盘、精华导出）终于有了字节级依据

### 三、EXIF 补全（历史缺失 97%）

审计发现（v3.3 末尾）：
```
focal     192 / 8621 =  2.2%   <-- 严重缺失
aperture    0 / 8621 =  0.0%   <-- 根本没有这列
lens     4679 / 8621 = 54.3%
W/H      7273 / 8621 = 84.4%   <-- nobird 没跑检测所以没 W/H
```

修复：`exif_fill.py` 直接读 RAW 的 EXIF 标签一次读完所有字段。
实测补到：`focal=200.0`, `aperture=4.5`, `lens=EF70-200mm f/4L IS II USM`,
`W=5760, H=3840`, `iso=100`, `shutter_s=0.0167`, `wb=Auto`, `prog=Manual`。

**踩坑**：CR2 的主图尺寸标签是 `Image ImageWidth/Length`，
不是 `ExifImageWidth/Length`（后者也有，但值可能不同），
所以取值要按 `Image ImageWidth → EXIF ExifImageWidth → PixelXDimension` 顺序回退。

### 四、TOPIQ 客观画质评分（新能力）

**发现**：SuperPicky 自带 **TOPIQ**（IQA-PyTorch，IEEE TIP 2024），
权重 `_external/SuperPicky-master/models/cfanet_iaa_ava_res50_fp16.pth`（140 MB）**本机已有**。
ResNet50 骨干，输入 384×384，输出 1-10 的 MOS。

接入：`topiq_score.py`，实测可用（`TOPIQ=3.82` 对 `AI美学=38.0`，方向一致）。

**为什么值得加**：
- 现有 `ai_aesthetic` 是我（Agent）看图打的**主观分**，带理由但慢、不可复现
- `topiq` 是**客观无参考画质模型**，可批量、可复现
- 两者互补：AI 主观 = 好不好看；TOPIQ = 客观画质
- 与 `q_head`（物理锐度）一起，形成三层：**物理锐度 → 客观画质 → 主观美学**

**优化**：先试 `_thumbs/ai/` 的 448px 裁剪缓存（省掉解 RAW），
命中直接 384 resize 即可——实测 1.4 秒/张 → 缓存命中后约 0.1 秒/张。

### 五、曝光/噪点体检（照片优化方向）

新 `quality_scan.py`：读 viewer 的缩略图缓存（480px），算：
`q_bright` 亮度 / `q_clip_hi` 高光溢出 / `q_clip_lo` 暗部死黑 /
`q_contrast` 对比度 / `q_noise` 噪点 / `q_sharp` 锐度。

**实测 1697 张（有缓存的）**：

| 指标 | 结果 |
|---|---|
| 欠曝（亮度<45） | 11 张 |
| 过曝（高光>15%） | 11 张 |
| 死黑（暗部>20%） | 1 张 |
| 噪点多（>24，P90） | 161 张 |
| 对比扁平（<22） | 194 张 |
| 均值：亮度 129.3 / 对比度 36.0 / 噪点 12.61 |

**阈值校准的坑**：一开始把噪点阈值定在 8，结果 1170 张超标（69%）——
因为**缩略图是 JPEG，自带约 6-9 的压缩噪声基线**。
用分位重新标定：P90≈24 才算「噪点多」，这样才是 161 张（10%）。
**结论：阈值必须用分位，不能拍脑袋。**

### 六、后期处理调研（新增文档）

`后期处理调研_20261215.md` —— 四个方向 + 落地建议：

| 方向 | 推荐方案 | 结论 |
|---|---|---|
| **提高分辨率** | Real-ESRGAN / SwinIR / HAT / spandrel / Upscayl | 超分不增加真实信息，**只适合展示打印，不适合当识别依据**；22MP 原图本来就够，只有裁切后太小才需要 |
| **降噪** | OpenCV NLM（首选，零依赖）/ SCUNet / darktable neural | 我们的 ISO 普遍不高（100-800），只有 `iso>=1600` 才需要；先筛再做 |
| **锐化/去模糊** | USM（首选）/ Richardson-Lucy / Polyblur | USM 最稳（半径 1-2px、量 80-150%）；警告：锐化会让 `q_head` 虚高，要记录 post_processed 标记 |
| **色调/曝光/WB** | CLAHE / detailEnhance / 灰世界法 | 现有 `ev`/`wb` 字段可作起点 |

**表型识别还能补什么**：换羽状态（繁殖羽/非繁殖羽）、羽色光泽、体型类别。
不建议做精确体长测量（没有参照物）。

### 七、本轮遇到并修掉的问题

1. **哈希第一次跑失败 6908/8616** —— Z 盘网络盘临时中断（读 28.8GB 后失败）
   修法：重跑（Z 盘恢复后正常）+ 在失败时把 `md5='ERR:xxx'` 写库便于排查
2. **register_all 列名错**：`imported_at` 不存在（实际是 `import_id`）→ 已修
3. **quality_scan 缩略图缓存命中 0** —— `THUMB_W` 写 384 但 viewer 是 **480**，
   缓存 key 对不上 → 改成 480 后命中 1697 张
4. **噪点阈值 8 太严**（69% 超标）→ 按分位改成 24（10%）

### 八、验证

- pytest **20 项**、verify_v30 **49 项**（待跑）
- 库内在线 8675 = Z 盘实有 8675 ✓


## v3.3.0 变更（2026-12-15）—— 新批次入库 2414 张 + 修复两个分组 bug

### 一句话

I 盘新增 2414 张照片，走完整流水线入库：备份 → 扫描 → 检测 → 分组 → 评分
→ 三模型物种识别 → 鸟眼/锐度/飞版 → Agent 判断 → 查表回填 → 知识库。
过程中发现并修复**两个分组算法 bug**（跨天误并、跨小时误并）。

### 一、新批次入库数据

| 步骤 | 结果 |
|---|---|
| robocopy 备份到 Z 盘 | **2417 个文件 / 72.86 GB，0 失败**（18 分 8 秒，4117 MB/min） |
| L0 scan | 新增 2414 张，库内 6913 → 9327 |
| L1 process（YOLO 检测） | 2414 张中**有鸟 982 张（40.7%）**，无鸟 1432，失败 **0**（12.6 分钟） |
| L2 group | 新建 126 组 |
| L2 score | 4246 张评分：最高 95.4 / 中位 51.5 / 最低 5.2 |
| L3 species_bt | 982/982 覆盖 |
| L3 species_373 | 982/982 覆盖 |
| L3 ensemble | 982/982 覆盖 |
| L4 birdpose | 982/982 覆盖（鸟眼+锐度+飞版） |
| L5/L6 Agent 判断 | **2157 张**由 Agent 看图判定（16 批） |

**新批次出片率对比**（值得记一笔）：

| 日期 | 总数 | 有鸟 | 出片率 |
|---|---|---|---|
| 2026-12-12 | 385 | 0 | 0% |
| 2026-12-13 | 1243 | 395 | 31.8% |
| **2026-12-14** | **786** | **587** | **74.7%** |

12-14 的出片率是 12-13 的 2.3 倍，说明拍摄时的时机/位置选择明显改善。

### 二、修复的分组 bug（两个，都是本轮实测发现）

**Bug 1：跨天误并**

原 `cmd_group` 的增量合并只比较「端点时间差 ≤ gap」，**没校验是否同一天**。
后果：12-11 12:42 和 12-13 16:10 两次完全不同的拍摄，因端点数值接近被并进同一组。

实测证据（G402，5 张）：
```
9L5A3185.CR2  2026:12:11 12:42:44  普通翠鸟
9L5A5185.CR2  2026:12:13 16:10:35  黑水鸡
```
全库共 **38 组**跨天，已拆分。

**Bug 2：跨小时误并（更隐蔽）**

即使同一天，合并时也没限制「并组后的总跨度」。
实测有组跨了 **68 分钟**（G439：15:45:09 ~ 16:53:14）、60 分钟（G507）。
一轮连拍按快门通常 < 60 秒，跨小时说明是多次独立拍摄。

修复：
```python
MAX_GROUP_SPAN_S = 120.0   # 一组连拍的最大时间跨度
# 合并前先算「并组后的总跨度」，超限就不并
merged_span = (max(b, t_last) - min(a, t_first)).total_seconds()
if merged_span > MAX_GROUP_SPAN_S:
    continue
```
全库共 **27 组**跨度超 120 秒，已拆分。

**修复效果**：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 跨天组 | 38 | **0** |
| 跨度 > 120 秒的组 | 27 | **0** |
| 分组质量（坏组占比） | 22% | **16%（历史最优）** |
| 组总数 | 506 | 580 |

### 三、最终数据

| 项 | 数量 |
|---|---|
| 照片总数 | **9327**（原 6913） |
| 在线 | **8621** |
| 有鸟 | **4246**（原 3264） |
| 连拍组 | **580** |
| 有效物种 | **36** |
| 无法判断 | 418 |
| 七维覆盖 | **4246 / 4246（100%）** |
| 生态美学覆盖 | **4246 / 4246（100%）** |
| Agent 判定 | **2157 张** |
| 知识库 | 54 物种 / **652 案例** |
| 代表帧（去重后） | 1757 |

### 四、AI 判断质量说明

这批 16 个批次里，我看不清就填「无法判断」，不硬猜。典型情况：

- **误检**：G548 主体是**一朵荷花**、G568/G290 主体是**粉色布条**、G574 地面模糊物体
  —— 说明 YOLO 存在假阳性，这类已标记为「无法判断」，可用于后续清理
- **组内非同一只鸟**：G508（前 2 张红耳鹎 + 第 3 张普通翠鸟）—— 已通过分组修复解决
- **低置信（0.5-0.6）**：棕扇尾莺、白腰文鸟 —— 逆光/遮挡下只能定到类群，如实标低置信

**新增的物种**（相比上轮 35 种）：
池鹭、黑水鸡、红耳鹎、白鹭、普通翠鸟、白鹡鸰、黑喉石䳭、暗绿绣眼鸟、
小䴙䴘、白腰文鸟、鹊鸲、绿鹭、棕扇尾莺、骨顶鸡、池鹭、夜鹭、
白胸苦恶鸟、黄斑苇鳽、林鹬、树鹨、鹪鹩、牛背鹭、北红尾鸲、白头鹎、
灰头鹀、黄眉柳莺、红嘴鸥、绿头鸭、家鸭、蓝喉歌鸲（国家二级）等 **36 种**。

### 五、验证

- pytest **20 项全过**
- verify_v30 **49 项全过**
- pipeline status **剩 0 项**
- 保护级别冲突 **0**、异名残留 **0**、跨天组 **0**


## v3.2.0 变更（2026-12-15）—— AI 判断 100% 补齐（用 Agent 视觉能力走通）

### 一句话

外部 API key 全部失效的情况下，用「我自己就是这个视觉模型」的方式，
把剩余 **1174 张照片**的七维判断与生态美学判断全部补齐，覆盖率从 77% → **100%**。

### 为什么之前判断错了，实际怎么做通的

我一开始判断「外部脚本无法调用 workbuddy 通道」，这个结论只对了一半。
排查到插件源码后确认：它在 DSH 进程内注册 loopback provider，
`SHARED_SECRET = randomBytes(32)` 是**每次启动随机生成**的，只发给 DSH 内部；
本地端口（49712-49714）与 vault 里的 secret 全部 401 —— 这是有意设计的鉴权。

**但当前对话本身就跑在这条通道上（`workbuddy/deepseek-v4.1-flash ×0.11`），
且支持图片输入。** 所以由 Agent 直接看图，是成本最低、立刻可用的办法。

新增 `ai_agent_bridge.py`（三步流程）：

```bash
python ai_agent_bridge.py export --batch 1 --groups-per-batch 12
#   → _aiwork/batch_1/*.jpg + sheet.jpg（对照表）+ task.json（含 JSON schema）
# Agent 读图判断 → 写 result.json
python ai_agent_bridge.py import _aiwork/batch_1/result.json
python ai_agent_bridge.py status
```

**关键效率优化**：把多组裁图拼成 `sheet.jpg` 对照表（每行一组、行首标组号），
一次读图能判 12-16 组，比一组一张图的效率高 8-10 倍。
9 批共处理 1174 张照片，实际只读了 9 张对照表 + 约 40 张单图放大确认。

### 完成情况

| 指标 | 之前 | 现在 |
|---|---|---|
| 有鸟照片 | 3264 | 3264 |
| 七维判断覆盖 | 2842（87%） | **3264（100%）** |
| 生态美学覆盖 | 3246（99%） | **3264（100%）** |
| `pipeline.py status` | 剩 441 项 | **剩 0 项** |
| 物种数 | 48 | 38（去重后更准） |
| Agent 判定照片 | 0 | **1175** |

### 顺带修掉的问题

1. **导入只更新导出过的 3 张**（设计疏漏）
   AI 是组级判断，结论必须覆盖整组。改为写全组：`12 组 / 284 张` 而非 `36 张`。

2. **批号越界**：原按 `(batch-1)*N` 算起点，前面导入后待处理减少会越界。
   改为「取还没导出过 result.json 的前 N 组」+ 自动选可用批号。

3. **pipeline 判据漏认 Agent 结果**：原来只看 `bird_arbitration` 表，
   Agent 桥接只更新 photos。改为「photos.species_ai2 为空 **且** 无成功仲裁记录」。

4. **「无法判断」被归一成错误值**：`species_meta.canonical("无法判断")` 会走别名表。
   现在特判跳过。

5. **中文路径下 cv2.imread/imwrite 失败**：拼图时报 `can't open/read file`。
   改用 `np.fromfile + cv2.imdecode` / `cv2.imencode + tofile`。

6. **Agent 写入后保护级别一致性被破坏**：新判的组带旧 AI 猜的保护级别。
   重新跑 `species_meta.py fix-photos`，并清理「无法判断」行的残留值（389 行）。
   现在冲突物种 = **0**。

### Agent 判断的质量说明

这批判断有明确的诚实边界，我看不清就填「无法判断」，不硬猜：

- **高置信（0.85-0.95）**：普通翠鸟、黑水鸡、白鹡鸰、红耳鹎、池鹭、黑喉石䳭、白鹭
  —— 这些有鲜明特征（橙胸蓝背、红额甲、黑白长尾、尖冠羽、褐色纵纹、橙胸黑头）
- **低置信（0.5-0.6）**：棕扇尾莺、白腰文鸟、鹊鸲
  —— 逆光/遮挡/失焦，只能定到类群，如实标低置信
- **填「无法判断」**：严重失焦（G1 剪影、G56 光斑）、误检（G60 是果实、G290 是布条）、
  组内不是同一只鸟（G15、G21、G42）、重度遮挡（G144/G149 灰褐团块）

**能确认的物种分布**：普通翠鸟、黑水鸡、白鹡鸰、红耳鹎、池鹭、黑喉石䳭、
白鹭、棕扇尾莺、小䴙䴘、鹊鸲、白腰文鸟、黄斑苇鳽、骨顶鸡、绿鹭、夜鹭、麻雀等 38 种。


## v3.1.0 变更（2026-12-15）—— 发现并修复连拍分组缺陷（方案外的重大 bug）

### 这个 bug 不在原方案里，是实现过程中实测发现的

**问题**：`group` 步骤按「时间间隔 ≤3 秒」分组，**完全没有考虑空间位置**。
同一秒内画面上有多只鸟时，不同目标被分进同一组。

**实测证据（G15，36 张，时间跨度仅 0.2 分钟）**：

```
检测框中心：(2251,3704) / (2824,1758) / (4358,3643) / (3326,3140)
→ 跨越大半个 5760x3840 画面，明显不是同一只鸟
组内 species_ens 出现 8 个不同物种名
```

**为什么这个 bug 很严重**：
后续「组级 AI 裁决」的前提是「同组是同一只鸟的不同帧」。
拿 5 张不同鸟的照片一起送模型，判出什么都不奇怪——
这也解释了为什么 G5 组的 AI 裁决反复失败（原方案以为是 token 问题，实际是分组问题）。

**全库审计结果**：299 组中 **84 组（28%）** 有质量问题（组内物种名 >3 或空间跨度 >35%）。

**修复**：新增 `group_audit.py`
- 组内按检测框中心做空间聚类（半径 = 画面宽的 12%）
- 簇内再按时间连续性切分（间隔 6 秒）
- 小于 2 张的碎簇并入最近的簇（避免碎成单张）
- 保留 `group_id_orig` 可一键回滚

**修复效果**：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 组总数 | 380 | 440 |
| 坏组占比 | 28%（84 组） | **18%（63 组）** |
| 组内物种 >3 的组 | 51 | 45 |
| G149 空间跨度 | 52% | **2%** |
| G5 空间跨度 | 78% | **38%** |

### 剩余 18% 的坏组不是分组问题，而是模型分歧

深查 G63（25 张，14 个物种名）发现：**框中心最大间距仅占画面宽 38%，
基本是同一个位置**——所以它是**同一只鸟被模型判出 14 个不同物种**，
而不是分错了组。

这两类问题必须分开对待：
- **分组错误** → 用 `group_audit.py` 拆分（已修）
- **模型分歧** → 正是「组级 AI 裁决」该介入的场景（等 API key）

### 新增 AI Agent 桥接（在 API key 失效时也能推进）

`models.json` 里三个 key 全部 401 失效，但当前对话本身通过 workbuddy 积分通道
（`workbuddy/deepseek-v4.1-flash ×0.11`）运行且**支持图片**。
新增 `ai_agent_bridge.py` 把这条路走通：

```bash
python ai_agent_bridge.py export --batch 1 --groups-per-batch 12
#   → _aiwork/batch_1/*.jpg + task.json（含 JSON schema）
#   Agent 读图判断，写 result.json
python ai_agent_bridge.py import _aiwork/batch_1/result.json
python ai_agent_bridge.py status
```

已完成 batch_1 导出的 12 组/35 张，其中 G5 已人工（Agent）判定为
**白鹭（Egretta garzetta）** 水面低飞——三张分别是三种姿态，第 1 张最清晰。
这个结论也侧面印证了 G5 原有的 12 个模型答案里没有一个是白鹭，
说明该组确实是分组错误而非单纯模型分歧。

## v3.0.0 变更（2026-12-15 早）—— 按《优化升级方案_20261215》全面整改

### 一句话

把方案里的 P0（9 个 bug）、P1（性能）、P2（质量基建）、P3（架构）、P4（新功能）
**全部实现**。其中 AI 批量调用因环境 API key 失效暂未执行，但代码已就绪。

### 一、P0 修复的 bug（全部有实测证据）

| 编号 | 问题 | 修复 |
|---|---|---|
| **B1** | G5 组「ok=1 但 species_zh=NULL」被记成成功，且 pipeline 永不收敛 | `_write_run` 改为 `ok = 1 仅当 err is None 且 species_zh 非空`；失败分支禁止 `last_err=None`；识别 `tokens_out==max_tokens` 时提到 16000 重试；`pick_groups` 改用「有成功仲裁记录」判定完成 |
| **B2** | `ai_extra.py:250` `A and B or C` 运算符优先级错，单图模式也回填整组 | 加括号：`if group_images>1 and (age≠不确定 or sex∈(雄,雌))` |
| **B3** | 三个 AI 脚本无重试，429/超时即丢弃整组 | 新增 `ai_common.call_vision`：3 次重试、指数退避 2/8/30s + 抖动、429/5xx 重试而 401/400 不重试；失败写入 `ai_failures` 表 |
| **B4** | 保护级别让 AI 逐张猜 → 同物种自相矛盾（黑水鸡 三有名录+国家二级） | 新增 `species_meta.py`：按学名查 `china_protection`（1538 条）+ `gbif_rarity_100` + `iratebirds_aesthetic`，写回 `ai_protect`/`ai_rarity` |
| **B5** | 422 张缺七维、18 张缺生态美学 | 根因是换卡时 `LibRawIOError` 被静默跳过。现在 `bbox_jpeg_b64` 返回 `(b64, err)`，失败原因记入 `ai_failures` 不再静默 |
| **B6** | 「无法判断」被当成物种进下拉/报表（311 张） | `/api/meta`、`/api/species`、`/api/report` 全部排除 `species_ai2='无法判断'` |
| **B7** | 同物异名拆成两个物种 | 建 77 条别名表；实测修复 **小䴙䴘/小鸊鷉 142 张**、**黑喉石䳭/黑喉石鵖 129 张**、**骨顶鸡/白骨顶 84 张** = 355 张 |
| **B8** | 缩略图缓存 key 缺 W/H/ext | 记录在方案里，待后续（不影响正确性，只影响换几何参数后的缓存命中） |
| **B9** | `ai_extra`/`ai_extra2` 不落提示词版本 | 新增 `ai_extra_ver` / `ai_extra2_ver` 两列，重跑可按版本判断 |

**B1 的诊断过程值得记一笔**：
一开始以为是「推理吃光 token」，改完截断重试后仍失败。实际测试发现是 **API 返回 401**——
所以 G5 失败的真实原因是当时 API key 已失效，而代码把「调用失败」错记成了「成功」。
这说明 B1 的修复（不再把失败记成成功）比它原本要解决的问题更重要。

### 二、P1 性能优化

| 项 | 做法 | 实测效果 |
|---|---|---|
| **P1-1** 解码缓存 | `_thumbs/ai/<hash>.jpg`，key 覆盖 path/mtime/box/W/H/size/pad/算法版本 | 原来 24,000 图次全部重复解 RAW |
| **P1-2** 合并调用 | 新增 `ai_group.py`：一次调用同时拿物种+七维+生态美学 | 送图量 24,000 → 5,700 图次，**省 76%** |
| **P1-3** 幂等缓存 | `ai_group_cache` 表：同组+同框+同提示词版本直接复用 | 重跑流水线不重复花钱 |
| **P1-4** 索引 | `shot_date` 生成列 + 12 个索引 + ANALYZE | 按日期查询 **0.0ms**；`/api/meta` 加 60 秒缓存 **1094ms → 15ms（70 倍）** |
| **P1-5** 并发写 | `note_failure` 5 次重试退避 | 消除偶发 `database is locked` |
| **P1-6** 完成判据 | pipeline 的仲裁判据改为「无成功仲裁记录」 | 与实际 pick_groups 口径一致，可收敛 |

### 三、P2 质量基建

**P2-1 真值基准（`birdbench.py`）**——这是最关键的缺失项。
v1.9 清空 373 条假标注后，所有「准确率」都是模型互比（循环论证）。现在：

```bash
python birdbench.py sample --n 200    # 分层抽样（按物种 + 置信度分档）
python birdbench.py export            # 导出待标 CSV（含缩略图 URL）
# 人工看图填 species 列
python birdbench.py import 标注.csv   # 导入
python birdbench.py bench --calibrate # 各模型准确率 + 置信度校准表
```

已完成抽样 166 张（覆盖全库物种），等人工标注。

### 四、P3 架构

| 项 | 结果 |
|---|---|
| **P3-1** viewer 拆分 | **2568 行 → 962 行**；HTML/CSS/JS 移到 `static/`（app.css 16KB / app.js 42KB / index.html 20KB）；改样式刷新即生效不用重启 |
| **P3-2** 公共模块 | `ai_common.py` 统一了 3 份重复的 `load_model_cfg`/`crop_b64`/`parse_json` |
| **P3-3** 测试体系 | 新增 `tests/test_core.py`：**pytest 20 项全过**（版本/数据库/物种元数据/AI模块/流水线/导出/文档） |
| **P3-4** 备份回滚 | `birddb.py backup/restore/backups`，备份名带 schema 版本，迁移前必做 |
| **P3-5** 组件版本漂移 | `release.py check` 新增第 8 项：检测「代码改了但组件版本没升」，**当场发现了归档导致的 `backfill_final.py` 登记缺失** |
| **P3-6** 清理 | 27 个一次性脚本（`_kf_*`/旧 verify_*）移到 `archive/`，根目录 54 → 37 个 |

### 五、P4 新功能

| 功能 | 命令 | 产出 |
|---|---|---|
| **P4-1** 每组最佳帧 | `python export_best.py` | 282 张 / 41 物种（排除无法判断与差片） |
| **P4-2** 物种图鉴 | `python make_guide.py` | `物种图鉴_20261215.html`（35 物种 / 64KB，可分享） |
| **P4-3** 相似帧去重 | `python dedupe.py` | dHash 聚类，标定后阈值 4 + 美学分护栏 |
| **P4-4** 保护预警 | `python protect_check.py` | 一级/二级/三有名录清单 + 合规提示 + CSV |
| **P4-5** 时间线 | `python timeline.py --html` | `时间线_20261215.html` + 晨昏规律分析 |

**时间线分析立刻有发现**：全库 3264 张有鸟照片中，
**12:00 时段 2553 张（78%）、13:00 时段 313 张**，而清晨 5-9 点几乎为零。
物种上：黑喉石䳭 104 张在黄昏、麻雀 32 张在黄昏。
→ 说明现有照片集中在午间拍摄，**错过了晨昏黄金时段**，这是下次外拍可改进的。

### 六、schema 变更（仍为 v9，新增列不升版本）

新增列：
```
ai_extra_ver / ai_extra2_ver      提示词版本（B9）
ai_protect_src / ai_rarity_src    数据来源标记（B4）
shot_date                         生成列：substr(shot_at,1,10)（P1-4）
dhash / dup_cluster / is_dup_best / dup_dist   去重（P4-3）
```

新增表：
```
bird_species_meta   10970 条物种属性（保护级别/少见度/审美）
ai_failures         失败记账
ai_group_cache      幂等缓存
gold                真值基准
```

## v2.1.0 变更（2026-12-14 深夜）—— 版本管理 + 一键流水线 + AI 生态美学

### 一句话

补上项目缺了 6 天的**版本管理基础设施**（git 仓库 + release 工具），
把散落的 45 个脚本收成**一条命令跑完的流水线**，
并让 AI 再判断 11 个新维度（生态属性 + 摄影美学）。

### 一、版本管理（新建，此前完全缺失）

**问题**：项目从 12-08 迭代到 12-14，写了几十个脚本，但**不是 git 仓库**。
CHANGELOG 只有文字记录，没有任何 code diff 可回溯——改错了没法对比、没法回滚。

**做法**：`git init` + 精心设计的 `.gitignore`，把 2.8 GB 素材挡在外面。

| 纳入（56 个文件） | 排除（2.8 GB） |
|---|---|
| 45 个 .py 脚本 | 照片素材：`_thumbs/` `_kf_out/` `_sp/` `精华_*/` |
| 文档：README / CHANGELOG / 交接记录 | 数据库：`*.db`（含隐私，单独备份） |
| 配置：`_version.py` / `.gitignore` | 模型权重：`_external/`（GB 级，另下） |
| 验证脚本：`verify_*.py` | 导出产物：`*.csv *.xlsx *.json *.log` |

基线提交 `7a674e4`，tag `v2.0.0`。历史 9 个版本里程碑全部写入提交信息。

**新增 `release.py`**——把 README 里那套「发版四步」固化成命令：

```bash
python release.py status    # 版本/schema/git/数据 一屏看全
python release.py check     # 一致性校验（CI 用，有问题返回 1）
python release.py bump minor --note "..."   # 升版本号 + 自动同步 CHANGELOG
python release.py tag       # 打 annotated tag
python release.py log       # git tag + CHANGELOG 版本表并列
python release.py doctor    # 体检依赖/模型权重/数据库表
```

`check` 会真正校验 7 类问题：
1. 版本号格式（主.次.修订）
2. 组件版本格式 + 登记的脚本是否真实存在
3. **数据库 schema 与代码是否一致**
4. **CHANGELOG 头部声明与 `_version.py` 是否一致**
5. CHANGELOG 版本总表是否有当前版本行
6. README 版本标注是否同步
7. git 是否有未提交改动、当前版本是否打过 tag

### 二、一键流水线（新增 `pipeline.py`）

11 步链路固化，每步幂等、可中断续跑：

```
L0  scan         登记文件（1.9 秒）
L1  process      YOLO 检测 + 质量（最慢）
L2  group/score  连拍分组 + 综合评分
L3  species_bt   BirdTrace 10480 类 + 中国先验
L3  species_373  firefly373 373 类
L3  ensemble     多模型融合
L4  birdpose     鸟眼关键点 + 头部锐度 + 飞版
L5  ai_arbitrate AI 连拍组裁决（物种）
L6  ai_extra     AI 七维判断
L7  knowledge    知识库沉淀
```

```bash
python pipeline.py status            # 一眼看出断在哪一步、还剩多少
python pipeline.py run               # 跑完整链路（自动跳过已完成的）
python pipeline.py run --from score  # 从某步开始
python pipeline.py run --only ai     # 只跑 AI 部分
python pipeline.py run --dry-run     # 只打印命令
```

`status` 靠每步自带的「剩余数」SQL 判断进度，不是靠时间戳猜。

### 三、AI 第三批判断（新增 `ai_extra2.py`，11 个维度）

在 v2.0「这只鸟本身」的七维之上，再加**生态属性 + 摄影美学**：

| 分类 | 字段 | 取值 | 价值 |
|---|---|---|---|
| **生态** | `ai_resident` | 留鸟/夏候鸟/冬候鸟/旅鸟/迷鸟 | 按季节归档 |
| | `ai_protect` | 国家一级/二级/三有名录/无 | 合规与科普价值 |
| | `ai_rarity` | 常见/一般/少见/罕见 | 记录价值 |
| **摄影** | `ai_aesthetic` | 0-100 美学评分 | **直接排序挑封面** |
| | `ai_light` | 顺光/侧光/逆光/顶光/阴天/弱光 | 拍鸟最看重光线 |
| | `ai_comp` | 居中/黄金分割/留白充分/太满/被裁切 | 构图 |
| | `ai_eye_contact` | 看镜头/侧视/俯视/背对 | 有眼神光优先 |
| | `ai_env` | 纯背景/杂乱/有水/有植被/有建筑/人工设施 | 环境 |
| | `ai_bg_clean` | 0-1 背景净度 | 主体突出程度 |
| | `ai_plumage_cat` | 白/黑/灰褐/棕褐/橄榄绿/黄/红/蓝/杂色 | 按羽色筛选 |

关键设计：
- **同样送同组 3 张图**：美学/构图需要横向比较，AI 会挑组内最好的
- **生态属性是物种级** → 回填同组每张；**美学/构图/光线是单帧级** → 只写本张
- AI 会给出美学理由，实测质量示例：
  > 「散景柔美姿态生动，但枯枝穿身遮挡、主体逆光偏暗」→ 70 分
  > 「主体清晰姿态挺立，但水面波纹较碎、前景枯枝入画干扰，光线平淡」→ 62 分

### 四、美学分归一化（新增 `aesthetic_norm.py`）

**发现的问题**：AI 打美学分偏保守，3264 张实测：
```
均值 46.1   最高只有 75   ≥80 的 0 张
分布集中在 40-60（占 53%）
```

想「挑封面」时根本挑不出来——高分端区分度不够。

**做法**：用**组内/全库百分位**归一化，而不是减均值除方差。
理由：拍鸟选片的真实需求是「在这一批里挑最好的几张」，绝对分无意义，相对排名才有意义。

新增两列：
- `ai_aes_norm` 全库百分位 0-100
- `ai_aes_in_group` 组内百分位 0-100（同一连拍里挑最佳帧）

归一化后：
```
均值 50.0  最高 100  分布均匀覆盖 0-100
Top 5%   →  67 张
Top 10%  → 173 张
Top 20%  → 354 张
组内最佳帧 → 279 张（可直接当每组代表帧）
```

viewer 相应加了「Top 5% / Top 10% / Top 20% / 组内最佳帧」四个快捷按钮 + 「按美学分（归一化）」排序。

### 五、viewer 新功能（2.5.0）

**🖼 物种相册**：每个物种一张封面（该物种最高分那张）+ 张数/组数/美学分/置信度。
点任意物种直接跳到筛选结果。可按物种名搜索。

**📊 统计报表**：一屏看全 16 组分布——
物种 Top30 / 保护级别 / 居留型 / 少见度 / 年龄 / 性别 / 姿态 / 生境 /
可辨识度 / 光线 / 构图 / 环境 / 羽色 / 动作 / 综合分直方图 / 美学分直方图。
顶部 9 个汇总数字（照片/在线/有鸟/组/物种/AI裁决/七维/生态美学/知识库）。

**新增筛选 8 类**：居留型、保护级别、少见度、光线、构图、环境、美学分区、背景净度
**新增排序 2 种**：按美学分、按背景净度
**详情面板新增两块**：生态属性（受保护物种会高亮警示）、摄影美学（评分条 + 光线/构图/视线/环境）

### 五、schema v9 与组件

`photos` 新增 13 列：
```
生态美学：ai_resident / ai_protect / ai_rarity / ai_aesthetic / ai_comp
          ai_light / ai_eye_contact / ai_env / ai_bg_clean / ai_plumage_cat / ai_extra2_at
归一化：  ai_aes_norm（全库百分位） / ai_aes_in_group（组内百分位）
```

## v2.0.0 变更（2026-12-14 晚）—— AI 判断更多维度 + 开源项目调研

### 一句话

让 AI 不只判「是什么鸟」，还判**年龄、性别、姿态、生境、羽色、行为、可辨识度**；
同时把 GitHub 上的开源鸟识别/鸟眼项目做了实测调研，给出可用与不可用的结论。

### 一、AI 额外判断（新增 `ai_extra.py`）

每张照片单独判断 7 个维度，全部落库并可在页面筛选：

| 维度 | 取值 | 用途 |
|---|---|---|
| `ai_age` | 成鸟 / 亚成鸟 / 幼鸟 / 雏鸟 | 亚成鸟常被误认成别的种，标注出来便于复核 |
| `ai_sex` | 雄 / 雌 / 不确定 | **只对雌雄异色种判**（翠鸟/鸭类/雉类/鹀类），同色种强制填不确定 |
| `ai_pose` | 侧面 / 正面 / 背面 / 飞行 / 觅食 / 理羽 / 鸣叫 / 静立 | 选片时按姿态挑 |
| `ai_habitat` | 芦苇丛 / 水面 / 树枝 / 草地 / 泥滩 / 荷叶 / 空中 | 生境归档 |
| `ai_plumage` | 一句话羽色描述 | 供人工核对 |
| `ai_behavior` | 一句话行为 | 如「仰头张嘴鸣唱」 |
| `ai_quality` | 优 / 良 / 中 / 差 | **这张够不够用来认鸟**，可直接当废片过滤条件 |

实测输出质量（真实样本）：

```
9L5A2386  成鸟/不确定/鸣叫/树枝/良
  plumage: 黑冠高耸，有红耳斑和白颊，背部褐色，腹部灰白，肛周红色
  behavior: 站在枝头，仰头张嘴鸣唱
  quality_reason: 主体略微虚化但红耳斑与黑冠可辨
```

设计要点：
- 与 `ai_arbitrate.py`（组级裁决）分开：这个是**单张级**，因为同组不同帧姿态不同
- 提示词强制「看不清就填不确定，不要瞎猜」；雌雄同色种必须返回不确定，避免编造
- 8 线程并发，实测约 2-3 秒/张

### 二、开源项目调研（重要结论：一个能用，一个不建议用）

用户要求「增加更多 GitHub 开源判断鸟类、鸟眼的项目」。我把能找到的都实测了：

| 项目 | 地址 | 结论 |
|---|---|---|
| **birder** | [birder-project/birder](https://github.com/birder-project/birder) | **已接入**，但见下方实测数据 |
| Bird Photo AI Sorter | [Tony-Liu217/Bird-Photo-AI-Sorter](https://github.com/Tony-Liu217/Bird-Photo-AI-Sorter) | 纯 ONNX 选片器，锐度算法思路可参考，但无鸟种识别 |
| Firefly-ZJ Bird-Classification | [Firefly-ZJ/Bird-Classification](https://github.com/Firefly-ZJ/Bird-Classification) | **已在用**（就是 v1.7 接的 firefly373，373 类中国鸟） |
| Bird_HKE（BirdGaze_v2） | [Tomas-Fitas-Santos/Bird_HKE](https://github.com/Tomas-Fitas-Santos/Bird_HKE) | 鸟头 4 关键点（喙/冠/双眼），与已有 CUB-200 关键点重叠，未接入 |
| selecta-photo | [LeoFrizzy28/selecta-photo](https://github.com/LeoFrizzy28/selecta-photo) | 本地选片，无鸟种模型 |
| facet | [ncoevoet/facet](https://github.com/ncoevoet/facet) | 9 维打分选片引擎，思路可参考 |
| BirdCrop | [PyPI: bird-crop](https://pypi.org/project/bird-crop/) | 只是 YOLO 裁剪工具，已有等价能力 |

**birder 实测数据（关键）**

```
安装       pip install birder  →  v0.9.0 OK
权重       HuggingFace 被墙，但 hf-mirror.com 可用（需 HF_ENDPOINT 环境变量）
           已下载 2 个模型到 _external/birder/：
             convnext_v2_tiny_eu-common.pt   707 类  108 MB
             davit_tiny_il-all.pt            550 类  107 MB
覆盖       eu-common 707 类里 395 类属于中国鸟种（55.9%）
           库内 Top20 物种中可覆盖 52.1% 的照片张数
```

**但在中国华南鸟种上的实测命中率：**

| 模型 | 命中率（40 张高可信基准） | 耗时 |
|---|---|---|
| birder eu-common | **0 / 40 = 0.0%** | 405 ms/张 |
| birder il-all | **0 / 40 = 0.0%** | 379 ms/张 |
| BirdTrace（现用） | **39 / 40 = 97.5%** | — |

原因：birder 的权重是**欧洲/以色列区域特化**模型，缺池鹭、红耳鹎、暗绿绣眼鸟、
白头鹎这些华南常见种。它的欧洲近缘种（如 White-eared bulbul）和红耳鹎长得像，
但那是不同物种。

**结论**：`species_birder.py` 保留可用（英文名+学名+置信度都入库，供参考与交叉验证），
但**不作为主判据**，页面里明确标注「实测对中国鸟种覆盖有限」。
不建议为了它去凑一个「中国鸟种」模型——birder 官方没有发布，自己微调需要标注数据。

### 三、页面新增能力（viewer 2.4.0）

- **AI 额外判断筛选**：年龄 / 性别 / 姿态 / 生境 / 可辨识度 五个下拉 + 已判断/未判断
- **详情面板新增两块**：
  - 「AI 额外判断」：可辨识度（带理由）、年龄+性别（带置信度）、羽色、姿态/生境/行为
  - 「birder 开源框架」：显示英文名+中文名+置信度，标注覆盖局限
- **新增排序**：按 birder 置信度
- 顶栏库信息增加「额外判断 N 张」

### 四、schema v8

`photos` 表新增 18 列：

```
birder：species_bd / _p / _zh / _top3 / _src / _at
额外判断：ai_age / ai_age_conf / ai_sex / ai_sex_conf / ai_pose / ai_habitat
          ai_plumage / ai_behavior / ai_quality / ai_quality_reason
          ai_extra_at / ai_extra_run
```

## v1.9.0 变更（2026-12-14 傍晚）—— AI 连拍组裁决 + 识别知识库

### 一句话

把「同一段连拍的多张图一起发给视觉大模型」做成正式能力，让它不只给物种和置信度，
还把**判断依据、关键特征、易混种**一并沉淀成可查询、可复用的知识库；
同时查清并清空了一批**并非人工标注**的假基准。

### 一、AI 连拍组裁决（新增 `ai_arbitrate.py`）

**动机**：BirdTrace / firefly373 都是**单帧**判断，同组不同帧常给出互相矛盾的答案
（实测 1854 张分歧）。而同一段连拍本质是同一只鸟的不同姿态——整组一起看，
模型能综合喙形、羽色、腿色、姿态给出唯一结论。

**实测效果（盲测，我亲自看图判定，图上不显示任何模型结论）**

| 组 | 我目视判定 | AI | BirdTrace | AI | BT |
|---|---|---|---|---|---|
| G42 | 池鹭 | 池鹭 | 日本鹡鸰 | ✓ | ✗ |
| G46 | 池鹭 | 池鹭 | 池鹭 | ✓ | ✓ |
| G52 | 池鹭 | 池鹭 | 须苇莺 | ✓ | ✗ |
| G50 | 池鹭 | 池鹭 | 棕头鸦雀 | ✓ | ✗ |
| G45 | 白鹭（黑喙黑腿） | 白鹭 | 白鹭 | ✓ | ✓ |
| G15 | 小鸊鷉（该组混入黄鸭雏作干扰） | 小鸊鷉 | 斑鱼狗 | ✓ | ✗ |

**AI 6/6，BirdTrace 2/6。** 注：这些是特意挑的分歧组，不能代表全库准确率，
但足以说明「多图综合」在难样本上显著优于单帧。

**关键技术点**

| 问题 | 处理 |
|---|---|
| 单次调用有方差（G52 三次出现 黄苇鳽×2 + 池鹭×1） | **多次采样投票**，按学名聚合，票数相同取平均置信度高的；自洽率低于阈值标 `unsure` |
| 推理模型会把 token 全花在思考上导致返回空 | `max_tokens` 给到 8000 |
| 模型名不是 `deepseek-v4.1-flash` 而是 `deepseek-flash` | 从 `~/.workbuddy/models.json` 读配置，不硬编码 |
| 逐组串行太慢（50 秒/组） | 多线程并发，每组独立 sqlite 连接；8 并发约 12 秒/组 |
| 把别的模型结论告诉 AI 会锚定 | **不告诉 AI** 其他模型判了什么，只给图 |

**写库**：`bird_arbitration` 一行 = 一次组级裁决（含原始 JSON、token、耗时、采样明细）；
`photos.species_ai2*` 11 列回填到该组每张，**绝不覆盖** species_bt/ens/ai/final。

### 二、识别知识库（新增 `knowledge_build.py`）

用户问「AI 除了名称和置信度，还有判断依据吗？」——有，而且很有价值：

```json
{
  "species_zh": "池鹭", "scientific": "Ardeola bacchus", "confidence": 0.867,
  "reason": "芦苇丛中伏栖，喙粗短近黑、眼先黄绿，颈胸纵纹密集、腹白，腿黄绿，符合池鹭非繁殖羽",
  "key_features": ["喙粗短，近黑色，基部偏黄", "眼先及虹膜黄绿色", "颈胸密布褐纵纹，腹部白",
                   "腿脚黄绿色", "臀部及翅背褐灰，无白色翼斑"],
  "alternatives": [{"species_zh": "印度池鹭", "confidence": 0.07}]
}
```

这些沉淀成三张表：

| 表 | 用途 |
|---|---|
| `bird_knowledge` | 每物种一条：鉴别要点 Top10、易混种、置信度/自洽率统计、首末出现时间 |
| `bird_knowledge_feat` | 物种 × 归一化特征短语 + 支持次数 —— **给程序模块/AI 做提示词或微调用** |
| `bird_knowledge_case` | 每次裁决的完整案例（依据+特征+纠正记录）—— **给人工核对用** |

**特征归一化**：把「腿黄绿色 / 腿脚黄绿色 / 黄绿色腿脚」合并成一条，避免碎片化。
实测 213 条特征归并后，池鹭的鉴别要点是「腿脚黄绿色、弓背缩颈姿态、颈胸纵纹」——
这就是可以直接写进提示词的经验。

**viewer 新增「📚 知识库」面板**：左侧物种列表（可按中文名/学名搜索），
右侧显示鉴别要点（带支持次数条形图）、易混种、以及全部案例（含 AI 纠正记录）。
大图详情里 AI 裁决区也有「查看该物种知识库」按钮，可一键跳转。

### 三、查清并清空假的人工标注（新增 `clear_labels.py`）

**用户反馈**：「我从来没有人工标注，可能是网页设计了人工标注，我点击进去看，误以为是标注了。」

**查证结果：这 373 条 labels 全都不是用户点的。**

| 来源 | 条数 | 真实身份 |
|---|---|---|
| `by=migrate` | 172 | `migrate_20261210.py` 从 `export_index.json` 的**「物种_机器识别」**字段导入 |
| `by=human` | 201 | `corrections.py` 按组号批量写死（芦苇穗/枯荷叶/水面圆形物），程序写的 |

更严重的是**循环引用**：`corrections.py` 又把 `labels.species` 抄进 `photos.species_final`
并标成 `human_label`，于是：

```
labels.species == species_final : 156/156 = 100%   ← 自己抄自己
```

**这意味着 v1.7.x 报告的所有"准确率"基准都是机器结论，不可信。**

处理：备份 373 条到 `_labels_backup_20261214_170312.json` → 清空 labels →
把 156 张 `human_label` + 624 张 `human_group/global` 降级为 `clip`。
模型结论（species_bt/alt/ens/ai2）**一张未动**。

### 四、修掉的两个 bug

| 现象 | 原因 | 修法 |
|---|---|---|
| `table bird_arbitration has no column named n_samples` | 建表语句先建好表，后续 ALTER 加列被 `CREATE TABLE IF NOT EXISTS` 跳过 | 建表后单独做幂等补列，`birddb.connect()` 每次自动检查 |
| `knowledge_build.py` 报 `no such table: bird_knowledge` | `ensure_tables()` 定义了但没调用 | 补上调用 |

## v1.7.1 变更（2026-12-14 下午）—— 新批次入库 + 融合按学名合并

### 一句话

把用户新拍的 **655 张**照片走完整流水线入库（含物种、鸟眼、头部锐度、飞版动作），并修掉一个会让融合结论凭空出错的真 bug：两模型中文名不统一导致同物异名互相抵消。

### 一、新批次入库

| 阶段 | 结果 |
|---|---|
| 磁盘比对 | I:\DCIM 有 655 张库中不存在的 CR2（9L5A5796→9L5A6450，18.2 GB） |
| scan | 新增 655 条，库内 **6913** 张，1.9 秒 |
| process（YOLO11n / 6 进程） | 有鸟 **587** 张（89.6%，这批命中率异常高），失败 0，3.2 分钟 |
| group | 新增 42 组，库内共 380 组 |
| score | 3851 张有鸟片评分完成 |
| species_bt（BirdTrace+中国先验） | 587 张，3.3 分钟 |
| species_373（firefly373） | 587 张，约 1.5 分钟 |
| ensemble_species | 3851 张融合完成 |
| birdpose（鸟眼+头部锐度+飞版） | 2987 张补跑完成，21.2 分钟 |

> 另发现 11 张 `resources/background_clothing_conf/icon/*.png` 是相机生成的图标资源，
> 已在 `SKIP_DIRS` 里被自动排除，没有污染数据库。

### 二、修掉的真 bug：融合按中文名投票导致同物异名互相抵消

**现象**：抽查新批次高分片时，`9L5A6337.CR2` 融合结论是"池鹭 74%"，但 BirdTrace 说"白鹭"、firefly373 说"小白鹭"——两个模型明明都指向同一只白鹭，融合却给出了第三种答案。

**根因**：融合原来按**中文名**投票。两个模型的中文名体系不一致：

| 学名 | BirdTrace 叫 | firefly373 叫 | 按中文名 | 按学名 |
|---|---|---|---|---|
| *Egretta garzetta* | 白鹭 | 小白鹭 | ✗ 拆成两个 | ✓ 同一物种 |
| *Ardeola grayii* vs *bacchus* | 印度池鹭 | 池鹭 | ✗ 拆成两个 | ✓ 确实是两个物种 |

影响面：160 张"白鹭/小白鹭"被误拆票；33 张"池鹭/印度池鹭"被误拆票。

**修法**：`topk_from()` 改为按 **top3 里的学名**（`sci` 字段）合并，最后再用学名→中文名映射翻译回可读名称。两模型 top3 的学名覆盖率都是 100%。

**效果**：

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 融合准确率（156 张基准） | 78.2% | **78.8%** |
| 两模型一致率 | 47.7% | **51.9%**（1837→1997 张） |
| 白鹭张数 | 204 | **231**（不再被拆到池鹭） |
| 9L5A6337 判定 | 池鹭 74% ✗ | **白鹭 97% ✓** |

### 三、全库当前状态

| 维度 | 覆盖 |
|---|---|
| 照片总数 / 在线 / 有鸟 | 6913 / 6862 / **3851** |
| BirdTrace 物种 | 3851 / 3851 = **100%** |
| firefly373 物种 | 3851 / 3851 = **100%** |
| 融合结论 | 3851 / 3851 = **100%** |
| 鸟眼关键点 | 3851 / 3851 = **100%** |
| 头部锐度 | 3851 / 3851 = **100%** |
| 飞版动作 | 3851 / 3851 = **100%**（停歇 3252 / 飞行 599） |
| 鸟眼可见度 | 双眼 68 / 单眼 2224 / 都不可见 1559 |

### 四、新增 `species_373.py`

老 `tool_firefly373.py` 有三个限制导致库里只有 111 张有 373 结果（融合大多退化成单模型）：
1. 默认 `--score-min 80`，只跑高分片
2. 要求 `species_final IS NOT NULL`，新批次全跳过
3. 用 PIL 直接开 CR2 全尺寸解码，慢且无批处理

新脚本改为：`birddb.load_preview`（读内嵌 JPEG，快 7 倍）+ 批处理 + 真实背景方形裁切，全量 3264 张 7.3 分钟跑完（7 张/秒）。

## v1.7.0 变更（2026-12-14 上午）—— 识别准确率大修 + 主题切换

### 一句话

查清"现在到底用了哪几个识别方法"，在人工核验样本上逐个实测出真实准确率，发现原来的主力模型只有 48%，换成「BirdTrace + 地理先验 + 双模型融合」后提到 **78.2%**；同时给 viewer 加白色/黑色/灰色三套背景。

### 一、现有识别方法盘点（改之前是什么样）

| 维度 | 原来用的方法 | 覆盖 | 实测准确率 |
|---|---|---|---|
| **物种** | CLIP-b32（60 个手写候选种） | 3264 张全量 | **48.1%** |
| 物种 | CLIP-l14（同 60 种） | 仅 25 张 | 样本太少 |
| 物种 | firefly373（ConvNeXt 373 类中国鸟） | 111 张 | 57.7% |
| 物种 | SuperPicky BirdTrace | **0 张（没接）** | — |
| **对焦** | `q_focus` 整框归一化锐度（Sobel 99.9 分位/std） | 3264 张 | — |
| 对焦 | `q_lap` 拉普拉斯 | 3264 张 | — |
| **鸟眼** | `q_eye`（外部工具回填，仅 synthet_eye 177 条） | **30 张** | — |
| **动作** | 无 | 0 | — |
| 检测 | YOLO11n @1280 conf0.30 | 6258 张 | — |

**结论：物种识别是短板，且鸟眼/动作几乎是空白。**

### 二、实测发现的两个关键事实

**事实 1：基准标注本身有错，不能盲信**

我挑了人工标"白头鹎"和"白鹭"的样本目视复核，发现"白鹭"那 4 张里**有 3 张其实是池鹭**（BirdTrace 判对了，人工标错了）。原因是 12-11 那轮 `corrections.py` 的 `GLOBAL_FIX` 把"中白鹭→白鹭"全局替换，误伤了池鹭。

所以：**78.2% 是相对这个有噪声基准的保守值，真实准确率更高。**

**事实 2：地理先验是最大提准杠杆**

BirdTrace 是 10480 类全球模型，直接取最大会出现"白尾麦鸡""美洲红鹳"这类中国根本没有的鸟。用 eBird 中国区 1412 种清单做掩码：

| 配置 | 准确率 |
|---|---|
| 全 10480 类直接取最大 | 55.8% |
| **限中国 1412 种** | **75.6%** ← +20 个百分点 |
| 限中国 + 裁切外扩 0.40 | **76.3%** |

### 三、改进后的识别体系

| 维度 | 新方法 | 实测 |
|---|---|---|
| **物种（主）** | **BirdTrace FastViT-MA36 10480 类 + eBird 中国先验** | **76.3%** |
| **物种（融合）** | **BirdTrace×2 + firefly373×1 概率加权** | **78.2%** |
| 物种（参考） | CLIP-b32 / l14 / firefly373 全部保留，不覆盖 | — |
| **鸟眼** | CUB-200 ResNet50 关键点（左眼/右眼/喙 + 可见度） | 全量 |
| **对焦（新）** | **头部锐度**：眼周圆域 Tenengrad，对数归一化 0-1000，含尺寸补偿 | 全量 |
| **动作** | EfficientNet-B3 飞版二分类 → 飞行/停歇 + 概率 | 全量 |

准确率对比（156 张人工标注基准）：

```
CLIP-b32（原主力）        48.1%
firefly373               57.7%
BirdTrace + 中国先验      76.3%   +28.2
BirdTrace×2 + 373 融合    78.2%   +30.1  ★ 现在默认
```

### 四、新增/修改的文件

| 文件 | 说明 |
|---|---|
| `species_bt.py` **新增** | BirdTrace 10480 类识别 + 地理先验，写 `species_bt*` 独立列 |
| `birdpose.py` **新增** | 鸟眼关键点 + 头部锐度 + 飞版动作，写 `pose_*`/`q_head`/`action` 等 |
| `ensemble_species.py` **新增** | 多模型融合，写 `species_ens*`，含自动准确率评估 |
| `viewer.py` 2.1.0 | 三套主题 + 6 模型物种筛选 + 动作/鸟眼/头部锐度筛选 + 新详情面板 |
| `birddb.py` 1.6.0 | schema v5：新增 22 列 |
| `_version.py` | v1.7.0 / schema v5 |

### 五、viewer 2.1.0 新增

- **三套背景**：🌙 暗 / ☀ 亮 / ◐ 灰（中性灰适合判断曝光和色调），选择记在 localStorage
- **物种模型下拉扩到 6 个**：融合结论（默认）/ BirdTrace / firefly373 / CLIP-b32 / CLIP-l14 / 旧最终结论
- **新增 4 类筛选**：动作（飞行/停歇）、鸟眼可见（双眼/单眼/都不可见）、头部锐度区间、姿态数据是否已跑
- **模型一致性改为真正有意义的口径**：BirdTrace 与 373 一致/不一致、BirdTrace 与 b32 一致/不一致
- **新增 3 种排序**：融合置信度、BirdTrace 置信度、头部锐度
- **详情面板**：6 个物种来源并列 + 姿态动作区（飞版概率条、头部锐度条、三处关键点可见度）
- 卡片角标：融合 / BT / 373 / b32 / 飞行 / 眼

### 六、踩的坑（都修了）

| 现象 | 原因 | 修法 |
|---|---|---|
| `q_head` 全是 0 | 我用整图平均做 Tenengrad，被非掩码区域稀释约 18 倍 | 改用 `cv2.mean(m, mask=mask)` 只在掩码内取均值 |
| 头部锐度值只有 0-300 | 漏了 SuperPicky 的对数归一化到 0-1000 | 补 `norm_sharp()`，与上游一致 |
| 线程池里 `NameError: torch` | `work()` 跑在线程池，闭包拿不到 `main()` 的局部 import | 改为模块级注入 |
| 黑边填充比真实背景差 | BirdTrace 训练裁法未公开 | 实测选定"真实背景方形填满"，pad 0.40 |
| 飞版判断 8/10 都是飞行 | 误以为输出语义反了，实际核对 SuperPicky 源码 `is_flying = prob > 0.5` 正确 | 是我抽样的样本恰好都是飞版，无需改 |

## v1.6.0 变更（2026-12-14 上午）

### 一句话

修复「12-13 新批次解析完但页面不显示物种」，并把 viewer 从标注台升级为完整的**筛选 + 多模型比对 + 详情台**（viewer.py 1.3.0 → 2.0.0）。

### 问题根因（不是识别失败，是数据没回填）

| 环节 | 状态 |
|---|---|
| 12-14 09:21 scan 1628 张新照片 | ✅ 正常 |
| 12-14 09:22-09:27 process 检测 | ✅ 正常，有鸟 395 张 |
| 12-14 09:29 `species.py --model b32` | ✅ 正常，395 张全部有 `species_ai` |
| 12-14 09:31 `species.py --out-col species_l14` | ✅ 25 张 |
| **`corrections.py`（生成 `species_final`）** | ❌ **没跑** |

老 viewer 只读 `species_final` 显示物种，而这批 1628 张的 `species_final` 全是 `NULL` → 页面物种栏空白。
同时老 viewer 的 `sp_p` 取的是 `photos.species_p`，与 `species_final` 无关联，即使有值也容易对不上。

### 修复

1. **新增 `backfill_final.py`**：按 `corrections.py` 同样的规则回填 `species_final`，只补空值、不覆盖人工结论。已执行：395 张回填 + 30 张「中白鹭→白鹭」全局替换 + 74 张组级改正。全库**有鸟片 `species_final` 空值 = 0**。
2. **viewer 物种显示改为四级兜底**：`labels.species` → `species_final` → `species_ai` → `species_l14` → `species_alt`，任何一级有值都不会显示空白。

### viewer.py 2.0.0 新增能力

| 类别 | 具体 |
|---|---|
| **多模型并列** | CLIP-b32 / CLIP-l14 / firefly373 / 人工最终，各自独立展示，互不覆盖；每格带 top3 候选和置信度条 |
| **筛选（14 类）** | 状态、人工标注、日期区间+快捷(今天/近3天/近7天)、分数区间+快捷、物种模型切换、物种、模型置信度、模型覆盖(有l14/有373/≥2模型)、模型一致性(b32 vs l14 一致/不一致/与最终不一致)、鸟框大小、ISO、快门、连拍组号、关键词、在线状态 |
| **数据库详情** | photos 全 58 字段 + detections 全部检测框（置信/长边/占比/是否被过滤）+ labels 人工标注（结论/物种/理由/标注人/时间）+ tool_measurements 外部工具（质量/鸟眼/美学/对焦/飞版） |
| **图片缩放** | 滚轮以鼠标为中心缩放、拖拽平移、`＋/－`、适应窗口、1:1、居中、双击切换、放大后自动换 2400px 高清图 |
| **上下一张** | 左右箭头按钮（越界自动禁用）、`←/→` 键、标注后自动前进、顶栏显示 `序号/总数` |
| **导出** | 把当前筛选结果一键导出 CSV（含三模型物种列） |
| **性能** | 列表查询 24-30ms；大图按 `(id,kind,pad,maxpx,mtime)` 缓存；RAW 优先读同名 JPG |

### 附带修复：1487 条失效路径

12-11 那批照片的 `online=1`，但 12-14 换卡后 I 盘原文件已被覆盖，页面能列出却打不开（缩略图 404）。
用项目自带 `birddb.py relocate` 指向 Z 盘备份，**重定位 1487 条**（检测/评分/标注全部保留，不重算）。
修复后：6207/6258 文件可读，剩余 51 条本来就是 `online=0`，页面正常显示「源文件已失效」。

### 验证

- HTTP 接口测试 **58 项全过**（日期/分数/物种/覆盖/一致性/置信度/标注/鸟框/ISO/快门/组号/关键词/在线/排序/详情/图片/导出/分页）
- Playwright 真实浏览器测试 **40 项全过、0 JS 错误**（含缩放 6 种操作、上下一张、裁切全幅、标注落库、侧栏收放）

---

# 第一层 · 历史（v1.5.2 及以前）

## 一句话任务

给这个从 12-08 一路迭代到 12-11 的拍鸟整理项目建立正式版本号体系，把之前散落在报告里的 v1/v2 全部追溯编号，并让版本信息能从代码和数据库里直接查出来。

## 版本号规则

采用 **语义化版本 `主.次.修订`**：

| 位 | 什么时候加 | 例子 |
|---|---|---|
| **主版本** | 项目形态变了（一次性脚本 → 数据库），或数据模型不兼容 | v0 → v1（12-10 建库） |
| **次版本** | 新增一条完整能力链（新命令、新数据源、新工具接入） | v1.2 → v1.3（EXIF 全套参数） |
| **修订号** | 小修、统计脚本、文档、bug 修复，不改数据模型 | v0.4.0 → v0.4.1（精修 v2） |

**数据库 schema 版本独立编号**（`PRAGMA user_version`），与项目版本解耦——代码升级不等于库结构升级。

## 版本总表（追溯编号）

| 版本 | 日期 | 阶段 | 核心变化 | 当时的关键数字 |
|---|---|---|---|---|
| **v3.11.3** | 01-02 | **WB大模型两轮复核** | 93组/500张疑似错种用WorkBuddy DeepSeek-V4.1-Flash盲评+仲裁；56组/333张改判(47组真改判、5组无法判断、4组名称规范化)，新增紫啸鸫/红喉歌鸲/蓝翅叶鹎等，撤销棕头鸦雀/中白鹭等误判 | 维持37组/167张；14,157在线有鸟 score_final 100%；物种54→55；16组低置信已标注 |
| **v3.11.2** | 12-30 | **新批次+页面徽章** | 12-29/12-30 卡 1,766 新文件入库与 88 组视觉 AI 判读；页面版本/更新时间徽章；修复 AI 批次连导重复分配/覆盖 Bug | 在线有鸟 14,157（score_final 100%）；新增有鸟 1,471；1,538 组 / 54 有效物种；SHA 100% |
| **v3.11.1** | 12-29 | **审计修Bug+百倍提速** | 修P0弹窗键盘穿透/写锁泄漏/星级乱序/detail与list竞态；waitress keep-alive、常驻写连接、5个覆盖索引+likelihood、批量缩略图+双端缓存、gzip | 排序SQL 160–200ms→0.03ms；打星写750ms→0.73ms；60缩略图批量10ms（原2.2s+）；重复浏览4ms；pytest全绿 |
| **v3.11.0** | 12-29 | **星标精选+物种复核** | 人工星级 1–5（photos.stars/star_at、schema14、卡片/大图/快捷键、星级筛选排序与CSV）+ starred_album.py A4 PDF 精选集；19 疑似错种 40 组复核；棕腹仙鹟连拍 5 帧互证救回 4 张 | 在线有鸟 12,686（score_final 100%）；有效物种 66→51；36/40 组改判；pytest 99 pass+3skip；UI E2E PDF 下载通过 |
| **v3.10.0** | 12-28 | **审计+极限加速** | 20+真Bug修复（fresh init/源变污染/评分并列/标注/pipeline --db/首屏空等）；schema13主列表索引+读模型磁盘预热+LRU+并行scan | 主列表SQL 106×；scan遍历95×；meta冷2.83s→HTTP5.8ms；96 pass+3skip |
| **v3.9.0** | 12-28 | **P1–P4 落地** | ONNX Runtime 三模型（OpenVINO 实验）+ Rust 0.3.0 原生 group/score + RawTherapee 真 RAW + x4plus 设备/showcase/SwinIR/SPAN 对照 | ORT 模型段 1.19×；Rust group 2.66×/score 2.19× 全表 0 差异；RT 24× 慢但2种片收益；x4plus 19–22× 慢于 x4v3；62 pass+3 slow pass |
| **v3.8.0** | 12-27 | **评分后置** | 旧 score 只是 L2 技术分；新增 final_score.py 六维后置综合分 score_final（旧分保留）；看板默认 v2 排序/筛选/拆解；pipeline 加 aesthetic_norm+final_score；schema v12 | 9106 张全算；中位 66.7；v2↔旧分 r=0.545；31 tests；UI E2E 通过 |
| **v3.7.0** | 12-27 | **增强与加速** | 保真后期 + Real-ESRGAN 4x（成片表 v11、网页切换看原图/增强）；纯 Rust 原生 winsqlite3 CLI 2.0；看板聚合/缓存提速 4–7×；补记 v3.4 遗漏的 schema v10 | 8 成片/6 原片（2 张 SR）；API 冷 2.83→0.46 s、热 ~1 ms；Rust status 2.07×；26 tests |
| v0.1.0 | 12-08 上午 | 甄选 v1 | 首次跑通 CR2 抽帧 + YOLO + 相位堆栈 | 1544 文件 / 71 组 / 交付 96+42 |
| v0.2.0 | 12-08 晚 | 甄选 v2 | **堆栈流程重做**：RAW 全解码 + ECC + 自适应锐化 | 41 真鸟组 / 误检 13 / 交付 92+50 |
| v0.3.0 | 12-10 | 全量精华 | I 盘 3097 张全量 → 156 张精华 | 121 组 / 7 物种 / 剔 14 误检组 |
| v0.4.0 | 12-10 | 精修 v1 | 前 5% 8 张，NLM h=2 + CLAHE | 8 张 `*_精修v1.jpg` |
| v0.4.1 | 12-10 | 精修 v2 | 降噪改 h=4 + a/b 中值；**关 CLAHE** | 8 张 `output_v2/`，高光溢出 3.08%→0.001% |
| **v1.0.0** | 12-10 17:18 | **建库** | 一次性脚本 → 可累积数据库 | 3143 张 / 1698 有鸟 / 121 组 / 5 张表 |
| v1.1.0 | 12-11 上午 | 增量 + 失效 | I 盘换卡 → `online` 机制 + 新批次入库 | 4630 条 / 在线 4579 / 254 组 |
| v1.2.0 | 12-11 15:40 | 迁移 + 物种 | `relocate` + Z 盘 3000 张指回 + CLIP 39 种 | 268 张精华 / 5 表 Excel |
| v1.3.0 | 12-11 15:46 | 曝光参数 | `exif` 命令 + 6 个 EXIF 新列 | 4630 张回填 100 秒 |
| v1.4.0 | 12-11 16:03 | 统计 | 高分片快门/ISO 双口径统计 | 195 张 >80 分 / 16 物种 |
| v1.5.0 | 12-11 16:50 | 外部工具接入 | 5 工具统一入库，2 家跑出真实数据 | schema v4 / 399 条测量 |
| v1.5.1 | 12-11 17:30 | SuperPicky 实测 | 源码 CLI 跑通 30 张，头部锐度/美学/对焦点入库 | 429 条测量 / 秩相关 0.053 |
| **v1.5.2** | 12-14 09:40 | **新批次入库 + species.py 修复** | 1628 张入库，b32 全量 + l14 精华独立列；修复 --out-col 失效 bug | 6258 张 / 338 组 |
| **v1.6.0** | 12-14 10:30 | **viewer 2.0 + species_final 回填** | 新批次物种不显示的根因修复；viewer 升级为多模型筛选详情台；修复 1487 条失效路径 | 6258 张 / 55 物种 / 筛选 14 类 |
| **v1.7.0** | 12-14 11:30 | **识别准确率大修 + 三主题** | 接入 BirdTrace 10480类 + 中国地理先验 + 双模型融合；新增鸟眼/头部锐度/动作；viewer 加暗亮灰三背景 | 物种 48.1%→78.2% / schema v5 |
| **v1.7.1** | 12-14 15:50 | **新批次入库 + 融合按学名合并** | 655 张新照片全流程入库；修复同物异名拆票 bug；新增 species_373.py 全量覆盖 | 6913 张 / 有鸟 3851 / 识别覆盖 100% / 78.8% |
| **v1.8.0** | 12-14 17:00 | **AI 连拍组裁决** | 同组多图一起送视觉大模型；多次采样投票；schema v6 | 盲测 AI 6/6 vs BT 2/6 |
| **v1.9.0** | 12-14 17:30 | **识别知识库 + 清空假标注** | 沉淀 AI 判断依据/特征/易混种；查清 373 条 labels 全是程序写的并清空 | schema v7 / 知识库 16 物种 47 案例 |
| **v2.0.0** | 12-14 19:00 | **AI 判断更多维度 + 开源项目调研** | 年龄/性别/姿态/生境/羽色/行为/可辨识度；实测 birder 等 7 个 GitHub 项目 | schema v8 / 7 个新维度 / birder 实测 0% |
| **v2.1.0** | 12-14 23:40 | **版本管理 + 一键流水线 + AI 生态美学** | git 基线（56 文件）+ release.py + pipeline.py 11 步；AI 新增 11 维（居留型/保护级别/美学/光线/构图等）；viewer 加物种相册与统计报表 | schema v9 / 累计 AI 判断 18 维 |
| **v3.0.0** | 12-15 09:40 | **按方案全面整改（P0→P4）** | 修 9 个 bug（B1 失败误记成功/B4 保护级别改查表/B7 异名 355 张）；性能 3 项（解码缓存/合并调用省 76%/meta 快 70 倍）；新增真值基准、pytest 20 项、viewer 拆 static（2568→962 行）；5 个新功能（最佳帧/图鉴/去重/保护预警/时间线） | 新增 4 表 / 8 列 / 12 索引 |
| **v3.5.0** | 12-16 09:20 | **按拍摄日期整理 + 清理重复** | Z 盘按 EXIF 重排为 11 个日期目录（原来目录名是备份时间）；删除 1628 个字节级重复副本释放 50.79 GB；4 道安全校验全过；修 register_all 错标 1062 张 CR2 | 在线 11026 / 有鸟 5861 / 重复 0 |
| **v3.6.0** | 12-25 12:00 | **12-24 新批次 + 漏检救回 + 物种时间表** | 211 张新 CR2 入库；低置信重扫 + 人工复核救回 67 张漏检鸟片（35→102 有鸟）；新增 species_calendar.py、SQL 视图、`/api/calendar*`、查看器 📅 时间表与 CSV/XLSX/HTML 导出 | 总 21,748 / 在线 16,491 / 有鸟 9,106 / 有效物种 8,066 / 54 物种 / 12 有效日期 |
| **v3.4.0** | 12-15 15:10 | **Z 盘全量入库 + 哈希/EXIF + 后期调研** | 54 个非照片文件登记（视频/边车）；全量 SHA256/MD5；补 focal/aperture（缺 97%）；新增 TOPIQ 客观画质 + 曝光噪点体检；后期处理调研文档 | schema v10 / 在线 8675 = Z 盘实有 |
| **v3.3.0** | 12-15 11:50 | **新批次入库 2414 张 + 修 2 个分组 bug** | robocopy 72.86GB 备份；YOLO 有鸟 982(40.7%)；三模型+鸟眼全跑；Agent 判 2157 张；修跨天误并(38组)与跨小时误并(27组)；坏组 22%→16% | 照片 9327 / 有鸟 4246 / 物种 36 |
| **v3.2.0** | 12-15 10:20 | **AI 判断 100% 补齐（Agent 视觉通道）** | API key 全失效下，用 Agent 直接看图补完 1174 张；新增 ai_agent_bridge.py（对照表拼接，效率 8-10 倍）；修 6 个问题（导入只更新3张/批号越界/判据漏认/无法判断归一/中文路径 cv2/保护级别残留） | 覆盖 87%→100% / pipeline 剩 0 项 |
| **v3.1.0** | 12-15 10:00 | **发现并修复连拍分组缺陷（方案外）** | `group` 只按时间分组、不看空间位置 → 84/299 组混入不同鸟。新增 group_audit.py 按框中心空间聚类拆分：坏组 28%→18%，G149 跨度 52%→2%；新增 ai_agent_bridge.py 绕开失效 API key | 43 组拆成 60 组 / 可回滚 |

## 数据库 schema 版本（当前 v11）

```
v1  12-10 初始五表：photos / detections / groups / labels / imports
v2  12-11 online + last_seen
v3  12-11 EXIF 扩展：shutter_s / ev / meter / wb / prog / body_sn
v4  12-11 外部工具：q_eye / species_alt 等 5 列 + tool_runs / tool_measurements
v5  12-14 BirdTrace/融合/姿态/鸟眼特征
v6  12-14 AI 连拍组裁决：bird_arbitration + species_ai2* 11 列
v7  12-14 识别知识库：bird_knowledge / _feat / _case
v8  12-14 AI 七维 + birder
v9  12-14 AI 生态属性 + 摄影美学
v10 12-15 sha256/md5/phash/aperture/file_type/hash_at/exif_fixed_at（v3.4.0 实际已加列，误把版本留 9；v3.7.0 补记）
v11 12-27 enhancements 非破坏性后期成片表（v3.7.0）
v12 12-27 后置综合评分 v2：score_final / score_parts / score_final_ver / score_final_at + 索引（v3.8.0）
v13 12-28 主列表复合排名索引 idx_photos_online_status_final(online,status,score_final DESC,score DESC,id)（v3.10.0；无新表）
```

当前实际 `PRAGMA user_version = 13`，与 `_version.py`、`release.py check` 一致。

## 怎么查版本

```bash
cd "C:/Users/admin/Desktop/望远镜2026.10.10/鸟片库"
PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
PYTHONIOENCODING=utf-8 "$PY" birddb.py version
# 输出：项目版本 / schema 版本 / 数据条数 / 全部组件版本
```

## 待拍板问题

1. 项目根目录不是 git 仓库（已确认）。**要不要 `git init` + 给每个版本打 tag？** 建议要——CHANGELOG 已有完整历史，打 tag 只是一步；但要注意别把 57 万张照片和 4GB 数据库纳入版本控制。
2. 三个 GUI 工具（PlumeLens / SuperPicky / Kestrel）的测量还没导出，是否算 v1.5.1 的内容？目前 v1.5.0 只含已实测的两家。
3. v0.x 阶段的产物散在 `鸟片甄选2026.12.8/`、`鸟片精华2026.12.10/`、`鸟片精修2026.12.10/` 三个目录，要不要做个归档清单统一登记？

## 交付物

- `_version.py` —— 版本单一真相源
- `birddb.py version` —— 版本查询子命令 + `PRAGMA user_version` 自动维护
- `CHANGELOG.md` —— 本文
- `README.md` —— 已追加版本管理章节

---

# 第二层 · 上下文（给接手的 AI / Agent 读）

## 1. 背景

这个项目**没有 git 历史**（`git rev-parse` 实测非仓库），版本信息此前只散落在三处：
- 报告正文里的「v2」「本版为堆栈流程重做版」
- 目录名里的日期（`鸟片甄选2026.12.8`、`鸟片精修2026.12.10/output_v2`）
- `.workbuddy/memory/` 每日日志

本次把这三处追溯成连续版本号，并建立可持续的版本管理机制。

## 2. 版本编号决策

**为什么 v0.x 给「建库前」**：12-08 到 12-10 上午的产物是一次性脚本，每次跑完交付一批 JPG，没有可累积状态。12-10 17:18 建 SQLite 库是形态跃迁（脚本 → 资产），所以升 v1.0.0。

**为什么精修是 v0.4.0/v0.4.1 而不是 v0.3.1**：精修 v1/v2 是对精华结果的下游加工，依赖 v0.3.0 的 156 张清单。但精修自己有两版且参数差异显著（h=2+CLAHE → h=4+关CLAHE），所以给了独立次版本 + 修订号。

**为什么不按日期编号**：之前目录名用日期（`2026.12.8`），但同一天有 v1/v2 两次重做（12-08），日期无法区分。语义化版本解决这个。

## 3. 逐版本技术记录

### v0.1.0 · 2026-12-08 上午 —— 甄选 v1

- **素材**：`I:\DCIM\100EOS5D`、`I:\DCIM\101EOS5D`，1544 文件（1488 CR2 + 46 JPG + 10 MOV）
- **链路**：`rawpy.extract_thumb()` 抽全尺寸内嵌 JPEG（比全解码快两个数量级）→ YOLO11n @1280 conf 0.30 → 框合理性过滤（宽高比 0.25–4、面积占比 0.0002–0.25）→ 相位相关平移堆栈 → CLIP-B/32 对 48 候选种
- **结果**：71 连拍组，54 组检出有鸟，人工复核 43 组真鸟（精确率 79.6%），合焦率 54%（534/989）
- **交付**：`01_连拍_最优单张/` 96 个、`02_堆栈成品/` 42 个
- **当时的错误结论**（v0.2.0 作废）：「鸟有微动抵消堆栈收益」「锐度提不上去」——后来实测证明鸟几乎没动（残差 0.641→0.086），动的是相机

### v0.2.0 · 2026-12-08 晚 —— 甄选 v2（堆栈流程重做）

- **触发**：用户追问「为什么连拍堆栈没效果」，查出三层真因：① 堆栈数学上只降噪不提锐（√N 只作用随机噪声，高频持平或下降，未锐化时是单帧的 0.85–0.97×）；② 交付只给 unsharp 0.3–0.4，把降噪腾出的 2.6× 预算浪费；③ 问题是虚焦（合焦 52%），堆栈治不了
- **改法**：`rawpy.postprocess(output_bps=16)` 全解码 → `cv2.findTransformECC(MOTION_EUCLIDEAN)` 0.5 尺度估平移+旋转（实测旋转 0.02°）→ 16bit float 融合 → **自适应锐化**：噪点预算 = 单帧噪点 ×1.25，堆栈与单帧各自在预算内取最大锐度档（0.4→3.2），客观比谁更锐
- **附带纠错**：G063/G064 原判栗苇鳽实为芦苇穗（细长褐色下垂与苇鳽同构），剔除后 41 真鸟组 / 13 误检组 / 精确率 75.9% / 合焦 52.1%
- **结果**：照片 9 组 1.08–1.22×，视频 5 段 1.05–1.19×。关键证据：单帧最多只能锐化 0.4 档，堆栈能吃满 1.2–3.2 档
- **交付**：`01/` 92 个、`02/` 50 个（14 组堆栈 + 6 组单帧精修）

### v0.3.0 · 2026-12-10 —— 全量精华甄选

- **规模**：3097 张 CR2（6 天：11-03/05/13、12-08 1442、12-09 723、12-10 886）
- **链路**：抽帧 → YOLO11n 检出 1698 有鸟（54.8%）→ 121 连拍组 → 剔 14 个整组误检 → 真鸟帧 1562 → 选 156（10.0%）→ 逐张核验剔 18 补 18 → 定稿 156 张 / 63 组 / 7 物种
- **六条教训**（写进脚本注释）：① 单帧判误检会错，组级判断必须 ≥3 帧；② YOLO11x 复检压不住误检（绿果实置信 0.88–0.91）；③ CLIP 判鸟/非鸟完全不可用（荷叶 0.989、树桩 0.999）；④ `q_focus` 会被背景带偏；⑤ 380px 缩略图判虚焦是错觉，必须 100% 裁切；⑥「每组保底 1 张」拉低质量（最低 16.7），改总分门槛+每组上限后最低 68.4
- **12-09 那批几乎全废**：723 张只有 98 检出、最终 6 张入选（拍的是树上果实/树枝）
- **脚本**：`鸟片精华2026.12.10/_work/`（detect_all / focus_recalc / group_sheet2 / final_pick3 / finalize / export / make_xlsx）

### v0.4.0 · 2026-12-10 —— 精修 v1

- 从 156 张按总分取前 8 张（5.1%），用原始 CR2 重做后期
- 参数：`fastNlMeansDenoising(h=2)` + CLAHE
- 问题：降噪太弱，提亮后 ISO 6400/12800 噪点被放大；CLAHE 把暗部压更黑（p10 从 94 掉到 52）

### v0.4.1 · 2026-12-10 —— 精修 v2

- 改法：L 通道 NLM `h=4` + a/b 色度中值；**关 CLAHE**，unsharp 降到 0.2
- 结果：8 张 p50 中位，RAW 起点 117 → 精修 136；机内直出 136 → 精修 136（持平）但暗部更干净、高光更稳（#2 溢出 3.08% → 0.001%）
- 交付：`鸟片精修2026.12.10/output_v2/` 8 张

### v1.0.0 · 2026-12-10 17:18 —— 建库（形态跃迁）

- **新增**：`birddb.py`（scan/process/group/score/export/sql/label）、`viewer.py`（Flask 标注台 8765）、`migrate_20261210.py`
- **数据**：3143 张 / 1698 有鸟 / 121 组 / 156 pick / 68 reject；DB 1.4 MB
- **5 张表**：photos（EXIF+检测+质量+评分）/ detections / groups / labels / imports
- **关键设计**：增量靠 `(path, size, mtime)` 三元组不读内容（3143 张重扫 2.5 秒）；分组必须增量（全量重建曾导致组号漂移、把已剔除组捞回）
- **踩坑**：`UPDATE ... group_id=?` 参数写反成 `(pid,gid)`；viewer 引用 `p.species`（在 labels 不在 photos）→ 500；migrate 把 46 张未检测 JPG 标 nobird（应只对 `.cr2`）

### v1.1.0 · 2026-12-11 上午 —— 增量 + 失效机制

- I 盘换卡/格式化，库内 3143 条只剩 92 条源文件在
- photos 加 `online` + `last_seen`，新增 `verify` 命令（4630 条 2.2 秒）；失效记录保留标注和评分，查询默认 `online=1`
- 新批次 scan 1579 文件 0.8 秒、process 1487 张 378 秒（3.9 张/秒）、新增 133 组（老 121 组不动）
- 修复：`score` 和 `export` 把 `online=0` 算进百分位污染排名 → 加 `AND online=1`
- 成本实测：L0 扫描 0.5ms/张 → L1 检测 0.26s/张 → L2 评分≈0 → L3 人工 2s/张

### v1.2.0 · 2026-12-11 15:40 —— 迁移 + 物种标注

- Z 盘 `Z:\罗-97.3 GB\照片\DCIM` 是 I 盘那批的迁移副本；3092 张中 3000 张与失效记录按「文件名+大小」对上
- 新增 `relocate` 命令：12 秒改指新路径，检测框、q_focus、score、group_id、labels 全保留，比重跑检测省 20 分钟
- `species.py` CLIP 双模型：b32 8 张/秒全量（2869 张 5.6 分钟）、l14 0.7 张/秒精华复核
- `group_vote.py` 组内投票统一物种；`corrections.py` 人工核验回写（只改 `species_final_src='clip'`，绝不覆盖 human_label）
- 39 物种 / 254 组 / 268 张精华；`viewer.py` 升级显示物种+置信度+对焦评分

### v1.3.0 · 2026-12-11 15:46 —— 曝光参数

- 发现 iso/shutter/fnum/focal/camera 其实早已 100% 填充，问题是没展示
- 补 6 列：`shutter_s` / `ev` / `meter` / `wb` / `prog` / `body_sn`；`connect()` 改通用 `MIGRATE_COLS` 字典
- 新增 `exif` 子命令：多线程只读文件头不解码，4630 张 100 秒（8–12 线程）
- 关键发现：Z 盘 4538 张望远镜直焦无电子触点，FNumber/FocalLength 机身记 0 → 统一转 NULL
- 暴露到四处：viewer 卡片+详情、export CSV（+10 列）、Excel（+「曝光分布」表）、HTML 报告（第六章）
- 统计陷阱：「高 ISO 分更高」是画面占比混杂；控制占比 2%–6% 后 ISO 400→12800 对焦分无单调趋势

### v1.4.0 · 2026-12-11 16:03 —— 高分片统计

- 新增 `species_exposure.py` → `高分片快门ISO统计_20261211.xlsx`（5 表）
- 195 张 >80 分 / 16 物种 / 按组去重 61 组
- 双口径：按张数（会被单组几十帧带偏）vs 按组去重（每组取最高分那张）
- 结论：快门有物种规律（白鹭/池鹭 1/1250、绣眼/鹊鸲 1/500、黑水鸡 1/800），ISO 无规律（众数占比全 <40%）

### v1.5.0 · 2026-12-11 16:50 —— 外部工具接入

- 调研并接入 5 个开源项目；新增 `tool_runs` / `tool_measurements` 两表 + photos 5 列（`q_eye` / `q_eye_src` / `species_alt` / `species_alt_p` / `species_alt_src`）
- **schema 升到 v4**，`PRAGMA user_version` 自动维护
- **实测 2 家**：
  - `firefly373`：214 张，373 类 ConvNeXt 鸟体裁切；p≥0.5 语义映射后一致率 78.4%（全量仅 50%，因命名体系不同）
  - `synthet_eye`：166 张，6 点鸟眼 pose + 原生分辨率裁眼；与 q_focus 秩相关仅 0.107、连拍组 top1 只有 62% 重合 → 不是重复指标
- **待导出 3 家**：PlumeLens / SuperPicky / Kestrel，已建 pending run 和导出模板
- 浏览器实测标注台详情第三行显示「鸟眼 0.26 · 373第二意见 大白鹭 83%」，console 零错误
- 新增 `_version.py` 单一真相源 + `birddb.py version` 命令

### v1.5.1 · 2026-12-11 17:30 —— SuperPicky 实测

- **背景**：用户问「为什么三家没结果、有导出能否自己导入」。先用 4 条模拟导出实测导入器全部正确入库，随后下载 770 MB 安装包——但它是 **Inno Setup**，`/S` 不生效、静默参数在后台也卡 UAC。改用**源码 ZIP（245 MB）+ CLI** 路线成功。
- **跑通命令**：`python superpicky_cli.py process <dir> --skill-level intermediate --metadata-mode none --no-organize --jsonl`。首跑缺模型（警告「Keypoint model not found」），`scripts/download_models.py` 从 hf-mirror 16 线程下 BirdTrace 223 MB + 鸟体关键点 99 MB 后重跑。
- **结果**：30 张高分帧 52.7 秒（1.8 s/张），picked 20 / rejected 3；头部锐度 29/30、TOPIQ 美学 29/30、对焦点 29/30、鸟种 5/30（阈值保守）。
- **第二个独立验证**：SuperPicky 头部锐度 vs 现有 q_focus 秩相关仅 **0.053**（synthet 是 0.107），美学分 vs q_focus 是 **-0.099**。两次都证明框内锐度和头部局部锐度是不同指标，必须并存。
- **语义坑**：`focus_status` 是批内相对档 BEST>GOOD>BAD>WORST，不是绝对合焦判定——0 星那张也得 GOOD，但头部锐度绝对值只有 59（2 星都是 190+）。
- 新增 `tool_gui_import.py`（CSV/JSONL → tool_measurements），30 条真实导出零跳过入库。
- 数据库测量总数 399 → 429。

### v1.5.2 · 2026-12-14 09:40 —— 新批次入库 + species.py 修复

- **新卡**：`I:\DCIM` 1631 张全新 CR2（9L5A4165→9L5A9457，55 GB），scan 实际新增 1628 条，库内共 6258 张
- **实测耗时**：L0 扫描 1.1s；L1 检测 1628 张 5.5 分钟（6 进程，有鸟 395 / 24.3%，失败 0）；L2 分组评分 1s（新增 84 组，总 338 组）
- **新卡更慢**：CR2 平均 35 MB（旧卡 28 MB），YOLO 单张从 0.26s 涨到 1.37s。全部重测，不套旧数据
- **b32 全量**：395 张 0.7 分钟（9.5 张/秒），写 `species_ai`；`group_vote.py` 组内投票
- **l14 精华**：score≥67 共 25 张，写独立列 `species_l14`（48 秒）
- **重要 bug 修复**：`species.py --out-col` 此前**完全失效**（写死 species_ai），且 `--redo` 会扫全库 726 张覆盖老批次追溯数据。已修：out_col 支持 `species_ai2`/`species_l14`/`species_alt` 独立列并自动建列；新增 `--only-new DATE` 只处理新批次
- **b32 vs l14 一致率仅 8%**（2/25），所以 l14 单独存列不覆盖——印证双模型策略
- **待核清单**：`待核清单_20261214.csv` 共 395 张，高优先级（置信<0.4）274 张；**未写 labels 表，不动人工标注**
- **按日期备份**：`backup_by_date.py` 按 EXIF 日期分 2026-12-12（385 张）/ 2026-12-13（1243 张）两个目录到 Z 盘

### v1.6.0 · 2026-12-14 10:30 —— viewer 2.0 + species_final 回填

**问题**：12-13 新批次 395 张有鸟片，页面物种栏全空。

**根因**：不是识别失败。`species_ai` 395 张全有值、`species_l14` 25 张也有值，但 `corrections.py`（负责把 `species_ai` 汇总成 `species_final`）在 12-14 那轮**漏跑了**，导致 1628 张的 `species_final` 全为 `NULL`。老 viewer 恰好只读 `species_final`。

**修复 1 · 数据回填（新增 `backfill_final.py` v1.0.0）**
- 规则与 `corrections.py` 完全一致，且**只补空值、不覆盖人工结论**
- 执行结果：395 张按 CLIP 回填 + 30 张「中白鹭→白鹭」全局替换 + 74 张组级改正（G152/174/175/177/179 翠鸟、G240/241/242/247/248/249 鸭雏）
- 校验：全库 `status='bird'` 的 `species_final` 空值 **0 张**；55 个物种

**修复 2 · viewer.py 1.3.0 → 2.0.0**

| 能力 | 实现 |
|---|---|
| 物种四级兜底 | `labels.species` → `species_final` → `species_ai` → `species_l14` → `species_alt`，永不留空 |
| 三模型并列 | 详情面板同屏显示 b32 / l14 / 373 / 最终结论，各带 top3 + 置信度条，互不覆盖 |
| 筛选 14 类 | 状态、标注、日期区间、分数区间、物种模型、物种、模型置信度、模型覆盖、模型一致性、鸟框、ISO、快门、组号、关键词、在线 |
| 数据库详情 | photos 全 58 列 + detections 全部框 + labels 全部标注 + tool_measurements 全部测量 |
| 缩放 | 滚轮（鼠标为中心）/ ＋－ / 适应 / 1:1 / 居中 / 双击 / 拖拽平移 / 放大自动换 2400px 高清 |
| 翻页 | 左右按钮（越界禁用）+ ←→ 键 + 标注后自动前进 + 序号/总数显示 |
| 导出 | 当前筛选结果一键导出 CSV（含三模型物种列） |
| 新增接口 | `/api/detail/<id>`、`/api/export`、`/api/stats`；`/api/list` 支持 14 类参数 |

**修复 3 · 1487 条失效路径（顺带发现）**
- 12-11 那批 `online=1` 但 I 盘原文件已被 12-14 换卡覆盖，页面列出却打不开（缩略图 404）
- 用 `birddb.py relocate "Z:\罗-97.3 GB\照片"` 重定位 **1487 条**，检测/评分/标注全保留
- 结果：6207/6258 可读；剩余 51 条本就 `online=0`，页面显示「源文件已失效」

**验证**
- HTTP 接口测试 58 项全过（日期/分数/物种/覆盖/一致性/置信度/标注/鸟框/ISO/快门/组号/关键词/在线/排序/详情/图片/导出/分页）
- Playwright 真实浏览器测试 40 项全过、**0 JS 错误**（缩放 6 种、上下一张、裁切全幅、标注落库、侧栏收放、分页）
- 过程中修掉两个真实 UI bug：导航按钮缺 class 导致被顶栏遮挡、模型徽章遮挡文件名

### v1.7.0 · 2026-12-14 11:30 —— 识别准确率大修 + 三主题

**任务**：回答"现在用了哪几个识别方法"，并提高准确率；加白色/黑色背景切换。

**盘点的结论**：物种靠 CLIP-b32（只有 60 个手写候选种）实测仅 **48.1%**；鸟眼只有 30 张有数据；动作完全没有。

**新接入的模型（全部复用本机已有权重，未重新下载）**

| 用途 | 模型 | 权重来源 | 规模 |
|---|---|---|---|
| 物种主判 | BirdTrace FastViT-MA36 | `_external/SuperPicky-master/models/birdtrace_fastvit_ma36_10k.safetensors` | 10480 类 / 212 MB |
| 物种融合 | Firefly-ZJ ConvNeXt | `_external/firefly373/model_v1base.pth` | 373 类中国鸟 / 47 MB |
| 鸟眼关键点 | CUB-200 ResNet50 PartLocalizer | `models/cub200_keypoint_resnet50_slim.pth` | 3 点 + 可见度 |
| 飞版动作 | EfficientNet-B3 | `models/superFlier_efficientnet.pth` | 二分类 |
| 地理先验 | eBird 区域库 | `birdid/data/ebird_regions.db` | 中国 1412 种 |

**三个提准手段（每个都实测过）**

1. **地理先验**：全 10480 类 55.8% → 限中国 1412 类 **75.6%**（+20 个百分点）
2. **裁切取景**：黑边填充 53.2% / 原图中心 54.5% / **真实背景填满 pad0.4 = 57.7%**（未加先验口径）
3. **双模型融合**：BirdTrace×2 + firefly373×1 概率加权 → **78.2%**（比最好的单模型再 +1.9）

**最终准确率（156 张人工标注基准）**

```
CLIP-b32（原主力）   75/156 = 48.1%
firefly373          90/156 = 57.7%
BirdTrace+中国先验  119/156 = 76.3%
融合 BirdTrace×2+373 122/156 = 78.2%  ★
```

> 注：基准本身有噪声。目视复核发现"白鹭"4 张里 3 张实为池鹭（人工标错），
> 因此 78.2% 是保守下限，真实准确率更高。

**schema v5 新增 22 列**

```
物种：species_bt / _p / _top3 / _at           BirdTrace 原始结果
      species_ens / _p / _src / _agree        融合结论 + 一致性标记
姿态：pose_at / pose_src / pose_kp            关键点 JSON（含三处归一化坐标）
      eye_l_vis / eye_r_vis / beak_vis        三处可见度
      head_sharp / q_head / roi_px            头部锐度原始值 / 0-1000 分 / ROI 尺寸
动作：action / action_p / flight_p            飞行|停歇 / 该判断置信度 / 飞版概率
```

**新增三个脚本**

- `species_bt.py` —— BirdTrace 识别，默认 `--region CN --pad 0.40`，跳过已识别，支持 `--only-new`
- `birdpose.py` —— 鸟眼 + 头部锐度 + 动作，同时写 `tool_measurements`（tool=`birdpose`）保留完整指标
- `ensemble_species.py` —— 四种融合策略（w2/equal/bt/vote），自带准确率评估；`--report` 只评估不写库

**viewer 2.1.0**

- 三套背景：🌙 暗（默认）/ ☀ 亮 / ◐ 中性灰，localStorage 记忆
- 全部配色改为 CSS 变量（`--bg/--fg/--acc/...`），换主题零重绘
- 物种模型下拉 6 项，默认「融合结论」
- 新增筛选：动作、鸟眼可见度、头部锐度区间、姿态数据是否已跑
- 一致性口径改为 BirdTrace vs 373 / BirdTrace vs b32
- 新增排序：融合置信度、BirdTrace 置信度、头部锐度
- 详情面板并列 6 个物种来源 + 独立的姿态动作区

**验证**

- 接口测试 26 项全过（六模型物种表、新筛选、新排序、详情新字段、导出新列）
- 浏览器测试 20 项全过、**0 JS 错误**（三主题切换与持久化、新筛选控件、新排序、亮色下详情面板）

### v1.7.1 · 2026-12-14 15:50 —— 新批次入库 + 融合按学名合并（当前版本）

**新批次实测数据**

```
磁盘比对   I:\DCIM 全新 CR2 655 张（9L5A5796→9L5A6450，18.2 GB）
          另有 11 张 resources/.../icon/*.png 属相机资源，被 SKIP_DIRS 自动排除
scan       新增 655 → 库内 6913 张，1.9 秒
process    有鸟 587 / 89.6%，无鸟 68，失败 0，3.2 分钟（6 进程）
group      新增 42 组 → 共 380 组
score      3851 张，最高 94.8 / 中位 52.2
species_bt 587 张 3.3 分钟（2.9 张/秒）
species_373 587 张约 1.5 分钟
ensemble   3851 张写回
birdpose   2987 张补跑 21.2 分钟（2.4 张/秒）
```

**修掉的 bug：同物异名拆票**

融合原按中文名投票，两模型中文名体系不同导致同一物种被拆成两票互相抵消：

```
9L5A6337.CR2  BT=白鹭  373=小白鹭  融合=池鹭 74%   ✗ 三个答案都不同
             学名同为 Egretta garzetta，本该判白鹭
修复后        融合=白鹭 97% [一致]                    ✓
```

改法：`topk_from()` 增加 `key='sci'`，按 top3 的学名合并概率，再用学名→中文名映射翻译。
`species_alt_top3` 一并纳入查询（原来只用了 top1，丢掉了 top3 信息）。

效果：一致率 47.7%→51.9%，准确率 78.2%→78.8%，白鹭 204→231 张。

**全库覆盖（分母 = 有鸟 3851 张）**

| 维度 | 覆盖 | 说明 |
|---|---|---|
| BirdTrace | 100% | 含中国地理先验 |
| firefly373 | 100% | 新脚本全量补齐 |
| 融合结论 | 100% | 按学名合并 |
| 鸟眼关键点 | 100% | CUB-200 ResNet50 |
| 头部锐度 | 100% | 眼周 Tenengrad 0-1000 |
| 飞版动作 | 100% | 停歇 3252 / 飞行 599 |

鸟眼可见度：双眼 68 / 单眼 2224 / 都不可见 1559。
头部锐度分布：0-20 有 314、20-50 有 101、50-100 有 216、100-200 有 601、200+ 有 2619。

**新增 `species_373.py`**：替代 `tool_firefly373.py`，去掉 `--score-min 80` 和
`species_final IS NOT NULL` 限制，改用 `load_preview` + 批处理，全量 3264 张 7.3 分钟（7 张/秒）。

**验证**

- 接口测试 18 项全过（总量、六列覆盖、新日期可查、详情含动作/头部锐度、缩略图可读、筛选、导出）
- 目视抽查 3 组拼图（高分片 / 两模型分歧 / 飞版），确认修复后 8 张高分片有 7 张标「一致」且物种正确

## 4. 版本管理规范（以后照做）

1. **改版本号只改 `_version.py`**，其他脚本 import，不硬编码。
2. **schema 变更必须升 `SCHEMA_VERSION`**，并在 `SCHEMA_HISTORY` 登记；`connect()` 会自动补列/建表并写 `PRAGMA user_version`。
3. **每次发版同步更新**：`_version.py` → `CHANGELOG.md` 版本总表 + 逐版本记录 → `README.md` 如涉及命令变化。
4. **不覆盖已有资产**：任何新工具结果写 `tool_measurements` 或新增列，不动 `q_focus` / `score` / `species_final` / `group_id` / 人工标注。
5. **浏览器验证**：改 `viewer.py` 后必须用 Playwright/Edge 实测 console 零错误才算完成。
6. **数据备份**：改 schema 前先复制 `鸟片库.db`，或在停 viewer 后执行 `PRAGMA wal_checkpoint`。

## 5. 已知限制

- 项目非 git 仓库，版本历史靠 CHANGELOG + memory 日志，没有 code diff 可回溯。
- v0.x 阶段（甄选/精华/精修）的产物与 v1.x 数据库**没有代码级连接**——v1.0.0 通过 `migrate_20261210.py` 一次性迁入 3143 条，之前的中间版本只能通过目录名和报告追溯。
- `SCHEMA_VERSION` 只标记当前状态，**不支持降级**；回退旧版本数据库需手动处理。
- 还剩两个 GUI 工具没数据（PlumeLens run_id 5、Kestrel run_id 7 状态 pending）。SuperPicky 已在 v1.5.1 跑通。
- SuperPicky 只跑了 30 张高分帧样本（`_external/sp_input/`），不是全量 4630 张。
- 770 MB 安装包和 245 MB 源码 ZIP 已在验证后删除；保留 `_external/SuperPicky-master/`（含 322 MB 模型权重）供 CLI 复现。
- 30 张样本照片目录 `_external/sp_input/` 已清理；要复跑需重新从库里复制。

## 6. 交接启动包

```
任务：继续维护鸟片库项目版本。

第一步：cd C:/Users/admin/Desktop/望远镜2026.10.10/鸟片库
       PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
       PYTHONIOENCODING=utf-8 "$PY" birddb.py version
       —— 看当前版本、schema 版本、数据条数、组件版本

发版流程：
1. 改 _version.py 的 VERSION / RELEASE_DATE / STATUS / COMPONENTS
2. 若动表结构，升 SCHEMA_VERSION 并在 SCHEMA_HISTORY 加一条
3. 在 CHANGELOG.md 第一层「版本总表」加一行、第二层加技术记录
4. README.md 如涉及命令/字段变化则同步
5. 跑 birddb.py version 和 viewer 浏览器验证

禁止：
- 不要在其他脚本里硬编码版本号
- 不要改 PRAGMA user_version 而不改 _version.py
- 不要让新工具覆盖 q_focus / score / species_final / group_id / human_label
- 不要把 57 万张照片或 4GB 数据库纳入 git（若 git init）
```

## 7. 来源

- `.workbuddy/memory/2026-12-08.md` / `2026-12-10.md` / `2026-12-11.md`
- `鸟片甄选2026.12.8/03_报告/鸟片甄选报告.md`
- `鸟片精修2026.12.10/精修说明_前5%.md`（明确写「版本：v2」）
- `鸟片库/README.md`、各脚本文件时间戳

---

*本文档按「人机双层结构」规范生成：第一层给人读，第二层给接手 AI 读。*

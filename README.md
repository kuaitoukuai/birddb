# 鸟片库 —— 摄影素材数据库

> **🗂 接手 AI 请先看 [`归档交接_20261211.md`](归档交接_20261211.md)（v1.5.1 归档，含完整上下文与启动包）**
> 版本历史见 [`CHANGELOG.md`](CHANGELOG.md)；文件校验见 `_archive_manifest.json`
> **📋 优化方案：[`优化升级方案_20261215.md`](优化升级方案_20261215.md)**（v3.0.0 实现 P0→P4；v3.1.0 修复连拍分组缺陷；v3.2.0 AI 判断补齐 100%）
> **📊 项目总结：[`项目总结_20261215.md`](项目总结_20261215.md)**（现状 / 技术决策 / 踩过的坑 / 后续方向）
> **🔖 版本管理：[`版本管理.md`](版本管理.md)**（发版 6 步流程 / release.py 8 项校验 / git 规范 / 备份回滚）
> **📷 后期处理：[`后期处理调研_20261215.md`](后期处理调研_20261215.md)**（调研；v3.7.0 已落地 `photo_enhance.py`）
> **🚀 增强与加速：[`增强与加速_20261227.md`](增强与加速_20261227.md)**（v3.6.0 → v3.7.0：保真后期、Real-ESRGAN 4x、纯 Rust 读库、API 提速、基准与备选方案）
> **🧮 综合评分后置：[`综合评分后置_20261227.md`](综合评分后置_20261227.md)**（v3.8.0：旧 `score` 只是 L2 早期技术分；新 `score_final` 在鸟眼/姿态/美学/TOPIQ 等全部细项后计算，六维透明拆解）
> **⚙️ P1–P4 落地：[`P1-P4落地报告_20261228.md`](P1-P4落地报告_20261228.md)**（v3.9.0：ONNX Runtime/OpenVINO 对拍、Rust 原生 group/score、RawTherapee 真 RAW A/B、GPU/showcase/x4plus/SwinIR/SPAN 对照）
> **🛡 全面审计与极限加速：[`审计与性能_20261228.md`](审计与性能_20261228.md)**（v3.10.0：修 20+ 真 Bug；主列表 SQL 106×、磁盘预热首请求 meta 2.83s→~1ms、扫描 80.8s→0.85s 遍历；诚实说明哪些路径不可能 100×）

把「选鸟片」从一次性脚本变成**可累积的资产**：每张照片只分析一次，之后所有筛选、导出、统计都走数据库。

- 单文件 SQLite：`鸟片库.db`（**21748 条 / 在线 16491 / 有鸟 9106**，74 MB）
- Z 盘照片目录**按 EXIF 拍摄日期整理**（19 个日期目录 + `_未分类`），内部重复已清零
- AI 判断覆盖：**七维 9106/9106（100%）、生态美学 9106/9106（100%）**
- 连拍组 **1259** · 有效物种 **54** · 知识库 72 物种 / 1239 案例
- 物种拍摄时间表：**按物种×日期 / 按日期×物种**（查看器 📅 时间表 + SQL 视图 + CSV/XLSX/HTML，v3.6.0）
- 一条命令导入一整张卡，**已处理过的自动跳过**（3143 张重扫 2.5 秒）
- 人工决策（入选/剔除/物种）写进库，导出可 1:1 还原
- **v3.7.0 新增非破坏性后期成片**：保真提亮/高 ISO 降噪/温和锐化 + 可选 Real-ESRGAN 4x；成片登记在 `enhancements` 表，不覆盖原件，不改识别或评分
- **v3.7.0 新增纯 Rust 只读核心 `birddb-rs 0.2.0`**：不启动 Python，直接读 Windows 自带的 `winsqlite3.dll`；看板的元数据/报表/统计/物种/时间表冷查询提速 4–7 倍，热缓存约 1 ms（Flask test client 内；真实 HTTP 约 3–27 ms）
- **v3.8.0 综合评分后置**：旧 `score` 是 L2 早期技术分（只含对焦/占比/检测置信/曝光）；真正的综合分 `score_final` 在鸟眼/姿态/美学/光线/构图/TOPIQ/物种可信度等全部完成后计算（六维权重透明可调）；看板默认按 v2 排序/筛选/展示拆解，旧分原值保留
- **v3.9.0 P1–P4 落地**：① YOLO/BirdTrace/TOPIQ 可选 `--onnx`（ORT；OpenVINO 实验更快，默认 PT 不变）；② `birddb-rs 0.3.0` 原生写回 `group`/`score`，`birddb.py` `--engine auto` 自动派发（golden 全库 0 差异）；③ RawTherapee 5.13 真 RAW 开发包装 + 12 张 A/B；④ x4plus 支持 `--device auto|cpu|cuda` 与 `showcase` 精选流程，完成 SwinIR-M/SPAN CPU 实测对照（默认仍 x4v3）
- **v3.10.0 全面审计 + 极限加速**：修 fresh-init 缺列、scan 源变污染旧标注/评分、pipeline `--db` 未生效、组内美学并列全员 100、旧 score_final 残留、清除标注不删/覆盖人工物种、label 同名写错、EXIF `--force` 不覆盖、看板口径混用、默认首屏空列表等 20+ 真 Bug；新增主列表复合索引 `(online,status,score_final DESC,score DESC,id)`（SQL 110→1.04ms=106×）、看板读模型落盘+启动预热（meta/report/stats/species/calendar CPU 0.4–1.1ms）、`/api/list` LRU、scan 改 `os.scandir` 并行（80.8s→0.85s 遍历≈95×，完整 scan 1.4s）、final_score 窄查询 2.2→0.77s
- **v3.11.0 人工星级 1–5 与星标精选 PDF**：新增 `photos.stars / star_at`（schema v14，MIGRATE_COLS 幂等补列）；卡片直接点星、大图点星或按 `1`–`5` 打星（`0` 清除、`F` 适应、`Z` 1:1），左侧星级筛选、顶栏按星级排序、CSV 含星级；顶栏 `⭐ 星标精选` 一键导出带封面/目录的 A4 PDF 精选集（`starred_album.py`）。本版同时完成生产库新批次入库（USB 12-27/28、12-26 卡）、19 个疑似错种 40 组 AI 复核（有效物种 66→51）与棕腹仙鹟 5 帧连拍互证救回
- **v3.11.3 WB 视觉大模型两轮复核**：用 WorkBuddy 通道 DeepSeek-V4.1-Flash 对 93 组 / 500 张疑似错种照片盲评，再对 60 个分歧组做多帧+提亮仲裁；最终改判 56 组 / 333 张（47 组真改判、5 组→无法判断、4 组小白鹭→白鹭名称规范化），并同步刷新保护级别、稀有度、知识库、`score_final`、新批次报表与物种时间表；报告见 `../物种复核_WB积分模型_20270102.md`（交付目录）。
- **v3.11.1 审计修 Bug 与百倍级提速**：双路审计修 P0 弹窗键盘穿透、超大 id 写锁泄漏（曾锁库 32s）、星级响应乱序、`loadDetail`/`load` 竞态、老库无 stars 列 500 等 15 项 Bug；服务端优先用 `waitress`（固定线程池 + HTTP/1.1 keep-alive，未装时回退自带 server）+ 常驻写连接（打星写 ~750ms→0.73ms）+ 5 个排序/星级覆盖索引与 `likelihood`（排序 SQL 160–200ms→0.03ms）+ `/api/thumbs_batch` 二进制缩略图包与内存 LRU + 前端 SWR 页缓存/ObjectURL 缩略图缓存（重复浏览约 4ms）+ 列表/详情预序列化 gzip（91KB→7.5KB）+ 大图 1200px 首显按需升 2400px

---

## 常用命令速查（v3.11.3）

```bash
PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
cd "C:/Users/admin/Desktop/望远镜2026.10.10/鸟片库"

# —— 日常 ——
PYTHONIOENCODING=utf-8 "$PY" pipeline.py status      # 流水线断在哪
PYTHONIOENCODING=utf-8 "$PY" pipeline.py run         # 跑（自动跳过已完成）
PYTHONIOENCODING=utf-8 "$PY" viewer.py --port 8765   # 打开查看器（启动自动预载 _cache/viewer 磁盘缓存）
PYTHONIOENCODING=utf-8 "$PY" viewer.py --warm-cache-only   # 批处理后只构建读模型缓存后退出

# —— 导出与报告 ——
PYTHONIOENCODING=utf-8 "$PY" export_best.py          # 每组最佳帧（282 张）
PYTHONIOENCODING=utf-8 "$PY" make_guide.py           # 物种图鉴 HTML
PYTHONIOENCODING=utf-8 "$PY" timeline.py --html      # 时间线图表
PYTHONIOENCODING=utf-8 "$PY" species_calendar.py build --out-dir "../望远镜2026.12.10"  # 物种×日期时间表（CSV/XLSX/HTML）
PYTHONIOENCODING=utf-8 "$PY" species_calendar.py summary  # 终端看两张时间表摘要
PYTHONIOENCODING=utf-8 "$PY" protect_check.py --csv  # 保护物种清单

# —— 综合评分 v2（v3.8.0；全部细项完成后才跑，旧 score 保留）——
PYTHONIOENCODING=utf-8 "$PY" final_score.py                  # 重算全库 score_final（幂等）
PYTHONIOENCODING=utf-8 "$PY" final_score.py --dry-run --report   # 只看分布和 Top20
PYTHONIOENCODING=utf-8 "$PY" final_score.py --id 17879       # 看一张的六维拆解

# —— 后期增强（v3.7.0，成片写到 enhanced/，原件不动）——
PYTHONIOENCODING=utf-8 "$PY" photo_enhance.py run --id 17879              # 自然保真后期（裁切）
PYTHONIOENCODING=utf-8 "$PY" photo_enhance.py run --id 17879 --profile detail
PYTHONIOENCODING=utf-8 "$PY" photo_enhance.py run --id 15597 --sr x4v3     # 可选 Real-ESRGAN 4x
PYTHONIOENCODING=utf-8 "$PY" photo_enhance.py download-models             # 首次需下权重（SHA-256 校验）
PYTHONIOENCODING=utf-8 "$PY" photo_enhance.py list                        # 看成片登记

# —— 纯 Rust 只读分析（v3.7.0）+ 原生写回 group/score（v3.9.0）——
# 构建：$env:CARGO_TARGET_DIR='C:\Users\admin\birdrs-target'; cargo build --release --offline --manifest-path rust-birddb/Cargo.toml
$rs = 'C:\Users\admin\birdrs-target\release\birddb-rs.exe'; $db = '.\鸟片库.db'
& $rs $db status; & $rs $db species; & $rs $db top 60 --out top60.csv
& $rs $db score                         # 原生重算旧技术分 v1（先备份！）
& $rs $db group --rebuild --gap 3.0     # 原生重建连拍分组（先备份！）
python birddb.py score --engine auto    # auto=有 birddb-rs 则 Rust；--engine python 强制旧路径

# —— P1 推理加速（可选 ONNX Runtime；默认 PyTorch 不变）——
python onnx_export.py --only all        # 导出到 _external/onnx（可重导，不入 git）
python birddb.py process --onnx --jobs 6 --imgsz 1280   # YOLO 检测 ORT
python species_bt.py --onnx --threads 6 --redo --limit 20
python topiq_score.py run --onnx --threads 6 --limit 20
python onnx_benchmark.py --section parity --out bench_onnx.json  # 对拍/延迟

# —— P3 真 RAW（RawTherapee 5.13 便携包在 _external/rawtherapee）——
python raw_develop.py --ids 21276,20659 --out-dir enhanced/raw
# 复刻 A/B 需传 --profile E:\@@个人项目\望远镜2026.12.10\ops_p1234_1227\p3_raw_profile\Auto-Matched_ISO_Medium_no_lens.pp3

# —— P4 重点片 x4plus / 超分对照 ——
python photo_enhance.py showcase --id 21276 --out-dir enhanced/_showcase --device auto
python photo_enhance.py run --id 21276 --sr x4plus --device auto --sr-max-input 512
python superres_bench.py --out-dir benchmark_superres --threads 4 --runs 2   # 需已下载 spandrel/权重，见报告

# —— 数据维护 ——
PYTHONIOENCODING=utf-8 "$PY" birddb.py backup        # 备份（带 schema 版本）
PYTHONIOENCODING=utf-8 "$PY" db_optimize.py          # 索引优化 + 查询报告
PYTHONIOENCODING=utf-8 "$PY" dedupe.py               # 相似帧去重
PYTHONIOENCODING=utf-8 "$PY" species_meta.py report  # 物种属性查表覆盖
PYTHONIOENCODING=utf-8 "$PY" ai_agent_bridge.py status   # Agent 判断进度
PYTHONIOENCODING=utf-8 "$PY" group_audit.py --report # 分组质量审计

# —— 质量与验收 ——
PYTHONIOENCODING=utf-8 "$PY" release.py check        # 8 项一致性校验
PYTHONIOENCODING=utf-8 "$PY" -m pytest tests/ -q     # 31 项冒烟/单元测试
PYTHONIOENCODING=utf-8 "$PY" birdbench.py status     # 真值基准进度
```

---

## 架构（v3.0.0 拆分后）

```
viewer.py            962 行  Flask 路由
static/index.html          HTML 骨架
static/app.css            样式（3 套主题）
static/app.js             前端逻辑

ai_common.py         AI 调用公共层：重试/退避/解码缓存/失败记账
ai_arbitrate.py      物种裁决（组级多图 + 多次采样投票）
ai_extra.py          七维判断（年龄/性别/姿态/生境/羽色/行为/可辨识度）
ai_extra2.py         生态美学（居留型/保护级别/美学/光线/构图）
ai_group.py          合并版：一次调用拿全部（省 76% 送图）

species_meta.py      物种属性查表（替代 AI 猜测）
species_bt.py        BirdTrace 10480 类
species_373.py       firefly373 373 类
ensemble_species.py  多模型融合（按学名）
birdpose.py          鸟眼关键点 + 头部锐度 + 飞版

birddb.py            数据库 schema/迁移/备份
db_optimize.py       索引与生成列
dedupe.py            相似帧聚类
birdbench.py         真值基准

pipeline.py          一键流水线（14 步：L7 末步 final_score 后置综合评分）
final_score.py       后置综合评分 v2：late-fusion-v1 六维透明拆解（v3.8.0）
onnx_models.py / onnx_export.py / onnx_benchmark.py  可选 ONNX Runtime 推理、导出、精度/延迟对拍（v3.9.0）
rust_accel.py        birddb.py → birddb-rs 的 group/score 派发桥（v3.9.0）
raw_develop.py       RawTherapee 真 RAW → JPEG/TIFF16 开发包装（v3.9.0）
superres_bench.py    x4v3/x4plus/SwinIR-M/SPAN 同输入 CPU 对照（v3.9.0）
photo_enhance.py     非破坏性后期：保真调色/降噪/锐化 + 可选 Real-ESRGAN 4x；auto/cpu/cuda + showcase（v3.9.0）
rust-birddb/         纯 Rust CLI 0.3.0：status/species/top 只读 + group/score 原生写回（v3.9.0）
release.py           版本管理（8 项校验）
```

---

## 物种识别与质量分析（v3.5.0）

---

## 快速开始

```bash
cd "C:/Users/admin/Desktop/望远镜2026.10.10/鸟片库"
PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 导入一张新卡（扫描 → 检测 → 分组 → 评分，一条龙）
PYTHONIOENCODING=utf-8 "$PY" birddb.py import "I:/DCIM/102EOS5D" --jobs 8

# 导入整棵目录树（含子目录）
PYTHONIOENCODING=utf-8 "$PY" birddb.py import "D:/照片/2026-12" --recursive --jobs 8

# 看统计
PYTHONIOENCODING=utf-8 "$PY" birddb.py stats

# 导出前 10% 精华
PYTHONIOENCODING=utf-8 "$PY" birddb.py export --out "./精华_20261215" --ratio 0.10

# 打开标注台（浏览器）
PYTHONIOENCODING=utf-8 "$PY" viewer.py
```

Windows 下建议存成 `bird.bat`：

```bat
@echo off
set PYTHONIOENCODING=utf-8
set PY=C:\Users\admin\.workbuddy\binaries\python\envs\default\Scripts\python.exe
"%PY%" "%~dp0birddb.py" %*
```

---

## 命令一览

| 命令 | 作用 | 耗时（参考） |
|---|---|---|
| `init` | 建库 | <1s |
| `scan <目录>` | 只扫描登记（不检测） | **1579 个文件 0.8s** |
| `process` | 检测 + 质量（只跑 pending） | 0.26s/张 × 8 进程 |
| `import <目录>` | scan + process + group + score + stats | 同上 |
| `verify` | 核对源文件是否还在（换卡/搬移后跑） | 4630 条 2.2s |
| `relocate <新根目录>` | **照片搬移后重新指路**（按文件名+大小匹配，检测/评分/标注全保留） | 3092 张 12s |
| `exif` | **回填曝光参数**（快门/ISO/光圈/焦距/EV/测光/白平衡/镜头/机身SN），只读文件头不解码 | 4630 张 **100s** |
| `group` | 连拍分组（**增量**，老组号不变） | 秒级 |
| `score` | 重算综合评分 | 1s/千张 |
| `stats` | 统计报表 | <1s |
| `export --out X` | 导出精华（全幅 + 裁切 + 清单） | 117 张约 30s |
| `sql "..."` | 直接查库 | — |
| `label a.csv` | CSV 批量回写标注 | 秒级 |

### 物种识别相关

| 脚本 | 作用 | 耗时（参考） |
|---|---|---|
| `species.py --model b32` | CLIP 物种识别（快） | **2869 张 5.6 分钟**（8 张/秒） |
| `species.py --model l14` | 同上，ViT-L/14-336（准但慢） | 1.44 秒/张 |
| `group_vote.py` | 组内投票校正（同组必是同一只鸟） | 秒级 |
| `corrections.py` | 人工核验结论回写（剔除/存疑/物种改正） | 秒级 |
| `make_species_sheet.py` | 每组代表拼图（核对物种用） | 254 组 40s |
| `batch_check.py` | 低置信组批量核验表 | 秒级 |
| `check_suspect.py 12 34 56` | 指定组抽 4 帧放大 | 秒级 |

## 阶段成本（决定执行顺序）

| 阶段 | 做什么 | 单张成本 | 1579 张 | 10 万张 |
|---|---|---|---|---|
| **L0** | 扫描登记（名字/大小/时间） | 0.5 ms | **0.8 秒** | 50 秒 |
| **L1** | YOLO 检测 + 锐度/曝光指标 | 0.26 秒 | **6.3 分钟** | 7.2 小时 |
| **L2** | 连拍分组 + 综合评分 | ≈0 | 1 秒 | 1 分钟 |
| **L3** | 人工核验（看图定取舍） | 2 秒 | 117×2s ≈ 4 分钟 | 1 万×2s = 5.6 小时 |

**顺序不能反**：L0 比 L1 便宜 500 倍，却能让 100% 的照片立刻可查。所以永远先扫全量，再挑着检测。

L1 是唯一瓶颈。三个提速手段：
1. **跳过无用文件**：`resources/` 目录、<30KB 的缩略图、视频（`.mov` 不入库）
2. **按目录分批跑**，不用等全盘 —— 每跑完一批就能用
3. **进程数 = 核数**，6 核跑 8 进程会争抢（实测 3.9 张/秒）

L3 只能人工，所以要把量压到最小：`export --ratio 0.10` 只出 10%，人只过这 10%。


常用参数：

```bash
# 只处理 100 张试试水
birddb.py process --limit 100

# 重跑之前失败的
birddb.py process --retry

# 导出：每组最多 2 张，鸟框至少 600px
birddb.py export --out ./精选 --ratio 0.08 --max-per-group 2 --min-box 600

# 导出：完全按人工标注（1:1 还原历史决策）
birddb.py export --out ./定稿 --use-labels

# 换模型 / 放宽置信度
birddb.py process --model "C:/.../yolo11x.pt" --conf 0.25 --imgsz 1536
```

---

## 数据表

```
photos        每张照片一行（EXIF / 检测结果 / 质量指标 / 评分）
detections    每个检测框一行（一张图多鸟时全保留）
groups        连拍组（t0/t1/n）
labels        人工标注（species / verdict / reason）
imports       导入批次（可追溯每次导入多少张）
```

关键字段：

| 字段 | 含义 |
|---|---|
| `status` | `pending` 待处理 / `bird` 有鸟 / `nobird` 无鸟 / `failed` 失败 |
| `box` | 最优检测框 JSON `[x1,y1,x2,y2]`（原图坐标） |
| `box_long` | 框长边像素，直接反映"鸟占多大" |
| `q_focus` | 框内归一化锐度（ROI 缩到 512 长边的 Sobel p99.9 ÷ 标准差） |
| `center_ratio` | 中心 50% 锐度 ÷ 全框锐度，用于识别"背景锐、鸟虚" |
| `over` / `under` | 过曝 / 欠曝像素占比（%） |
| `score` | 综合分 = 清晰 50% + 占比 25% + 置信 15% + 曝光 10% |
| `group_id` | 连拍组号（≤3 秒间隔算同一组） |
| `verdict` | `pick` 入选 / `reject` 剔除 / `unsure` 存疑 |
| `online` | 1 源文件在 / 0 已失效（换卡、搬移、删除） |
| `species_ai` | CLIP 原始识别结果（**不覆盖，留作追溯**） |
| `species_p` | CLIP 置信度（softmax over 60 个候选种） |
| `species_top3` | CLIP 前 3 候选 JSON |
| `species_src` | CLIP 结果来源：`group` 组投票 / `group_weak` 低可信统一 / `frame` 单帧 |
| `species_final` | **最终物种**（CLIP + 人工校正后的值，导出用这个） |
| `species_final_src` | `clip` 未改 / `human_global` 全局改正 / `human_group` 组级改正 |

### 曝光参数（EXIF）

| 字段 | 含义 |
|---|---|
| `shutter` | 快门原样文本 `1/1250` |
| `shutter_s` | 快门秒数 `0.0008`，**可排序可平均**（`ORDER BY shutter_s`、`AVG(shutter_s)`） |
| `iso` | 感光度 |
| `fnum` | 光圈 F 值；**望远镜直焦为 NULL**（机身记 0，已转空） |
| `focal` | 焦距 mm；**望远镜直焦为 NULL** |
| `ev` | 曝光补偿 |
| `meter` | 测光模式 `Spot` / `Pattern` / `CenterWeightedAverage` |
| `wb` | 白平衡 `Manual` / `Auto` |
| `prog` | 曝光模式 `Manual` / `Aperture priority` |
| `lens` | 镜头型号；望远镜直焦为空 |
| `camera` | 机身型号 |
| `body_sn` | 机身序列号（多机身时区分） |

> ⚠️ **Z 盘 4538 张没有光圈和焦距，不是 bug**。望远镜直焦拍摄，镜筒无电子触点，机身读不到镜头，把 `FNumber` / `FocalLength` 都记成 `0`、`LensModel` 为空。库里已把 0 统一转 NULL，避免把 0 当真实光圈去平均。只有 I 盘 46 组 EF70-200 拍的才有完整镜头信息。

> 💡 **高 ISO 不等于画质差（本库实测）**。全部真鸟按 ISO 分档，表面看 ISO&gt;6400 的均分（62.2）远高于 ISO≤400（46.6），但高 ISO 组的画面占比也高 2.5 倍——「高 ISO」其实是「鸟离得近」的代理变量。**控制画面占比 2%–6% 后，ISO 400→12800 对焦分在 58.3–65.0 之间无单调趋势**，说明脚架支撑下高感噪点没压垮锐度。实操：光线不够大胆推 ISO，别为低感把快门降到 1/500 以下。

> ⚠️ **源文件会消失**。换卡、格式化、搬盘之后跑一次 `verify`，失效记录会标 `online=0` 但**标注和评分全部保留**。所有查询默认加 `WHERE online=1`。
> 已导出的 JPG 成品是独立资产，不依赖源卡。

> 💡 **照片只是换了位置，用 `relocate` 而不是重跑**。2026-12-11 实测：I 盘那批 3000 张迁到 Z 盘，`relocate` 按「文件名 + 大小」精确匹配，12 秒把 path 改指新位置，**检测框、对焦评分、连拍组号、人工标注一条不丢**，比重新跑检测省 20 分钟。
> 若原位文件还在（重复副本），会跳过并提示，不产生重复记录。

---

## 常用查询

```sql
-- 每个拍摄日的有鸟数量
select substr(shot_at,1,10) d, count(*) n from photos
where status='bird' group by d order by d;

-- 分数前 20（含物种和标注）
select name, score, box_long, species, verdict from v_bird
order by score desc limit 20;

-- 每组最锐的那张
select group_id, name, max(q_focus) q from photos
where status='bird' group by group_id order by q desc limit 30;

-- 鸟框够大但分数低的（可能是好构图被算法低估）
select name, score, box_long, q_focus from photos
where status='bird' and box_long>1500 and score<60 order by box_long desc;

-- 被剔除的都是什么原因
select reason, count(*) n from labels where verdict='reject' group by reason order by n desc;

-- 物种统计（用最终物种，排除误检）
select species_final sp, count(*) n, round(avg(species_p),3) p
from photos where online=1 and status='bird'
  and id not in (select photo_id from labels where verdict='reject')
group by sp order by n desc;

-- 低可信帧（需要人工确认）
select name, species_final, round(species_p,3) p from photos
where online=1 and status='bird' and species_p<0.4 order by p limit 50;

-- 某个物种的照片
select p.name, p.score from photos p join labels l on l.photo_id=p.id
where l.species='池鹭' order by p.score desc;

-- 曝光：安全区里的高分帧（快门够快 + ISO 不虚高）
select name, shutter, iso, score from photos
where online=1 and status='bird' and shutter_s<=0.001 and iso<=3200
order by score desc limit 30;

-- 曝光：控制画面占比后比较 ISO 档对锐度的影响（避免"鸟近"混杂）
select case when iso<=800 then 'a ≤800'
            when iso<=3200 then 'b 801-3200'
            else 'c >3200' end iso_band,
       count(*) n, round(avg(score),1) 均分, round(avg(q_focus),2) 均对焦
from photos
where online=1 and status='bird' and box_frac between 0.02 and 0.06
group by iso_band;

-- 曝光：快门分布
select shutter, count(*) n from photos
where online=1 and status='bird' group by shutter order by n desc;

-- 哪些帧完全没曝光信息（源文件失效或 EXIF 读失败）
select count(*) from photos where online=1 and shutter is null;
```

内置视图：
- `v_bird` —— 有鸟照片 + 标注（最常用）
- `v_pick` —— 按分数排序的可用照片（排除 reject 的逻辑在导出里做）

---

# 鸟片库 · 拍鸟照片整理流水线

> v2.1.0 · 6913 张照片 / 380 连拍组 / AI 累计判断 18 个维度

## 快速开始

```bash
PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"
cd "C:/Users/admin/Desktop/望远镜2026.10.10/鸟片库"

# 看版本与状态
PYTHONIOENCODING=utf-8 "$PY" release.py status

# 体检：依赖/模型/数据库是否齐全
PYTHONIOENCODING=utf-8 "$PY" release.py doctor

# 一键流水线：看断在哪
PYTHONIOENCODING=utf-8 "$PY" pipeline.py status

# 一键流水线：跑（自动跳过已完成的）
PYTHONIOENCODING=utf-8 "$PY" pipeline.py run

# 打开查看器
PYTHONIOENCODING=utf-8 "$PY" viewer.py --port 8765
# 浏览器 http://127.0.0.1:8765
```

---

## 版本管理

本项目用 **git + `_version.py` 单一真相源 + `release.py` 校验** 三重保障。

### 版本号规则

| 位 | 什么时候加 | 例子 |
|---|---|---|
| **主版本** | 项目形态变了或数据模型不兼容 | v1.0（一次性脚本→数据库）、v2.0（传统 CV→AI 判断为主） |
| **次版本** | 新增一条完整能力链 | v1.7（BirdTrace+地理先验）、v2.1（版本管理+流水线） |
| **修订号** | 小修、bug 修复、文档 | v1.7.0 → v1.7.1（融合按学名合并） |

**数据库 schema 独立编号**（`PRAGMA user_version`），与项目版本解耦。

### 发版流程（`release.py` 已固化）

```bash
python release.py bump minor --note "新能力"   # 升版本号 + 同步 CHANGELOG 头部
# 手工在 CHANGELOG.md 版本总表加一行 + 写详细记录
python release.py check                        # 校验 7 类一致性问题
git add -A && git commit -m "feat: ..."
python release.py tag                          # 自动用 _version.py 的版本打 tag
```

### `release.py check` 校验什么

1. 版本号格式（主.次.修订）
2. 组件版本格式 + 登记的脚本是否真实存在
3. **数据库 schema 与代码期望是否一致**
4. **CHANGELOG 头部声明与 `_version.py` 是否一致**
5. CHANGELOG 版本总表是否有当前版本行
6. README 版本标注是否同步
7. git 未提交改动数、当前版本是否已打 tag

### git 里有什么、没什么

| 纳入（56 文件） | 排除（2.8 GB） |
|---|---|
| 45 个 `.py` 脚本 | 照片素材 `_thumbs/` `_kf_out/` `精华_*/` |
| 文档 README / CHANGELOG / 交接记录 | 数据库 `*.db`（单独备份） |
| 配置 `_version.py` / `.gitignore` | 模型权重 `_external/`（另下） |
| 验证脚本 `verify_*.py` | 导出 `*.csv *.xlsx *.json *.log` |

> 数据库与素材单独备份：`Copy-Item 鸟片库.db 鸟片库.db.bak_<时间戳>`
> 模型权重按 `release.py doctor` 提示的路径单独准备。

---

## 一键流水线

11 步链路，每步幂等可续跑：

```
L0  scan         登记文件（1.9 秒）
L1  process      YOLO 检测 + 质量（最慢，6 进程）
L2  group/score  连拍分组 + 综合评分
L3  species_bt   BirdTrace 10480 类 + eBird 中国先验
L3  species_373  firefly373 373 类中国鸟
L3  ensemble     多模型融合（按学名）
L4  birdpose     鸟眼关键点 + 头部锐度 + 飞版动作
L5  ai_arbitrate AI 连拍组裁决（物种，多图投票）
L6  ai_extra     AI 七维（年龄/性别/姿态/生境/羽色/行为/可辨识度）
L6  ai_extra2    AI 十一维（居留型/保护级别/美学/光线/构图/环境…）
L7  knowledge    知识库沉淀
```

```bash
python pipeline.py status             # 每步剩余数，一眼看出断在哪
python pipeline.py run                # 完整链路
python pipeline.py run --from score   # 从某步开始
python pipeline.py run --only ai      # 只跑 AI 三步
python pipeline.py run --dry-run      # 只打印将执行的命令
python pipeline.py run --limit 20     # 每步只处理 20 张（试跑）
```

失败时自动停下并提示从哪步续跑。

---

## 物种识别与质量分析（v2.1.0）

### AI 判断的 18 个维度

**第一批 · 物种（`ai_arbitrate.py`，组级多图投票）**

| 字段 | 说明 |
|---|---|
| `species_ai2` / `_p` / `_sci` | 物种中文名 / 置信度 / 学名 |
| `species_ai2_reason` | **判断依据**（一句话） |
| `species_ai2_feat` | **关键特征**（3-5 条） |
| `species_ai2_alt` | **易混种**及各自置信度 |
| `species_ai2_vote` | 确认 / 纠正 / 新增 / 存疑 |
| `species_ai2_stab` | 自洽率（3 次采样中投给最终结论的比例） |

**第二批 · 个体与画面（`ai_extra.py`，同组 3 图）**

| 字段 | 取值 |
|---|---|
| `ai_age` | 成鸟 / 亚成鸟 / 幼鸟 / 雏鸟 |
| `ai_sex` | 雄 / 雌 / 不确定（**只对雌雄异色种判**） |
| `ai_pose` | 侧面 / 正面 / 背面 / 飞行 / 觅食 / 理羽 / 鸣叫 / 静立 |
| `ai_habitat` | 芦苇丛 / 水面 / 树枝 / 草地 / 泥滩 / 荷叶 / 空中 |
| `ai_plumage` | 羽色描述（如「尾下覆羽鲜红」） |
| `ai_behavior` | 行为（如「仰头张嘴鸣唱」） |
| `ai_quality` | 优 / 良 / 中 / 差（**这张够不够认鸟**） |

**第三批 · 生态与美学（`ai_extra2.py`，同组 3 图）**

| 字段 | 取值 | 用途 |
|---|---|---|
| `ai_resident` | 留鸟 / 夏候鸟 / 冬候鸟 / 旅鸟 / 迷鸟 | 按季节归档 |
| `ai_protect` | 国家一级 / 二级 / 三有名录 / 无 | 合规与科普价值 |
| `ai_rarity` | 常见 / 一般 / 少见 / 罕见 | 记录价值 |
| `ai_aesthetic` | 0-100 | **直接排序挑封面** |
| `ai_light` | 顺光 / 侧光 / 逆光 / 顶光 / 阴天 / 弱光 | 拍鸟最看重光线 |
| `ai_comp` | 居中 / 黄金分割 / 留白充分 / 太满 / 被裁切 | 构图 |
| `ai_eye_contact` | 看镜头 / 侧视 / 俯视 / 背对 | 有眼神光优先 |
| `ai_env` | 纯背景 / 杂乱 / 有水 / 有植被 / 有建筑 / 人工设施 | 环境 |
| `ai_bg_clean` | 0-1 | 主体突出程度 |
| `ai_plumage_cat` | 白 / 黑 / 灰褐 / 棕褐 / 橄榄绿 / 黄 / 红 / 蓝 / 杂色 | 按羽色筛 |

### 传统 CV 模型（交叉验证用）

| 维度 | 方法 | 实测准确率 |
|---|---|---|
| 物种 | BirdTrace FastViT-MA36 10480 类 + 中国 1412 种先验 | 76.3% |
| 物种 | BirdTrace×2 + firefly373×1 按学名融合 | 78.8% |
| 物种 | CLIP-b32 / l14（60 个手写候选种） | 48.1% |
| 物种 | birder 开源框架（欧洲/以色列权重） | **对中国鸟种 0%** |
| 鸟眼 | CUB-200 ResNet50 关键点（左眼/右眼/喙 + 可见度） | — |
| 对焦 | 头部锐度：眼周 Tenengrad 0-1000，含尺寸补偿 | — |
| 动作 | EfficientNet-B3 飞版二分类 | — |
| 检测 | YOLO11n @1280 conf0.30 | — |

**AI vs 传统模型盲测对比**（我亲自看图判定，图上不显示任何模型结论）：

```
AI 连拍组裁决   6/6
BirdTrace       2/6
```

### 准确率提升的五个手段

| 手段 | 效果 |
|---|---|
| **多图连拍裁决**（同组 5 张一起送 AI） | 盲测 AI 6/6 vs BirdTrace 2/6 |
| **多次采样投票**（每组 3 次，按学名聚合） | 消除单次方差（G52 曾三次两答案） |
| **地理先验**（只在中国 1412 种取最大） | 55.8% → 75.6%，+20 个百分点 |
| **裁切取景**（真实背景填满，外扩 40%） | 黑边 53.2% → 真实背景 57.7% |
| **按学名融合**（不用中文名投票） | 78.2% → 78.8%，白鹭不再被拆到池鹭 |

---

## 标注台 / 查看器（v2.5）

```bash
PYTHONIOENCODING=utf-8 "$PY" viewer.py --port 8765
# 浏览器打开 http://127.0.0.1:8765
```

### 浏览与筛选

- 网格浏览，缩略图自动裁到鸟身上；卡片显示**物种 + 置信度 + 角标**（融合/BT/373/b32/飞行/眼）
- **三套背景**：顶栏 `🌙 暗 / ☀ 亮 / ◐ 灰`，选择自动记住
  - 暗色适合长时间看片；亮色接近印刷效果；**中性灰**背景亮度居中，判断曝光和色调时不受干扰
- 左侧筛选栏 **18 类条件**，改完立即生效：
  - 状态、人工标注
  - **日期区间** + 快捷（今天 / 近 3 天 / 近 7 天）
  - **分数区间** + 快捷（≥80 / ≥60 / ≥40）
  - **物种模型切换**（融合 / BirdTrace / firefly373 / CLIP-b32 / CLIP-l14 / 旧最终）→ 物种下拉随之变化
  - 物种、**模型置信度区间**
  - **模型覆盖**（BT+373 都有 / 有 BT / 有 373 / ≥2 模型）
  - **模型一致性**（BT 与 373 一致·不一致 / BT 与 b32 一致·不一致 / 与旧最终不一致）
  - **动作**（飞行 / 停歇）
  - **鸟眼可见**（双眼 / 单眼 / 都不可见 / 至少一只）
  - **头部锐度区间** + 快捷（≥300 / ≥200 / ≥100）
  - **姿态数据**是否已跑
  - 鸟框大小、ISO、快门（不慢于）、连拍组号、关键词、在线状态
- 排序：分数 / 时间正逆 / 组号 / 鸟框 / 融合置信度 / BirdTrace 置信度 / 头部锐度 / ISO / 文件名
- 「导出筛选结果」把当前条件一键导出 CSV（含六模型物种、动作、头部锐度、鸟眼可见度）

### 大图与详情

- 点开大图：**滚轮以鼠标为中心缩放**、拖拽平移、`＋/－`、适应窗口、`1:1`、居中、双击切换
- 放大后自动换 2400px 高清图，低清先出不闪
- **裁切 ↔ 全幅** 切换（`Space`），看细节判断虚实
- 右侧详情面板：
  - **物种六个来源并列**：人工标注 / 融合结论（带两模型一致性）/ BirdTrace（含中国先验 top3）/ firefly373 / CLIP-b32 / CLIP-l14 / 旧最终结论，各带 top3 候选与置信度条，互不覆盖
  - **姿态动作区**：飞版概率条、头部锐度条（0-1000）、三处关键点可见度（左眼/右眼/喙）
  - **photos 全字段**：EXIF（ISO/快门/光圈/焦距/曝光补偿/测光/白平衡/模式）、镜头机身、质量指标、鸟框、路径
  - **detections**：全部检测框（置信 / 长边 / 占比 / 是否被过滤）
  - **labels**：人工结论、物种、理由、标注人、时间
  - **tool_measurements**：外部工具（firefly373 / synthet_eye / SuperPicky / birdpose）的质量、鸟眼、美学、对焦、飞版

### 快捷键

| 键 | 作用 |
|---|---|
| `←` `→` | 上一张 / 下一张（大图内翻图，网格内翻页） |
| `P` / `X` / `U` | 入选 / 剔除 / 存疑（标完自动前进） |
| `Space` | 裁切 ↔ 全幅 |
| `+` `-` | 放大 / 缩小 |
| `1` `2` `3` `4` `5` | **人工星级 1–5 星**（停留当前张，不自动跳走） |
| `0` | **清除星级** |
| `F` / `Z` | 适应窗口 / 1:1 原尺寸（原 0 / 1 快捷键改到 F / Z） |
| `Esc` | 关闭大图 |

标注直接写 `labels` 表，`export --use-labels` 可以原样导出。

### 人工星级 1–5 与星标精选 PDF（v3.10.x）

- **存在哪**：`photos.stars`（整数 0–5，0=未标）与 `photos.star_at`，由 `birddb.MIGRATE_COLS` 幂等补列；不影响评分、物种或 `labels`。
- **怎么标**：缩略图卡片底部直接点星星（点 `清除` 归零）；或点开大图后点顶部星级条 / 按键盘 `1`–`5` 打星、`0` 清除。
- **怎么筛**：左侧「人工星级」筛选（已标星 / 5 星 / ≥4 星 / ≥3 星 / ≥2 星 / 未标星）；顶栏排序新增「按星级（5星优先）」。
- **怎么出精选 PDF**：顶栏 `⭐ 星标精选` 打开弹窗，看各级星级张数，选最低星级、排序（按星级 / 按物种分组 / 按时间）与每页 1 或 2 张，一键下载 A4 PDF 精选集；也可预览 HTML 或导出星标 CSV。
- **接口与命令行**：
  - `POST /api/star`：`{"id": 123, "stars": 4}` 或批量 `{"ids": [1,2], "stars": 5}`，`stars=0` 清除（合法范围 0–5，越界 400）
  - `GET /api/star_stats`：各级星级在线张数统计
  - 筛选参数：`stars=0..5`（精确）、`star_min=1..5` / `star_max=1..5`（区间）；`/api/list`、`/api/export` 均支持，CSV 末尾含 `星级` 列
  - `GET /api/starred.pdf?min_stars=3&order=stars&per_page=2`（别名 `/api/starred_pdf`）：生成并下载 PDF；`GET /starred_album.html?...`：HTML 预览
  - CLI：`python starred_album.py --min-stars 3 --order species --per-page 2 --out 精选.pdf`

### 物种显示优先级

页面统一按这个顺序兜底，任一级有值都不会空白：

```
labels.species（人工逐张）
  → species_ens（融合结论 · 最准）
    → species_bt（BirdTrace + 中国先验）
      → species_final（旧最终结论）
        → species_ai（CLIP-b32）
          → species_l14 / species_alt
```

所有模型的原始结论**永远各自独立存储、独立展示**，互不覆盖，方便比对谁更可信。

> ⚠️ 新批次入库后如果页面物种空白，按顺序补跑：
> `species_bt.py` → `birdpose.py` → `ensemble_species.py`。
> 只补旧列的话跑 `backfill_final.py`（只补空值，不动人工结论）。

---

## 增量是怎么做到的

`scan` 用 `(path, size, mtime)` 三元组判断：三者都没变就跳过，不读文件内容。

- 同一张卡重复导入 → 0 处理，秒回
- 改过名的文件 → 当新文件处理（路径变了）
- 用 LR 改过色调再存回原路径 → size/mtime 变了，会重新检测

`group` 是增量的：只给 `group_id IS NULL` 的帧分组，按时间找最近的同目录组并入，**已有组号永远不动**。需要全量重排时用 `group --rebuild`（组号会变，慎用）。

---

## 已知限制

1. **只认 COCO 的 `bird` 类**。YOLO 认不出的稀有鸟会漏检，`conf` 阈值默认 0.30，宁可多检不错过。
2. **误检压不住**。果实、荷叶、树桩、树枝常被判成鸟（置信度能到 0.9+）。换 YOLO11x 复检无效，CLIP 判"是不是鸟"也无效（实测荷叶 p=0.989）。**只能靠人眼**——这就是标注台存在的理由。
3. **`over`/`under` 是迁移批次留空的**（2026-12-10 那批没单独存），新导入的照片会自动算。
4. **物种靠 CLIP 投票，不可靠**。池鹭会被认成绿鹭/黄苇鳽，白头鹎会被认成红耳鹎，**白鹭会被系统性认成中白鹭**（2026-12-11 实测 526 张全偏）。
   - 缓解手段：① 组内投票（同组 3 秒内必是同一只，254 组里 235 组能统一）；② 逐组目视校正；③ `species_p < 0.4` 的当线索不当结论。
   - `species_ai` 保留 CLIP 原始值，`species_final` 是校正后的值，两者都留着可追溯。
5. **检测框会偏到背景上**。荷叶上的翠鸟，框可能框住荷叶——CLIP 拿着荷叶去认鸟，必然错。这类只能靠人眼，或换更好的检测器。
6. **JPG/PNG 用原图检测**，RAW 用内嵌 JPEG（5D3 是全尺寸 5760×3840）。内嵌图被相机降过噪的话，锐度指标会偏高。
7. **缩略图缓存在 `_thumbs/`**，改过框或换图后需要删缓存（文件名带 mtime 哈希，一般自动失效）。

---

## 文件

```
鸟片库/
├── birddb.py               主程序（建库/导入/分组/评分/导出/查询/relocate）
├── viewer.py               查看器 v2.1（三主题 + 多模型筛选 + 详情 + 缩放，127.0.0.1:8765）
├── species_bt.py           BirdTrace 10480类识别 + 中国地理先验（准确率 76.3%）
├── birdpose.py             鸟眼关键点 + 头部锐度 + 飞版动作
├── ensemble_species.py     多模型融合（78.2%）+ 自动准确率评估
├── backfill_final.py       回填 species_final（新批次漏跑 corrections.py 时用）
├── species.py              CLIP 物种识别（--model b32 快 / l14 准）
├── group_vote.py           组内投票校正
├── corrections.py          人工核验结论回写（剔除/存疑/物种改正）
├── make_species_sheet.py   每组代表拼图（核物种）
├── batch_check.py          低置信组批量核验表
├── check_suspect.py        指定组抽 4 帧放大
├── make_xlsx.py            生成 Excel 清单
├── migrate_20261210.py     把 2026-12-10 那批结果迁进库（一次性，已跑过）
├── 鸟片库.db               数据库（SQLite）
├── 鸟片库清单_20261211.xlsx 五张表：精华/物种统计/全部鸟帧/剔除/存疑
├── 鸟片库报告_20261211.html 本次全量入库与物种标注报告
├── 精华_Z盘_20261211/      268 张精华（01_全幅 / 02_裁切 / 清单.csv）
├── _sp/                    物种核验联系表
└── _thumbs/                缩略图缓存（可删，会自动重建）
```

数据库备份：直接复制 `鸟片库.db` 即可（WAL 模式下先停 viewer 或执行 `PRAGMA wal_checkpoint`）。

---

## 外部工具测量（2026-12-11 新增）

把 5 个开源鸟片工具的输出统一入库，**不覆盖** `q_focus` / `score` / `species_final` / `group_id` / 人工标注。

### 表结构

```
tool_runs            每次工具运行（tool / version / started / n_images / note）
tool_measurements    每工具每照片一条，完整原始输出在 raw(JSON)
                     quality / quality_label / q_eye / q_eye_grade / eye_metrics / keypoints
                     species / species_p / species_top3 / aesthetics / flight / af_point / over / under
photos 新增汇总列     q_eye / q_eye_src / species_alt / species_alt_p / species_alt_src
```

### 实测状态

| 工具 | 状态 | 已测 | 说明 |
|---|---|---:|---|
| `firefly373` | ✅ 已跑 | 214 | 373 类 ConvNeXt，鸟体裁切；p≥0.5 语义映射后一致率 **78.4%** |
| `synthet_eye` | ✅ 已跑 | 166 | 6 点鸟眼 pose + 原生分辨率裁眼；与 q_focus 秩相关仅 **0.107**，组内 top1 只有 62% 重合 |
| `plumelens` | ⏳ 待导出 | 0 | 桌面 GUI，需导出中文清单后导入 |
| `superpicky` | ✅ 已跑 | 30 | 源码 CLI + 223MB 鸟种模型；头部锐度 vs q_focus 秩相关 **0.053** |
| `kestrel` | ⏳ 待导出 | 0 | 桌面 GUI；无官方 CLI（源码版有 analyzer/cli.py） |

### 复现命令

```bash
PY="C:/Users/admin/.workbuddy/binaries/python/envs/default/Scripts/python.exe"

# 看当前状态
PYTHONIOENCODING=utf-8 "$PY" tools_bridge.py summary

# 373 类识别（权重已下到 _external/firefly373/model_v1base.pth）
PYTHONIOENCODING=utf-8 "$PY" tool_firefly373.py --limit 300

# 鸟眼局部锐度（权重已下到 _external/synthet_eye/eye_pose_v0.pt）
PYTHONIOENCODING=utf-8 "$PY" tool_synthet_eye.py --limit 300

# SuperPicky（源码 CLI，模型已下到 _external/SuperPicky-master/models/）
cd _external/SuperPicky-master
PYTHONIOENCODING=utf-8 "$PY" superpicky_cli.py process "绝对路径/照片目录" \
  --skill-level intermediate --metadata-mode none --no-organize --jsonl > ../sp_run.jsonl
cd ../..
# 把 .superpicky/report.db 转成 JSONL 后导入（转换脚本见 CHANGELOG v1.5.1）
PYTHONIOENCODING=utf-8 "$PY" tools_bridge.py run-start --tool superpicky --version 4.6.5RC11
PYTHONIOENCODING=utf-8 "$PY" tool_gui_import.py import --tool superpicky _external/superpicky_real.jsonl --run-id <ID>

# 纯 GUI 工具的导出模板（PlumeLens / Kestrel）
PYTHONIOENCODING=utf-8 "$PY" tool_gui_import.py template --tool plumelens
PYTHONIOENCODING=utf-8 "$PY" tool_gui_import.py template --tool kestrel
PYTHONIOENCODING=utf-8 "$PY" tools_bridge.py run-start --tool plumelens --version 0.7.10
PYTHONIOENCODING=utf-8 "$PY" tool_gui_import.py import --tool plumelens 导出.csv --run-id <ID>

# 汇总报告
PYTHONIOENCODING=utf-8 "$PY" make_tool_report.py
```

### 关键结论

- **373 类只在 p≥0.5 时采信**：全量 top1 一致率仅 50%，但高置信档 78.4%。低置信时错误率过半，所以只写 `species_alt`，不动 `species_final`。
- **鸟眼评分不是 q_focus 的重复指标**：秩相关 0.107、连拍组 top1 只 62% 重合。两者应并存，由人工判断哪个更可信。
- **命名体系必须映射**：库里「白鹭」对应模型的「大白鹭/中白鹭/小白鹭」，直接按字面比会把一致率低估近 20 个百分点。
- **AGPL 权重注意**：synthet / SuperPicky / Kestrel 是 AGPL，权重不可商用；Firefly-ZJ 是 MIT。

- **头部锐度 ≠ 框内锐度（两次独立验证）**：synthet 秩相关 0.107、SuperPicky 0.053，美学分甚至是 -0.099。三种分数并存，别混着排序。
- **`focus_status` 是批内相对档**（BEST>GOOD>BAD>WORST），不是绝对合焦判定。0 星那张也能得 GOOD，但头部锐度绝对值只有 59（2 星都是 190+）。

交付：`外部工具测量汇总_20261211.xlsx`（工具状态 / 高分帧对比 / 评分差异 / 命名映射）。

---

## 版本管理

**当前版本：`v3.10.0`（2026-12-28）· 数据库 schema：`v13`**

```bash
PYTHONIOENCODING=utf-8 "$PY" birddb.py version
PYTHONIOENCODING=utf-8 "$PY" release.py check
```

输出项目版本、schema 版本、数据条数和全部组件版本。

**规则**：
- 版本号定义在 `_version.py`，改版本只改这一个文件，其他脚本 import
- 主版本＝形态变化（脚本→数据库 v1.0.0）；次版本＝新能力链；修订号＝小修/统计/文档
- 数据库 schema 版本独立（`PRAGMA user_version`），与项目版本解耦；`connect()` 自动补列建表并写版本号
- 当前仓库是 git（分支 master，tag 到 v3.10.0）；历史基线 v3.6.0 / v3.7.0 / v3.8.0 / v3.9.0 均可检出

**近期版本**（完整历史见 [`CHANGELOG.md`](CHANGELOG.md)）：

| 版本 | 日期 | 事件 |
|---|---|---|
| v1.0.0 | 12-10 | 建库，一次性脚本 → 可累积数据库 |
| v2.0.0 | 12-14 | AI 年龄/性别/姿态等七维 + 鸟眼/动作 + 开源项目实测 |
| v2.1.0 | 12-14 | 版本管理 + 一键流水线 + AI 生态美学 |
| v3.0.0 | 12-15 | 按优化方案整改 P0→P4，20 项 pytest |
| v3.4.0 | 12-15 | Z 盘全量入库 + 内容哈希/EXIF 补齐 + TOPIQ + 后期调研；**当时已加 schema v10 的列，但 `SCHEMA_VERSION` 误留 9（v3.7.0 修正）** |
| v3.5.0 | 12-16 | 按 EXIF 拍摄日期重排 + 清 50.79 GB 重复 |
| v3.6.0 | 12-25 | 12-24 新批次 + 漏检救回 67 张 + 物种拍摄时间表 |
| **v3.7.0** | **12-27** | **非破坏性保真后期 + Real-ESRGAN 4x（直接 PyTorch 权重）；纯 Rust `birddb-rs 0.2.0` 原生读 SQLite；看板聚合缓存，API 冷查询快 4–7 倍；schema v11 补记 v10 + `enhancements` 表** |
| **v3.8.0** | **12-27** | **综合评分后置：旧 `score` 保留为 L2 早期技术分；新增 `score_final` 六维透明拆解（清晰 25 / 鸟眼姿态 15 / 美学 25 / 技术曝光 10 / 主体 10 / 物种可信 15），全部 9,106 张有鸟重算；流水线加 `aesthetic_norm`+`final_score`；看板默认 v2 排序/筛选/拆解，schema v12** |
| **v3.9.0** | **12-28** | **P1–P4 落地：ONNX Runtime 三模型可选后端（ORT 模型段约 1.19×，OpenVINO 更快仅实验）；纯 Rust 0.3.0 原生 group/score（golden 0 差异）+ Python auto 派发；RawTherapee 5.13 真 RAW 12 张 A/B；x4plus auto/cpu/cuda + showcase，SwinIR/SPAN 对照** |
| **v3.10.0** | **12-28** | **全面 Bug 审计 + 极限加速：fresh init 全 schema、scan 源变退役旧记录、pipeline --db 传播、aesthetic 并列修正、score_final 失格清理、人工标注优先/清除、label 唯一定位、EXIF force、看板口径统一、首屏空列表修复；schema13 排名索引+磁盘缓存预热+LRU+并行扫描，主列表 SQL 106×/扫描遍历约95×/meta 热 0.8ms** |

**发版**：改 `_version.py` → 升 `SCHEMA_VERSION`（若动表）→ 更新 `CHANGELOG.md` / `README.md` → `pytest` + `release.py check` → commit + `release.py tag`。

> 照片、模型权重与数据库不进入 git；成片目录 `enhanced/` 也在 `.gitignore`。

# birddb-rs 0.3.0

鸟片库的纯 Rust CLI：**只读分析 + 原生写回 `group` / `score`**。零 Python、零新增 crate、零 C 编译器，
通过 `LoadLibraryW/GetProcAddress` 动态加载 Windows 自带 `winsqlite3.dll`（实测 3.43.2）。

> 为什么不是 rusqlite？本机 `x86_64-pc-windows-gnu` 没有 gcc/cl/cc，`libsqlite3-sys bundled` 需要 C 编译器；
> Go 未安装。动态加载系统 SQLite 是免编译器、免联网的可靠路径。

## 命令

| 命令 | 写库 | 说明 |
|---|---|---|
| `status [--json]` | 否 | 总览：项目/schema 版本与照片/在线/有鸟/组/物种计数 |
| `species [--json]` / `csv <out>` | 否 | 有效物种统计（UTF-8 BOM CSV） |
| `top [N] [--json] [--out out.csv]` | 否 | 高分候选：跨组按旧技术分排序，每组只留最高分，N 默认 60 |
| `group [--rebuild] [--gap 3.0]` | **是** | 连拍分组：默认增量；`--rebuild` 全量重排。规则与 `birddb.cmd_group` 逐行一致（同天/120s跨度/并入已有组） |
| `score` | **是** | 旧技术分 v1（在线有鸟；q_focus 组内60%+全库40%百分位、box_long 25%、conf15%、曝光10%）；稳定排名语义（`np.argsort(kind="stable")`） |
| `version` | 否 | CLI 版本 |

```powershell
$env:CARGO_TARGET_DIR = 'C:\Users\admin\birdrs-target'   # 仓库含中文，target 放 ASCII 路径（项目约定）
cargo test --offline --manifest-path .\rust-birddb\Cargo.toml
cargo build --release --offline --manifest-path .\rust-birddb\Cargo.toml
$exe = "$env:CARGO_TARGET_DIR\release\birddb-rs.exe"
$db = '.\鸟片库.db'    # 或设 BIRDDB_DB；省略时取仓库上一级 鸟片库.db

& $exe $db status
& $exe $db top 60 --out .\top60.csv
& $exe $db score                       # 写库前请备份！
& $exe $db group --rebuild --gap 3.0   # 写库前请备份！
```

Python 桥 `rust_accel.py`：`python birddb.py score` / `group` 默认 `--engine auto`，若找到 exe 且 schema 匹配自动走 Rust；
找不到/旧 schema 回退原 Python（显式 `--engine rust` 则报错、不静默回退）；也可 `--engine python` 强制旧路径。
`pipeline.py`、`intake.py` 调 `birddb.py` 时自动继承。

## Golden 实测（v3.9.0，项目 Python 3.13.14 / numpy 2.5.3）

- Rust 单测 **17 passed**；`cargo build --release --offline` 成功。
- 独立副本、5 个实测轮交替先后：rebuild 后 groups 967 行 0 差异；`photos.group_id` 21,748 行 0；`photos.score`
  21,748 行 double **bitwise 0 差异（含 21600/21699 并列）**；stdout 相同；除 group_id/score 外 152 列×21,748 行相对基线 0 变化。
- 真实规模增量：312 pending，两边均新建 118 组/并入 187 组/总 1377，0 差异。

| 操作 | Python | Rust 0.3.0 | 提升 |
|---|---:|---:|---:|
| `group --rebuild --gap 3.0`（9106帧） | 4.125 s | **1.549 s** | **2.66×** |
| `score`（9106行） | 1.119 s | **0.511 s** | **2.19×** |
| `group` no-op | 0.217 s | **0.053 s** | **4.09×** |

- **稳定性说明**：numpy 的 quicksort 并列顺序随版本/SIMD 变；从 v3.9.0 起 `birddb.pct_rank` 固定 `kind="stable"`，
  Rust 用严格稳定排序复刻，跨机器/numpy 版本一致。相对 v3.8.0，全库只有 2 张差 0.1 分，已重算。
- 读写命令只作用于**显式传入**的 DB 路径；请先备份。生产测试用 sqlite backup 副本，未直接写生产库。
- 不执行 `birddb.connect()` 的自动迁移（要求 schema v12）；老库先跑 `python birddb.py version`。
- 只读命令完整保留；写命令是新能力，旧 `status/species/csv/top` 语义不变。

## 文件

- `src/sqlite.rs`：winsqlite3 FFI：只读 open_v2 + 读写 open + 参数绑定/execute/changes/reset/clear_bindings/事务。
- `src/npsort.rs`：稳定排名 `pct_rank`（v3.9.0；不再仿真某版 AVX2 quicksort）。
- `src/pydt.rs`：`_parse_dt` 三 strptime 格式 + 常见 ISO 语义。
- `src/lib.rs`：BirdDb 只读分析 + `group(gap,rebuild)` + `score()` + 17 单测。
- `src/main.rs`：CLI 解析与帮助。
- 证据：`E:\@@个人项目\望远镜2026.12.10\ops_p1234_1227\p2_rust_report.md`、`p2_rust_group_score_benchmark.json`、`p2_rust_golden_bench.py`。

## 未迁移（有意保留 Python）

YOLO/ONNX 检测、BirdTrace/TOPIQ 推理、AI 裁决与美学、RAW 解码、看板、导出报告。
它们是 PyTorch/网络/文件 I/O 主导，Rust 重写收益不在语言层；本轮 P1 已用 ONNX Runtime/OpenVINO 单独优化推理。

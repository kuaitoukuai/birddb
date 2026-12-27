# birddb-rs 0.2.0

鸟片库的**纯 Rust 只读分析 CLI**。当前实现完全不再启动 Python：通过 Windows 自带的
`C:\Windows\System32\winsqlite3.dll`（实测 SQLite 3.43.2）以只读方式直接读 `鸟片库.db`。

> 为什么不是 rusqlite？本机是 `x86_64-pc-windows-gnu` 工具链且没有 gcc/cl/cc，`libsqlite3-sys`
> 的 bundled 构建需要 C 编译器；本机也未安装 Go。因此采用 `LoadLibraryW` + `GetProcAddress`
> 动态加载系统 SQLite 的方案，**不需要新增 crate、不需要联网下载 native 库**。

## 能力

| 命令 | 说明 |
|---|---|
| `status [--json]` | 总览：项目/schema 版本、照片/在线/有鸟/无鸟/组/有效物种/未知数 |
| `species [--json]` | 有效物种统计（照片数、平均/最高分、平均头部锐度），默认 UTF-8 CSV 到 stdout |
| `csv <out.csv>` | 物种统计写 UTF-8 BOM CSV |
| `top [N] [--json] [--out out.csv]` | 高分候选：按综合分降序，同连拍组只留最高分一张，仅有效物种；默认 N=60 |
| `version` | 打印 `birddb-rs 0.2.0` |

“有效物种”口径：`online=1 AND status='bird'`，且 `species_ai2` 非 NULL、非空、非「无法判断」。
数据库严格以 `SQLITE_OPEN_READONLY` 打开，不迁移/不写任何表；重复读取不会改变数据。

## 构建与测试

```powershell
# 仓库路径含中文时，建议把 target 放到 ASCII 路径（项目既有约定）
$env:CARGO_TARGET_DIR = 'C:\Users\admin\birdrs-target'
cargo test --offline --manifest-path .\rust-birddb\Cargo.toml
cargo build --release --offline --manifest-path .\rust-birddb\Cargo.toml
$exe = "$env:CARGO_TARGET_DIR\release\birddb-rs.exe"
```

依赖只有原本就在 `Cargo.lock` 的 `serde / serde_json / thiserror`；没有新增 crate。

## 运行

```powershell
$db = '.\鸟片库.db'                 # 或设 BIRDDB_DB；省略时默认取本仓库上一级的 鸟片库.db
& $exe $db status
& $exe $db status --json
& $exe $db species
& $exe $db csv .\species.csv
& $exe $db top 60 --out .\top60.csv
& $exe version
```

## 0.1.0 → 0.2.0 实机基准

Windows 本机，库 21,748 行/约 74 MB，8 次取中位数（CI 数字会随盘/缓存变化）：

| 命令 | 0.1.0（Rust 外壳调 Python） | 0.2.0（原生 winsqlite3） | 提升 |
|---|---:|---:|---:|
| `status` | 271.9 ms | 131.5 ms | 2.07× |
| `species` | 223.1 ms | 102.1 ms | 2.19× |
| `csv`（同物种导出） | 223.9 ms | 102.9 ms | 2.18× |
| `top 60`（新增） | — | 107.1 ms | — |
| `version` | — | 10.8 ms | — |

`species` 与旧版输出逐行一致（含 UTF-8 BOM，55 行、1774 字节）。

## 文件

- `src/sqlite.rs`：最小 winsqlite3 FFI（连接、prepare、step、列读取、校验错误）；只有读取接口。
- `src/lib.rs`：`BirdDb` 的 overview / species_rows / top_candidates / CSV 输出 + 3 个单测。
- `src/main.rs`：命令解析、帮助与 JSON 输出。

## 未迁移（有意保留 Python）

YOLO 检测、BirdTrace/firefly373/CLIP、TOPIQ、AI 仲裁/美学、RAW 解码、查看器/标注、导出报告。
这些依赖 PyTorch/OpenCV/网络 API，推理本身已是原生 C++/SIMD；换 Rust 外壳不会带来端到端数量级提速。
下一步若继续 Rust，优先 `group`（重建连拍 9106 帧约 3.8 s）与 `score`（约 0.9 s），须先补回归测试；
不要先重写模型推理或整个 Web 看板。

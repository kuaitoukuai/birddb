# birddb-rs

Rust 重构的鸟片库只读分析核心。当前 CLI 自身版本为 `0.1.0`；`status` 输出的 `project_version` 从鸟片库目录的 `_version.py` 动态读取。

## 当前状态

- 选择 Rust 而非 Go：本机有 Rust 1.100.1 / cargo，Go 未安装。
- 当前实现是**最小可运行核心**：
  - `status`：只读读取 SQLite，输出项目版本（`_version.py`）、schema、照片/在线/有鸟/组/物种统计；
  - `species`：输出每个物种的照片数、平均分、最高分、平均头部锐度（CSV 到 stdout）；
  - `csv <path>`：导出上述物种统计 CSV（UTF-8 BOM，Excel 友好）。
- 尚未迁移：YOLO/深度学习、RAW 解码、TopIQ、AI 美学、WorkBuddy UI 自动化。这些依赖 Python 生态和模型权重，保留在原 Python 项目中。

## 构建

```powershell
$env:CARGO_TARGET_DIR='C:\Users\admin\birdrs-target'
cargo build --manifest-path .\rust-birddb\Cargo.toml --offline
```

> 注意：项目路径含中文，Windows GNU 工具链下建议把 `CARGO_TARGET_DIR` 设到 ASCII 路径。

## 运行

```powershell
$exe = 'C:\Users\admin\birdrs-target\debug\birddb-rs.exe'
$db  = 'C:\Users\admin\Desktop\望远镜2026.10.10\鸟片库\鸟片库.db'
& $exe --help
& $exe $db status
& $exe $db species
& $exe $db csv '.\species.csv'
```

## 实现说明

- 为兼容当前 Windows GNU 工具链且离线构建，本版不引入 `sqlx/libsqlite3-sys`；由 Rust CLI 调用 Python + `sqlite3` 做只读查询，Rust 负责参数、错误处理和 CSV 输出。
- Python 解释器优先级：环境变量 `BIRDDB_PYTHON` > 当前默认 bundled Python 路径。换机器请设置 `BIRDDB_PYTHON`。
- SQLite 连接使用 `pathlib.Path.as_uri() + "?mode=ro"`，避免路径中的 `#` 被当成 URI fragment，也避免拼 URI 覆盖 `mode=ro`。
- `unknown` 口径：在线有鸟照片中 `species_ai2` 为 `NULL`、`''` 或 `'无法判断'` 都计入“未定种”；只统计有效物种名时这三者都不进入 `species`。
- 这是**过渡架构**：后续可替换为纯 Rust SQLite 驱动（需补齐 Windows GNU 工具链或改用 MSVC target），CLI 接口保持不变。
- 数据库只读，不修改鸟片库.db。

## 下一步

1. 迁移镜头口径分组（T300/M500）与 TopIQ/q_head 分位数统计。
2. 迁移高分候选筛选（score/q_head/TopIQ 排序 + 同组去重）。
3. 增加导出 CSV 的校验（行数、BOM、中文编码）。

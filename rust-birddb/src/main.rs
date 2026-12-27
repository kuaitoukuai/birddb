use birddb_rs::{csv_escape, species_csv_line, BirdDb};
use std::path::PathBuf;

fn default_db() -> String {
    if let Ok(p) = std::env::var("BIRDDB_DB") {
        return p;
    }
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .parent()
        .unwrap_or(std::path::Path::new("."))
        .join("鸟片库.db")
        .to_string_lossy()
        .into_owned()
}

fn print_help() {
    println!("birddb-rs 0.3.0 — 纯 Rust / 零 Python 的鸟片库 CLI（只读分析 + 原生写回 group/score）");
    println!();
    println!("用法：");
    println!("  birddb-rs [db-path] status [--json]       总览计数");
    println!("  birddb-rs [db-path] species [--json]      物种统计（默认 CSV 到 stdout）");
    println!("  birddb-rs [db-path] csv <out.csv>         物种统计写 CSV（UTF-8 BOM）");
    println!("  birddb-rs [db-path] top [N] [--json] [--out out.csv]");
    println!("                                            每组最高分、跨组 Top N 候选（默认 60）");
    println!("  birddb-rs [db-path] group [--rebuild] [--gap 3.0]");
    println!("                                            连拍分组：默认增量，--rebuild 全量重排");
    println!("  birddb-rs [db-path] score                 旧技术分 v1（只更新 online=1 status='bird'）");
    println!("  birddb-rs [db-path] version               显示 CLI 版本");
    println!();
    println!("说明：");
    println!("  · status/species/csv/top 以 SQLITE_OPEN_READONLY 读库，不修改任何表。");
    println!("  · group 只写 groups / photos.group_id；score 只写 photos.score（有鸟在线行）。");
    println!("  · group/score 用读写连接，只作用于显式传入的 db；写之前请自行备份。");
    println!("  · db-path 省略时：$BIRDDB_DB，否则用本仓库上一级目录的 鸟片库.db。");
    println!("  · 不再启动 Python；也不需要 pip 安装任何依赖。");
}

fn parse_group_args(rest: &[&str]) -> Result<(f64, bool), String> {
    let mut gap = 3.0f64;
    let mut rebuild = false;
    let mut i = 0usize;
    while i < rest.len() {
        let a = rest[i];
        if a == "--rebuild" {
            rebuild = true;
        } else if a == "--gap" {
            i += 1;
            let v = rest.get(i).ok_or_else(|| "group: --gap 缺少数值参数".to_string())?;
            gap = v
                .parse::<f64>()
                .map_err(|_| format!("group: --gap 不是数字: {}", v))?;
        } else if let Some(v) = a.strip_prefix("--gap=") {
            gap = v
                .parse::<f64>()
                .map_err(|_| format!("group: --gap 不是数字: {}", v))?;
        } else {
            return Err(format!("group: 无法识别参数 {}", a));
        }
        i += 1;
    }
    Ok((gap, rebuild))
}

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().collect();
    if args.iter().any(|a| a == "-h" || a == "--help") {
        print_help();
        return Ok(());
    }
    if args.get(1).map(|s| s.as_str()) == Some("version") {
        println!("birddb-rs {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    let db_path = if args.len() >= 2 { args[1].clone() } else { default_db() };
    let cmd = args.get(2).map(|s| s.as_str()).unwrap_or("status");
    let rest: Vec<&str> = args.iter().skip(3).map(|s| s.as_str()).collect();
    let json = rest.iter().any(|a| *a == "--json");
    // group/score need a writable connection; everything else stays read-only.
    let db = if cmd == "group" || cmd == "score" {
        BirdDb::open_readwrite(&db_path)?
    } else {
        BirdDb::open(&db_path)?
    };
    match cmd {
        "status" => {
            let o = db.overview()?;
            if json {
                println!("{}", serde_json::to_string_pretty(&o)?);
            } else {
                println!("bird library status (native sqlite)");
                println!("project_version = {}", o.project_version);
                println!("schema_version  = {}", o.schema_version);
                println!("photos_total    = {}", o.photos_total);
                println!("online          = {}", o.online);
                println!("online_bird     = {}", o.online_bird);
                println!("online_nobird   = {}", o.online_nobird);
                println!("groups          = {}", o.groups);
                println!("species         = {}", o.species);
                println!("unknown         = {}", o.unknown);
            }
        }
        "species" => {
            let rows = db.species_rows()?;
            if json {
                println!("{}", serde_json::to_string_pretty(&rows)?);
            } else {
                print!("species,photos,avg_score,max_score,avg_qhead\n");
                for r in &rows {
                    print!("{}", species_csv_line(r));
                }
            }
        }
        "csv" => {
            let out = rest.first().copied().unwrap_or("species.csv");
            let n = db.species_csv(out)?;
            println!("wrote {} species rows to {}", n, out);
        }
        "top" => {
            let mut limit: usize = 60;
            let mut out: Option<String> = None;
            let mut i = 0;
            while i < rest.len() {
                match rest[i] {
                    "--json" => {}
                    "--out" => {
                        i += 1;
                        out = rest.get(i).map(|s| s.to_string());
                    }
                    s if s.chars().all(|c| c.is_ascii_digit()) => {
                        limit = s.parse().unwrap_or(60).max(1);
                    }
                    other => return Err(format!("top: 无法识别参数 {}", other).into()),
                }
                i += 1;
            }
            let rows = db.top_candidates(limit)?;
            if let Some(path) = out {
                let n = db.top_csv(&path, limit)?;
                println!("wrote {} candidate rows to {}", n, path);
            } else if json {
                println!("{}", serde_json::to_string_pretty(&rows)?);
            } else {
                println!("rank,id,name,group_id,species,score,ai_aesthetic,q_head,q_bright,iso,box_long,topiq");
                for r in &rows {
                    println!(
                        "{},{},{},{},{},{},{},{},{},{},{},{}",
                        r.rank, r.id, csv_escape(&r.name), r.group_id, csv_escape(&r.species),
                        opt(r.score, 2), opt(r.ai_aesthetic, 1), opt(r.q_head, 1),
                        opt(r.q_bright, 1), opt(r.iso, 0), opt(r.box_long, 1), opt(r.topiq, 2)
                    );
                }
            }
        }
        "group" => {
            let (gap, rebuild) = parse_group_args(&rest)?;
            let s = db.group(gap, rebuild)?;
            if s.frames == 0 {
                println!("没有待分组的有鸟照片（全部已分组）");
            } else {
                println!(
                    "增量分组：处理 {} 帧 → 新建 {} 组，并入已有 {} 组；库内共 {} 组",
                    s.frames, s.new_groups, s.merged_groups, s.groups_total
                );
            }
        }
        "score" => {
            if let Some(extra) = rest.first() {
                return Err(format!("score: 无法识别参数 {}", extra).into());
            }
            let s = db.score()?;
            if s.updated == 0 {
                println!("没有有鸟照片可评分");
            } else {
                println!(
                    "旧技术分 v1 完成 {} 张：最高 {:.1}，中位 {:.1}，最低 {:.1}",
                    s.updated,
                    s.max.unwrap_or(0.0),
                    s.median.unwrap_or(0.0),
                    s.min.unwrap_or(0.0)
                );
                println!("  ↑ 只含对焦/占比/检测置信/曝光；完整综合分请跑 python final_score.py（写 score_final）");
            }
        }
        other => {
            eprintln!("unknown command: {}", other);
            print_help();
            std::process::exit(2);
        }
    }
    Ok(())
}

fn opt(v: Option<f64>, digits: usize) -> String {
    match v {
        Some(x) if x.is_finite() => format!("{:.*}", digits, x),
        _ => String::new(),
    }
}

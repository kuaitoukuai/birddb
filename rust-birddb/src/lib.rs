#![allow(dead_code)]

//! birddb-rs 0.2.0 — 真正的纯 Rust 只读分析核心。
//!
//! 0.1.0 只是 Rust 参数外壳：每次查询都 `python -c` 启动解释器再跑 sqlite3。
//! 0.2.0 通过 Windows 自带 winsqlite3.dll 直接读库（sqlite.rs），零 Python 依赖。
//! 仍然严格只读，不迁移/不写鸟片库.db。

mod sqlite;

use serde::Serialize;
use sqlite::Connection;
use std::collections::HashSet;
use std::path::Path;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum BirdError {
    #[error("database not found: {0}")]
    NotFound(String),
    #[error("sqlite error: {0}")]
    Sqlite(String),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

#[derive(Debug, Serialize)]
pub struct Overview {
    pub project_version: String,
    pub schema_version: i64,
    pub photos_total: i64,
    pub online: i64,
    pub online_bird: i64,
    pub online_nobird: i64,
    pub groups: i64,
    pub species: i64,
    pub unknown: i64,
}

#[derive(Debug, Serialize)]
pub struct SpeciesRow {
    pub species: String,
    pub photos: i64,
    pub avg_score: f64,
    pub max_score: f64,
    pub avg_qhead: f64,
}

#[derive(Debug, Serialize)]
pub struct CandidateRow {
    pub rank: usize,
    pub id: i64,
    pub name: String,
    pub group_id: i64,
    pub species: String,
    pub score: Option<f64>,
    pub ai_aesthetic: Option<f64>,
    pub q_head: Option<f64>,
    pub q_bright: Option<f64>,
    pub iso: Option<f64>,
    pub box_long: Option<f64>,
    pub topiq: Option<f64>,
}

pub struct BirdDb {
    path: String,
    conn: Connection,
}

impl BirdDb {
    pub fn open(path: &str) -> Result<Self, BirdError> {
        if !Path::new(path).exists() {
            return Err(BirdError::NotFound(path.to_string()));
        }
        let conn = Connection::open_readonly(path).map_err(BirdError::Sqlite)?;
        Ok(Self { path: path.to_string(), conn })
    }

    pub fn path(&self) -> &str {
        &self.path
    }

    pub fn overview(&self) -> Result<Overview, BirdError> {
        // 一张 photos 只扫一遍：把总数/在线/有鸟/无鸟/有效物种/未知都放进同一聚合。
        let sql = "SELECT COUNT(*), \
            COALESCE(SUM(CASE WHEN online=1 THEN 1 ELSE 0 END),0), \
            COALESCE(SUM(CASE WHEN online=1 AND status='bird' THEN 1 ELSE 0 END),0), \
            COALESCE(SUM(CASE WHEN online=1 AND status='nobird' THEN 1 ELSE 0 END),0), \
            COALESCE(COUNT(DISTINCT CASE WHEN online=1 AND status='bird' \
                AND species_ai2 IS NOT NULL AND species_ai2 NOT IN ('','无法判断') \
                THEN species_ai2 END),0), \
            COALESCE(SUM(CASE WHEN online=1 AND status='bird' \
                AND (species_ai2 IS NULL OR species_ai2 IN ('','无法判断')) THEN 1 ELSE 0 END),0), \
            (SELECT COUNT(*) FROM groups), \
            (SELECT CAST(user_version AS INTEGER) FROM pragma_user_version) FROM photos";
        let mut st = self.conn.prepare(sql).map_err(BirdError::Sqlite)?;
        if !st.step().map_err(BirdError::Sqlite)? {
            return Err(BirdError::Sqlite("overview returned no row".into()));
        }
        Ok(Overview {
            project_version: self.project_version()?,
            photos_total: st.int64(0),
            online: st.int64(1),
            online_bird: st.int64(2),
            online_nobird: st.int64(3),
            species: st.int64(4),
            unknown: st.int64(5),
            groups: st.int64(6),
            schema_version: st.int64(7),
        })
    }

    fn project_version(&self) -> Result<String, BirdError> {
        let root = Path::new(&self.path).parent().unwrap_or(Path::new("."));
        let txt = std::fs::read_to_string(root.join("_version.py"))?;
        for line in txt.lines() {
            let s = line.trim();
            if let Some(rest) = s.strip_prefix("VERSION") {
                if let Some(rest) = rest.trim_start().strip_prefix('=') {
                    let v = rest.trim().trim_matches(|c| c == '"' || c == '\'');
                    if !v.is_empty() {
                        return Ok(v.to_string());
                    }
                }
            }
        }
        Ok("unknown".to_string())
    }

    pub fn species_rows(&self) -> Result<Vec<SpeciesRow>, BirdError> {
        let sql = "SELECT species_ai2, COUNT(*), ROUND(AVG(score),2), ROUND(MAX(score),2), \
            ROUND(AVG(q_head),1) FROM photos \
            WHERE online=1 AND status='bird' AND species_ai2 IS NOT NULL \
              AND species_ai2 NOT IN ('','无法判断') \
            GROUP BY species_ai2 ORDER BY 2 DESC, species_ai2";
        let mut st = self.conn.prepare(sql).map_err(BirdError::Sqlite)?;
        let mut out = Vec::new();
        while st.step().map_err(BirdError::Sqlite)? {
            out.push(SpeciesRow {
                species: st.text(0),
                photos: st.int64(1),
                avg_score: if st.is_null(2) { 0.0 } else { st.double(2) },
                max_score: if st.is_null(3) { 0.0 } else { st.double(3) },
                avg_qhead: if st.is_null(4) { 0.0 } else { st.double(4) },
            });
        }
        Ok(out)
    }

    /// 高分候选：按综合分降序、同一连拍组只保留最高分一张，取前 limit 张。
    /// 仅 online=1、有鸟、有效物种（排除空/无法判断）、有组号的记录。
    pub fn top_candidates(&self, limit: usize) -> Result<Vec<CandidateRow>, BirdError> {
        let sql = "SELECT id, name, group_id, species_ai2, score, ai_aesthetic, q_head, \
            q_bright, iso, box_long, topiq FROM photos \
            WHERE online=1 AND status='bird' AND group_id IS NOT NULL \
              AND species_ai2 IS NOT NULL AND species_ai2 NOT IN ('','无法判断') \
            ORDER BY score DESC, id";
        let mut st = self.conn.prepare(sql).map_err(BirdError::Sqlite)?;
        let mut seen: HashSet<i64> = HashSet::new();
        let mut rows = Vec::new();
        while st.step().map_err(BirdError::Sqlite)? {
            if rows.len() >= limit {
                break;
            }
            let group_id = st.int64(2);
            if !seen.insert(group_id) {
                continue;
            }
            let opt = |i: i32| if st.is_null(i) { None } else { Some(st.double(i)) };
            rows.push(CandidateRow {
                rank: rows.len() + 1,
                id: st.int64(0),
                name: st.text(1),
                group_id,
                species: st.text(3),
                score: opt(4),
                ai_aesthetic: opt(5),
                q_head: opt(6),
                q_bright: opt(7),
                iso: opt(8),
                box_long: opt(9),
                topiq: opt(10),
            });
        }
        Ok(rows)
    }

    pub fn species_csv(&self, path: &str) -> Result<usize, BirdError> {
        let rows = self.species_rows()?;
        let mut s = String::from("\u{feff}species,photos,avg_score,max_score,avg_qhead\n");
        for r in &rows {
            s.push_str(&species_csv_line(r));
        }
        std::fs::write(path, s)?;
        Ok(rows.len())
    }

    pub fn top_csv(&self, path: &str, limit: usize) -> Result<usize, BirdError> {
        let rows = self.top_candidates(limit)?;
        let mut s = String::from(
            "\u{feff}rank,id,name,group_id,species,score,ai_aesthetic,q_head,q_bright,iso,box_long,topiq\n",
        );
        for r in &rows {
            s.push_str(&format!(
                "{},{},{},{},{},{},{},{},{},{},{},{}\n",
                r.rank, r.id, csv_escape(&r.name), r.group_id, csv_escape(&r.species),
                csv_num(r.score, 2), csv_num(r.ai_aesthetic, 1), csv_num(r.q_head, 1),
                csv_num(r.q_bright, 1), csv_num(r.iso, 0), csv_num(r.box_long, 1), csv_num(r.topiq, 2)
            ));
        }
        std::fs::write(path, s)?;
        Ok(rows.len())
    }
}

pub fn species_csv_line(r: &SpeciesRow) -> String {
    format!(
        "{},{},{:.2},{:.2},{:.1}\n",
        csv_escape(&r.species), r.photos, r.avg_score, r.max_score, r.avg_qhead
    )
}

fn csv_num(v: Option<f64>, digits: usize) -> String {
    match v {
        Some(x) if x.is_finite() => format!("{:.*}", digits, x),
        _ => String::new(),
    }
}

pub fn csv_escape(s: &str) -> String {
    if s.contains(',') || s.contains('"') || s.contains('\n') || s.contains('\r') {
        format!("\"{}\"", s.replace('"', "\"\""))
    } else {
        s.to_string()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn csv_escape_quotes_specials() {
        assert_eq!(csv_escape("池鹭"), "池鹭");
        assert_eq!(csv_escape("a,b"), "\"a,b\"");
        assert_eq!(csv_escape("a\"b"), "\"a\"\"b\"");
    }

    #[test]
    fn csv_line_has_fixed_precision() {
        let s = species_csv_line(&SpeciesRow {
            species: "池鹭".into(), photos: 7, avg_score: 81.234, max_score: 92.0, avg_qhead: 500.0,
        });
        assert_eq!(s, "池鹭,7,81.23,92.00,500.0\n");
    }

    #[test]
    fn optional_number_is_blank_for_null() {
        assert_eq!(csv_num(None, 2), "");
        assert_eq!(csv_num(Some(12.345), 2), "12.35");
    }
}

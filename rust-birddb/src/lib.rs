#![allow(dead_code)]

use serde::Serialize;
use std::path::Path;
use std::process::Command;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum BirdError {
    #[error("database not found: {0}")]
    NotFound(String),
    #[error("python query failed: {0}")]
    Query(String),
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

pub struct BirdDb {
    path: String,
    python: String,
}

impl BirdDb {
    pub fn open(path: &str) -> Result<Self, BirdError> {
        if !Path::new(path).exists() {
            return Err(BirdError::NotFound(path.to_string()));
        }
        let python = std::env::var("BIRDDB_PYTHON")
            .unwrap_or_else(|_| r"C:\Users\admin\.workbuddy\binaries\python\envs\default\Scripts\python.exe".to_string());
        Ok(Self { path: path.to_string(), python })
    }

    fn sqlite(&self, sql: &str) -> Result<String, BirdError> {
        // Build the sqlite URI in Python with pathlib.Path.as_uri(); this avoids '#'
        // in filenames being interpreted as a URI fragment and keeps mode=ro last.
        let code = r#"
import sqlite3, json, sys, pathlib
p = pathlib.Path(sys.argv[1]).resolve()
uri = p.as_uri() + "?mode=ro"
c = sqlite3.connect(uri, uri=True)
row = c.execute(sys.argv[2]).fetchall()
print(json.dumps(row, ensure_ascii=False))
"#;
        let out = Command::new(&self.python)
            .arg("-c")
            .arg(code)
            .arg(&self.path)
            .arg(sql)
            .env("PYTHONIOENCODING", "utf-8")
            .output()?;
        if !out.status.success() {
            let err = String::from_utf8_lossy(&out.stderr).trim().to_string();
            let short = err.lines().last().unwrap_or(&err).to_string();
            return Err(BirdError::Query(short));
        }
        Ok(String::from_utf8_lossy(&out.stdout).trim().to_string())
    }

    pub fn overview(&self) -> Result<Overview, BirdError> {
        let raw = self.sqlite("SELECT (SELECT COUNT(*) FROM photos),(SELECT COUNT(*) FROM photos WHERE online=1),(SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird'),(SELECT COUNT(*) FROM photos WHERE online=1 AND status='nobird'),(SELECT COUNT(*) FROM groups),(SELECT COUNT(DISTINCT species_ai2) FROM photos WHERE online=1 AND status='bird' AND species_ai2 NOT IN ('无法判断','')),(SELECT COUNT(*) FROM photos WHERE online=1 AND status='bird' AND (species_ai2='无法判断' OR species_ai2 IS NULL OR species_ai2='')), (SELECT CAST(user_version AS INTEGER) FROM pragma_user_version)")?;
        let v: Vec<Vec<i64>> = serde_json::from_str(&raw).map_err(|e| BirdError::Query(e.to_string()))?;
        let r = v.get(0).ok_or_else(|| BirdError::Query("empty overview".into()))?;
        Ok(Overview {
            project_version: self.project_version()?,
            schema_version: *r.get(7).unwrap_or(&0),
            photos_total: *r.get(0).unwrap_or(&0),
            online: *r.get(1).unwrap_or(&0),
            online_bird: *r.get(2).unwrap_or(&0),
            online_nobird: *r.get(3).unwrap_or(&0),
            groups: *r.get(4).unwrap_or(&0),
            species: *r.get(5).unwrap_or(&0),
            unknown: *r.get(6).unwrap_or(&0),
        })
    }

    fn project_version(&self) -> Result<String, BirdError> {
        let root = Path::new(&self.path).parent().unwrap_or(Path::new("."));
        let vfile = root.join("_version.py");
        let txt = std::fs::read_to_string(&vfile)
            .map_err(|e| BirdError::Query(format!("read _version.py: {}", e)))?;
        for line in txt.lines() {
            let s = line.trim();
            if let Some(rest) = s.strip_prefix("VERSION") {
                let rest = rest.trim_start();
                if let Some(rest) = rest.strip_prefix('=') {
                    let v = rest.trim().trim_matches(|c| c == '"' || c == '\'');
                    if !v.is_empty() { return Ok(v.to_string()); }
                }
            }
        }
        Ok("unknown".to_string())
    }

    pub fn species_rows(&self) -> Result<Vec<SpeciesRow>, BirdError> {
        let raw = self.sqlite("SELECT species_ai2, COUNT(*), ROUND(AVG(score),2), ROUND(MAX(score),2), ROUND(AVG(q_head),1) FROM photos WHERE online=1 AND status='bird' AND species_ai2 IS NOT NULL AND species_ai2 NOT IN ('无法判断','') GROUP BY species_ai2 ORDER BY 2 DESC, species_ai2")?;
        let v: Vec<Vec<serde_json::Value>> = serde_json::from_str(&raw).map_err(|e| BirdError::Query(e.to_string()))?;
        let mut out = Vec::new();
        for r in v {
            out.push(SpeciesRow {
                species: r.get(0).and_then(|x| x.as_str()).unwrap_or("").to_string(),
                photos: r.get(1).and_then(|x| x.as_i64()).unwrap_or(0),
                avg_score: r.get(2).and_then(|x| x.as_f64()).unwrap_or(0.0),
                max_score: r.get(3).and_then(|x| x.as_f64()).unwrap_or(0.0),
                avg_qhead: r.get(4).and_then(|x| x.as_f64()).unwrap_or(0.0),
            });
        }
        Ok(out)
    }

    pub fn species_csv_line(&self, r: &SpeciesRow) -> String {
        format!("{},{},{:.2},{:.2},{:.1}\n", csv_escape(&r.species), r.photos, r.avg_score, r.max_score, r.avg_qhead)
    }

    pub fn csv_species(&self, path: &str) -> Result<usize, BirdError> {
        let rows = self.species_rows()?;
        let mut s = String::from("\u{feff}species,photos,avg_score,max_score,avg_qhead\n");
        for r in &rows {
            s.push_str(&self.species_csv_line(r));
        }
        std::fs::write(path, s)?;
        Ok(rows.len())
    }
}

fn csv_escape(s: &str) -> String {
    if s.contains(',') || s.contains('"') || s.contains('\n') || s.contains('\r') {
        format!("\"{}\"", s.replace('"', "\"\""))
    } else {
        s.to_string()
    }
}

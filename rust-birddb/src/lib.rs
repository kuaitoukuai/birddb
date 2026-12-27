#![allow(dead_code)]

//! birddb-rs 0.2.0 — 纯 Rust 的鸟片库分析核心（只读分析 + 原生写回 group/score）。
//!
//! 0.1.0 只是 Rust 参数外壳：每次查询都 `python -c` 启动解释器再跑 sqlite3。
//! 0.2.0 通过 Windows 自带 winsqlite3.dll 直接读库（sqlite.rs），零 Python 依赖。
//!
//! 0.3.0 在此之上补上 `group` / `score` 的原生写实现（sqlite.rs 扩展了读写
//! 连接、参数绑定、changes 与事务）；只读命令仍然用 SQLITE_OPEN_READONLY。
//! `npsort.rs` 用稳定排序复刻 birddb.py v3.9.0 的 `pct_rank`（`argsort(kind="stable")`），
//! `pydt.rs` 复刻 birddb.py `_parse_dt` 的常用格式。生产库请先备份；写命令只接受显式 db 路径。

mod npsort;
mod pydt;
mod sqlite;

use pydt::{parse_dt, DateTime};
use serde::Serialize;
use sqlite::{Connection, Value};
use std::collections::{HashMap, HashSet};
use std::path::Path;
use thiserror::Error;

#[derive(Debug, Error)]
pub enum BirdError {
    #[error("database not found: {0}")]
    NotFound(String),
    #[error("sqlite error: {0}")]
    Sqlite(String),
    #[error("{0}")]
    Invalid(String),
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}

impl From<String> for BirdError {
    fn from(e: String) -> Self {
        BirdError::Sqlite(e)
    }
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

#[derive(Debug, Serialize)]
pub struct GroupStats {
    pub frames: i64,
    pub new_groups: i64,
    pub merged_groups: i64,
    pub groups_total: i64,
    pub rebuild: bool,
    pub gap: f64,
}

#[derive(Debug, Serialize)]
pub struct ScoreStats {
    pub updated: i64,
    pub max: Option<f64>,
    pub median: Option<f64>,
    pub min: Option<f64>,
}

pub struct BirdDb {
    path: String,
    conn: Connection,
}

/// RAII transaction: ROLLBACK on drop unless committed.
struct Tx<'a> {
    conn: &'a Connection,
    open: bool,
}

impl<'a> Tx<'a> {
    fn begin(conn: &'a Connection) -> Result<Tx<'a>, BirdError> {
        conn.execute("BEGIN IMMEDIATE", &[])?;
        Ok(Tx { conn, open: true })
    }

    fn commit(mut self) -> Result<(), BirdError> {
        self.conn.execute("COMMIT", &[])?;
        self.open = false;
        Ok(())
    }
}

impl<'a> Drop for Tx<'a> {
    fn drop(&mut self) {
        if self.open {
            let _ = self.conn.execute("ROLLBACK", &[]);
        }
    }
}

fn count_groups(conn: &Connection) -> Result<i64, BirdError> {
    let mut st = conn.prepare("SELECT COUNT(*) FROM groups")?;
    if st.step()? {
        Ok(st.int64(0))
    } else {
        Err(BirdError::Sqlite("count groups returned no row".into()))
    }
}

impl BirdDb {
    pub fn open(path: &str) -> Result<Self, BirdError> {
        if !Path::new(path).exists() {
            return Err(BirdError::NotFound(path.to_string()));
        }
        let conn = Connection::open_readonly(path).map_err(BirdError::Sqlite)?;
        Ok(Self { path: path.to_string(), conn })
    }

    /// Writable connection for `group` / `score`. The file must already exist;
    /// this never creates a database.
    pub fn open_readwrite(path: &str) -> Result<Self, BirdError> {
        if !Path::new(path).exists() {
            return Err(BirdError::NotFound(path.to_string()));
        }
        let conn = Connection::open_readwrite(path).map_err(BirdError::Sqlite)?;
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

    /// birddb.py `cmd_group` port.
    ///
    /// * `rebuild=true`: DELETE groups, group_id=NULL for all photos, then
    ///   re-group all online bird frames with shot_at.
    /// * `rebuild=false`: incrementally group only rows with group_id NULL;
    ///   existing group ids never change. New temp groups can merge into an
    ///   existing group of the same dir on the same day when the endpoint gap
    ///   is <= gap and the merged span is <= MAX_GROUP_SPAN_S (120 s).
    pub fn group(&self, gap: f64, rebuild: bool) -> Result<GroupStats, BirdError> {
        let conn = &self.conn;
        // One transaction covers rebuild + regroup. birddb.py commits its
        // DELETE groups / group_id=NULL first, then regroups in a second
        // transaction; the final database state is identical and this is
        // strictly more atomic.
        let tx = Tx::begin(conn)?;
        if rebuild {
            conn.execute("DELETE FROM groups", &[])?;
            // Equivalent to Python's `UPDATE photos SET group_id=NULL` for all
            // rows, but faster: keep old group_id until each eligible frame is
            // overwritten with its new id, then clear only ineligible rows.
            // Final state is row-for-row identical (verified by golden diff).
        }

        struct Pending {
            id: i64,
            dir: Option<String>,
            shot_at: String,
        }
        let mut rows: Vec<Pending> = Vec::new();
        {
            let sql = if rebuild {
                "SELECT id, dir, shot_at FROM photos \
                 WHERE status='bird' AND shot_at IS NOT NULL AND online=1 \
                 ORDER BY shot_at, dir, id"
            } else {
                "SELECT id, dir, shot_at FROM photos \
                 WHERE status='bird' AND shot_at IS NOT NULL AND group_id IS NULL \
                   AND online=1 \
                 ORDER BY shot_at, dir, id"
            };
            let mut st = conn.prepare(sql)?;
            while st.step()? {
                rows.push(Pending { id: st.int64(0), dir: st.opt_text(1), shot_at: st.text(2) });
            }
        }
        if rows.is_empty() {
            if rebuild {
                conn.execute(
                    "UPDATE photos SET group_id=NULL WHERE group_id IS NOT NULL \
                     AND NOT (status='bird' AND online=1 AND shot_at IS NOT NULL)",
                    &[],
                )?;
            }
            let groups_total = count_groups(conn)?;
            tx.commit()?;
            return Ok(GroupStats {
                frames: 0,
                new_groups: 0,
                merged_groups: 0,
                groups_total,
                rebuild,
                gap,
            });
        }

        let parsed: Vec<Option<DateTime>> = rows.iter().map(|r| parse_dt(&r.shot_at)).collect();

        // 1. 新帧自己先按 gap / dir 连成临时组
        let mut tmp: Vec<Vec<usize>> = Vec::new();
        let mut cur: Vec<usize> = Vec::new();
        let mut last_dir: Option<String> = None;
        let mut last_t: Option<DateTime> = None;
        for (i, r) in rows.iter().enumerate() {
            let tt = parsed[i];
            let split_by_time = match (tt, last_t) {
                (Some(a), Some(b)) => a.diff_total_seconds(&b).map_err(BirdError::Invalid)? > gap,
                _ => false,
            };
            if !cur.is_empty() && (r.dir != last_dir || split_by_time) {
                tmp.push(std::mem::take(&mut cur));
            }
            cur.push(i);
            last_dir = r.dir.clone();
            last_t = tt;
        }
        if !cur.is_empty() {
            tmp.push(cur);
        }

        // 2. 每个临时组尝试并入已有组（同 dir、同一天、端点差 <= gap、总跨度 <= 120s）
        let mut nid = {
            let mut st = conn.prepare("SELECT COALESCE(MAX(id),0) FROM groups")?;
            if st.step()? {
                st.int64(0)
            } else {
                0
            }
        };
        let mut new_cnt: i64 = 0;
        let mut merge_cnt: i64 = 0;
        let mut upd_photo = conn.prepare("UPDATE photos SET group_id=? WHERE id=?")?;
        for g in &tmp {
            let first_idx = g[0];
            let last_idx = *g.last().unwrap();
            let d = rows[first_idx].dir.clone();
            let t_first = parsed[first_idx];
            let t_last = parsed[last_idx];
            let mut hit: Option<i64> = None;
            if let (Some(tf), Some(tl)) = (t_first, t_last) {
                let mut cand: Vec<(i64, Option<String>, Option<String>)> = Vec::new();
                {
                    let mut st = conn.prepare("SELECT id,t0,t1 FROM groups WHERE dir=? ORDER BY id")?;
                    match &d {
                        Some(s) => st.bind(1, Value::Text(s))?,
                        None => st.bind(1, Value::Null)?,
                    }
                    while st.step()? {
                        cand.push((st.int64(0), st.opt_text(1), st.opt_text(2)));
                    }
                }
                for (gid, t0, t1) in cand {
                    let a = match t0.as_deref().and_then(parse_dt) {
                        Some(x) => x,
                        None => continue,
                    };
                    let b = match t1.as_deref().and_then(parse_dt) {
                        Some(x) => x,
                        None => continue,
                    };
                    // 修复（v3.2.1）：必须同一天
                    if a.day_index() != tf.day_index() {
                        continue;
                    }
                    // 第二轮修复：并组后的总跨度 <= MAX_GROUP_SPAN_S
                    let big = if b.cmp_instant(&tl).map_err(BirdError::Invalid)? == std::cmp::Ordering::Greater {
                        b
                    } else {
                        tl
                    };
                    let small = if a.cmp_instant(&tf).map_err(BirdError::Invalid)? == std::cmp::Ordering::Less {
                        a
                    } else {
                        tf
                    };
                    let merged_span = big.diff_total_seconds(&small).map_err(BirdError::Invalid)?;
                    if merged_span > 120.0 {
                        continue;
                    }
                    let gap1 = tf.diff_total_seconds(&b).map_err(BirdError::Invalid)?.abs();
                    let gap2 = tl.diff_total_seconds(&a).map_err(BirdError::Invalid)?.abs();
                    if gap1 <= gap || gap2 <= gap {
                        hit = Some(gid);
                        break;
                    }
                }
            }
            let gid;
            if let Some(h) = hit {
                conn.execute(
                    "UPDATE groups SET \
                        t0=MIN(t0,?), t1=MAX(t1,?), \
                        n=(SELECT COUNT(*) FROM photos WHERE group_id=?) WHERE id=?",
                    &[
                        Value::Text(&rows[first_idx].shot_at),
                        Value::Text(&rows[last_idx].shot_at),
                        Value::Integer(h),
                        Value::Integer(h),
                    ],
                )?;
                gid = h;
                merge_cnt += 1;
            } else {
                nid += 1;
                gid = nid;
                conn.execute(
                    "INSERT INTO groups(id,dir,t0,t1,n) VALUES(?,?,?,?,?)",
                    &[
                        Value::Integer(gid),
                        match &d {
                            Some(s) => Value::Text(s),
                            None => Value::Null,
                        },
                        Value::Text(&rows[first_idx].shot_at),
                        Value::Text(&rows[last_idx].shot_at),
                        Value::Integer(g.len() as i64),
                    ],
                )?;
                new_cnt += 1;
            }
            for &i in g {
                upd_photo.bind(1, Value::Integer(gid))?;
                upd_photo.bind(2, Value::Integer(rows[i].id))?;
                while upd_photo.step()? {}
                upd_photo.reset()?;
            }
        }
        drop(upd_photo);
        if rebuild {
            // Clear stale group_id on rows that are not eligible for grouping
            // (nobird / offline / no shot_at). Eligible rows all received a new
            // id above, so this reproduces Python's full `group_id=NULL` reset.
            conn.execute(
                "UPDATE photos SET group_id=NULL WHERE group_id IS NOT NULL \
                 AND NOT (status='bird' AND online=1 AND shot_at IS NOT NULL)",
                &[],
            )?;
        }
        // 修 n
        conn.execute(
            "UPDATE groups SET n=(SELECT COUNT(*) FROM photos WHERE photos.group_id=groups.id)",
            &[],
        )?;
        tx.commit()?;
        let groups_total = count_groups(conn)?;
        Ok(GroupStats {
            frames: rows.len() as i64,
            new_groups: new_cnt,
            merged_groups: merge_cnt,
            groups_total,
            rebuild,
            gap,
        })
    }

    /// birddb.py `cmd_score` port: old technical score v1.
    ///
    /// Only rows with status='bird' AND online=1 are selected/updated. Ranks
    /// use numpy-compatible *stable* argsort (npsort.rs): tied values keep
    /// their input order, matching birddb.py's `argsort(kind="stable")`
    /// regardless of numpy version / CPU SIMD dispatch.
    pub fn score(&self) -> Result<ScoreStats, BirdError> {
        let conn = &self.conn;
        let mut ids: Vec<i64> = Vec::new();
        let mut gids: Vec<Option<i64>> = Vec::new();
        let mut qf: Vec<f64> = Vec::new();
        let mut cf: Vec<f64> = Vec::new();
        let mut bl: Vec<f64> = Vec::new();
        let mut over: Vec<f64> = Vec::new();
        let mut under: Vec<f64> = Vec::new();
        {
            // Python's query has no ORDER BY; on the v3.8 schema its plan is
            // idx_photos_online_status and returns ascending id. ORDER BY id
            // pins that observed order so tie ranks do not depend on the
            // winsqlite3 version's planner.
            let mut st = conn.prepare(
                "SELECT id, group_id, q_focus, conf, box_long, W, over, under \
                 FROM photos WHERE status='bird' AND online=1 ORDER BY id",
            )?;
            while st.step()? {
                ids.push(st.int64(0));
                gids.push(if st.is_null(1) { None } else { Some(st.int64(1)) });
                // sqlite3_column_double(NULL) == 0.0, matching `x or 0`.
                qf.push(st.double(2));
                cf.push(st.double(3));
                bl.push(st.double(4));
                over.push(st.double(6));
                under.push(st.double(7));
            }
        }
        let n = ids.len();
        if n == 0 {
            return Ok(ScoreStats { updated: 0, max: None, median: None, min: None });
        }

        let gq = npsort::pct_rank(&qf);
        let gc = npsort::pct_rank(&cf);
        let mut lp = vec![0.0f64; n];
        {
            // Python dict keyed by group_id (None is a valid key and forms one
            // group); insertion order preserved.
            let mut map: HashMap<Option<i64>, usize> = HashMap::new();
            let mut groups: Vec<Vec<usize>> = Vec::new();
            for i in 0..n {
                let key = gids[i];
                let gi = match map.get(&key) {
                    Some(&gi) => gi,
                    None => {
                        let gi = groups.len();
                        groups.push(Vec::new());
                        map.insert(key, gi);
                        gi
                    }
                };
                groups[gi].push(i);
            }
            for grp in &groups {
                let vals: Vec<f64> = grp.iter().map(|&i| qf[i]).collect();
                let ranks = npsort::pct_rank(&vals);
                for (k, &i) in grp.iter().enumerate() {
                    lp[i] = ranks[k];
                }
            }
        }

        let mut rounded = Vec::with_capacity(n);
        for i in 0..n {
            let s_focus = 0.6 * lp[i] + 0.4 * gq[i];
            let s_size = size_score(bl[i]);
            let s_conf = gc[i];
            let s_exp = clip_f64(100.0 - over[i] * 8.0 - under[i] * 4.0, 0.0, 100.0);
            let total = s_focus * 0.50 + s_size * 0.25 + s_conf * 0.15 + s_exp * 0.10;
            rounded.push(py_round1(total));
        }

        {
            let tx = Tx::begin(conn)?;
            let mut st = conn.prepare("UPDATE photos SET score=? WHERE id=?")?;
            for i in 0..n {
                st.bind(1, Value::Real(rounded[i]))?;
                st.bind(2, Value::Integer(ids[i]))?;
                while st.step()? {}
                st.reset()?;
            }
            drop(st);
            tx.commit()?;
        }

        let mut sorted = rounded.clone();
        sorted.sort_by(|a, b| a.partial_cmp(b).unwrap_or(std::cmp::Ordering::Equal));
        let median = if n % 2 == 1 {
            sorted[n / 2]
        } else {
            (sorted[n / 2 - 1] + sorted[n / 2]) / 2.0
        };
        Ok(ScoreStats {
            updated: n as i64,
            max: Some(sorted[n - 1]),
            median: Some(median),
            min: Some(sorted[0]),
        })
    }
}

/// Python `round(x, 1)` for the finite score range. Rust's fixed-precision float
/// formatting rounds the exact binary value with ties-to-even, same as CPython
/// (verified against Python round() on 202,017 random / boundary values).
pub fn py_round1(x: f64) -> f64 {
    if !x.is_finite() {
        return x;
    }
    format!("{:.1}", x).parse::<f64>().unwrap_or(x)
}

fn clip_f64(x: f64, lo: f64, hi: f64) -> f64 {
    if x < lo {
        lo
    } else if x > hi {
        hi
    } else {
        x
    }
}

/// numpy clip((log10(max(box_long or 1, 1)) - log10(300)) /
///            (log10(2400) - log10(300)), 0, 1) * 100
fn size_score(px: f64) -> f64 {
    let lo = 300.0f64.log10();
    let hi = 2400.0f64.log10();
    let px = if px == 0.0 { 1.0 } else { px };
    let px = if px.is_nan() {
        px
    } else if px > 1.0 {
        px
    } else {
        1.0
    };
    let x = (px.log10() - lo) / (hi - lo);
    clip_f64(x, 0.0, 1.0) * 100.0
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

    #[test]
    fn python_round_ties_to_even_like_cpython() {
        for (x, want) in [
            (2.25, 2.2),
            (2.35, 2.4),
            (2.45, 2.5),
            (0.15, 0.1),
            (0.35, 0.3),
            (40.05, 40.0),
            (21.25, 21.2),
            (99.95, 100.0),
        ] {
            assert_eq!(py_round1(x), want, "round({},1)", x);
        }
    }

    #[test]
    fn size_score_endpoints_and_midpoint() {
        assert!((size_score(300.0) - 0.0).abs() < 1e-12);
        assert!((size_score(2400.0) - 100.0).abs() < 1e-12);
        assert!((size_score(600.0) - 100.0 / 3.0).abs() < 1e-9);
        assert_eq!(size_score(0.0), 0.0);
        assert_eq!(size_score(100.0), 0.0);
    }

    fn temp_db_path(tag: &str) -> String {
        use std::sync::atomic::{AtomicU64, Ordering};
        static COUNTER: AtomicU64 = AtomicU64::new(0);
        let n = COUNTER.fetch_add(1, Ordering::SeqCst);
        let p = std::env::temp_dir().join(format!(
            "birddb-rs-test-{}-{}-{}.db",
            tag,
            std::process::id(),
            n
        ));
        let _ = std::fs::remove_file(&p);
        p.to_string_lossy().into_owned()
    }

    fn cleanup(path: &str) {
        for suffix in ["", "-wal", "-shm", "-journal"] {
            let _ = std::fs::remove_file(format!("{}{}", path, suffix));
        }
    }

    fn fixture(tag: &str) -> String {
        let path = temp_db_path(tag);
        std::fs::File::create(&path).unwrap();
        let conn = Connection::open_readwrite(&path).unwrap();
        conn.execute(
            "CREATE TABLE photos (id INTEGER PRIMARY KEY, path TEXT, dir TEXT, name TEXT, \
             shot_at TEXT, W INTEGER, status TEXT, conf REAL, box_long REAL, q_focus REAL, \
             over REAL, under REAL, group_id INTEGER, score REAL, online INTEGER DEFAULT 1, \
             score_final REAL, species_ai2 TEXT, q_head REAL, q_bright REAL, iso REAL, topiq REAL, ai_aesthetic REAL)",
            &[],
        )
        .unwrap();
        conn.execute(
            "CREATE TABLE groups (id INTEGER PRIMARY KEY, dir TEXT, t0 TEXT, t1 TEXT, n INTEGER DEFAULT 0)",
            &[],
        )
        .unwrap();
        // id, dir, shot_at, status, online, q_focus, conf, box_long, over, under, old_score
        let rows: [(i64, &str, &str, &str, i64, f64, f64, f64, f64, f64, Option<f64>); 8] = [
            (1, "D1", "2026:12:11 12:00:00", "bird", 1, 10.0, 0.90, 300.0, 0.0, 0.0, None),
            (2, "D1", "2026:12:11 12:00:02", "bird", 1, 20.0, 0.80, 600.0, 2.0, 1.0, None),
            (3, "D1", "2026:12:11 12:00:10", "bird", 1, 30.0, 0.85, 1200.0, 0.0, 0.0, None),
            (4, "D2", "2026:12:11 12:00:03", "bird", 1, 40.0, 0.70, 2400.0, 0.0, 0.0, None),
            (5, "D1", "2026:12:11 12:00:00", "nobird", 1, 0.0, 0.0, 0.0, 0.0, 0.0, Some(12.3)),
            (6, "D1", "2026:12:11 12:00:00", "bird", 0, 0.0, 0.0, 0.0, 0.0, 0.0, Some(45.6)),
            (7, "D1", "2026:12:11 12:00:00", "pending", 1, 0.0, 0.0, 0.0, 0.0, 0.0, Some(78.9)),
            (8, "D1", "2026:12:11 12:00:05", "bird", 1, 50.0, 0.95, 100.0, 0.0, 0.0, None),
        ];
        for (id, dir, shot, status, online, qf, conf, bl, over, under, old) in rows {
            conn.execute(
                "INSERT INTO photos(id,path,dir,name,shot_at,W,status,conf,box_long,q_focus,over,under,online,score) \
                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                &[
                    Value::Integer(id),
                    Value::Text("p"),
                    Value::Text(dir),
                    Value::Text("n"),
                    if id == 7 { Value::Null } else { Value::Text(shot) },
                    Value::Integer(1000),
                    Value::Text(status),
                    Value::Real(conf),
                    Value::Real(bl),
                    Value::Real(qf),
                    Value::Real(over),
                    Value::Real(under),
                    Value::Integer(online),
                    match old {
                        Some(v) => Value::Real(v),
                        None => Value::Null,
                    },
                ],
            )
            .unwrap();
        }
        drop(conn);
        path
    }

    fn group_ids(path: &str) -> Vec<(i64, Option<i64>)> {
        let conn = Connection::open_readonly(path).unwrap();
        let mut st = conn.prepare("SELECT id, group_id FROM photos ORDER BY id").unwrap();
        let mut out = Vec::new();
        while st.step().unwrap() {
            out.push((st.int64(0), if st.is_null(1) { None } else { Some(st.int64(1)) }));
        }
        out
    }

    #[test]
    fn group_rebuild_and_incremental_noop_match_birddb_py_rules() {
        let path = fixture("group");
        let db = BirdDb::open_readwrite(&path).unwrap();
        let s = db.group(3.0, true).unwrap();
        assert_eq!((s.frames, s.new_groups, s.merged_groups, s.groups_total), (5, 3, 1, 3));
        assert_eq!(
            group_ids(&path),
            vec![(1, Some(1)), (2, Some(1)), (3, Some(3)), (4, Some(2)), (5, None), (6, None), (7, None), (8, Some(1))]
        );
        {
            let conn = Connection::open_readonly(&path).unwrap();
            let mut st = conn.prepare("SELECT id,dir,t0,t1,n FROM groups ORDER BY id").unwrap();
            let mut got = Vec::new();
            while st.step().unwrap() {
                got.push((st.int64(0), st.text(1), st.text(2), st.text(3), st.int64(4)));
            }
            assert_eq!(
                got,
                vec![
                    (1, "D1".to_string(), "2026:12:11 12:00:00".to_string(), "2026:12:11 12:00:05".to_string(), 3),
                    (2, "D2".to_string(), "2026:12:11 12:00:03".to_string(), "2026:12:11 12:00:03".to_string(), 1),
                    (3, "D1".to_string(), "2026:12:11 12:00:10".to_string(), "2026:12:11 12:00:10".to_string(), 1),
                ]
            );
        }
        // No pending frames: incremental is a no-op and does not renumber groups.
        let s2 = db.group(3.0, false).unwrap();
        assert_eq!((s2.frames, s2.new_groups, s2.merged_groups, s2.groups_total), (0, 0, 0, 3));
        assert_eq!(
            group_ids(&path),
            vec![(1, Some(1)), (2, Some(1)), (3, Some(3)), (4, Some(2)), (5, None), (6, None), (7, None), (8, Some(1))]
        );
        drop(db);
        cleanup(&path);
    }

    #[test]
    fn incremental_group_merges_pending_frame_into_existing_group() {
        let path = fixture("group2");
        let db = BirdDb::open_readwrite(&path).unwrap();
        db.group(3.0, true).unwrap();
        // Simulate a newly imported frame adjacent to group 1 (t0=00, t1=05).
        let conn = Connection::open_readwrite(&path).unwrap();
        conn.execute(
            "INSERT INTO photos(id,path,dir,name,shot_at,W,status,conf,box_long,q_focus,over,under,online,group_id,score) \
             VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            &[
                Value::Integer(9), Value::Text("p9"), Value::Text("D1"), Value::Text("n9"),
                Value::Text("2026:12:11 12:00:07"), Value::Integer(1000), Value::Text("bird"),
                Value::Real(0.5), Value::Real(800.0), Value::Real(35.0), Value::Real(0.0),
                Value::Real(0.0), Value::Integer(1), Value::Null, Value::Null,
            ],
        )
        .unwrap();
        drop(conn);
        let s = db.group(3.0, false).unwrap();
        // Group 1 spans 00..05 on D1. The pending frame 9 at 00:07 is within
        // 3 s of t1 and extends the span to 7 s (<=120), so it merges into
        // group 1 without creating a new group or renumbering anything.
        assert_eq!((s.frames, s.new_groups, s.merged_groups, s.groups_total), (1, 0, 1, 3));
        let ids = group_ids(&path);
        assert_eq!(ids[8], (9, Some(1)));
        drop(db);
        cleanup(&path);
    }

    #[test]
    fn score_matches_birddb_py_formula_and_only_updates_online_bird() {
        let path = fixture("score");
        let db = BirdDb::open_readwrite(&path).unwrap();
        db.group(3.0, true).unwrap();
        let s = db.score().unwrap();
        assert_eq!(s.updated, 5);
        // scores computed by the reference formula:
        // id1: sf=0 -> 0 + 0 + 75*0.15 + 100*0.10 = 21.25 -> round 21.2
        // id2: sf=40 -> 20 + 33.333*0.25 + 25*0.15 + 80*0.10 = 40.0833 -> 40.1
        // id3: sf=80 -> 40 + 66.667*0.25 + 50*0.15 + 100*0.10 = 74.1667 -> 74.2
        // id4: sf=90 -> 45 + 100*0.25 + 0*0.15 + 100*0.10 = 80.0
        // id8: sf=100 -> 50 + 0 + 100*0.15 + 100*0.10 = 75.0
        assert_eq!(s.min, Some(21.2));
        assert_eq!(s.median, Some(74.2));
        assert_eq!(s.max, Some(80.0));
        {
            let conn = Connection::open_readonly(&path).unwrap();
            let mut st = conn.prepare("SELECT id, score, typeof(score) FROM photos ORDER BY id").unwrap();
            let mut got = Vec::new();
            while st.step().unwrap() {
                got.push((st.int64(0), if st.is_null(1) { None } else { Some(st.double(1)) }, st.text(2)));
            }
            assert_eq!(
                got,
                vec![
                    (1, Some(21.2), "real".to_string()),
                    (2, Some(40.1), "real".to_string()),
                    (3, Some(74.2), "real".to_string()),
                    (4, Some(80.0), "real".to_string()),
                    (5, Some(12.3), "real".to_string()),
                    (6, Some(45.6), "real".to_string()),
                    (7, Some(78.9), "real".to_string()),
                    (8, Some(75.0), "real".to_string()),
                ]
            );
        }
        drop(db);
        cleanup(&path);
    }
}

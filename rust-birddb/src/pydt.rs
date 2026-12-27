//! Small pure-Rust subset of Python's `_parse_dt` used by birddb.py group.
//!
//! birddb.py:
//!     for f in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
//!               "%Y:%m:%d %H:%M:%S.%f"):
//!         ...
//!     return datetime.fromisoformat(s)
//!
//! Real v3.8 data uses the first format for all 21,640 non-null shot_at rows.
//! The other two strptime formats and common ISO-8601 calendar forms
//! (date-only, T/space separator, basic YYYYMMDD / hhmmss, fraction, Z or
//! ±hh:mm offset) are supported here. Rare fromisoformat extensions (week
//! dates, fractional hours/minutes, arbitrary separators) return None instead
//! of raising; such values are not present in the library.

use std::cmp::Ordering;

const US_PER_SEC: i64 = 1_000_000;
const US_PER_DAY: i64 = 86_400 * US_PER_SEC;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct DateTime {
    /// Wall-clock microseconds since 1970-01-01 (naive local fields).
    pub wall_us: i64,
    /// Fixed UTC offset in microseconds east of UTC, None for naive datetimes.
    pub offset_us: Option<i64>,
}

fn is_leap(y: i64) -> bool {
    (y % 4 == 0 && y % 100 != 0) || y % 400 == 0
}

fn days_in_month(y: i64, m: i64) -> i64 {
    match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if is_leap(y) {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

/// Days since 1970-01-01 for a proleptic Gregorian civil date.
fn days_from_civil(y: i64, m: i64, d: i64) -> i64 {
    let y = y - if m <= 2 { 1 } else { 0 };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400; // [0, 399]
    let mp = (m + 9) % 12; // Mar = 0
    let doy = (153 * mp + 2) / 5 + d - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

impl DateTime {
    pub fn naive(y: i64, m: i64, d: i64, h: i64, mi: i64, s: i64, us: i64) -> Option<DateTime> {
        if !(1..=9999).contains(&y)
            || !(1..=12).contains(&m)
            || !(1..=days_in_month(y, m)).contains(&d)
            || !(0..=23).contains(&h)
            || !(0..=59).contains(&mi)
            || !(0..=59).contains(&s)
            || !(0..=999_999).contains(&us)
        {
            return None;
        }
        let days = days_from_civil(y, m, d);
        let secs = h * 3600 + mi * 60 + s;
        Some(DateTime { wall_us: days * US_PER_DAY + secs * US_PER_SEC + us, offset_us: None })
    }

    pub fn day_index(&self) -> i64 {
        self.wall_us.div_euclid(US_PER_DAY)
    }

    pub fn is_aware(&self) -> bool {
        self.offset_us.is_some()
    }

    fn instant_us(&self) -> i64 {
        self.wall_us - self.offset_us.unwrap_or(0)
    }

    /// Python raises TypeError when subtracting naive and aware datetimes.
    pub fn ensure_comparable(&self, other: &DateTime) -> Result<(), String> {
        if self.is_aware() != other.is_aware() {
            return Err("can't subtract offset-naive and offset-aware datetimes".to_string());
        }
        Ok(())
    }

    pub fn cmp_instant(&self, other: &DateTime) -> Result<Ordering, String> {
        self.ensure_comparable(other)?;
        Ok(self.instant_us().cmp(&other.instant_us()))
    }

    /// `(self - other).total_seconds()` with CPython's float arithmetic:
    /// days*86400.0 + seconds + microseconds/1e6 after timedelta normalisation.
    pub fn diff_total_seconds(&self, other: &DateTime) -> Result<f64, String> {
        self.ensure_comparable(other)?;
        let diff = self.instant_us() - other.instant_us();
        let days = diff.div_euclid(US_PER_DAY);
        let rem = diff.rem_euclid(US_PER_DAY);
        let secs = rem / US_PER_SEC;
        let us = rem % US_PER_SEC;
        Ok(days as f64 * 86_400.0 + secs as f64 + us as f64 / 1_000_000.0)
    }
}

fn expect(b: &[u8], pos: &mut usize, c: u8) -> Option<()> {
    if *pos < b.len() && b[*pos] == c {
        *pos += 1;
        Some(())
    } else {
        None
    }
}

fn read_exact_digits(b: &[u8], pos: &mut usize, n: usize) -> Option<i64> {
    if *pos + n > b.len() {
        return None;
    }
    let mut v: i64 = 0;
    for &c in &b[*pos..*pos + n] {
        if !c.is_ascii_digit() {
            return None;
        }
        v = v * 10 + (c - b'0') as i64;
    }
    *pos += n;
    Some(v)
}

/// 1-2 digits, greedy (what Python strptime does for %m/%d/%H/%M/%S).
fn read_short_digits(b: &[u8], pos: &mut usize) -> Option<i64> {
    let start = *pos;
    let mut v: i64 = 0;
    let mut n = 0;
    while *pos < b.len() && n < 2 && b[*pos].is_ascii_digit() {
        v = v * 10 + (b[*pos] - b'0') as i64;
        *pos += 1;
        n += 1;
    }
    if *pos == start {
        None
    } else {
        Some(v)
    }
}

fn parse_strptime_like(s: &str, wide_date: bool, fractional: bool) -> Option<DateTime> {
    let b = s.as_bytes();
    let mut p = 0usize;
    let y = read_exact_digits(b, &mut p, 4)?;
    expect(b, &mut p, if wide_date { b'-' } else { b':' })?;
    let mo = read_short_digits(b, &mut p)?;
    expect(b, &mut p, if wide_date { b'-' } else { b':' })?;
    let d = read_short_digits(b, &mut p)?;
    expect(b, &mut p, b' ')?;
    let h = read_short_digits(b, &mut p)?;
    expect(b, &mut p, b':')?;
    let mi = read_short_digits(b, &mut p)?;
    expect(b, &mut p, b':')?;
    let se = read_short_digits(b, &mut p)?;
    let mut us = 0i64;
    if fractional {
        expect(b, &mut p, b'.')?;
        let start = p;
        let mut val = 0i64;
        while p < b.len() && p - start < 6 && b[p].is_ascii_digit() {
            val = val * 10 + (b[p] - b'0') as i64;
            p += 1;
        }
        if p == start {
            return None;
        }
        // strptime %f allows 1-6 digits, right padded to microseconds
        for _ in (p - start)..6 {
            val *= 10;
        }
        us = val;
    }
    if p != b.len() {
        return None;
    }
    DateTime::naive(y, mo, d, h, mi, se, us)
}

fn parse_iso_time(b: &[u8], p: &mut usize) -> Option<(i64, i64, i64, i64)> {
    // extended (hh:mm[:ss]) or basic (hhmm[ss])
    let (h, mi, se);
    let start = *p;
    let basic = !(*p + 2 < b.len() && b.get(*p + 2) == Some(&b':'));
    if basic {
        h = read_exact_digits(b, p, 2)?;
        if *p + 1 < b.len() && b[*p].is_ascii_digit() && b[*p + 1].is_ascii_digit() {
            mi = read_exact_digits(b, p, 2)?;
            if *p + 1 < b.len() && b[*p].is_ascii_digit() && b[*p + 1].is_ascii_digit() {
                se = read_exact_digits(b, p, 2)?;
            } else {
                se = 0;
            }
        } else {
            mi = 0;
            se = 0;
        }
    } else {
        h = read_exact_digits(b, p, 2)?;
        expect(b, p, b':')?;
        mi = read_exact_digits(b, p, 2)?;
        if *p < b.len() && b[*p] == b':' {
            *p += 1;
            se = read_exact_digits(b, p, 2)?;
        } else {
            se = 0;
        }
    }
    if *p == start {
        return None;
    }
    let mut us = 0i64;
    if *p < b.len() && (b[*p] == b'.' || b[*p] == b',') {
        *p += 1;
        let fs = *p;
        let mut val = 0i64;
        while *p < b.len() && *p - fs < 6 && b[*p].is_ascii_digit() {
            val = val * 10 + (b[*p] - b'0') as i64;
            *p += 1;
        }
        if *p == fs {
            return None;
        }
        for _ in (*p - fs)..6 {
            val *= 10;
        }
        us = val;
        // arbitrary extra fraction digits: ignore (fromisoformat truncates to us)
        while *p < b.len() && b[*p].is_ascii_digit() {
            *p += 1;
        }
    }
    Some((h, mi, se, us))
}

fn parse_iso(s: &str) -> Option<DateTime> {
    let b = s.as_bytes();
    let mut p = 0usize;
    let y;
    let mo;
    let d;
    if b.len() >= 10 && b[4] == b'-' && b[7] == b'-' {
        y = read_exact_digits(b, &mut p, 4)?;
        expect(b, &mut p, b'-')?;
        mo = read_exact_digits(b, &mut p, 2)?;
        expect(b, &mut p, b'-')?;
        d = read_exact_digits(b, &mut p, 2)?;
    } else if b.len() >= 8 {
        y = read_exact_digits(b, &mut p, 4)?;
        mo = read_exact_digits(b, &mut p, 2)?;
        d = read_exact_digits(b, &mut p, 2)?;
    } else {
        return None;
    }
    let mut h = 0i64;
    let mut mi = 0i64;
    let mut se = 0i64;
    let mut us = 0i64;
    let mut offset_us = None;
    if p < b.len() {
        // fromisoformat accepts any single separator in place of 'T'
        if b[p].is_ascii_digit() {
            return None;
        }
        p += 1;
        if p >= b.len() {
            return None;
        }
        let (hh, mm, ss, uu) = parse_iso_time(b, &mut p)?;
        h = hh;
        mi = mm;
        se = ss;
        us = uu;
        if p < b.len() {
            if b[p] == b'Z' || b[p] == b'z' {
                p += 1;
                offset_us = Some(0);
            } else if b[p] == b'+' || b[p] == b'-' {
                let sign = if b[p] == b'+' { 1i64 } else { -1i64 };
                p += 1;
                let oh = read_exact_digits(b, &mut p, 2)?;
                let mut om = 0i64;
                let mut ose = 0i64;
                if p < b.len() && b[p] == b':' {
                    p += 1;
                    om = read_exact_digits(b, &mut p, 2)?;
                    if p < b.len() && b[p] == b':' {
                        p += 1;
                        ose = read_exact_digits(b, &mut p, 2)?;
                    }
                } else if p + 2 <= b.len() && b[p].is_ascii_digit() && b[p + 1].is_ascii_digit() {
                    om = read_exact_digits(b, &mut p, 2)?;
                    if p + 2 <= b.len() && b[p].is_ascii_digit() && b[p + 1].is_ascii_digit() {
                        ose = read_exact_digits(b, &mut p, 2)?;
                    }
                }
                if oh > 23 || om > 59 || ose > 59 {
                    return None;
                }
                offset_us = Some(sign * (oh * 3600 + om * 60 + ose) * 1_000_000);
            }
        }
    }
    if p != b.len() {
        return None;
    }
    if offset_us.is_some() && p == 0 {
        return None;
    }
    let mut dt = DateTime::naive(y, mo, d, h, mi, se, us)?;
    dt.offset_us = offset_us;
    Some(dt)
}

/// Subset of birddb.py `_parse_dt` (strptime formats first, then fromisoformat).
/// Empty string -> None, exactly like `if not s: return None`.
pub fn parse_dt(s: &str) -> Option<DateTime> {
    if s.is_empty() {
        return None;
    }
    if let Some(dt) = parse_strptime_like(s, false, false) {
        return Some(dt);
    }
    if let Some(dt) = parse_strptime_like(s, true, false) {
        return Some(dt);
    }
    if let Some(dt) = parse_strptime_like(s, false, true) {
        return Some(dt);
    }
    parse_iso(s)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_the_three_strptime_formats() {
        let a = parse_dt("2026:12:11 12:42:00").unwrap();
        let b = parse_dt("2026-12-11 12:42:00").unwrap();
        assert_eq!(a.wall_us, b.wall_us);
        assert!(!a.is_aware());
        assert_eq!(a.diff_total_seconds(&b).unwrap(), 0.0);
        assert_eq!(a.day_index(), b.day_index());
        let c = parse_dt("2026:12:11 12:42:00.500000").unwrap();
        assert_eq!(c.diff_total_seconds(&a).unwrap(), 0.5);
    }

    #[test]
    fn gap_seconds_match_python_style_float() {
        let a = parse_dt("2026:12:11 12:42:00").unwrap();
        let b = parse_dt("2026:12:11 12:42:03").unwrap();
        assert_eq!(b.diff_total_seconds(&a).unwrap(), 3.0);
        let c = parse_dt("2026:12:11 12:42:03.000001").unwrap();
        assert!(c.diff_total_seconds(&a).unwrap() > 3.0);
        let d = parse_dt("2026:12:10 12:42:00").unwrap();
        assert_eq!(d.diff_total_seconds(&a).unwrap(), -86400.0);
        assert_ne!(a.day_index(), d.day_index());
    }

    #[test]
    fn iso_forms() {
        assert_eq!(parse_dt("2026-12-11").unwrap().day_index(), parse_dt("2026:12:11 00:00:00").unwrap().day_index());
        assert_eq!(parse_dt("20261211").unwrap().day_index(), parse_dt("2026-12-11").unwrap().day_index());
        assert_eq!(parse_dt("2026-12-11T12:42:00.25").unwrap().wall_us % 1_000_000, 250_000);
        let z = parse_dt("2026-12-11T12:42:00Z").unwrap();
        assert!(z.is_aware());
        assert_eq!(z.offset_us, Some(0));
        let off = parse_dt("2026-12-11T12:42:00+08:00").unwrap();
        assert_eq!(off.offset_us, Some(8 * 3600 * 1_000_000));
        // aware subtraction normalizes to UTC
        assert_eq!(z.diff_total_seconds(&off).unwrap(), 8.0 * 3600.0);
        let naive = parse_dt("2026-12-11T12:42:00").unwrap();
        assert!(naive.diff_total_seconds(&z).is_err());
    }

    #[test]
    fn invalid_or_empty_is_none() {
        assert!(parse_dt("").is_none());
        assert!(parse_dt("not a time").is_none());
        assert!(parse_dt("2026-13-01 00:00:00").is_none());
        assert!(parse_dt("2026:02:30 00:00:00").is_none());
    }
}

//! Stable numpy-compatible percentile ranks for birddb.py's legacy technical score.
//!
//! v3.9.0: birddb.py's `pct_rank(a)` is
//!
//! ```text
//! order = np.argsort(a, kind="stable")
//! ranks = np.empty(len(a), dtype=float)
//! ranks[order] = np.arange(len(a), dtype=float)
//! return ranks / (len(a) - 1) * 100
//! ```
//!
//! `kind="stable"` makes equal values keep their original input order, so the
//! result no longer depends on numpy's quicksort / CPU SIMD dispatch (it used
//! to differ between numpy builds on the handful of tied `conf` values).
//!
//! Rust's `slice::sort_by` is a stable sort, so sorting index positions by
//! value gives exactly the same order: ties stay in input order. This module
//! therefore no longer emulates AVX2/x86-simd-sort quicksort at all.
//!
//! NaN (unreachable from SQLite, which stores NaN as NULL) sorts last like
//! numpy's stable argsort; ties among NaNs keep input order as well.

use std::cmp::Ordering;

fn compare_values(a: f64, b: f64) -> Ordering {
    match (a.is_nan(), b.is_nan()) {
        (true, true) => Ordering::Equal,
        (true, false) => Ordering::Greater,
        (false, true) => Ordering::Less,
        _ => a.partial_cmp(&b).unwrap_or(Ordering::Equal),
    }
}

/// birddb.py `pct_rank(a)` with `np.argsort(a, kind="stable")` semantics.
///
/// Returns, for each input position, `rank_position / (n - 1) * 100` where
/// `rank_position` is its position in the stable ascending order.
pub fn pct_rank(values: &[f64]) -> Vec<f64> {
    let n = values.len();
    if n == 0 {
        return Vec::new();
    }
    if n == 1 {
        return vec![100.0];
    }
    // Vec::sort_by is stable: equal values keep their original order (the
    // numpy `kind="stable"` / argsort stability contract).
    let mut order: Vec<usize> = (0..n).collect();
    order.sort_by(|&a, &b| compare_values(values[a], values[b]));
    let mut ranks = vec![0.0f64; n];
    for (pos, &idx) in order.iter().enumerate() {
        ranks[idx] = pos as f64 / (n as f64 - 1.0) * 100.0;
    }
    ranks
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pct_rank_singleton_pairs_and_unique() {
        assert_eq!(pct_rank(&[42.0]), vec![100.0]);
        let r = pct_rank(&[30.0, 10.0, 20.0]);
        assert_eq!(r, vec![100.0, 0.0, 50.0]);
        // two equal values: stable order is input order -> 0 then 100
        assert_eq!(pct_rank(&[1.0, 1.0]), vec![0.0, 100.0]);
    }

    #[test]
    fn stable_ties_keep_input_order_small() {
        // Order by (value, input index): 6,7 | 1,2 | 3,4,5 | 0.
        // numpy stable argsort of [3,1,1,2,2,2,0,0] is [6,7,1,2,3,4,5,0].
        let a = [3.0, 1.0, 1.0, 2.0, 2.0, 2.0, 0.0, 0.0];
        let r = pct_rank(&a);
        assert_eq!(r[6], 0.0);
        assert_eq!(r[7], 1.0 / 7.0 * 100.0);
        assert_eq!(r[1], 2.0 / 7.0 * 100.0);
        assert_eq!(r[2], 3.0 / 7.0 * 100.0);
        assert_eq!(r[3], 4.0 / 7.0 * 100.0);
        assert_eq!(r[4], 5.0 / 7.0 * 100.0);
        assert_eq!(r[5], 6.0 / 7.0 * 100.0);
        assert_eq!(r[0], 100.0);
        // This is the stable order, NOT numpy's unstable AVX2 quicksort order
        // ([6,7,1,2,5,3,4,0]) that v3.8 used before the pct_rank fix.
        assert!(r[5] > r[3]);
    }

    #[test]
    fn stable_ties_keep_input_order_on_large_arrays() {
        // Many tied values, n > 256 (past the old SIMD quick-sort partition
        // threshold). For every equal-value pair i < j the stable rank of i
        // must be strictly smaller than the rank of j.
        let a: Vec<f64> = (0..1000).map(|i| ((i * 37) % 11) as f64).collect();
        let r = pct_rank(&a);
        let n = a.len();
        for i in 0..n {
            for j in (i + 1)..n {
                if a[i] == a[j] {
                    assert!(r[i] < r[j], "stable tie order violated for i={} j={}", i, j);
                }
            }
        }
        // all ranks are a permutation of 0..n-1 scaled to 0..100
        let mut sorted: Vec<f64> = r.clone();
        sorted.sort_by(|x, y| x.partial_cmp(y).unwrap());
        for (pos, v) in sorted.iter().enumerate() {
            assert!((*v - pos as f64 / (n as f64 - 1.0) * 100.0).abs() < 1e-12);
        }
    }

    #[test]
    fn all_equal_values_keep_input_order() {
        let r = pct_rank(&[5.0, 5.0, 5.0, 5.0]);
        for (pos, v) in r.iter().enumerate() {
            let want = pos as f64 / 3.0 * 100.0;
            assert!((*v - want).abs() < 1e-12, "rank {} = {}, want {}", pos, v, want);
        }
        assert_eq!(r[0], 0.0);
        assert_eq!(r[3], 100.0);
    }

    #[test]
    fn nan_sorts_last_and_keeps_input_order() {
        // numpy.argsort([1, nan, 1, nan], kind="stable") -> [0, 2, 1, 3]
        let r = pct_rank(&[1.0, f64::NAN, 1.0, f64::NAN]);
        let approx = |a: f64, b: f64| (a - b).abs() < 1e-12;
        assert_eq!(r[0], 0.0);
        assert!(approx(r[1], 200.0 / 3.0), "r1={}", r[1]);
        assert!(approx(r[2], 100.0 / 3.0), "r2={}", r[2]);
        assert!(approx(r[3], 100.0), "r3={}", r[3]);
    }
}

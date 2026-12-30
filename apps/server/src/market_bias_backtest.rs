//! Pure aggregation for the historical market-bias backtest.
//!
//! The replay harness produces closed-candle bias decisions and forward
//! returns. This module groups them by research window, horizon and confidence
//! bucket so the GitHub evaluation summary can inspect directional accuracy
//! and payoff without guessing from raw per-bar lines.

use crate::market_bias::MarketBiasDirection;
use serde::Serialize;

pub const BIAS_BACKTEST_HORIZONS: [usize; 3] = [4, 8, 24];
pub const BIAS_BACKTEST_LOOKBACK: usize = 1_000;
pub const BIAS_BACKTEST_MIN_BARS: usize = 200;
pub const BIAS_CONFIDENCE_BUCKETS: [(&str, i32, i32); 4] = [
    ("0-39", 0, 39),
    ("40-59", 40, 59),
    ("60-79", 60, 79),
    ("80-100", 80, 100),
];

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct BiasForwardSample {
    pub direction: MarketBiasDirection,
    pub confidence: i32,
    /// Forward close-to-close return in percent.
    pub return_pct: f64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BiasBacktestRow {
    pub window: &'static str,
    pub horizon_bars: usize,
    pub bucket: &'static str,
    pub decisions: usize,
    pub up: usize,
    pub down: usize,
    pub neutral: usize,
    pub directional: usize,
    pub correct: usize,
    pub accuracy: Option<f64>,
    pub mean_forward_return_pct: Option<f64>,
    pub mean_directional_return_pct: Option<f64>,
    pub mean_up_return_pct: Option<f64>,
    pub mean_down_return_pct: Option<f64>,
}

/// Summarizes one `(window, horizon)` sample set into an ALL row plus the four
/// confidence buckets. Values are rounded to six decimals for stable CSV output.
pub fn summarize_bias_backtest(
    window: &'static str,
    horizon_bars: usize,
    samples: &[BiasForwardSample],
) -> Vec<BiasBacktestRow> {
    let mut rows = vec![summarize_bucket(window, horizon_bars, "ALL", samples)];
    for (label, lower, upper) in BIAS_CONFIDENCE_BUCKETS {
        let bucket_samples = samples
            .iter()
            .copied()
            .filter(|sample| sample.confidence >= lower && sample.confidence <= upper)
            .collect::<Vec<_>>();
        rows.push(summarize_bucket(
            window,
            horizon_bars,
            label,
            &bucket_samples,
        ));
    }
    rows
}

fn summarize_bucket(
    window: &'static str,
    horizon_bars: usize,
    bucket: &'static str,
    samples: &[BiasForwardSample],
) -> BiasBacktestRow {
    let mut up = 0_usize;
    let mut down = 0_usize;
    let mut neutral = 0_usize;
    let mut correct = 0_usize;
    let mut forward_sum = 0.0_f64;
    let mut directional_sum = 0.0_f64;
    let mut directional_count = 0_usize;
    let mut up_sum = 0.0_f64;
    let mut down_sum = 0.0_f64;
    for sample in samples {
        forward_sum += sample.return_pct;
        match sample.direction {
            MarketBiasDirection::Up => {
                up += 1;
                up_sum += sample.return_pct;
                directional_sum += sample.return_pct;
                directional_count += 1;
                if sample.return_pct > 0.0 {
                    correct += 1;
                }
            }
            MarketBiasDirection::Down => {
                down += 1;
                down_sum += sample.return_pct;
                directional_sum -= sample.return_pct;
                directional_count += 1;
                if sample.return_pct < 0.0 {
                    correct += 1;
                }
            }
            MarketBiasDirection::Neutral => neutral += 1,
        }
    }
    let decisions = samples.len();
    let directional = up + down;
    let accuracy = (directional > 0).then(|| round6(correct as f64 / directional as f64 * 100.0));
    let mean_forward_return_pct = (decisions > 0).then(|| round6(forward_sum / decisions as f64));
    let mean_directional_return_pct =
        (directional_count > 0).then(|| round6(directional_sum / directional_count as f64));
    let mean_up_return_pct = (up > 0).then(|| round6(up_sum / up as f64));
    let mean_down_return_pct = (down > 0).then(|| round6(down_sum / down as f64));
    BiasBacktestRow {
        window,
        horizon_bars,
        bucket,
        decisions,
        up,
        down,
        neutral,
        directional,
        correct,
        accuracy,
        mean_forward_return_pct,
        mean_directional_return_pct,
        mean_up_return_pct,
        mean_down_return_pct,
    }
}

fn round6(value: f64) -> f64 {
    (value * 1_000_000.0).round() / 1_000_000.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn summarizes_directional_accuracy_payoff_and_confidence_buckets() {
        let samples = [
            BiasForwardSample {
                direction: MarketBiasDirection::Up,
                confidence: 82,
                return_pct: 1.0,
            },
            BiasForwardSample {
                direction: MarketBiasDirection::Up,
                confidence: 45,
                return_pct: -0.5,
            },
            BiasForwardSample {
                direction: MarketBiasDirection::Down,
                confidence: 68,
                return_pct: -0.8,
            },
            BiasForwardSample {
                direction: MarketBiasDirection::Neutral,
                confidence: 20,
                return_pct: 0.3,
            },
        ];
        let rows = summarize_bias_backtest("validation", 4, &samples);
        assert_eq!(rows.len(), 5);
        let all = &rows[0];
        assert_eq!(all.bucket, "ALL");
        assert_eq!(all.decisions, 4);
        assert_eq!((all.up, all.down, all.neutral), (2, 1, 1));
        assert_eq!(all.directional, 3);
        assert_eq!(all.correct, 2);
        assert_eq!(all.accuracy, Some(66.666667));
        assert_eq!(all.mean_forward_return_pct, Some(0.0));
        // UP: +1.0 and -0.5; DOWN: -(-0.8) = +0.8; average = (1.0-0.5+0.8)/3 = 0.433333
        assert_eq!(all.mean_directional_return_pct, Some(0.433333));
        assert_eq!(all.mean_up_return_pct, Some(0.25));
        assert_eq!(all.mean_down_return_pct, Some(-0.8));

        let high = rows.iter().find(|row| row.bucket == "80-100").unwrap();
        assert_eq!(high.decisions, 1);
        assert_eq!(high.accuracy, Some(100.0));
        let empty = rows.iter().find(|row| row.bucket == "0-39").unwrap();
        assert_eq!(empty.decisions, 1);
        assert_eq!(empty.accuracy, None);
        assert_eq!(empty.mean_directional_return_pct, None);
    }
}

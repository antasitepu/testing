//! Display-only multi-timeframe confluence bias.
//!
//! This combines confirmed chart areas (structure, supply/demand, FVG,
//! liquidity sweeps, sessions, RSI divergence, candle patterns, Ichimoku,
//! Fibonacci, pivots and support/resistance) across 4h/1h/15m/5m into a single
//! UP/DOWN/NEUTRAL bias with a score and calibrated confidence. It never feeds
//! plans, signals or execution and uses closed candles only.

use crate::chart_areas::{ChartAreasDto, IchimokuPointDto, SessionRangeAreaDto};
use crate::support_resistance::{SupportResistanceKind, SupportResistanceZoneDto};
use analysis_core::{FairValueGapDirection, calculate_adx, calculate_atr, calculate_ema};
use analysis_domain::{Direction, FactLifecycle};
use market_domain::{Candle, Symbol, Timeframe};
use rust_decimal::Decimal;
use rust_decimal::prelude::ToPrimitive;
use serde::Serialize;
use std::collections::BTreeMap;
use std::sync::Mutex;

/// Versioned display model identity for backtest provenance.
pub const MARKET_BIAS_MODEL_VERSION: &str = "market-bias-v2";

/// Timeframes and their confluence weights, from higher to lower.
pub const MARKET_BIAS_TIMEFRAMES: [(Timeframe, i32); 4] = [
    (Timeframe::H4, 4),
    (Timeframe::H1, 3),
    (Timeframe::M15, 2),
    (Timeframe::M5, 1),
];

pub const DEFAULT_BIAS_HORIZON_BARS: u8 = 8;
pub const MARKET_BIAS_HORIZONS: [(u8, f64); 3] = [(4, 0.20), (8, 0.25), (24, 0.30)];

const DIRECTION_THRESHOLD: i32 = 15;
const MIN_DIRECTION_SCORE: i32 = 40;
const STRUCTURE_WEIGHT: i32 = 3;
const SUPPLY_DEMAND_WEIGHT: i32 = 3;
const FVG_WEIGHT: i32 = 2;
const LIQUIDITY_WEIGHT: i32 = 2;
const SESSION_WEIGHT: i32 = 2;
const DIVERGENCE_WEIGHT: i32 = 2;
const PATTERN_WEIGHT: i32 = 1;
const ICHIMOKU_WEIGHT: i32 = 2;
const FIBONACCI_WEIGHT: i32 = 1;
const PIVOT_WEIGHT: i32 = 1;
const SUPPORT_RESISTANCE_WEIGHT: i32 = 2;
const TREND_REGIME_WEIGHT: i32 = 3;
const TOTAL_MAX_FACTOR_WEIGHT: f64 = 24.0;
const MAX_STRUCTURE_AGE_BARS: i64 = 24;
const MAX_SWEEP_AGE_BARS: i64 = 16;
const MAX_DIVERGENCE_AGE_BARS: i64 = 24;
const MAX_PATTERN_AGE_BARS: i64 = 8;
const MAX_FVG_AGE_BARS: i64 = 120;
const MAX_ZONE_AGE_BARS: i64 = 240;
const MAX_SESSION_AGE_MS: i64 = 3 * 24 * 60 * 60 * 1_000;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum MarketBiasDirection {
    Up,
    Down,
    Neutral,
}

impl MarketBiasDirection {
    fn from_score(score: i32, threshold: i32) -> Self {
        if score >= threshold {
            Self::Up
        } else if score <= -threshold {
            Self::Down
        } else {
            Self::Neutral
        }
    }

    fn sign(self) -> i32 {
        match self {
            Self::Up => 1,
            Self::Down => -1,
            Self::Neutral => 0,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct BiasFactorDto {
    pub kind: &'static str,
    pub direction: MarketBiasDirection,
    pub score: i32,
    pub weight: i32,
    pub reason: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TimeframeBiasDto {
    pub timeframe: Timeframe,
    pub direction: MarketBiasDirection,
    pub score: i32,
    pub weight: i32,
    pub as_of: i64,
    pub factors: Vec<BiasFactorDto>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MarketBiasHorizonDto {
    pub horizon_bars: u8,
    pub direction: MarketBiasDirection,
    pub score: i32,
    pub confidence: i32,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MarketBiasDto {
    pub symbol: Symbol,
    pub model_version: &'static str,
    pub direction: MarketBiasDirection,
    pub score: i32,
    pub confidence: i32,
    pub as_of: Option<i64>,
    pub timeframes: Vec<TimeframeBiasDto>,
    pub reasons: Vec<String>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub horizons: Vec<MarketBiasHorizonDto>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MarketBiasModelsDto {
    pub v1: MarketBiasDto,
    pub v2: MarketBiasDto,
}

/// Backward-compatible response: top-level fields stay v2, while `models`
/// carries both versions for the two Bias cards.
#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct MarketBiasResponseDto {
    #[serde(flatten)]
    pub current: MarketBiasDto,
    pub models: MarketBiasModelsDto,
}

impl MarketBiasResponseDto {
    pub fn from_models(v1: MarketBiasDto, v2: MarketBiasDto) -> Self {
        Self {
            current: v2.clone(),
            models: MarketBiasModelsDto { v1, v2 },
        }
    }
}

pub struct MarketBiasInput<'a> {
    pub timeframe: Timeframe,
    pub weight: i32,
    pub candles: &'a [Candle],
    pub areas: &'a ChartAreasDto,
    pub support_resistance: &'a [SupportResistanceZoneDto],
}

/// The bias only changes when one of its closed-candle inputs changes.
#[derive(Clone, Debug, Eq, PartialEq)]
pub struct MarketBiasCacheKey {
    pub timeframes: Vec<(Timeframe, i64)>,
    pub daily_close: Option<i64>,
}

struct MarketBiasCacheEntry {
    key: MarketBiasCacheKey,
    response: MarketBiasResponseDto,
}

/// Bounded, single-entry cache that avoids recomputing four chart-area scans
/// on every 60-second card refresh while no input candle has closed.
#[derive(Default)]
pub struct MarketBiasCache {
    entry: Mutex<Option<MarketBiasCacheEntry>>,
}

impl MarketBiasCache {
    pub fn get(&self, key: &MarketBiasCacheKey) -> Option<MarketBiasResponseDto> {
        let guard = self.entry.lock().ok()?;
        guard
            .as_ref()
            .filter(|entry| entry.key == *key)
            .map(|entry| entry.response.clone())
    }

    pub fn put(&self, key: MarketBiasCacheKey, response: MarketBiasResponseDto) {
        if let Ok(mut guard) = self.entry.lock() {
            *guard = Some(MarketBiasCacheEntry { key, response });
        }
    }
}

struct Factor {
    kind: &'static str,
    weight: i32,
    score: f64,
    reason: String,
}

impl Factor {
    fn new(kind: &'static str, weight: i32, score: f64, reason: impl Into<String>) -> Option<Self> {
        let score = score.clamp(-100.0, 100.0);
        (score.abs() >= 1.0).then_some(Self {
            kind,
            weight,
            score: score.round(),
            reason: reason.into(),
        })
    }
}

#[derive(Clone, Copy, Debug)]
struct RegimeContext {
    adx: f64,
    trend_score: Option<f64>,
    trend_strength: f64,
    volatility_percentile: f64,
    is_trend: bool,
}

impl RegimeContext {
    fn clarity(self) -> f64 {
        if self.is_trend {
            0.75 + 0.25 * self.trend_strength
        } else if self.volatility_percentile >= 0.8 || self.volatility_percentile <= 0.2 {
            0.65
        } else {
            0.55
        }
    }
}

struct TimeframeScore {
    timeframe: Timeframe,
    weight: i32,
    as_of: i64,
    factors: Vec<Factor>,
    coverage: f64,
    regime_clarity: f64,
}

impl TimeframeScore {
    fn available_weight(&self) -> i32 {
        self.factors.iter().map(|factor| factor.weight).sum()
    }

    fn score(&self) -> i32 {
        let available = self.available_weight();
        if available <= 0 {
            return 0;
        }
        let weighted = self
            .factors
            .iter()
            .map(|factor| f64::from(factor.weight) * factor.score)
            .sum::<f64>();
        (weighted / f64::from(available))
            .round()
            .clamp(-100.0, 100.0) as i32
    }

    fn threshold(&self) -> i32 {
        effective_threshold(self.coverage)
    }

    fn direction(&self) -> MarketBiasDirection {
        MarketBiasDirection::from_score(self.score(), self.threshold())
    }
}

pub fn analyze_market_bias(symbol: &Symbol, inputs: &[MarketBiasInput<'_>]) -> MarketBiasDto {
    let mut rows = Vec::new();
    for input in inputs {
        if input.candles.is_empty() {
            continue;
        }
        if let Some(row) = score_timeframe(input) {
            rows.push(row);
        }
    }
    if rows.is_empty() {
        return MarketBiasDto {
            symbol: symbol.clone(),
            model_version: MARKET_BIAS_MODEL_VERSION,
            direction: MarketBiasDirection::Neutral,
            score: 0,
            confidence: 0,
            as_of: None,
            timeframes: Vec::new(),
            reasons: Vec::new(),
            horizons: Vec::new(),
        };
    }

    apply_higher_timeframe_zone_confluence(&mut rows);
    let total_weight: i32 = rows.iter().map(|row| row.weight).sum();
    let total_weight_f = f64::from(total_weight.max(1));
    let avg_coverage = rows
        .iter()
        .map(|row| row.coverage * f64::from(row.weight))
        .sum::<f64>()
        / total_weight_f;
    let avg_regime_clarity = rows
        .iter()
        .map(|row| row.regime_clarity * f64::from(row.weight))
        .sum::<f64>()
        / total_weight_f;
    let weighted_score = rows
        .iter()
        .map(|row| f64::from(row.score() * row.weight))
        .sum::<f64>()
        / total_weight_f;

    let high_rows: Vec<(i32, i32)> = {
        let mut values: Vec<(i32, i32)> = rows
            .iter()
            .filter(|row| row.weight >= 3)
            .map(|row| (row.weight, row.score()))
            .collect();
        values.sort_by(|left, right| right.0.cmp(&left.0));
        values
    };
    let mut adjusted_score = weighted_score;
    let high_total: i32 = high_rows.iter().map(|(weight, _)| *weight).sum();
    if high_total > 0 && weighted_score != 0.0 {
        let score_sign = weighted_score.signum();
        let high_support: i32 = high_rows
            .iter()
            .filter(|(_, score)| f64::from(*score).signum() == score_sign)
            .map(|(weight, _)| *weight)
            .sum();
        if high_support == 0 {
            adjusted_score *= 0.75;
        } else if high_support == high_total {
            adjusted_score *= 1.05;
        }
    }
    let score = if adjusted_score != 0.0 {
        match high_rows.first() {
            Some((_, top_score))
                if *top_score != 0 && f64::from(*top_score).signum() == adjusted_score.signum() =>
            {
                adjusted_score
            }
            Some(_) => 0.0,
            None => adjusted_score,
        }
    } else {
        0.0
    };
    let score = score.round().clamp(-100.0, 100.0) as i32;
    let threshold = effective_threshold(avg_coverage);
    let direction = MarketBiasDirection::from_score(score, threshold);

    let aligned_weight: i32 = rows
        .iter()
        .filter(|row| match direction {
            MarketBiasDirection::Up => row.score() > 0,
            MarketBiasDirection::Down => row.score() < 0,
            MarketBiasDirection::Neutral => row.direction() == MarketBiasDirection::Neutral,
        })
        .map(|row| row.weight)
        .sum();
    let agreement = f64::from(aligned_weight) / total_weight_f;
    let top_alignment = if direction == MarketBiasDirection::Neutral || high_total <= 0 {
        0.5
    } else {
        let sign = direction.sign();
        let supported: i32 = high_rows
            .iter()
            .filter(|(_, row_score)| row_score.signum() == sign)
            .map(|(weight, _)| *weight)
            .sum();
        f64::from(supported) / f64::from(high_total)
    };
    let raw_confidence = 0.6 * f64::from(score.abs()) + 0.4 * agreement * 100.0;
    let coverage_quality = 0.70 + 0.30 * avg_coverage;
    let alignment_quality = 0.70 + 0.30 * top_alignment;
    let regime_quality = 0.85 + 0.15 * avg_regime_clarity;
    let calibrated = |slope: f64| {
        (50.0
            + (raw_confidence - 50.0)
                * coverage_quality
                * alignment_quality
                * regime_quality
                * slope)
            .round()
            .clamp(0.0, 100.0) as i32
    };
    let horizons: Vec<MarketBiasHorizonDto> = MARKET_BIAS_HORIZONS
        .iter()
        .map(|(horizon_bars, slope)| MarketBiasHorizonDto {
            horizon_bars: *horizon_bars,
            direction,
            score,
            confidence: calibrated(*slope),
        })
        .collect();
    let confidence = horizons
        .iter()
        .find(|horizon| horizon.horizon_bars == DEFAULT_BIAS_HORIZON_BARS)
        .map(|horizon| horizon.confidence)
        .unwrap_or(0);

    let timeframes: Vec<TimeframeBiasDto> = rows
        .iter()
        .map(|row| TimeframeBiasDto {
            timeframe: row.timeframe,
            direction: row.direction(),
            score: row.score(),
            weight: row.weight,
            as_of: row.as_of,
            factors: row
                .factors
                .iter()
                .map(|factor| {
                    let factor_score = factor.score.round() as i32;
                    BiasFactorDto {
                        kind: factor.kind,
                        direction: MarketBiasDirection::from_score(factor_score, 1),
                        score: factor_score,
                        weight: factor.weight,
                        reason: factor.reason.clone(),
                    }
                })
                .collect(),
        })
        .collect();

    let mut ranked_reasons = Vec::new();
    for row in &rows {
        for factor in &row.factors {
            let importance = i64::from(row.weight)
                * i64::from(factor.weight)
                * (factor.score.abs().round() as i64);
            if factor.score == 0.0 || importance == 0 {
                continue;
            }
            ranked_reasons.push((
                importance,
                format!(
                    "{} {}: {}",
                    row.timeframe.as_str(),
                    factor.kind.replace('_', " "),
                    factor.reason
                ),
            ));
        }
    }
    ranked_reasons.sort_by(|left, right| right.0.cmp(&left.0).then_with(|| left.1.cmp(&right.1)));
    let reasons = ranked_reasons
        .into_iter()
        .take(5)
        .map(|(_, reason)| reason)
        .collect();

    MarketBiasDto {
        symbol: symbol.clone(),
        model_version: MARKET_BIAS_MODEL_VERSION,
        direction,
        score,
        confidence,
        as_of: rows.iter().map(|row| row.as_of).max(),
        timeframes,
        reasons,
        horizons,
    }
}

fn effective_threshold(_coverage: f64) -> i32 {
    MIN_DIRECTION_SCORE
}

fn apply_higher_timeframe_zone_confluence(rows: &mut [TimeframeScore]) {
    let htf_signs: Vec<i32> = (0..rows.len())
        .map(|index| {
            let higher_weight: i32 = rows
                .iter()
                .filter(|row| row.weight > rows[index].weight)
                .map(|row| row.weight)
                .sum();
            if higher_weight <= 0 {
                return 0;
            }
            let higher_score = rows
                .iter()
                .filter(|row| row.weight > rows[index].weight)
                .map(|row| f64::from(row.score() * row.weight))
                .sum::<f64>()
                / f64::from(higher_weight);
            if higher_score >= f64::from(DIRECTION_THRESHOLD) {
                1
            } else if higher_score <= -f64::from(DIRECTION_THRESHOLD) {
                -1
            } else {
                0
            }
        })
        .collect();
    for (row, htf_sign) in rows.iter_mut().zip(htf_signs) {
        if htf_sign == 0 {
            continue;
        }
        for factor in &mut row.factors {
            if !matches!(
                factor.kind,
                "supply_demand" | "fair_value_gap" | "support_resistance"
            ) || factor.score == 0.0
            {
                continue;
            }
            let same_direction = factor.score.signum() == f64::from(htf_sign);
            factor.score = (factor.score * if same_direction { 1.10 } else { 0.85 })
                .clamp(-100.0, 100.0)
                .round();
        }
    }
}

fn score_timeframe(input: &MarketBiasInput<'_>) -> Option<TimeframeScore> {
    let last = input.candles.last()?;
    let last_time = last.close_time;
    let close = last.close;
    let timeframe = input.timeframe;
    let atr = reference_atr(input.candles);
    let regime = regime_context(input.candles, atr);
    let mut factors = Vec::new();
    if let Some(factor) = structure_factor(input.areas, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = supply_demand_factor(input.areas, close, atr, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = fvg_factor(input.areas, close, atr, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = liquidity_factor(input.areas, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = session_factor(input.areas, close, last_time) {
        factors.push(factor);
    }
    if let Some(factor) = divergence_factor(input.areas, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = candlestick_factor(input.areas, last_time, timeframe) {
        factors.push(factor);
    }
    if let Some(factor) = ichimoku_factor(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = fibonacci_factor(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = pivot_factor(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) =
        support_resistance_factor(input.support_resistance, close, atr, last_time, timeframe)
    {
        factors.push(factor);
    }
    if let Some(factor) = trend_regime_factor(regime) {
        factors.push(factor);
    }
    apply_regime_weights(&mut factors, regime);
    let available_nominal: i32 = factors
        .iter()
        .map(|factor| nominal_factor_weight(factor.kind))
        .sum();
    let coverage = (f64::from(available_nominal) / TOTAL_MAX_FACTOR_WEIGHT).clamp(0.0, 1.0);
    Some(TimeframeScore {
        timeframe,
        weight: input.weight,
        as_of: last_time,
        factors,
        coverage,
        regime_clarity: regime.clarity(),
    })
}

fn nominal_factor_weight(kind: &str) -> i32 {
    match kind {
        "structure" => STRUCTURE_WEIGHT,
        "supply_demand" => SUPPLY_DEMAND_WEIGHT,
        "fair_value_gap" => FVG_WEIGHT,
        "liquidity_sweep" => LIQUIDITY_WEIGHT,
        "session_range" => SESSION_WEIGHT,
        "rsi_divergence" => DIVERGENCE_WEIGHT,
        "candlestick_pattern" => PATTERN_WEIGHT,
        "ichimoku" => ICHIMOKU_WEIGHT,
        "fibonacci" => FIBONACCI_WEIGHT,
        "pivot" => PIVOT_WEIGHT,
        "support_resistance" => SUPPORT_RESISTANCE_WEIGHT,
        "trend_regime" => TREND_REGIME_WEIGHT,
        _ => 1,
    }
}

fn apply_regime_weights(factors: &mut [Factor], regime: RegimeContext) {
    for factor in factors {
        let base = f64::from(factor.weight);
        let mut multiplier = 1.0;
        if regime.is_trend {
            match factor.kind {
                "structure" | "liquidity_sweep" | "fair_value_gap" | "ichimoku" | "fibonacci"
                | "pivot" => multiplier = 1.15,
                "supply_demand" | "support_resistance" => multiplier = 0.85,
                _ => {}
            }
        } else {
            match factor.kind {
                "supply_demand" | "support_resistance" => multiplier = 1.10,
                "structure" | "liquidity_sweep" | "fair_value_gap" | "ichimoku" | "fibonacci"
                | "pivot" => multiplier = 0.90,
                _ => {}
            }
        }
        if regime.volatility_percentile >= 0.8 {
            match factor.kind {
                "structure" | "liquidity_sweep" | "fair_value_gap" => multiplier *= 1.10,
                "supply_demand" | "support_resistance" => multiplier *= 0.90,
                _ => {}
            }
        } else if regime.volatility_percentile <= 0.2 {
            match factor.kind {
                "supply_demand" | "support_resistance" => multiplier *= 1.10,
                "structure" | "liquidity_sweep" | "fair_value_gap" => multiplier *= 0.90,
                _ => {}
            }
        }
        factor.weight = (base * multiplier).round().max(1.0) as i32;
    }
}

fn regime_context(candles: &[Candle], atr: Decimal) -> RegimeContext {
    let adx = calculate_adx(candles, 14)
        .ok()
        .and_then(|output| output.values.into_iter().flatten().last())
        .map(to_f64)
        .unwrap_or(0.0);
    let closes: Vec<Decimal> = candles.iter().map(|candle| candle.close).collect();
    let ema = calculate_ema(&closes, 50, 5).ok();
    let ema_value = ema
        .as_ref()
        .and_then(|output| output.values.last().copied().flatten());
    let ema_slope = ema
        .as_ref()
        .and_then(|output| output.slopes.last().copied().flatten());
    let close = candles
        .last()
        .map(|candle| candle.close)
        .unwrap_or(Decimal::ZERO);
    let trend_sign = match (ema_value, ema_slope) {
        (Some(value), Some(slope)) if close > value && slope > Decimal::ZERO => 1.0,
        (Some(value), Some(slope)) if close < value && slope < Decimal::ZERO => -1.0,
        _ => 0.0,
    };
    let adx_strength = ((adx - 15.0) / 20.0).clamp(0.0, 1.0);
    let trend_score =
        (trend_sign != 0.0 && adx >= 18.0).then_some(trend_sign * (40.0 + 60.0 * adx_strength));
    let trend_strength = if trend_sign != 0.0 {
        adx_strength.max(0.35)
    } else {
        0.0
    };
    let atr_values: Vec<f64> = calculate_atr(candles, 14)
        .ok()
        .map(|output| {
            output
                .values
                .into_iter()
                .flatten()
                .map(to_f64)
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    let current_atr = to_f64(atr);
    let volatility_percentile = if atr_values.len() >= 20 && current_atr > 0.0 {
        let sample = &atr_values[atr_values.len().saturating_sub(200)..];
        sample.iter().filter(|value| **value <= current_atr).count() as f64 / sample.len() as f64
    } else {
        0.5
    };
    RegimeContext {
        adx,
        trend_score,
        trend_strength,
        volatility_percentile,
        is_trend: trend_score.is_some() && adx >= 20.0,
    }
}

fn freshness_bars(
    confirmed_at: i64,
    last_close_time: i64,
    timeframe: Timeframe,
    max_age_bars: i64,
) -> f64 {
    let age_ms = last_close_time.saturating_sub(confirmed_at).max(0);
    let bar_ms = timeframe.duration_ms().max(1);
    let age_bars = age_ms as f64 / bar_ms as f64;
    if age_bars > max_age_bars as f64 {
        0.0
    } else {
        1.0 - 0.6 * (age_bars / max_age_bars as f64)
    }
}

fn freshness_time(confirmed_at: i64, last_close_time: i64, max_age_ms: i64) -> f64 {
    let age_ms = last_close_time.saturating_sub(confirmed_at).max(0);
    if age_ms > max_age_ms {
        0.0
    } else {
        1.0 - 0.6 * (age_ms as f64 / max_age_ms as f64)
    }
}

fn zone_width_quality(low: Decimal, high: Decimal, atr: Decimal) -> Option<f64> {
    let width = high - low;
    if width <= Decimal::ZERO || atr <= Decimal::ZERO {
        return None;
    }
    Some(1.0 / (1.0 + 0.5 * to_f64(width / atr)))
}

fn reference_atr(candles: &[Candle]) -> Decimal {
    calculate_atr(candles, 14)
        .ok()
        .and_then(|output| output.values.into_iter().flatten().last())
        .filter(|value| *value > Decimal::ZERO)
        .unwrap_or_else(|| {
            let close = candles
                .last()
                .map(|candle| candle.close)
                .unwrap_or(Decimal::ONE);
            let fallback = close * Decimal::new(1, 3);
            if fallback > Decimal::ZERO {
                fallback
            } else {
                Decimal::ONE
            }
        })
}

fn parse_decimal(value: &str) -> Option<Decimal> {
    value.parse().ok()
}

fn to_f64(value: Decimal) -> f64 {
    value.to_f64().unwrap_or(0.0)
}

fn proximity_strength(distance: Decimal, atr: Decimal, base: f64) -> f64 {
    if distance <= Decimal::ZERO || atr <= Decimal::ZERO {
        base
    } else {
        base / (1.0 + to_f64(distance / atr))
    }
}

fn structure_factor(
    areas: &ChartAreasDto,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let latest = areas
        .structure_events
        .iter()
        .max_by_key(|event| (event.confirmed_at, event.candle_open_time))?;
    let freshness = freshness_bars(
        latest.confirmed_at,
        last_close_time,
        timeframe,
        MAX_STRUCTURE_AGE_BARS,
    );
    if freshness <= 0.0 {
        return None;
    }
    let (sign, direction) = match latest.direction {
        Direction::Buy => (1.0, "up"),
        Direction::Sell => (-1.0, "down"),
        Direction::None => return None,
    };
    Factor::new(
        "structure",
        STRUCTURE_WEIGHT,
        sign * 100.0 * freshness,
        format!("{} {}", latest.kind, direction),
    )
}

fn supply_demand_factor(
    areas: &ChartAreasDto,
    close: Decimal,
    atr: Decimal,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let mut positive: Option<(f64, &'static str)> = None;
    let mut negative: Option<(f64, &'static str)> = None;
    for zone in &areas.supply_demand_zones {
        if zone.lifecycle == FactLifecycle::Filled {
            continue;
        }
        let (Some(low), Some(high)) = (parse_decimal(&zone.low), parse_decimal(&zone.high)) else {
            continue;
        };
        let Some(width_quality) = zone_width_quality(low, high, atr) else {
            continue;
        };
        let freshness = freshness_bars(
            zone.confirmed_at,
            last_close_time,
            timeframe,
            MAX_ZONE_AGE_BARS,
        );
        if freshness <= 0.0 {
            continue;
        }
        let quality = (0.65 + 0.35 * freshness) * width_quality;
        if zone.kind.eq_ignore_ascii_case("DEMAND") {
            let (distance, base, reason) = if close >= high {
                (close - high, 1.0, "demand zone below")
            } else if close >= low {
                (Decimal::ZERO, 0.5, "inside demand zone")
            } else {
                continue;
            };
            let strength = proximity_strength(distance, atr, base) * quality;
            if positive.as_ref().is_none_or(|(best, _)| strength > *best) {
                positive = Some((strength, reason));
            }
        } else if zone.kind.eq_ignore_ascii_case("SUPPLY") {
            let (distance, base, reason) = if close <= low {
                (low - close, 1.0, "supply zone above")
            } else if close <= high {
                (Decimal::ZERO, 0.5, "inside supply zone")
            } else {
                continue;
            };
            let strength = proximity_strength(distance, atr, base) * quality;
            if negative.as_ref().is_none_or(|(best, _)| strength > *best) {
                negative = Some((strength, reason));
            }
        }
    }
    combine_sides("supply_demand", SUPPLY_DEMAND_WEIGHT, positive, negative)
}

fn fvg_factor(
    areas: &ChartAreasDto,
    close: Decimal,
    atr: Decimal,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let mut positive: Option<(f64, &'static str)> = None;
    let mut negative: Option<(f64, &'static str)> = None;
    for gap in &areas.fair_value_gaps {
        if gap.lifecycle == FactLifecycle::Filled {
            continue;
        }
        let (Some(low), Some(high)) = (parse_decimal(&gap.low), parse_decimal(&gap.high)) else {
            continue;
        };
        let Some(width_quality) = zone_width_quality(low, high, atr) else {
            continue;
        };
        let freshness = freshness_bars(
            gap.confirmed_at,
            last_close_time,
            timeframe,
            MAX_FVG_AGE_BARS,
        );
        if freshness <= 0.0 {
            continue;
        }
        let distance = (close - (low + high) / Decimal::TWO).abs();
        if distance > atr * Decimal::from(12) {
            continue;
        }
        let bonus = if gap.related_displacement { 1.15 } else { 1.0 };
        let strength = proximity_strength(distance, atr, 1.0)
            * width_quality
            * (0.65 + 0.35 * freshness)
            * bonus;
        match gap.direction {
            FairValueGapDirection::Bullish => {
                if positive.as_ref().is_none_or(|(best, _)| strength > *best) {
                    positive = Some((strength, "bullish FVG nearby"));
                }
            }
            FairValueGapDirection::Bearish => {
                if negative.as_ref().is_none_or(|(best, _)| strength > *best) {
                    negative = Some((strength, "bearish FVG nearby"));
                }
            }
        }
    }
    combine_sides("fair_value_gap", FVG_WEIGHT, positive, negative)
}

fn liquidity_factor(
    areas: &ChartAreasDto,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let latest = areas
        .liquidity_sweeps
        .iter()
        .max_by_key(|sweep| (sweep.confirmed_at, sweep.sweep_candle_open_time))?;
    let freshness = freshness_bars(
        latest.confirmed_at,
        last_close_time,
        timeframe,
        MAX_SWEEP_AGE_BARS,
    );
    if freshness <= 0.0 {
        return None;
    }
    let (sign, reason) = match latest.direction {
        Direction::Buy => (1.0, "bullish liquidity sweep"),
        Direction::Sell => (-1.0, "bearish liquidity sweep"),
        Direction::None => return None,
    };
    Factor::new(
        "liquidity_sweep",
        LIQUIDITY_WEIGHT,
        sign * 100.0 * freshness,
        reason,
    )
}

fn session_factor(areas: &ChartAreasDto, close: Decimal, last_close_time: i64) -> Option<Factor> {
    let mut latest: BTreeMap<&str, &SessionRangeAreaDto> = BTreeMap::new();
    for range in &areas.session_ranges {
        if !range.complete || range.end_time > last_close_time {
            continue;
        }
        latest
            .entry(range.session)
            .and_modify(|current| {
                if range.end_time > current.end_time {
                    *current = range;
                }
            })
            .or_insert(range);
    }
    let mut weighted_sum = 0.0;
    let mut total_weight = 0.0;
    let mut reasons = Vec::new();
    for (session, range) in latest {
        let freshness = freshness_time(range.end_time, last_close_time, MAX_SESSION_AGE_MS);
        if freshness <= 0.0 {
            continue;
        }
        let (Some(high), Some(low)) = (parse_decimal(&range.high), parse_decimal(&range.low))
        else {
            continue;
        };
        let session_weight = match session {
            "ASIA" => 0.65,
            "LONDON" | "US" => 1.0,
            _ => 0.75,
        };
        let weight = session_weight * freshness;
        let session_label = session.to_ascii_lowercase();
        if close > high {
            weighted_sum += weight;
            total_weight += weight;
            reasons.push(format!("above {session_label} range"));
        } else if close < low {
            weighted_sum -= weight;
            total_weight += weight;
            reasons.push(format!("below {session_label} range"));
        }
    }
    if total_weight <= 0.0 {
        return None;
    }
    Factor::new(
        "session_range",
        SESSION_WEIGHT,
        weighted_sum / total_weight * 100.0,
        reasons.join(", "),
    )
}

fn divergence_factor(
    areas: &ChartAreasDto,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let latest = areas
        .rsi_divergences
        .iter()
        .max_by_key(|divergence| (divergence.confirmed_at, divergence.second_time))?;
    let freshness = freshness_bars(
        latest.confirmed_at,
        last_close_time,
        timeframe,
        MAX_DIVERGENCE_AGE_BARS,
    );
    if freshness <= 0.0 {
        return None;
    }
    let (sign, reason) = match latest.kind {
        "BULLISH" => (1.0, "bullish RSI divergence"),
        "BEARISH" => (-1.0, "bearish RSI divergence"),
        _ => return None,
    };
    Factor::new(
        "rsi_divergence",
        DIVERGENCE_WEIGHT,
        sign * 100.0 * freshness,
        reason,
    )
}

fn candlestick_factor(
    areas: &ChartAreasDto,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    if areas.candlestick_patterns.is_empty() {
        return None;
    }
    let mut patterns: Vec<_> = areas.candlestick_patterns.iter().collect();
    patterns.sort_by_key(|pattern| (pattern.confirmed_at, pattern.open_time));
    let recent = patterns.into_iter().rev().take(5).collect::<Vec<_>>();
    let mut weighted_sum = 0.0;
    let mut active = 0.0;
    let mut latest_reason = None;
    for pattern in &recent {
        let freshness = freshness_bars(
            pattern.confirmed_at,
            last_close_time,
            timeframe,
            MAX_PATTERN_AGE_BARS,
        );
        if freshness <= 0.0 {
            continue;
        }
        let value = match pattern.direction {
            "BULLISH" => 1.0,
            "BEARISH" => -1.0,
            _ => 0.0,
        };
        if value == 0.0 {
            continue;
        }
        if latest_reason.is_none() {
            latest_reason = Some(pattern.kind.to_ascii_lowercase().replace('_', " "));
        }
        weighted_sum += value * freshness;
        active += freshness;
    }
    if active <= 0.0 {
        return None;
    }
    Factor::new(
        "candlestick_pattern",
        PATTERN_WEIGHT,
        weighted_sum / active * 100.0,
        latest_reason.unwrap_or_else(|| "candlestick pattern".to_owned()),
    )
}

fn latest_point(points: &[IchimokuPointDto]) -> Option<Decimal> {
    points.last().and_then(|point| parse_decimal(&point.value))
}

fn ichimoku_factor(areas: &ChartAreasDto, close: Decimal) -> Option<Factor> {
    let ichimoku = areas.ichimoku.as_ref()?;
    if let Some(cloud) = ichimoku.cloud.last() {
        let (Some(high), Some(low)) = (parse_decimal(&cloud.high), parse_decimal(&cloud.low))
        else {
            return None;
        };
        if close > high {
            return Factor::new("ichimoku", ICHIMOKU_WEIGHT, 100.0, "above Ichimoku cloud");
        }
        if close < low {
            return Factor::new("ichimoku", ICHIMOKU_WEIGHT, -100.0, "below Ichimoku cloud");
        }
    }
    let (Some(tenkan), Some(kijun)) = (
        latest_point(&ichimoku.tenkan),
        latest_point(&ichimoku.kijun),
    ) else {
        return None;
    };
    if tenkan > kijun {
        Factor::new("ichimoku", ICHIMOKU_WEIGHT, 50.0, "tenkan above kijun")
    } else if tenkan < kijun {
        Factor::new("ichimoku", ICHIMOKU_WEIGHT, -50.0, "tenkan below kijun")
    } else {
        None
    }
}

fn fibonacci_factor(areas: &ChartAreasDto, close: Decimal) -> Option<Factor> {
    let fibonacci = areas.fibonacci.as_ref()?;
    let level = fibonacci
        .levels
        .iter()
        .find(|level| level.ratio == "0.5")
        .and_then(|level| parse_decimal(&level.price))?;
    if close > level {
        Factor::new("fibonacci", FIBONACCI_WEIGHT, 100.0, "above fib 0.5")
    } else if close < level {
        Factor::new("fibonacci", FIBONACCI_WEIGHT, -100.0, "below fib 0.5")
    } else {
        None
    }
}

fn pivot_factor(areas: &ChartAreasDto, close: Decimal) -> Option<Factor> {
    let pivot = areas
        .pivot_points
        .as_ref()?
        .levels
        .iter()
        .find(|level| level.label == "P")
        .and_then(|level| parse_decimal(&level.price))?;
    if close > pivot {
        Factor::new("pivot", PIVOT_WEIGHT, 100.0, "above daily pivot")
    } else if close < pivot {
        Factor::new("pivot", PIVOT_WEIGHT, -100.0, "below daily pivot")
    } else {
        None
    }
}

fn support_resistance_factor(
    zones: &[SupportResistanceZoneDto],
    close: Decimal,
    atr: Decimal,
    last_close_time: i64,
    timeframe: Timeframe,
) -> Option<Factor> {
    let mut positive: Option<(f64, &'static str)> = None;
    let mut negative: Option<(f64, &'static str)> = None;
    for zone in zones {
        let (Some(low), Some(high)) = (parse_decimal(&zone.low), parse_decimal(&zone.high)) else {
            continue;
        };
        let Some(width_quality) = zone_width_quality(low, high, atr) else {
            continue;
        };
        let freshness = freshness_bars(
            zone.confirmed_at,
            last_close_time,
            timeframe,
            MAX_ZONE_AGE_BARS,
        );
        if freshness <= 0.0 {
            continue;
        }
        let touches_quality = 0.75 + 0.25 * f64::from(zone.touches.min(4)) / 4.0;
        let quality = (0.65 + 0.35 * freshness) * width_quality * touches_quality;
        match zone.kind {
            SupportResistanceKind::Support => {
                let (distance, base, reason) = if close >= high {
                    (close - high, 1.0, "support below")
                } else if close >= low {
                    (Decimal::ZERO, 0.5, "inside support zone")
                } else {
                    continue;
                };
                let strength = proximity_strength(distance, atr, base) * quality;
                if positive.as_ref().is_none_or(|(best, _)| strength > *best) {
                    positive = Some((strength, reason));
                }
            }
            SupportResistanceKind::Resistance => {
                let (distance, base, reason) = if close <= low {
                    (low - close, 1.0, "resistance above")
                } else if close <= high {
                    (Decimal::ZERO, 0.5, "inside resistance zone")
                } else {
                    continue;
                };
                let strength = proximity_strength(distance, atr, base) * quality;
                if negative.as_ref().is_none_or(|(best, _)| strength > *best) {
                    negative = Some((strength, reason));
                }
            }
        }
    }
    combine_sides(
        "support_resistance",
        SUPPORT_RESISTANCE_WEIGHT,
        positive,
        negative,
    )
}

fn trend_regime_factor(regime: RegimeContext) -> Option<Factor> {
    let score = regime.trend_score?;
    let reason = if score > 0.0 {
        format!("EMA50 slope up with ADX {:.0}", regime.adx)
    } else {
        format!("EMA50 slope down with ADX {:.0}", regime.adx)
    };
    Factor::new("trend_regime", TREND_REGIME_WEIGHT, score, reason)
}

fn combine_sides(
    kind: &'static str,
    weight: i32,
    positive: Option<(f64, &'static str)>,
    negative: Option<(f64, &'static str)>,
) -> Option<Factor> {
    let pos_strength = positive.map_or(0.0, |(strength, _)| strength);
    let neg_strength = negative.map_or(0.0, |(strength, _)| strength);
    let score = ((pos_strength - neg_strength) * 100.0).clamp(-100.0, 100.0);
    if score.abs() < 1.0 {
        return None;
    }
    let reason = if score > 0.0 {
        positive.map_or("nearby zone", |(_, reason)| reason)
    } else {
        negative.map_or("nearby zone", |(_, reason)| reason)
    };
    Factor::new(kind, weight, score, reason)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart_areas::{
        FairValueGapAreaDto, LiquiditySweepAreaDto, RsiDivergenceAreaDto, StructureEventAreaDto,
        SupplyDemandZoneAreaDto,
    };
    use crate::market_bias_v1::{MARKET_BIAS_V1_VERSION, analyze_market_bias_v1};
    use crate::support_resistance::SupportResistanceZoneDto;
    use analysis_core::FairValueGapDirection;
    use analysis_domain::FactLifecycle;
    use rust_decimal::Decimal;

    const BASE_TIME: i64 = 1_700_000_000_000;

    fn symbol() -> Symbol {
        Symbol::new("XAUUSD").unwrap()
    }

    fn last_close_time() -> i64 {
        BASE_TIME + 19 * 3_600_000 + 3_599_999
    }

    fn candles(close: i64) -> Vec<Candle> {
        (0..20)
            .map(|index| {
                Candle::new(
                    symbol(),
                    Timeframe::H1,
                    BASE_TIME + i64::from(index) * 3_600_000,
                    BASE_TIME + i64::from(index) * 3_600_000 + 3_599_999,
                    Decimal::new(close - 1, 0),
                    Decimal::new(close + 2, 0),
                    Decimal::new(close - 2, 0),
                    Decimal::new(close, 0),
                )
                .unwrap()
            })
            .collect()
    }

    fn rising_candles(timeframe: Timeframe, count: i64) -> Vec<Candle> {
        let duration = timeframe.duration_ms();
        (0..count)
            .map(|index| {
                let close = 4_000 + index;
                Candle::new(
                    symbol(),
                    timeframe,
                    BASE_TIME + index * duration,
                    BASE_TIME + index * duration + duration - 1,
                    Decimal::new(close - 1, 0),
                    Decimal::new(close + 2, 0),
                    Decimal::new(close - 2, 0),
                    Decimal::new(close, 0),
                )
                .unwrap()
            })
            .collect()
    }

    fn empty_areas(timeframe: Timeframe) -> ChartAreasDto {
        crate::chart_areas::detect_chart_areas(&symbol(), timeframe, &[], &[], 30).unwrap()
    }

    fn sr_zone_with_touches(
        kind: SupportResistanceKind,
        low: i64,
        high: i64,
        touches: u32,
    ) -> SupportResistanceZoneDto {
        SupportResistanceZoneDto {
            zone_id: format!("sr-{low}-{high}"),
            symbol: symbol(),
            timeframe: Timeframe::H4,
            kind,
            low: low.to_string(),
            high: high.to_string(),
            level: ((low + high) as f64 / 2.0).to_string(),
            confirmed_at: last_close_time(),
            touches,
            flipped_from: None,
            source: "SWING_CLUSTER",
        }
    }

    fn sr_zone(kind: SupportResistanceKind, low: i64, high: i64) -> SupportResistanceZoneDto {
        sr_zone_with_touches(kind, low, high, 2)
    }

    #[test]
    fn aligned_areas_produce_directional_bias_with_reasons() {
        let h4_candles = candles(4_100);
        let mut h4_areas = empty_areas(Timeframe::H4);
        h4_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-1".to_owned(),
            kind: "BOS",
            direction: Direction::Buy,
            level: "4080".to_owned(),
            confirmation_close: "4090".to_owned(),
            candle_open_time: last_close_time() - 3_600_000,
            confirmed_at: last_close_time(),
        });
        h4_areas.supply_demand_zones.push(SupplyDemandZoneAreaDto {
            id: "sd-1".to_owned(),
            kind: "DEMAND",
            low: "4050".to_owned(),
            high: "4060".to_owned(),
            start_time: last_close_time() - 7_200_000,
            confirmed_at: last_close_time() - 3_600_000,
            lifecycle: FactLifecycle::Confirmed,
        });
        h4_areas.fair_value_gaps.push(FairValueGapAreaDto {
            id: "fvg-1".to_owned(),
            direction: FairValueGapDirection::Bullish,
            low: "4065".to_owned(),
            high: "4075".to_owned(),
            start_time: last_close_time() - 7_200_000,
            confirmed_at: last_close_time() - 3_600_000,
            lifecycle: FactLifecycle::Confirmed,
            related_displacement: true,
        });
        let h4_sr = [sr_zone(SupportResistanceKind::Support, 4_070, 4_075)];
        let m15_candles = candles(4_100);
        let mut m15_areas = empty_areas(Timeframe::M15);
        m15_areas.rsi_divergences.push(RsiDivergenceAreaDto {
            id: "div-1".to_owned(),
            kind: "BULLISH",
            price: "4080".to_owned(),
            first_time: last_close_time() - 7_200_000,
            second_time: last_close_time() - 3_600_000,
            confirmed_at: last_close_time(),
        });
        let inputs = [
            MarketBiasInput {
                timeframe: Timeframe::H4,
                weight: 4,
                candles: &h4_candles,
                areas: &h4_areas,
                support_resistance: &h4_sr,
            },
            MarketBiasInput {
                timeframe: Timeframe::M15,
                weight: 2,
                candles: &m15_candles,
                areas: &m15_areas,
                support_resistance: &[],
            },
        ];

        let bias = analyze_market_bias(&symbol(), &inputs);

        assert_eq!(bias.model_version, MARKET_BIAS_MODEL_VERSION);
        assert_eq!(bias.direction, MarketBiasDirection::Up);
        assert!(bias.score > 0);
        assert!(bias.confidence > 0);
        assert_eq!(bias.timeframes.len(), 2);
        assert_eq!(bias.timeframes[0].timeframe, Timeframe::H4);
        assert!(bias.timeframes[0].factors.iter().any(
            |factor| factor.kind == "structure" && factor.direction == MarketBiasDirection::Up
        ));
        assert!(
            bias.timeframes[0]
                .factors
                .iter()
                .any(|factor| factor.kind == "supply_demand")
        );
        assert!(!bias.reasons.is_empty());
    }

    #[test]
    fn stale_events_do_not_drive_bias() {
        let h4_candles = candles(4_100);
        let mut h4_areas = empty_areas(Timeframe::H4);
        let stale = last_close_time() - 60 * Timeframe::H4.duration_ms();
        h4_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-stale".to_owned(),
            kind: "BOS",
            direction: Direction::Buy,
            level: "4080".to_owned(),
            confirmation_close: "4090".to_owned(),
            candle_open_time: stale,
            confirmed_at: stale,
        });
        let inputs = [MarketBiasInput {
            timeframe: Timeframe::H4,
            weight: 4,
            candles: &h4_candles,
            areas: &h4_areas,
            support_resistance: &[],
        }];

        let bias = analyze_market_bias(&symbol(), &inputs);

        assert_eq!(bias.direction, MarketBiasDirection::Neutral);
        assert_eq!(bias.score, 0);
        assert!(bias.timeframes[0].factors.is_empty());
    }

    #[test]
    fn zone_quality_rewards_fresh_touched_zones() {
        let candles = candles(4_100);
        let mut areas = empty_areas(Timeframe::H4);
        areas.supply_demand_zones.push(SupplyDemandZoneAreaDto {
            id: "sd-1".to_owned(),
            kind: "DEMAND",
            low: "4050".to_owned(),
            high: "4060".to_owned(),
            start_time: last_close_time() - 7_200_000,
            confirmed_at: last_close_time() - 3_600_000,
            lifecycle: FactLifecycle::Confirmed,
        });
        let weak = [sr_zone_with_touches(
            SupportResistanceKind::Support,
            4_070,
            4_075,
            0,
        )];
        let strong = [sr_zone_with_touches(
            SupportResistanceKind::Support,
            4_070,
            4_075,
            4,
        )];
        let weak_input = [MarketBiasInput {
            timeframe: Timeframe::H4,
            weight: 4,
            candles: &candles,
            areas: &areas,
            support_resistance: &weak,
        }];
        let strong_input = [MarketBiasInput {
            timeframe: Timeframe::H4,
            weight: 4,
            candles: &candles,
            areas: &areas,
            support_resistance: &strong,
        }];

        let weak_bias = analyze_market_bias(&symbol(), &weak_input);
        let strong_bias = analyze_market_bias(&symbol(), &strong_input);

        let weak_sr = weak_bias.timeframes[0]
            .factors
            .iter()
            .find(|factor| factor.kind == "support_resistance")
            .unwrap();
        let strong_sr = strong_bias.timeframes[0]
            .factors
            .iter()
            .find(|factor| factor.kind == "support_resistance")
            .unwrap();
        assert!(strong_sr.score > weak_sr.score);
    }

    #[test]
    fn trend_regime_factor_uses_ema_and_adx_on_long_series() {
        let h4_candles = rising_candles(Timeframe::H4, 70);
        let areas = empty_areas(Timeframe::H4);
        let inputs = [MarketBiasInput {
            timeframe: Timeframe::H4,
            weight: 4,
            candles: &h4_candles,
            areas: &areas,
            support_resistance: &[],
        }];

        let bias = analyze_market_bias(&symbol(), &inputs);

        assert_eq!(bias.direction, MarketBiasDirection::Up);
        assert!(
            bias.timeframes[0]
                .factors
                .iter()
                .any(|factor| factor.kind == "trend_regime"
                    && factor.direction == MarketBiasDirection::Up)
        );
    }

    #[test]
    fn v1_v2_comparison_shows_freshness_difference_on_stale_structure() {
        let h4_candles = candles(4_100);
        let mut h4_areas = empty_areas(Timeframe::H4);
        let stale = last_close_time() - 60 * Timeframe::H4.duration_ms();
        h4_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-stale".to_owned(),
            kind: "BOS",
            direction: Direction::Buy,
            level: "4080".to_owned(),
            confirmation_close: "4090".to_owned(),
            candle_open_time: stale,
            confirmed_at: stale,
        });
        h4_areas.liquidity_sweeps.push(LiquiditySweepAreaDto {
            id: "sweep-stale".to_owned(),
            direction: Direction::Buy,
            extreme: "4090".to_owned(),
            sweep_candle_open_time: stale,
            confirmed_at: stale,
        });
        let inputs = [MarketBiasInput {
            timeframe: Timeframe::H4,
            weight: 4,
            candles: &h4_candles,
            areas: &h4_areas,
            support_resistance: &[],
        }];

        let v1 = analyze_market_bias_v1(&symbol(), &inputs);
        let v2 = analyze_market_bias(&symbol(), &inputs);

        assert_eq!(v1.model_version, MARKET_BIAS_V1_VERSION);
        assert_eq!(v2.model_version, MARKET_BIAS_MODEL_VERSION);
        assert_eq!(v1.direction, MarketBiasDirection::Up);
        assert_eq!(v2.direction, MarketBiasDirection::Neutral);
    }

    #[test]
    fn opposing_timeframes_remain_neutral_when_they_cancel() {
        let h4_candles = candles(4_100);
        let mut h4_areas = empty_areas(Timeframe::H4);
        h4_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-up".to_owned(),
            kind: "BOS",
            direction: Direction::Buy,
            level: "4080".to_owned(),
            confirmation_close: "4090".to_owned(),
            candle_open_time: last_close_time() - 3_600_000,
            confirmed_at: last_close_time(),
        });
        let m5_candles = candles(4_100);
        let mut m5_areas = empty_areas(Timeframe::M5);
        m5_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-down".to_owned(),
            kind: "BOS",
            direction: Direction::Sell,
            level: "4120".to_owned(),
            confirmation_close: "4110".to_owned(),
            candle_open_time: last_close_time() - 3_600_000,
            confirmed_at: last_close_time(),
        });
        let inputs = [
            MarketBiasInput {
                timeframe: Timeframe::H4,
                weight: 1,
                candles: &h4_candles,
                areas: &h4_areas,
                support_resistance: &[],
            },
            MarketBiasInput {
                timeframe: Timeframe::M5,
                weight: 1,
                candles: &m5_candles,
                areas: &m5_areas,
                support_resistance: &[],
            },
        ];

        let bias = analyze_market_bias(&symbol(), &inputs);

        assert_eq!(bias.direction, MarketBiasDirection::Neutral);
        assert_eq!(bias.score, 0);
    }

    #[test]
    fn empty_inputs_are_neutral_without_timeframes() {
        let bias = analyze_market_bias(&symbol(), &[]);
        assert_eq!(bias.direction, MarketBiasDirection::Neutral);
        assert_eq!(bias.score, 0);
        assert_eq!(bias.confidence, 0);
        assert_eq!(bias.as_of, None);
        assert_eq!(bias.model_version, MARKET_BIAS_MODEL_VERSION);
        assert!(bias.timeframes.is_empty());
        assert!(bias.reasons.is_empty());
    }

    #[test]
    fn cache_returns_only_matching_closed_candle_keys() {
        let cache = MarketBiasCache::default();
        let bias = MarketBiasResponseDto::from_models(
            analyze_market_bias_v1(&symbol(), &[]),
            analyze_market_bias(&symbol(), &[]),
        );
        let key = MarketBiasCacheKey {
            timeframes: vec![(Timeframe::H1, 100)],
            daily_close: Some(200),
        };
        assert!(cache.get(&key).is_none());
        cache.put(key.clone(), bias.clone());
        assert_eq!(cache.get(&key), Some(bias));
        assert!(
            cache
                .get(&MarketBiasCacheKey {
                    timeframes: vec![(Timeframe::H1, 101)],
                    daily_close: Some(200),
                })
                .is_none()
        );
    }
}

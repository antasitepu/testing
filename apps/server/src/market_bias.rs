//! Display-only multi-timeframe confluence bias.
//!
//! This combines confirmed chart areas (structure, supply/demand, FVG,
//! liquidity sweeps, sessions, RSI divergence, candle patterns, Ichimoku,
//! Fibonacci, pivots and support/resistance) across 4h/1h/15m/5m into a single
//! UP/DOWN/NEUTRAL bias with a score and confidence. It never feeds plans,
//! signals or execution and uses closed candles only.

use crate::chart_areas::{ChartAreasDto, IchimokuPointDto, SessionRangeAreaDto};
use crate::support_resistance::{SupportResistanceKind, SupportResistanceZoneDto};
use analysis_core::{FairValueGapDirection, calculate_atr};
use analysis_domain::Direction;
use market_domain::{Candle, Symbol, Timeframe};
use rust_decimal::Decimal;
use rust_decimal::prelude::ToPrimitive;
use serde::Serialize;
use std::collections::BTreeMap;
use std::sync::Mutex;

/// Timeframes and their confluence weights, from higher to lower.
pub const MARKET_BIAS_TIMEFRAMES: [(Timeframe, i32); 4] = [
    (Timeframe::H4, 4),
    (Timeframe::H1, 3),
    (Timeframe::M15, 2),
    (Timeframe::M5, 1),
];

const DIRECTION_THRESHOLD: i32 = 15;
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
const TOTAL_FACTOR_WEIGHT: f64 = 21.0;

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
pub struct MarketBiasDto {
    pub symbol: Symbol,
    pub direction: MarketBiasDirection,
    pub score: i32,
    pub confidence: i32,
    pub as_of: Option<i64>,
    pub timeframes: Vec<TimeframeBiasDto>,
    pub reasons: Vec<String>,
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
    response: MarketBiasDto,
}

/// Bounded, single-entry cache that avoids recomputing four chart-area scans
/// on every 60-second card refresh while no input candle has closed.
#[derive(Default)]
pub struct MarketBiasCache {
    entry: Mutex<Option<MarketBiasCacheEntry>>,
}

impl MarketBiasCache {
    pub fn get(&self, key: &MarketBiasCacheKey) -> Option<MarketBiasDto> {
        let guard = self.entry.lock().ok()?;
        guard
            .as_ref()
            .filter(|entry| entry.key == *key)
            .map(|entry| entry.response.clone())
    }

    pub fn put(&self, key: MarketBiasCacheKey, response: MarketBiasDto) {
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

pub fn analyze_market_bias(symbol: &Symbol, inputs: &[MarketBiasInput<'_>]) -> MarketBiasDto {
    let mut timeframes = Vec::new();
    for input in inputs {
        if input.candles.is_empty() {
            continue;
        }
        if let Some(row) = score_timeframe(input) {
            timeframes.push(row);
        }
    }
    if timeframes.is_empty() {
        return MarketBiasDto {
            symbol: symbol.clone(),
            direction: MarketBiasDirection::Neutral,
            score: 0,
            confidence: 0,
            as_of: None,
            timeframes: Vec::new(),
            reasons: Vec::new(),
        };
    }
    let total_weight: i32 = timeframes.iter().map(|row| row.weight).sum();
    let weighted_score = timeframes
        .iter()
        .map(|row| f64::from(row.score * row.weight))
        .sum::<f64>()
        / f64::from(total_weight.max(1));
    let score = weighted_score.round().clamp(-100.0, 100.0) as i32;
    let direction = MarketBiasDirection::from_score(score, DIRECTION_THRESHOLD);
    let aligned_weight: i32 = timeframes
        .iter()
        .filter(|row| match direction {
            MarketBiasDirection::Up => row.score > 0,
            MarketBiasDirection::Down => row.score < 0,
            MarketBiasDirection::Neutral => row.score.abs() < DIRECTION_THRESHOLD,
        })
        .map(|row| row.weight)
        .sum();
    let agreement = f64::from(aligned_weight) / f64::from(total_weight.max(1));
    let confidence = (0.6 * f64::from(score.abs()) + 0.4 * agreement * 100.0)
        .round()
        .clamp(0.0, 100.0) as i32;

    let mut ranked_reasons = Vec::new();
    for row in &timeframes {
        for factor in &row.factors {
            let importance =
                i64::from(row.weight) * i64::from(factor.weight) * i64::from(factor.score.abs());
            if factor.score == 0 || importance == 0 {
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
        direction,
        score,
        confidence,
        as_of: timeframes.iter().map(|row| row.as_of).max(),
        timeframes,
        reasons,
    }
}

fn score_timeframe(input: &MarketBiasInput<'_>) -> Option<TimeframeBiasDto> {
    let last = input.candles.last()?;
    let close = last.close;
    let atr = reference_atr(input.candles);
    let mut factors = Vec::new();
    if let Some(factor) = structure_factor(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = supply_demand_factor(input.areas, close, atr) {
        factors.push(factor);
    }
    if let Some(factor) = fvg_factor(input.areas, close, atr) {
        factors.push(factor);
    }
    if let Some(factor) = liquidity_factor(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = session_factor(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = divergence_factor(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = candlestick_factor(input.areas) {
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
    if let Some(factor) = support_resistance_factor(input.support_resistance, close, atr) {
        factors.push(factor);
    }
    let weighted = factors
        .iter()
        .map(|factor| f64::from(factor.weight) * factor.score)
        .sum::<f64>();
    let score = (weighted / TOTAL_FACTOR_WEIGHT)
        .round()
        .clamp(-100.0, 100.0) as i32;
    let direction = MarketBiasDirection::from_score(score, DIRECTION_THRESHOLD);
    Some(TimeframeBiasDto {
        timeframe: input.timeframe,
        direction,
        score,
        weight: input.weight,
        as_of: last.close_time,
        factors: factors
            .into_iter()
            .map(|factor| {
                let factor_score = factor.score.round() as i32;
                BiasFactorDto {
                    kind: factor.kind,
                    direction: MarketBiasDirection::from_score(factor_score, 1),
                    score: factor_score,
                    weight: factor.weight,
                    reason: factor.reason,
                }
            })
            .collect(),
    })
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

fn structure_factor(areas: &ChartAreasDto) -> Option<Factor> {
    let latest = areas
        .structure_events
        .iter()
        .max_by_key(|event| (event.confirmed_at, event.candle_open_time))?;
    let (score, direction) = match latest.direction {
        Direction::Buy => (100.0, "up"),
        Direction::Sell => (-100.0, "down"),
        Direction::None => return None,
    };
    Factor::new(
        "structure",
        STRUCTURE_WEIGHT,
        score,
        format!("{} {}", latest.kind, direction),
    )
}

fn supply_demand_factor(areas: &ChartAreasDto, close: Decimal, atr: Decimal) -> Option<Factor> {
    let mut positive: Option<(Decimal, f64, &'static str)> = None;
    let mut negative: Option<(Decimal, f64, &'static str)> = None;
    for zone in &areas.supply_demand_zones {
        let (Some(low), Some(high)) = (parse_decimal(&zone.low), parse_decimal(&zone.high)) else {
            continue;
        };
        if zone.kind.eq_ignore_ascii_case("DEMAND") {
            let (distance, base, reason) = if close >= high {
                (close - high, 1.0, "demand zone below")
            } else if close >= low {
                (Decimal::ZERO, 0.5, "inside demand zone")
            } else {
                continue;
            };
            let strength = proximity_strength(distance, atr, base);
            if positive
                .as_ref()
                .is_none_or(|(best, _, _)| distance < *best)
            {
                positive = Some((distance, strength, reason));
            }
        } else if zone.kind.eq_ignore_ascii_case("SUPPLY") {
            let (distance, base, reason) = if close <= low {
                (low - close, 1.0, "supply zone above")
            } else if close <= high {
                (Decimal::ZERO, 0.5, "inside supply zone")
            } else {
                continue;
            };
            let strength = proximity_strength(distance, atr, base);
            if negative
                .as_ref()
                .is_none_or(|(best, _, _)| distance < *best)
            {
                negative = Some((distance, strength, reason));
            }
        }
    }
    combine_sides("supply_demand", SUPPLY_DEMAND_WEIGHT, positive, negative)
}

fn fvg_factor(areas: &ChartAreasDto, close: Decimal, atr: Decimal) -> Option<Factor> {
    let mut positive: Option<(Decimal, f64, &'static str)> = None;
    let mut negative: Option<(Decimal, f64, &'static str)> = None;
    for gap in &areas.fair_value_gaps {
        let (Some(low), Some(high)) = (parse_decimal(&gap.low), parse_decimal(&gap.high)) else {
            continue;
        };
        let distance = (close - (low + high) / Decimal::TWO).abs();
        if distance > atr * Decimal::from(12) {
            continue;
        }
        let strength = proximity_strength(distance, atr, 1.0);
        match gap.direction {
            FairValueGapDirection::Bullish => {
                if positive
                    .as_ref()
                    .is_none_or(|(best, _, _)| distance < *best)
                {
                    positive = Some((distance, strength, "bullish FVG nearby"));
                }
            }
            FairValueGapDirection::Bearish => {
                if negative
                    .as_ref()
                    .is_none_or(|(best, _, _)| distance < *best)
                {
                    negative = Some((distance, strength, "bearish FVG nearby"));
                }
            }
        }
    }
    combine_sides("fair_value_gap", FVG_WEIGHT, positive, negative)
}

fn liquidity_factor(areas: &ChartAreasDto) -> Option<Factor> {
    let latest = areas
        .liquidity_sweeps
        .iter()
        .max_by_key(|sweep| (sweep.confirmed_at, sweep.sweep_candle_open_time))?;
    let (score, reason) = match latest.direction {
        Direction::Buy => (100.0, "bullish liquidity sweep"),
        Direction::Sell => (-100.0, "bearish liquidity sweep"),
        Direction::None => return None,
    };
    Factor::new("liquidity_sweep", LIQUIDITY_WEIGHT, score, reason)
}

fn session_factor(areas: &ChartAreasDto, close: Decimal) -> Option<Factor> {
    let mut latest: BTreeMap<&str, &SessionRangeAreaDto> = BTreeMap::new();
    for range in &areas.session_ranges {
        if !range.complete {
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
    let mut signals = Vec::new();
    let mut reasons = Vec::new();
    for (session, range) in latest {
        let (Some(high), Some(low)) = (parse_decimal(&range.high), parse_decimal(&range.low))
        else {
            continue;
        };
        let session_label = session.to_ascii_lowercase();
        if close > high {
            signals.push(1.0);
            reasons.push(format!("above {session_label} range"));
        } else if close < low {
            signals.push(-1.0);
            reasons.push(format!("below {session_label} range"));
        }
    }
    if signals.is_empty() {
        return None;
    }
    let score = signals.iter().sum::<f64>() / signals.len() as f64 * 100.0;
    Factor::new("session_range", SESSION_WEIGHT, score, reasons.join(", "))
}

fn divergence_factor(areas: &ChartAreasDto) -> Option<Factor> {
    let latest = areas
        .rsi_divergences
        .iter()
        .max_by_key(|divergence| (divergence.confirmed_at, divergence.second_time))?;
    let (score, reason) = match latest.kind {
        "BULLISH" => (100.0, "bullish RSI divergence"),
        "BEARISH" => (-100.0, "bearish RSI divergence"),
        _ => return None,
    };
    Factor::new("rsi_divergence", DIVERGENCE_WEIGHT, score, reason)
}

fn candlestick_factor(areas: &ChartAreasDto) -> Option<Factor> {
    if areas.candlestick_patterns.is_empty() {
        return None;
    }
    let mut patterns: Vec<_> = areas.candlestick_patterns.iter().collect();
    patterns.sort_by_key(|pattern| (pattern.confirmed_at, pattern.open_time));
    let recent = patterns.into_iter().rev().take(5).collect::<Vec<_>>();
    let mut total = 0.0;
    let mut latest_reason = None;
    for pattern in &recent {
        let value = match pattern.direction {
            "BULLISH" => 1.0,
            "BEARISH" => -1.0,
            _ => 0.0,
        };
        if value != 0.0 && latest_reason.is_none() {
            latest_reason = Some(pattern.kind.to_ascii_lowercase().replace('_', " "));
        }
        total += value;
    }
    if total == 0.0 {
        return None;
    }
    let score = total / recent.len() as f64 * 100.0;
    Factor::new(
        "candlestick_pattern",
        PATTERN_WEIGHT,
        score,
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
) -> Option<Factor> {
    let mut positive: Option<(Decimal, f64, &'static str)> = None;
    let mut negative: Option<(Decimal, f64, &'static str)> = None;
    for zone in zones {
        let (Some(low), Some(high)) = (parse_decimal(&zone.low), parse_decimal(&zone.high)) else {
            continue;
        };
        match zone.kind {
            SupportResistanceKind::Support => {
                let (distance, base, reason) = if close >= high {
                    (close - high, 1.0, "support below")
                } else if close >= low {
                    (Decimal::ZERO, 0.5, "inside support zone")
                } else {
                    continue;
                };
                let strength = proximity_strength(distance, atr, base);
                if positive
                    .as_ref()
                    .is_none_or(|(best, _, _)| distance < *best)
                {
                    positive = Some((distance, strength, reason));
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
                let strength = proximity_strength(distance, atr, base);
                if negative
                    .as_ref()
                    .is_none_or(|(best, _, _)| distance < *best)
                {
                    negative = Some((distance, strength, reason));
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

fn combine_sides(
    kind: &'static str,
    weight: i32,
    positive: Option<(Decimal, f64, &'static str)>,
    negative: Option<(Decimal, f64, &'static str)>,
) -> Option<Factor> {
    let pos = positive.map(|(_, strength, reason)| (strength, reason));
    let neg = negative.map(|(_, strength, reason)| (strength, reason));
    let pos_strength = pos.map_or(0.0, |(strength, _)| strength);
    let neg_strength = neg.map_or(0.0, |(strength, _)| strength);
    let score = ((pos_strength - neg_strength) * 100.0).clamp(-100.0, 100.0);
    if score.abs() < 1.0 {
        return None;
    }
    let reason = if score > 0.0 {
        pos.map_or("nearby zone", |(_, reason)| reason)
    } else {
        neg.map_or("nearby zone", |(_, reason)| reason)
    };
    Factor::new(kind, weight, score, reason)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::chart_areas::{
        FairValueGapAreaDto, RsiDivergenceAreaDto, StructureEventAreaDto, SupplyDemandZoneAreaDto,
    };
    use crate::support_resistance::SupportResistanceZoneDto;
    use analysis_core::FairValueGapDirection;
    use analysis_domain::FactLifecycle;
    use rust_decimal::Decimal;

    fn symbol() -> Symbol {
        Symbol::new("XAUUSD").unwrap()
    }

    fn candles(close: i64) -> Vec<Candle> {
        (0..20)
            .map(|index| {
                Candle::new(
                    symbol(),
                    Timeframe::H1,
                    i64::from(index) * 3_600_000,
                    i64::from(index) * 3_600_000 + 3_599_999,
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

    fn sr_zone(kind: SupportResistanceKind, low: i64, high: i64) -> SupportResistanceZoneDto {
        SupportResistanceZoneDto {
            zone_id: format!("sr-{low}-{high}"),
            symbol: symbol(),
            timeframe: Timeframe::H4,
            kind,
            low: low.to_string(),
            high: high.to_string(),
            level: ((low + high) as f64 / 2.0).to_string(),
            confirmed_at: 1,
            touches: 2,
            flipped_from: None,
            source: "SWING_CLUSTER",
        }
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
            candle_open_time: 10,
            confirmed_at: 20,
        });
        h4_areas.supply_demand_zones.push(SupplyDemandZoneAreaDto {
            id: "sd-1".to_owned(),
            kind: "DEMAND",
            low: "4050".to_owned(),
            high: "4060".to_owned(),
            start_time: 1,
            confirmed_at: 2,
            lifecycle: FactLifecycle::Confirmed,
        });
        h4_areas.fair_value_gaps.push(FairValueGapAreaDto {
            id: "fvg-1".to_owned(),
            direction: FairValueGapDirection::Bullish,
            low: "4065".to_owned(),
            high: "4075".to_owned(),
            start_time: 3,
            confirmed_at: 4,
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
            first_time: 1,
            second_time: 2,
            confirmed_at: 3,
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
    fn opposing_timeframes_remain_neutral_when_they_cancel() {
        let h4_candles = candles(4_100);
        let mut h4_areas = empty_areas(Timeframe::H4);
        h4_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-up".to_owned(),
            kind: "BOS",
            direction: Direction::Buy,
            level: "4080".to_owned(),
            confirmation_close: "4090".to_owned(),
            candle_open_time: 10,
            confirmed_at: 20,
        });
        let m5_candles = candles(4_100);
        let mut m5_areas = empty_areas(Timeframe::M5);
        m5_areas.structure_events.push(StructureEventAreaDto {
            id: "structure-down".to_owned(),
            kind: "BOS",
            direction: Direction::Sell,
            level: "4120".to_owned(),
            confirmation_close: "4110".to_owned(),
            candle_open_time: 10,
            confirmed_at: 20,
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
        assert!(bias.timeframes.is_empty());
        assert!(bias.reasons.is_empty());
    }

    #[test]
    fn cache_returns_only_matching_closed_candle_keys() {
        let cache = MarketBiasCache::default();
        let bias = analyze_market_bias(&symbol(), &[]);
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

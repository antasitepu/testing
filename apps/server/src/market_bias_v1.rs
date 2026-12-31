//! Frozen market-bias v1 implementation for backtest comparison only.

use crate::chart_areas::{ChartAreasDto, IchimokuPointDto, SessionRangeAreaDto};
use crate::market_bias::{
    BiasFactorDto, MarketBiasDirection, MarketBiasDto, MarketBiasInput, TimeframeBiasDto,
};
use crate::support_resistance::{SupportResistanceKind, SupportResistanceZoneDto};
use analysis_core::{FairValueGapDirection, calculate_atr};
use analysis_domain::Direction;
use market_domain::{Candle, Symbol};
use rust_decimal::Decimal;
use rust_decimal::prelude::ToPrimitive;
use std::collections::BTreeMap;

pub const MARKET_BIAS_V1_VERSION: &str = "market-bias-v1";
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

struct RawFactor {
    kind: &'static str,
    weight: i32,
    score: i32,
    reason: String,
}

impl RawFactor {
    fn new(kind: &'static str, weight: i32, score: f64, reason: impl Into<String>) -> Option<Self> {
        let score = score.clamp(-100.0, 100.0);
        (score.abs() >= 1.0).then_some(Self {
            kind,
            weight,
            score: score.round() as i32,
            reason: reason.into(),
        })
    }
}

pub fn analyze_market_bias_v1(symbol: &Symbol, inputs: &[MarketBiasInput<'_>]) -> MarketBiasDto {
    let timeframes: Vec<TimeframeBiasDto> = inputs
        .iter()
        .filter(|input| !input.candles.is_empty())
        .filter_map(|input| score_timeframe_v1(input))
        .collect();
    if timeframes.is_empty() {
        return MarketBiasDto {
            symbol: symbol.clone(),
            model_version: MARKET_BIAS_V1_VERSION,
            direction: MarketBiasDirection::Neutral,
            score: 0,
            confidence: 0,
            as_of: None,
            timeframes: Vec::new(),
            reasons: Vec::new(),
            horizons: Vec::new(),
        };
    }
    let total_weight: i32 = timeframes.iter().map(|row| row.weight).sum();
    let weighted_score = timeframes
        .iter()
        .map(|row| f64::from(row.score * row.weight))
        .sum::<f64>()
        / f64::from(total_weight.max(1));
    let score = weighted_score.round().clamp(-100.0, 100.0) as i32;
    let direction = direction_v1(score, DIRECTION_THRESHOLD);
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
    MarketBiasDto {
        symbol: symbol.clone(),
        model_version: MARKET_BIAS_V1_VERSION,
        direction,
        score,
        confidence,
        as_of: timeframes.iter().map(|row| row.as_of).max(),
        timeframes,
        reasons: ranked_reasons
            .into_iter()
            .take(5)
            .map(|(_, reason)| reason)
            .collect(),
        horizons: Vec::new(),
    }
}

fn direction_v1(score: i32, threshold: i32) -> MarketBiasDirection {
    if score >= threshold {
        MarketBiasDirection::Up
    } else if score <= -threshold {
        MarketBiasDirection::Down
    } else {
        MarketBiasDirection::Neutral
    }
}

fn score_timeframe_v1(input: &MarketBiasInput<'_>) -> Option<TimeframeBiasDto> {
    let last = input.candles.last()?;
    let close = last.close;
    let atr = reference_atr_v1(input.candles);
    let mut factors = Vec::new();
    if let Some(factor) = structure_factor_v1(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = supply_demand_factor_v1(input.areas, close, atr) {
        factors.push(factor);
    }
    if let Some(factor) = fvg_factor_v1(input.areas, close, atr) {
        factors.push(factor);
    }
    if let Some(factor) = liquidity_factor_v1(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = session_factor_v1(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = divergence_factor_v1(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = candlestick_factor_v1(input.areas) {
        factors.push(factor);
    }
    if let Some(factor) = ichimoku_factor_v1(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = fibonacci_factor_v1(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = pivot_factor_v1(input.areas, close) {
        factors.push(factor);
    }
    if let Some(factor) = support_resistance_factor_v1(input.support_resistance, close, atr) {
        factors.push(factor);
    }
    let weighted = factors
        .iter()
        .map(|factor| f64::from(factor.weight) * f64::from(factor.score))
        .sum::<f64>();
    let score = (weighted / TOTAL_FACTOR_WEIGHT)
        .round()
        .clamp(-100.0, 100.0) as i32;
    Some(TimeframeBiasDto {
        timeframe: input.timeframe,
        direction: direction_v1(score, DIRECTION_THRESHOLD),
        score,
        weight: input.weight,
        as_of: last.close_time,
        factors: factors
            .into_iter()
            .map(|factor| BiasFactorDto {
                kind: factor.kind,
                direction: direction_v1(factor.score, 1),
                score: factor.score,
                weight: factor.weight,
                reason: factor.reason,
            })
            .collect(),
    })
}

fn reference_atr_v1(candles: &[Candle]) -> Decimal {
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

fn structure_factor_v1(areas: &ChartAreasDto) -> Option<RawFactor> {
    let latest = areas
        .structure_events
        .iter()
        .max_by_key(|event| (event.confirmed_at, event.candle_open_time))?;
    let (score, direction) = match latest.direction {
        Direction::Buy => (100.0, "up"),
        Direction::Sell => (-100.0, "down"),
        Direction::None => return None,
    };
    RawFactor::new(
        "structure",
        STRUCTURE_WEIGHT,
        score,
        format!("{} {}", latest.kind, direction),
    )
}

fn supply_demand_factor_v1(
    areas: &ChartAreasDto,
    close: Decimal,
    atr: Decimal,
) -> Option<RawFactor> {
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
    combine_sides_v1("supply_demand", SUPPLY_DEMAND_WEIGHT, positive, negative)
}

fn fvg_factor_v1(areas: &ChartAreasDto, close: Decimal, atr: Decimal) -> Option<RawFactor> {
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
    combine_sides_v1("fair_value_gap", FVG_WEIGHT, positive, negative)
}

fn liquidity_factor_v1(areas: &ChartAreasDto) -> Option<RawFactor> {
    let latest = areas
        .liquidity_sweeps
        .iter()
        .max_by_key(|sweep| (sweep.confirmed_at, sweep.sweep_candle_open_time))?;
    let (score, reason) = match latest.direction {
        Direction::Buy => (100.0, "bullish liquidity sweep"),
        Direction::Sell => (-100.0, "bearish liquidity sweep"),
        Direction::None => return None,
    };
    RawFactor::new("liquidity_sweep", LIQUIDITY_WEIGHT, score, reason)
}

fn session_factor_v1(areas: &ChartAreasDto, close: Decimal) -> Option<RawFactor> {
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
    RawFactor::new("session_range", SESSION_WEIGHT, score, reasons.join(", "))
}

fn divergence_factor_v1(areas: &ChartAreasDto) -> Option<RawFactor> {
    let latest = areas
        .rsi_divergences
        .iter()
        .max_by_key(|divergence| (divergence.confirmed_at, divergence.second_time))?;
    let (score, reason) = match latest.kind {
        "BULLISH" => (100.0, "bullish RSI divergence"),
        "BEARISH" => (-100.0, "bearish RSI divergence"),
        _ => return None,
    };
    RawFactor::new("rsi_divergence", DIVERGENCE_WEIGHT, score, reason)
}

fn candlestick_factor_v1(areas: &ChartAreasDto) -> Option<RawFactor> {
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
    RawFactor::new(
        "candlestick_pattern",
        PATTERN_WEIGHT,
        score,
        latest_reason.unwrap_or_else(|| "candlestick pattern".to_owned()),
    )
}

fn latest_point_v1(points: &[IchimokuPointDto]) -> Option<Decimal> {
    points.last().and_then(|point| parse_decimal(&point.value))
}

fn ichimoku_factor_v1(areas: &ChartAreasDto, close: Decimal) -> Option<RawFactor> {
    let ichimoku = areas.ichimoku.as_ref()?;
    if let Some(cloud) = ichimoku.cloud.last() {
        let (Some(high), Some(low)) = (parse_decimal(&cloud.high), parse_decimal(&cloud.low))
        else {
            return None;
        };
        if close > high {
            return RawFactor::new("ichimoku", ICHIMOKU_WEIGHT, 100.0, "above Ichimoku cloud");
        }
        if close < low {
            return RawFactor::new("ichimoku", ICHIMOKU_WEIGHT, -100.0, "below Ichimoku cloud");
        }
    }
    let (Some(tenkan), Some(kijun)) = (
        latest_point_v1(&ichimoku.tenkan),
        latest_point_v1(&ichimoku.kijun),
    ) else {
        return None;
    };
    if tenkan > kijun {
        RawFactor::new("ichimoku", ICHIMOKU_WEIGHT, 50.0, "tenkan above kijun")
    } else if tenkan < kijun {
        RawFactor::new("ichimoku", ICHIMOKU_WEIGHT, -50.0, "tenkan below kijun")
    } else {
        None
    }
}

fn fibonacci_factor_v1(areas: &ChartAreasDto, close: Decimal) -> Option<RawFactor> {
    let fibonacci = areas.fibonacci.as_ref()?;
    let level = fibonacci
        .levels
        .iter()
        .find(|level| level.ratio == "0.5")
        .and_then(|level| parse_decimal(&level.price))?;
    if close > level {
        RawFactor::new("fibonacci", FIBONACCI_WEIGHT, 100.0, "above fib 0.5")
    } else if close < level {
        RawFactor::new("fibonacci", FIBONACCI_WEIGHT, -100.0, "below fib 0.5")
    } else {
        None
    }
}

fn pivot_factor_v1(areas: &ChartAreasDto, close: Decimal) -> Option<RawFactor> {
    let pivot = areas
        .pivot_points
        .as_ref()?
        .levels
        .iter()
        .find(|level| level.label == "P")
        .and_then(|level| parse_decimal(&level.price))?;
    if close > pivot {
        RawFactor::new("pivot", PIVOT_WEIGHT, 100.0, "above daily pivot")
    } else if close < pivot {
        RawFactor::new("pivot", PIVOT_WEIGHT, -100.0, "below daily pivot")
    } else {
        None
    }
}

fn support_resistance_factor_v1(
    zones: &[SupportResistanceZoneDto],
    close: Decimal,
    atr: Decimal,
) -> Option<RawFactor> {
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
    combine_sides_v1(
        "support_resistance",
        SUPPORT_RESISTANCE_WEIGHT,
        positive,
        negative,
    )
}

fn combine_sides_v1(
    kind: &'static str,
    weight: i32,
    positive: Option<(Decimal, f64, &'static str)>,
    negative: Option<(Decimal, f64, &'static str)>,
) -> Option<RawFactor> {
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
    RawFactor::new(kind, weight, score, reason)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn symbol() -> Symbol {
        Symbol::new("XAUUSD").unwrap()
    }

    #[test]
    fn legacy_analyzer_keeps_v1_identity_and_empty_result() {
        let bias = analyze_market_bias_v1(&symbol(), &[]);
        assert_eq!(bias.model_version, MARKET_BIAS_V1_VERSION);
        assert_eq!(bias.direction, MarketBiasDirection::Neutral);
        assert_eq!(bias.score, 0);
        assert_eq!(bias.confidence, 0);
    }
}

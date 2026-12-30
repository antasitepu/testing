use analysis_core::{
    ConfirmedSwing, DivergenceKind, FairValueGapDirection, LiquiditySide, SessionRangeParameters,
    SwingKind, SwingParameters, calculate_atr, calculate_rsi, detect_fair_value_gaps,
    detect_liquidity_pools, detect_liquidity_sweeps, detect_regular_divergence,
    detect_session_ranges, detect_structure, pool_lifecycle,
};
use analysis_domain::{Direction, FactId, FactLifecycle, PrimitiveVersion};
use market_domain::{Candle, Symbol, Timeframe};
use rust_decimal::Decimal;
use serde::Serialize;
use std::collections::HashMap;

const ALGORITHM_VERSION: &str = "chart-areas-v1";
const PARAMETER_VERSION: &str = "chart-areas-v1-swing2-rsi14";
const SWING_LEFT_BARS: usize = 2;
const SWING_RIGHT_BARS: usize = 2;
const ATR_PERIOD: usize = 14;
const RSI_PERIOD: usize = 14;
const MIN_FVG_SIZE: (i64, u32) = (1, 2);
const SD_MIN_BODY_ATR: (i64, u32) = (8, 1);
const SD_MIN_RANGE_ATR: (i64, u32) = (1, 0);
const SD_MAX_BASE_RANGE_ATR: (i64, u32) = (1, 0);

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ChartAreasDto {
    pub symbol: Symbol,
    pub timeframe: Timeframe,
    pub fair_value_gaps: Vec<FairValueGapAreaDto>,
    pub liquidity_pools: Vec<LiquidityPoolAreaDto>,
    pub liquidity_sweeps: Vec<LiquiditySweepAreaDto>,
    pub structure_events: Vec<StructureEventAreaDto>,
    pub rsi_divergences: Vec<RsiDivergenceAreaDto>,
    pub session_ranges: Vec<SessionRangeAreaDto>,
    pub candlestick_patterns: Vec<CandlestickPatternAreaDto>,
    pub supply_demand_zones: Vec<SupplyDemandZoneAreaDto>,
    pub ichimoku: Option<IchimokuAreaDto>,
    pub fibonacci: Option<FibonacciAreaDto>,
    pub pivot_points: Option<PivotPointsAreaDto>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FairValueGapAreaDto {
    pub id: String,
    pub direction: FairValueGapDirection,
    pub low: String,
    pub high: String,
    pub start_time: i64,
    pub confirmed_at: i64,
    pub lifecycle: FactLifecycle,
    pub related_displacement: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LiquidityPoolAreaDto {
    pub id: String,
    pub side: LiquiditySide,
    pub level: String,
    pub lower_bound: String,
    pub upper_bound: String,
    pub confirmed_at: i64,
    pub lifecycle: FactLifecycle,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct LiquiditySweepAreaDto {
    pub id: String,
    pub direction: Direction,
    pub extreme: String,
    pub sweep_candle_open_time: i64,
    pub confirmed_at: i64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct StructureEventAreaDto {
    pub id: String,
    pub kind: &'static str,
    pub direction: Direction,
    pub level: String,
    pub confirmation_close: String,
    pub candle_open_time: i64,
    pub confirmed_at: i64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct RsiDivergenceAreaDto {
    pub id: String,
    pub kind: &'static str,
    pub price: String,
    pub first_time: i64,
    pub second_time: i64,
    pub confirmed_at: i64,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SessionRangeAreaDto {
    pub id: String,
    pub session: &'static str,
    pub start_time: i64,
    pub end_time: i64,
    pub high: String,
    pub low: String,
    pub normalized_width: Option<String>,
    pub complete: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct CandlestickPatternAreaDto {
    pub id: String,
    pub kind: &'static str,
    pub direction: &'static str,
    pub open_time: i64,
    pub confirmed_at: i64,
    pub high: String,
    pub low: String,
    pub close: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SupplyDemandZoneAreaDto {
    pub id: String,
    pub kind: &'static str,
    pub low: String,
    pub high: String,
    pub start_time: i64,
    pub confirmed_at: i64,
    pub lifecycle: FactLifecycle,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IchimokuPointDto {
    pub time: i64,
    pub value: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IchimokuCloudAreaDto {
    pub start_time: i64,
    pub end_time: i64,
    pub low: String,
    pub high: String,
    pub bullish: bool,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct IchimokuAreaDto {
    pub tenkan: Vec<IchimokuPointDto>,
    pub kijun: Vec<IchimokuPointDto>,
    pub senkou_a: Vec<IchimokuPointDto>,
    pub senkou_b: Vec<IchimokuPointDto>,
    pub chikou: Vec<IchimokuPointDto>,
    pub cloud: Vec<IchimokuCloudAreaDto>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FibonacciLevelDto {
    pub ratio: String,
    pub price: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct FibonacciAreaDto {
    pub direction: &'static str,
    pub start_time: i64,
    pub high: String,
    pub low: String,
    pub levels: Vec<FibonacciLevelDto>,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PivotLevelDto {
    pub label: &'static str,
    pub price: String,
}

#[derive(Clone, Debug, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct PivotPointsAreaDto {
    pub day_start: i64,
    pub levels: Vec<PivotLevelDto>,
}

pub fn detect_chart_areas(
    symbol: &Symbol,
    timeframe: Timeframe,
    candles: &[Candle],
    daily_candles: &[Candle],
    limit: usize,
) -> Result<ChartAreasDto, String> {
    let limit = limit.min(100);
    let mut dto = ChartAreasDto {
        symbol: symbol.clone(),
        timeframe,
        fair_value_gaps: Vec::new(),
        liquidity_pools: Vec::new(),
        liquidity_sweeps: Vec::new(),
        structure_events: Vec::new(),
        rsi_divergences: Vec::new(),
        session_ranges: Vec::new(),
        candlestick_patterns: Vec::new(),
        supply_demand_zones: Vec::new(),
        ichimoku: None,
        fibonacci: None,
        pivot_points: None,
    };
    if candles.is_empty() || limit == 0 {
        return Ok(dto);
    }
    let structure = detect_structure(
        candles,
        SwingParameters {
            left_bars: SWING_LEFT_BARS,
            right_bars: SWING_RIGHT_BARS,
        },
        ALGORITHM_VERSION,
        PARAMETER_VERSION,
    )
    .map_err(|error| error.to_string())?;
    let closes: Vec<Decimal> = candles.iter().map(|candle| candle.close).collect();
    let atr_output = calculate_atr(candles, ATR_PERIOD).map_err(|error| error.to_string())?;
    let latest_atr = atr_output
        .values
        .iter()
        .rev()
        .find_map(|value| *value)
        .unwrap_or(Decimal::ZERO);

    let mut gaps = detect_fair_value_gaps(
        candles,
        Decimal::new(MIN_FVG_SIZE.0, MIN_FVG_SIZE.1),
        None,
        ALGORITHM_VERSION,
        PARAMETER_VERSION,
    )
    .map_err(|error| error.to_string())?
    .into_iter()
    .filter(|gap| gap.lifecycle != FactLifecycle::Filled)
    .collect::<Vec<_>>();
    gaps.sort_by_key(|gap| (gap.id.confirmed_at, gap.id.ordinal));
    dto.fair_value_gaps = gaps
        .into_iter()
        .rev()
        .take(limit.min(40))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|gap| FairValueGapAreaDto {
            id: format!("fvg-{}-{}", gap.id.confirmed_at, gap.id.ordinal),
            direction: gap.direction,
            low: gap.low.to_string(),
            high: gap.high.to_string(),
            start_time: gap.formation_open_times[0],
            confirmed_at: gap.id.confirmed_at,
            lifecycle: gap.lifecycle,
            related_displacement: gap.related_displacement_id.is_some(),
        })
        .collect();

    let pool_tolerance = crate::runtime::facts::liquidity_pool_tolerance(latest_atr);
    let sweep_tolerance = crate::runtime::facts::liquidity_sweep_tolerance(latest_atr);
    let mut pools = detect_liquidity_pools(
        &structure.swings,
        pool_tolerance,
        ALGORITHM_VERSION,
        PARAMETER_VERSION,
    )
    .map_err(|error| error.to_string())?;
    for pool in &mut pools {
        pool.lifecycle = pool_lifecycle(pool, candles, sweep_tolerance);
    }
    let sweeps = detect_liquidity_sweeps(
        &pools,
        candles,
        sweep_tolerance,
        ALGORITHM_VERSION,
        PARAMETER_VERSION,
    )
    .map_err(|error| error.to_string())?;
    let mut active_pools = pools
        .iter()
        .filter(|pool| pool.lifecycle == FactLifecycle::Confirmed)
        .collect::<Vec<_>>();
    active_pools.sort_by_key(|pool| (pool.id.confirmed_at, pool.id.ordinal));
    dto.liquidity_pools = active_pools
        .into_iter()
        .rev()
        .take(limit.min(30))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|pool| LiquidityPoolAreaDto {
            id: format!("pool-{}-{}", pool.id.confirmed_at, pool.id.ordinal),
            side: pool.side,
            level: pool.level.to_string(),
            lower_bound: pool.lower_bound.to_string(),
            upper_bound: pool.upper_bound.to_string(),
            confirmed_at: pool.id.confirmed_at,
            lifecycle: pool.lifecycle,
        })
        .collect();

    let mut sweeps = sweeps;
    sweeps.sort_by_key(|sweep| (sweep.id.confirmed_at, sweep.id.ordinal));
    dto.liquidity_sweeps = sweeps
        .into_iter()
        .rev()
        .take(limit.min(30))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|sweep| LiquiditySweepAreaDto {
            id: format!("sweep-{}-{}", sweep.id.confirmed_at, sweep.id.ordinal),
            direction: sweep.direction,
            extreme: sweep.extreme.to_string(),
            sweep_candle_open_time: sweep.sweep_candle_open_time,
            confirmed_at: sweep.id.confirmed_at,
        })
        .collect();

    let swing_prices: HashMap<FactId, Decimal> = structure
        .swings
        .iter()
        .map(|swing| (swing.id.clone(), swing.price))
        .collect();
    let mut events = structure.events.clone();
    events.sort_by_key(|event| (event.id.confirmed_at, event.id.ordinal));
    dto.structure_events = events
        .into_iter()
        .rev()
        .take(limit.min(40))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|event| {
            let level = swing_prices
                .get(&event.broken_swing_id)
                .copied()
                .unwrap_or(event.confirmation_close);
            StructureEventAreaDto {
                id: format!("structure-{}-{}", event.id.confirmed_at, event.id.ordinal),
                kind: match event.kind {
                    analysis_core::StructureEventKind::BreakOfStructure => "BOS",
                    analysis_core::StructureEventKind::ChangeOfCharacter => "CHOCH",
                },
                direction: event.direction,
                level: level.to_string(),
                confirmation_close: event.confirmation_close.to_string(),
                candle_open_time: event.confirmation_candle_open_time,
                confirmed_at: event.id.confirmed_at,
            }
        })
        .collect();

    let rsi = calculate_rsi(&closes, RSI_PERIOD).map_err(|error| error.to_string())?;
    let rsi_version = PrimitiveVersion {
        timeframe,
        primitive: "rsi".to_owned(),
        algorithm_version: ALGORITHM_VERSION.to_owned(),
        parameter_version: PARAMETER_VERSION.to_owned(),
    };
    let pivots =
        crate::runtime::facts::rsi_pivots(candles, &structure.swings, &rsi.values, &rsi_version);
    let divergences = detect_regular_divergence(
        &structure.swings,
        &pivots,
        2,
        20,
        ALGORITHM_VERSION,
        PARAMETER_VERSION,
    )
    .map_err(|error| error.to_string())?;
    let swings_by_id: HashMap<FactId, &ConfirmedSwing> = structure
        .swings
        .iter()
        .map(|swing| (swing.id.clone(), swing))
        .collect();
    let mut divergences = divergences
        .into_iter()
        .filter_map(|divergence| {
            let second = swings_by_id.get(&divergence.second_price_swing_id)?;
            let first = swings_by_id.get(&divergence.first_price_swing_id)?;
            Some((
                divergence,
                first.pivot_open_time,
                second.pivot_open_time,
                second.price,
            ))
        })
        .collect::<Vec<_>>();
    divergences
        .sort_by_key(|(divergence, _, _, _)| (divergence.id.confirmed_at, divergence.id.ordinal));
    dto.rsi_divergences = divergences
        .into_iter()
        .rev()
        .take(limit.min(20))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(
            |(divergence, first_time, second_time, price)| RsiDivergenceAreaDto {
                id: format!(
                    "divergence-{}-{}",
                    divergence.id.confirmed_at, divergence.id.ordinal
                ),
                kind: match divergence.kind {
                    DivergenceKind::RegularBullish => "BULLISH",
                    DivergenceKind::RegularBearish => "BEARISH",
                },
                price: price.to_string(),
                first_time,
                second_time,
                confirmed_at: divergence.id.confirmed_at,
            },
        )
        .collect();

    let mut session_ranges = Vec::new();
    for (session, parameters) in [
        ("ASIA", SessionRangeParameters::ASIA),
        ("LONDON", SessionRangeParameters::LONDON),
        ("US", SessionRangeParameters::US),
    ] {
        for (_index, range) in detect_session_ranges(candles, &atr_output.values, parameters)
            .map_err(|error| error.to_string())?
        {
            session_ranges.push((session, range));
        }
    }
    session_ranges.sort_by_key(|(session, range)| (range.window_start, *session));
    dto.session_ranges = session_ranges
        .into_iter()
        .rev()
        .take(limit.min(21))
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .map(|(session, range)| SessionRangeAreaDto {
            id: format!(
                "session-range-{}-{}",
                session.to_ascii_lowercase(),
                range.session_day
            ),
            session,
            start_time: range.window_start,
            end_time: range.window_end,
            high: range.high.to_string(),
            low: range.low.to_string(),
            normalized_width: range.normalized_width.map(|value| value.to_string()),
            complete: range.is_complete(),
        })
        .collect();
    dto.candlestick_patterns = candlestick_patterns(candles, limit.min(20));
    dto.supply_demand_zones = supply_demand_zones(candles, &atr_output.values, limit.min(30));
    dto.ichimoku = ichimoku(candles);
    dto.fibonacci = fibonacci(&structure.swings);
    dto.pivot_points = pivot_points(daily_candles);
    Ok(dto)
}

fn candlestick_patterns(candles: &[Candle], limit: usize) -> Vec<CandlestickPatternAreaDto> {
    if limit == 0 {
        return Vec::new();
    }
    let mut patterns = Vec::new();
    for index in 1..candles.len() {
        let candle = &candles[index];
        let previous = &candles[index - 1];
        let range = candle.high - candle.low;
        if range <= Decimal::ZERO {
            continue;
        }
        let body = (candle.close - candle.open).abs();
        let upper = candle.high - candle.open.max(candle.close);
        let lower = candle.open.min(candle.close) - candle.low;
        let previous_body = (previous.close - previous.open).abs();
        let (kind, direction) = if previous.close < previous.open
            && candle.close > candle.open
            && candle.open <= previous.close
            && candle.close >= previous.open
            && body >= previous_body
        {
            ("BULLISH_ENGULFING", "BULLISH")
        } else if previous.close > previous.open
            && candle.close < candle.open
            && candle.open >= previous.close
            && candle.close <= previous.open
            && body >= previous_body
        {
            ("BEARISH_ENGULFING", "BEARISH")
        } else if body <= range * Decimal::new(1, 1) {
            ("DOJI", "NEUTRAL")
        } else if lower >= body * Decimal::TWO && upper <= body * Decimal::new(5, 1) {
            ("HAMMER", "BULLISH")
        } else if upper >= body * Decimal::TWO && lower <= body * Decimal::new(5, 1) {
            ("SHOOTING_STAR", "BEARISH")
        } else {
            continue;
        };
        patterns.push(CandlestickPatternAreaDto {
            id: format!("pattern-{}-{}", candle.open_time, kind),
            kind,
            direction,
            open_time: candle.open_time,
            confirmed_at: candle.close_time,
            high: candle.high.to_string(),
            low: candle.low.to_string(),
            close: candle.close.to_string(),
        });
    }
    patterns
        .into_iter()
        .rev()
        .take(limit)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect()
}

fn supply_demand_zones(
    candles: &[Candle],
    atr_values: &[Option<Decimal>],
    limit: usize,
) -> Vec<SupplyDemandZoneAreaDto> {
    if limit == 0 || candles.len() < 2 {
        return Vec::new();
    }
    let min_body = Decimal::new(SD_MIN_BODY_ATR.0, SD_MIN_BODY_ATR.1);
    let min_range = Decimal::new(SD_MIN_RANGE_ATR.0, SD_MIN_RANGE_ATR.1);
    let max_base_range = Decimal::new(SD_MAX_BASE_RANGE_ATR.0, SD_MAX_BASE_RANGE_ATR.1);
    let mut zones = Vec::new();
    for index in 1..candles.len() {
        let Some(atr) = atr_values.get(index).copied().flatten() else {
            continue;
        };
        if atr <= Decimal::ZERO {
            continue;
        }
        let candle = &candles[index];
        let body = (candle.close - candle.open).abs();
        let range = candle.high - candle.low;
        if body <= Decimal::ZERO || body < atr * min_body || range < atr * min_range {
            continue;
        }
        let kind = if candle.close > candle.open {
            "DEMAND"
        } else {
            "SUPPLY"
        };
        let base = &candles[index - 1];
        let base_range = base.high - base.low;
        if base_range <= Decimal::ZERO || base_range > atr * max_base_range {
            continue;
        }
        let lifecycle = supply_demand_lifecycle(kind, base.low, base.high, &candles[index + 1..]);
        if lifecycle == FactLifecycle::Filled {
            continue;
        }
        zones.push(SupplyDemandZoneAreaDto {
            id: format!("sd-{}-{kind}", base.open_time),
            kind,
            low: base.low.to_string(),
            high: base.high.to_string(),
            start_time: base.open_time,
            confirmed_at: candle.close_time,
            lifecycle,
        });
    }
    zones
        .into_iter()
        .rev()
        .take(limit)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect()
}

fn supply_demand_lifecycle(
    kind: &str,
    low: Decimal,
    high: Decimal,
    future: &[Candle],
) -> FactLifecycle {
    let mut lifecycle = FactLifecycle::Confirmed;
    for candle in future {
        if kind == "DEMAND" {
            if candle.low <= low {
                return FactLifecycle::Filled;
            }
            if candle.low < high {
                lifecycle = FactLifecycle::PartiallyFilled;
            }
        } else {
            if candle.high >= high {
                return FactLifecycle::Filled;
            }
            if candle.high > low {
                lifecycle = FactLifecycle::PartiallyFilled;
            }
        }
    }
    lifecycle
}

fn period_extremes(candles: &[Candle], index: usize, period: usize) -> Option<(Decimal, Decimal)> {
    let start = index.checked_add(1)?.checked_sub(period)?;
    let slice = candles.get(start..=index)?;
    let high = slice.iter().map(|candle| candle.high).max()?;
    let low = slice.iter().map(|candle| candle.low).min()?;
    Some((high, low))
}

fn ichimoku(candles: &[Candle]) -> Option<IchimokuAreaDto> {
    if candles.len() < 52 {
        return None;
    }
    let mut tenkan = vec![None; candles.len()];
    let mut kijun = vec![None; candles.len()];
    let mut span_a = vec![None; candles.len()];
    let mut span_b = vec![None; candles.len()];
    let mut chikou = vec![None; candles.len()];
    for index in 0..candles.len() {
        if let Some((high, low)) = period_extremes(candles, index, 9) {
            tenkan[index] = Some((high + low) / Decimal::TWO);
        }
        if let Some((high, low)) = period_extremes(candles, index, 26) {
            kijun[index] = Some((high + low) / Decimal::TWO);
        }
        if let Some((high, low)) = period_extremes(candles, index, 52) {
            span_b[index] = Some((high + low) / Decimal::TWO);
        }
        if let (Some(tenkan_value), Some(kijun_value)) = (tenkan[index], kijun[index]) {
            let shifted = index.checked_add(26)?;
            if shifted < candles.len() {
                span_a[shifted] = Some((tenkan_value + kijun_value) / Decimal::TWO);
            }
        }
        let shifted_b = index.checked_add(26)?;
        if shifted_b < candles.len() {
            span_b[shifted_b] = span_b[index];
        }
        if let Some(lagged) = candles.get(index.checked_add(26)?) {
            chikou[index] = Some(lagged.close);
        }
    }
    // span_b was overwritten above with shifted values after computing raw values.
    // Recompute raw span B cleanly so the shifted series is correct.
    span_b.fill(None);
    for index in 0..candles.len() {
        if let Some((high, low)) = period_extremes(candles, index, 52) {
            let value = (high + low) / Decimal::TWO;
            if let Some(shifted) = index
                .checked_add(26)
                .filter(|shifted| *shifted < candles.len())
            {
                span_b[shifted] = Some(value);
            }
        }
    }
    let points = |values: &[Option<Decimal>]| -> Vec<IchimokuPointDto> {
        values
            .iter()
            .enumerate()
            .filter_map(|(index, value)| {
                Some(IchimokuPointDto {
                    time: candles[index].open_time,
                    value: (*value)?.to_string(),
                })
            })
            .rev()
            .take(200)
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .collect()
    };
    let tenkan = points(&tenkan);
    let kijun = points(&kijun);
    let senkou_a = points(&span_a);
    let senkou_b = points(&span_b);
    let chikou = points(&chikou);
    let cloud = (0..candles.len())
        .filter_map(|index| {
            let a = span_a[index]?;
            let b = span_b[index]?;
            let end_time = candles
                .get(index + 1)
                .map(|candle| candle.open_time)
                .unwrap_or_else(|| {
                    candles[index]
                        .open_time
                        .saturating_add(candles[index].timeframe.duration_ms())
                });
            Some(IchimokuCloudAreaDto {
                start_time: candles[index].open_time,
                end_time,
                low: a.min(b).to_string(),
                high: a.max(b).to_string(),
                bullish: a >= b,
            })
        })
        .rev()
        .take(80)
        .collect::<Vec<_>>()
        .into_iter()
        .rev()
        .collect();
    Some(IchimokuAreaDto {
        tenkan,
        kijun,
        senkou_a,
        senkou_b,
        chikou,
        cloud,
    })
}

fn fibonacci(swings: &[ConfirmedSwing]) -> Option<FibonacciAreaDto> {
    let latest_high = swings
        .iter()
        .filter(|swing| swing.kind == SwingKind::High)
        .max_by_key(|swing| swing.confirmed_at)?;
    let latest_low = swings
        .iter()
        .filter(|swing| swing.kind == SwingKind::Low)
        .max_by_key(|swing| swing.confirmed_at)?;
    let (high, low, direction, start_time) = if latest_high.price > latest_low.price {
        let (high, low, direction, first) = if latest_high.confirmed_at >= latest_low.confirmed_at {
            (
                latest_high.price,
                latest_low.price,
                "BULLISH",
                latest_low.pivot_open_time,
            )
        } else {
            (
                latest_high.price,
                latest_low.price,
                "BEARISH",
                latest_high.pivot_open_time,
            )
        };
        (high, low, direction, first)
    } else {
        return None;
    };
    let range = high - low;
    if range <= Decimal::ZERO {
        return None;
    }
    let ratios = [
        ("0", Decimal::ZERO),
        ("0.236", Decimal::new(236, 3)),
        ("0.382", Decimal::new(382, 3)),
        ("0.5", Decimal::new(5, 1)),
        ("0.618", Decimal::new(618, 3)),
        ("0.786", Decimal::new(786, 3)),
        ("1", Decimal::ONE),
    ];
    let levels = ratios
        .into_iter()
        .map(|(ratio_label, ratio)| {
            let price = if direction == "BULLISH" {
                high - range * ratio
            } else {
                low + range * ratio
            };
            FibonacciLevelDto {
                ratio: ratio_label.to_owned(),
                price: price.round_dp(6).normalize().to_string(),
            }
        })
        .collect();
    Some(FibonacciAreaDto {
        direction,
        start_time,
        high: high.to_string(),
        low: low.to_string(),
        levels,
    })
}

fn pivot_points(daily_candles: &[Candle]) -> Option<PivotPointsAreaDto> {
    let day = daily_candles.last()?;
    let (high, low, close) = (day.high, day.low, day.close);
    let pivot = (high + low + close) / Decimal::from(3);
    let r1 = pivot * Decimal::TWO - low;
    let s1 = pivot * Decimal::TWO - high;
    let r2 = pivot + (high - low);
    let s2 = pivot - (high - low);
    let r3 = high + Decimal::TWO * (pivot - low);
    let s3 = low - Decimal::TWO * (high - pivot);
    let levels = [
        ("S3", s3),
        ("S2", s2),
        ("S1", s1),
        ("P", pivot),
        ("R1", r1),
        ("R2", r2),
        ("R3", r3),
    ]
    .into_iter()
    .map(|(label, price)| PivotLevelDto {
        label,
        price: price.round_dp(6).normalize().to_string(),
    })
    .collect();
    Some(PivotPointsAreaDto {
        day_start: day.open_time,
        levels,
    })
}

#[cfg(test)]
mod tests {
    use super::detect_chart_areas;
    use analysis_domain::FactLifecycle;
    use market_domain::{Candle, Symbol, Timeframe};
    use rust_decimal::Decimal;

    fn sd_candle(open_time: i64, open: i64, high: i64, low: i64, close: i64) -> Candle {
        Candle::new(
            Symbol::new("XAUUSD").unwrap(),
            Timeframe::M15,
            open_time,
            open_time + 899_999,
            Decimal::new(open, 2),
            Decimal::new(high, 2),
            Decimal::new(low, 2),
            Decimal::new(close, 2),
        )
        .unwrap()
    }

    fn zone_fixture(future_low: i64) -> Vec<Candle> {
        let start = 1_791_158_400_000;
        let mut candles: Vec<_> = (0..16)
            .map(|index| sd_candle(start + index * 900_000, 10_000, 10_050, 9_950, 10_000))
            .collect();
        candles.push(sd_candle(
            start + 16 * 900_000,
            10_000,
            10_040,
            9_980,
            10_010,
        ));
        candles.push(sd_candle(
            start + 17 * 900_000,
            10_010,
            105_000,
            10_000,
            104_800,
        ));
        for offset in 0..3 {
            candles.push(sd_candle(
                start + (18 + offset) * 900_000,
                104_500,
                105_000,
                future_low,
                104_500,
            ));
        }
        candles
    }

    fn candle(open_time: i64, index: i64) -> Candle {
        let wave = (index % 8) - 4;
        let base = 3_500 + wave * 4 + (index / 8) * 2;
        let open = Decimal::new(base, 0);
        let close = Decimal::new(base + if index % 2 == 0 { 6 } else { -5 }, 0);
        let high = open.max(close) + Decimal::new(5, 0);
        let low = open.min(close) - Decimal::new(5, 0);
        Candle::new(
            Symbol::new("XAUUSD").unwrap(),
            Timeframe::M30,
            open_time,
            open_time + 1_799_999,
            open,
            high,
            low,
            close,
        )
        .unwrap()
    }

    #[test]
    fn detects_session_range_and_returns_serializable_areas() {
        let day = 86_400_000_i64 * 20_000;
        let candles: Vec<_> = (0..48)
            .map(|index| candle(day + index * 1_800_000, index))
            .collect();
        let areas = detect_chart_areas(
            &Symbol::new("XAUUSD").unwrap(),
            Timeframe::M30,
            &candles,
            &[],
            30,
        )
        .unwrap();
        assert_eq!(areas.timeframe, Timeframe::M30);
        assert_eq!(areas.session_ranges.len(), 3);
        assert!(["ASIA", "LONDON", "US"].iter().all(|session| {
            areas
                .session_ranges
                .iter()
                .any(|range| range.session == *session && range.complete)
        }));
        serde_json::to_value(&areas).unwrap();
    }

    #[test]
    fn detects_active_demand_zone_from_bullish_displacement() {
        let areas = detect_chart_areas(
            &Symbol::new("XAUUSD").unwrap(),
            Timeframe::M15,
            &zone_fixture(104_000),
            &[],
            30,
        )
        .unwrap();
        let zone = areas
            .supply_demand_zones
            .iter()
            .find(|zone| zone.kind == "DEMAND")
            .expect("demand zone");
        assert_eq!(zone.low, Decimal::new(9_980, 2).to_string());
        assert_eq!(zone.high, Decimal::new(10_040, 2).to_string());
        assert_eq!(zone.lifecycle, FactLifecycle::Confirmed);
        let json = serde_json::to_value(&areas).unwrap();
        assert!(!json["supplyDemandZones"].as_array().unwrap().is_empty());
    }

    #[test]
    fn filled_supply_demand_zone_is_not_returned() {
        let areas = detect_chart_areas(
            &Symbol::new("XAUUSD").unwrap(),
            Timeframe::M15,
            &zone_fixture(9_970),
            &[],
            30,
        )
        .unwrap();
        assert!(
            !areas
                .supply_demand_zones
                .iter()
                .any(|zone| zone.kind == "DEMAND")
        );
    }

    #[test]
    fn empty_history_returns_empty_areas() {
        let areas = detect_chart_areas(
            &Symbol::new("XAUUSD").unwrap(),
            Timeframe::M15,
            &[],
            &[],
            30,
        )
        .unwrap();
        assert!(areas.fair_value_gaps.is_empty());
        assert!(areas.session_ranges.is_empty());
    }
}

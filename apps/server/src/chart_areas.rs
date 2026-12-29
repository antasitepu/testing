use analysis_core::{
    ConfirmedSwing, DivergenceKind, FairValueGapDirection, LiquiditySide, SessionRangeParameters,
    SwingParameters, calculate_atr, calculate_rsi, detect_fair_value_gaps, detect_liquidity_pools,
    detect_liquidity_sweeps, detect_regular_divergence, detect_session_ranges, detect_structure,
    pool_lifecycle,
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
    pub start_time: i64,
    pub end_time: i64,
    pub high: String,
    pub low: String,
    pub normalized_width: Option<String>,
    pub complete: bool,
}

pub fn detect_chart_areas(
    symbol: &Symbol,
    timeframe: Timeframe,
    candles: &[Candle],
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

    dto.session_ranges =
        detect_session_ranges(candles, &atr_output.values, SessionRangeParameters::ASIA)
            .map_err(|error| error.to_string())?
            .into_iter()
            .rev()
            .take(limit.min(7))
            .collect::<Vec<_>>()
            .into_iter()
            .rev()
            .map(|(_index, range)| SessionRangeAreaDto {
                id: format!("session-range-{}", range.session_day),
                start_time: range.window_start,
                end_time: range.window_end,
                high: range.high.to_string(),
                low: range.low.to_string(),
                normalized_width: range.normalized_width.map(|value| value.to_string()),
                complete: range.is_complete(),
            })
            .collect();
    Ok(dto)
}

#[cfg(test)]
mod tests {
    use super::detect_chart_areas;
    use market_domain::{Candle, Symbol, Timeframe};
    use rust_decimal::Decimal;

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
            30,
        )
        .unwrap();
        assert_eq!(areas.timeframe, Timeframe::M30);
        assert_eq!(areas.session_ranges.len(), 1);
        assert!(areas.session_ranges[0].complete);
        serde_json::to_value(&areas).unwrap();
    }

    #[test]
    fn empty_history_returns_empty_areas() {
        let areas =
            detect_chart_areas(&Symbol::new("XAUUSD").unwrap(), Timeframe::M15, &[], 30).unwrap();
        assert!(areas.fair_value_gaps.is_empty());
        assert!(areas.session_ranges.is_empty());
    }
}

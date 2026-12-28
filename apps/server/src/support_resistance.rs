use analysis_core::{ConfirmedSwing, SwingKind, SwingParameters, calculate_atr, detect_structure};
use market_domain::{Candle, Symbol, Timeframe};
use rust_decimal::Decimal;
use serde::Serialize;

const ALGORITHM_VERSION: &str = "support-resistance-v2";
const PARAMETER_VERSION: &str = "support-resistance-v2-swing2-atr14";
const SWING_LEFT_BARS: usize = 2;
const SWING_RIGHT_BARS: usize = 2;
const ATR_PERIOD: usize = 14;
const CLUSTER_TOLERANCE_ATR: (i64, u32) = (35, 2); // 0.35 ATR
const ZONE_BUFFER_ATR: (i64, u32) = (10, 2); // 0.10 ATR
const CLOSE_BREAK_BUFFER_ATR: (i64, u32) = (10, 2); // 0.10 ATR
const WICK_PIERCE_BUFFER_ATR: (i64, u32) = (50, 2); // 0.50 ATR
const MAX_FLIP_RETEST_BARS: i64 = 200;

#[derive(Clone, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SupportResistanceZoneDto {
    pub zone_id: String,
    pub symbol: Symbol,
    pub timeframe: Timeframe,
    pub kind: SupportResistanceKind,
    pub low: String,
    pub high: String,
    pub level: String,
    pub confirmed_at: i64,
    pub touches: u32,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub flipped_from: Option<SupportResistanceKind>,
    pub source: &'static str,
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum SupportResistanceKind {
    Support,
    Resistance,
}

#[derive(Clone)]
struct ZoneCandidate {
    zone: SupportResistanceZoneDto,
    low: Decimal,
    high: Decimal,
    confirmed_at: i64,
    touches: u32,
    distance_from_price: Decimal,
}

pub fn detect_support_resistance_zones(
    candles: &[Candle],
    limit: usize,
) -> Result<Vec<SupportResistanceZoneDto>, String> {
    if candles.is_empty() || limit == 0 {
        return Ok(Vec::new());
    }
    let atr_output = calculate_atr(candles, ATR_PERIOD).map_err(|error| error.to_string())?;
    let mut atr_values: Vec<Decimal> = atr_output.values.into_iter().flatten().collect();
    if atr_values.is_empty() {
        return Ok(Vec::new());
    }
    atr_values.sort();
    let atr = atr_values[atr_values.len() / 2];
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
    Ok(zones_from_swings(&structure.swings, candles, atr, limit))
}

fn zones_from_swings(
    swings: &[ConfirmedSwing],
    candles: &[Candle],
    atr: Decimal,
    limit: usize,
) -> Vec<SupportResistanceZoneDto> {
    if swings.len() < 2 || limit == 0 {
        return Vec::new();
    }
    let latest_price = latest_close(candles).unwrap_or(Decimal::ZERO);
    let tolerance = atr * decimal(CLUSTER_TOLERANCE_ATR);
    let zone_buffer = atr * decimal(ZONE_BUFFER_ATR);
    let close_buffer = atr * decimal(CLOSE_BREAK_BUFFER_ATR);
    let pierce_buffer = atr * decimal(WICK_PIERCE_BUFFER_ATR);
    let mut candidates = Vec::new();
    for (swing_kind, kind) in [
        (SwingKind::High, SupportResistanceKind::Resistance),
        (SwingKind::Low, SupportResistanceKind::Support),
    ] {
        let matching = swings
            .iter()
            .filter(|swing| swing.kind == swing_kind)
            .collect::<Vec<_>>();
        for group in cluster_by_price(&matching, tolerance) {
            if let Some(candidate) = zone_candidate(
                &group,
                kind,
                candles,
                zone_buffer,
                close_buffer,
                pierce_buffer,
                latest_price,
            ) {
                candidates.push(candidate);
            }
        }
    }
    candidates.sort_by(|left, right| {
        right
            .touches
            .cmp(&left.touches)
            .then_with(|| right.confirmed_at.cmp(&left.confirmed_at))
            .then_with(|| left.distance_from_price.cmp(&right.distance_from_price))
    });
    let mut zones: Vec<ZoneCandidate> = Vec::new();
    for candidate in candidates {
        if zones.iter().any(|existing| overlaps(existing, &candidate)) {
            continue;
        }
        zones.push(candidate);
        if zones.len() >= limit {
            break;
        }
    }
    zones.into_iter().map(|candidate| candidate.zone).collect()
}

#[allow(clippy::too_many_arguments)]
fn zone_candidate(
    group: &[&ConfirmedSwing],
    kind: SupportResistanceKind,
    candles: &[Candle],
    zone_buffer: Decimal,
    close_buffer: Decimal,
    pierce_buffer: Decimal,
    latest_price: Decimal,
) -> Option<ZoneCandidate> {
    let raw_low = group.iter().map(|swing| swing.price).min()?;
    let raw_high = group.iter().map(|swing| swing.price).max()?;
    let confirmed_at = group.iter().map(|swing| swing.confirmed_at).max()?;
    let timeframe = group.first()?.id.timeframe;
    let zone_low = (raw_low - zone_buffer).round_dp(6).normalize();
    let zone_high = (raw_high + zone_buffer).round_dp(6).normalize();
    let break_low = raw_low - close_buffer;
    let break_high = raw_high + close_buffer;
    let pierce_low = raw_low - pierce_buffer;
    let pierce_high = raw_high + pierce_buffer;
    let flip_horizon_ms = timeframe.duration_ms().saturating_mul(MAX_FLIP_RETEST_BARS);
    let mut broken_at = None;
    let mut flipped_at = None;
    for candle in candles
        .iter()
        .filter(|candle| candle.close_time > confirmed_at)
    {
        if let Some(broken_time) = broken_at {
            if candle.close_time.saturating_sub(broken_time) > flip_horizon_ms {
                return None;
            }
            match kind {
                SupportResistanceKind::Resistance => {
                    if candle.close < break_low {
                        return None;
                    }
                    if candle.low <= zone_high
                        && candle.low >= zone_low
                        && candle.close >= zone_high
                    {
                        flipped_at = Some(candle.close_time);
                        break;
                    }
                }
                SupportResistanceKind::Support => {
                    if candle.close > break_high {
                        return None;
                    }
                    if candle.high >= zone_low
                        && candle.high <= zone_high
                        && candle.close <= zone_low
                    {
                        flipped_at = Some(candle.close_time);
                        break;
                    }
                }
            }
        } else {
            match kind {
                SupportResistanceKind::Resistance => {
                    if candle.close > break_high {
                        broken_at = Some(candle.close_time);
                    } else if candle.high > pierce_high {
                        return None;
                    }
                }
                SupportResistanceKind::Support => {
                    if candle.close < break_low {
                        broken_at = Some(candle.close_time);
                    } else if candle.low < pierce_low {
                        return None;
                    }
                }
            }
        }
    }
    let (final_kind, flipped_from, final_confirmed_at, touches) =
        if let Some(flipped_at) = flipped_at {
            let flipped_kind = match kind {
                SupportResistanceKind::Support => SupportResistanceKind::Resistance,
                SupportResistanceKind::Resistance => SupportResistanceKind::Support,
            };
            let touches = u32::try_from(group.len()).ok()?.saturating_add(1);
            (flipped_kind, Some(kind), flipped_at, touches)
        } else if broken_at.is_some() {
            return None;
        } else {
            (kind, None, confirmed_at, u32::try_from(group.len()).ok()?)
        };
    let low = zone_low;
    let high = zone_high;
    let level = ((raw_low + raw_high) / Decimal::TWO)
        .round_dp(6)
        .normalize();
    let first_pivot = group.iter().map(|swing| swing.pivot_open_time).min()?;
    let symbol = group.first()?.id.symbol.clone();
    let kind_label = match final_kind {
        SupportResistanceKind::Support => "support",
        SupportResistanceKind::Resistance => "resistance",
    };
    let zone = SupportResistanceZoneDto {
        zone_id: format!(
            "sr-{}-{}-{}-{}",
            timeframe.as_str(),
            kind_label,
            final_confirmed_at,
            first_pivot
        ),
        symbol,
        timeframe,
        kind: final_kind,
        low: low.to_string(),
        high: high.to_string(),
        level: level.to_string(),
        confirmed_at: final_confirmed_at,
        touches,
        flipped_from,
        source: "SWING_CLUSTER",
    };
    let distance_from_price = (level - latest_price).abs();
    Some(ZoneCandidate {
        zone,
        low,
        high,
        confirmed_at: final_confirmed_at,
        touches,
        distance_from_price,
    })
}

fn cluster_by_price<'a>(
    swings: &[&'a ConfirmedSwing],
    tolerance: Decimal,
) -> Vec<Vec<&'a ConfirmedSwing>> {
    let mut sorted = swings.to_vec();
    sorted.sort_by(|left, right| {
        left.price
            .cmp(&right.price)
            .then_with(|| left.pivot_open_time.cmp(&right.pivot_open_time))
            .then_with(|| left.id.ordinal.cmp(&right.id.ordinal))
    });
    let mut groups = Vec::new();
    let mut start = 0;
    while start < sorted.len() {
        let mut end = start + 1;
        let mut lower = sorted[start].price;
        let mut upper = sorted[start].price;
        while end < sorted.len() {
            let next_lower = lower.min(sorted[end].price);
            let next_upper = upper.max(sorted[end].price);
            if next_upper - next_lower > tolerance {
                break;
            }
            lower = next_lower;
            upper = next_upper;
            end += 1;
        }
        if end - start >= 2 {
            groups.push(sorted[start..end].to_vec());
        }
        start = end;
    }
    groups
}

fn overlaps(left: &ZoneCandidate, right: &ZoneCandidate) -> bool {
    left.zone.kind == right.zone.kind && right.low <= left.high && left.low <= right.high
}

fn decimal((scale_value, scale): (i64, u32)) -> Decimal {
    Decimal::new(scale_value, scale)
}

pub fn latest_close(candles: &[Candle]) -> Option<Decimal> {
    candles
        .iter()
        .max_by_key(|candle| candle.close_time)
        .map(|candle| candle.close)
}

#[cfg(test)]
mod tests {
    use super::*;
    use analysis_domain::{FactId, FactKind};
    use market_domain::Symbol;

    fn symbol() -> Symbol {
        Symbol::new("XAUUSD").unwrap()
    }

    fn swing(
        kind: SwingKind,
        price: i64,
        pivot_open_time: i64,
        confirmed_at: i64,
        ordinal: u32,
    ) -> ConfirmedSwing {
        ConfirmedSwing {
            id: FactId {
                symbol: symbol(),
                timeframe: Timeframe::M15,
                kind: match kind {
                    SwingKind::High => FactKind::SwingHigh,
                    SwingKind::Low => FactKind::SwingLow,
                },
                confirmed_at,
                ordinal,
                algorithm_version: ALGORITHM_VERSION.to_owned(),
                parameter_version: PARAMETER_VERSION.to_owned(),
            },
            kind,
            label: None,
            price: Decimal::new(price, 0),
            pivot_open_time,
            confirmed_at,
            source_start_time: pivot_open_time,
            source_end_time: confirmed_at,
        }
    }

    fn candle(open_time: i64, low: i64, high: i64, close: i64) -> Candle {
        candle_decimal(
            open_time,
            Decimal::new(low, 0),
            Decimal::new(high, 0),
            Decimal::new(close, 0),
        )
    }

    fn candle_decimal(open_time: i64, low: Decimal, high: Decimal, close: Decimal) -> Candle {
        Candle::new(
            symbol(),
            Timeframe::M15,
            open_time,
            open_time + 899_999,
            close,
            high,
            low,
            close,
        )
        .unwrap()
    }

    #[test]
    fn clusters_swings_by_price_even_when_other_swings_interleave_in_time() {
        let swings = vec![
            swing(SwingKind::Low, 100, 1_000, 900_000, 0),
            swing(SwingKind::Low, 50, 2_000, 1_800_000, 1),
            swing(SwingKind::Low, 100, 3_000, 2_700_000, 2),
        ];
        let zones = zones_from_swings(
            &swings,
            &[candle_decimal(
                3_600_000,
                Decimal::new(996, 1),
                Decimal::new(101, 0),
                Decimal::new(100, 0),
            )],
            Decimal::new(1, 0),
            10,
        );

        assert_eq!(zones.len(), 1);
        assert_eq!(zones[0].kind, SupportResistanceKind::Support);
        assert_eq!(zones[0].touches, 2);
        assert_eq!(zones[0].low, "99.9");
        assert_eq!(zones[0].high, "100.1");
        assert_eq!(zones[0].confirmed_at, 2_700_000);
        assert_eq!(zones[0].source, "SWING_CLUSTER");
    }

    #[test]
    fn atr_tolerance_controls_whether_swings_share_a_zone() {
        let swings = vec![
            swing(SwingKind::Low, 100, 1_000, 900_000, 0),
            swing(SwingKind::Low, 101, 2_000, 1_800_000, 1),
        ];
        let candles = [candle(3_600_000, 100, 120, 100)];

        assert_eq!(
            zones_from_swings(&swings, &candles, Decimal::new(3, 0), 10).len(),
            1
        );
        assert_eq!(
            zones_from_swings(&swings, &candles, Decimal::new(2, 0), 10).len(),
            0
        );
    }

    #[test]
    fn small_wick_pierce_survives_but_close_or_deep_pierce_invalidates_zone() {
        let swings = vec![
            swing(SwingKind::Low, 100, 1_000, 900_000, 0),
            swing(SwingKind::Low, 100, 2_000, 1_800_000, 1),
        ];
        let small_pierce = [candle_decimal(
            3_600_000,
            Decimal::new(996, 1),
            Decimal::new(101, 0),
            Decimal::new(100, 0),
        )];
        let close_break = [candle_decimal(
            3_600_000,
            Decimal::new(997, 1),
            Decimal::new(101, 0),
            Decimal::new(998, 1),
        )];
        let deep_pierce = [candle_decimal(
            3_600_000,
            Decimal::new(994, 1),
            Decimal::new(101, 0),
            Decimal::new(100, 0),
        )];

        assert_eq!(
            zones_from_swings(&swings, &small_pierce, Decimal::new(1, 0), 10).len(),
            1
        );
        assert_eq!(
            zones_from_swings(&swings, &close_break, Decimal::new(1, 0), 10).len(),
            0
        );
        assert_eq!(
            zones_from_swings(&swings, &deep_pierce, Decimal::new(1, 0), 10).len(),
            0
        );
    }

    #[test]
    fn ranks_by_touch_count_then_recency_and_deduplicates_overlaps() {
        let swings = vec![
            swing(SwingKind::Low, 100, 1_000, 900_000, 0),
            swing(SwingKind::Low, 100, 2_000, 1_800_000, 1),
            swing(SwingKind::Low, 100, 3_000, 2_700_000, 2),
            swing(SwingKind::Low, 200, 4_000, 3_600_000, 3),
            swing(SwingKind::Low, 200, 5_000, 4_500_000, 4),
            swing(SwingKind::Low, 100, 6_000, 5_400_000, 5),
        ];
        let candles = [candle(6_000_000, 200, 250, 200)];
        let zones = zones_from_swings(&swings, &candles, Decimal::new(1, 0), 10);

        assert_eq!(
            zones
                .iter()
                .map(|zone| (zone.touches, zone.low.as_str()))
                .collect::<Vec<_>>(),
            vec![(4, "99.9"), (2, "199.9")]
        );
    }

    #[test]
    fn resistance_flips_to_support_after_break_and_retest() {
        let swings = vec![
            swing(SwingKind::High, 100, 1_000, 900_000, 0),
            swing(SwingKind::High, 100, 2_000, 1_800_000, 1),
        ];
        let candles = [
            candle_decimal(
                3_600_000,
                Decimal::new(100, 0),
                Decimal::new(102, 0),
                Decimal::new(101, 0),
            ),
            candle_decimal(
                4_500_000,
                Decimal::new(100, 0),
                Decimal::new(101, 0),
                Decimal::new(1005, 1),
            ),
        ];
        let zones = zones_from_swings(&swings, &candles, Decimal::new(1, 0), 10);

        assert_eq!(zones.len(), 1);
        assert_eq!(zones[0].kind, SupportResistanceKind::Support);
        assert_eq!(
            zones[0].flipped_from,
            Some(SupportResistanceKind::Resistance)
        );
        assert_eq!(zones[0].touches, 3);
        assert_eq!(zones[0].confirmed_at, 5_399_999);
    }

    #[test]
    fn support_flips_to_resistance_after_break_and_retest() {
        let swings = vec![
            swing(SwingKind::Low, 100, 1_000, 900_000, 0),
            swing(SwingKind::Low, 100, 2_000, 1_800_000, 1),
        ];
        let candles = [
            candle_decimal(
                3_600_000,
                Decimal::new(98, 1),
                Decimal::new(100, 0),
                Decimal::new(99, 0),
            ),
            candle_decimal(
                4_500_000,
                Decimal::new(99, 0),
                Decimal::new(100, 0),
                Decimal::new(995, 1),
            ),
        ];
        let zones = zones_from_swings(&swings, &candles, Decimal::new(1, 0), 10);

        assert_eq!(zones.len(), 1);
        assert_eq!(zones[0].kind, SupportResistanceKind::Resistance);
        assert_eq!(zones[0].flipped_from, Some(SupportResistanceKind::Support));
        assert_eq!(zones[0].touches, 3);
    }

    #[test]
    fn broken_zone_without_a_retest_or_failed_flip_is_removed() {
        let resistance = vec![
            swing(SwingKind::High, 100, 1_000, 900_000, 0),
            swing(SwingKind::High, 100, 2_000, 1_800_000, 1),
        ];
        let break_only = [candle_decimal(
            3_600_000,
            Decimal::new(100, 0),
            Decimal::new(102, 0),
            Decimal::new(101, 0),
        )];
        assert!(zones_from_swings(&resistance, &break_only, Decimal::new(1, 0), 10).is_empty());

        let failed_break = [
            candle_decimal(
                3_600_000,
                Decimal::new(100, 0),
                Decimal::new(102, 0),
                Decimal::new(101, 0),
            ),
            candle_decimal(
                4_500_000,
                Decimal::new(99, 1),
                Decimal::new(100, 0),
                Decimal::new(998, 1),
            ),
        ];
        assert!(zones_from_swings(&resistance, &failed_break, Decimal::new(1, 0), 10).is_empty());
    }

    #[test]
    fn empty_short_or_limit_zero_inputs_return_no_zones() {
        assert!(detect_support_resistance_zones(&[], 10).unwrap().is_empty());
        assert!(
            detect_support_resistance_zones(&[candle(0, 100, 101, 100)], 10)
                .unwrap()
                .is_empty()
        );
        assert!(
            detect_support_resistance_zones(
                &[candle(0, 100, 101, 100), candle(900_000, 100, 101, 100)],
                0
            )
            .unwrap()
            .is_empty()
        );
    }
}

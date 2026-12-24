use chrono::{DateTime, SecondsFormat, Utc};
use market_domain::{Candle, Symbol, Timeframe};
use rust_decimal::Decimal;
use serde::Deserialize;
use serde_json::Value;
use std::str::FromStr;

pub(crate) const SESSION_MARKET: &str = "COMMODITY";

#[derive(Debug, Deserialize)]
pub(crate) struct DiscoveryPayload {
    pub access_point: String,
}

#[derive(Debug, Deserialize)]
pub(crate) struct InstrumentConditionPayload {
    pub instrument: String,
    pub point_digits: i32,
    #[serde(default)]
    pub trade_mode: String,
    #[serde(default)]
    pub trade_sessions: Vec<InstrumentSessionPayload>,
}

#[derive(Debug, Deserialize)]
pub(crate) struct InstrumentSessionPayload {
    #[serde(default)]
    pub trade_mode: String,
    #[serde(default)]
    pub week_start_time: Option<String>,
    #[serde(default)]
    pub week_end_time: Option<String>,
}

#[derive(Debug, Clone, Copy, Eq, PartialEq)]
pub(crate) struct WeekTime {
    pub day_index: i64,
    pub second_of_day: i64,
}

#[derive(Debug, Deserialize)]
pub(crate) struct ErrorPayload {
    pub code: Option<i64>,
    pub error_message: Option<String>,
    pub description: Option<String>,
}

pub(crate) fn parse_json<T: serde::de::DeserializeOwned>(
    endpoint: &'static str,
    body: &[u8],
) -> Result<T, crate::ExnessError> {
    serde_json::from_slice(body)
        .map_err(|error| crate::ExnessError::invalid(endpoint, format!("malformed JSON: {error}")))
}

pub(crate) fn parse_timestamp_ms(raw: &str) -> Result<i64, String> {
    DateTime::parse_from_rfc3339(raw)
        .map(|value| value.timestamp_millis())
        .map_err(|error| format!("invalid timestamp {raw}: {error}"))
}

pub(crate) fn format_utc_seconds(ms: i64) -> Result<String, String> {
    DateTime::<Utc>::from_timestamp_millis(ms)
        .map(|value| value.to_rfc3339_opts(SecondsFormat::Secs, false))
        .ok_or_else(|| format!("timestamp out of range: {ms}"))
}

pub(crate) fn align_down(ms: i64, duration_ms: i64) -> i64 {
    ms - ms.rem_euclid(duration_ms)
}

pub(crate) fn decimal_from_json(value: &Value, field: &str) -> Result<Decimal, String> {
    match value {
        Value::Number(number) => Decimal::from_str(&number.to_string())
            .map_err(|error| format!("{field}: invalid decimal: {error}")),
        Value::String(text) => {
            Decimal::from_str(text).map_err(|error| format!("{field}: invalid decimal: {error}"))
        }
        _ => Err(format!("{field}: expected a number")),
    }
}

pub(crate) fn rounded_price(value: &Value, field: &str, digits: u32) -> Result<Decimal, String> {
    let decimal = decimal_from_json(value, field)?;
    if decimal <= Decimal::ZERO {
        return Err(format!("{field}: price must be positive"));
    }
    Ok(decimal.round_dp(digits))
}

pub(crate) fn parse_candles(
    body: &Value,
    symbol: &Symbol,
    timeframe: Timeframe,
    price_digits: u32,
) -> Result<Vec<Candle>, String> {
    let rows = body
        .get("candles")
        .and_then(Value::as_array)
        .ok_or_else(|| "candles array is missing".to_owned())?;
    let duration = timeframe.duration_ms();
    let mut candles = Vec::with_capacity(rows.len());
    for (index, row) in rows.iter().enumerate() {
        let object = row
            .as_object()
            .ok_or_else(|| format!("row {index} is not an object"))?;
        let time = object
            .get("time")
            .and_then(Value::as_str)
            .ok_or_else(|| format!("row {index} time is missing"))?;
        let open_time =
            parse_timestamp_ms(time).map_err(|error| format!("row {index}: {error}"))?;
        let close_time = open_time
            .checked_add(duration - 1)
            .ok_or_else(|| format!("row {index}: close time overflow"))?;
        let field = |name: &str| -> Result<Decimal, String> {
            let value = object
                .get(name)
                .ok_or_else(|| format!("row {index} {name} is missing"))?;
            rounded_price(value, name, price_digits)
                .map_err(|error| format!("row {index}: {error}"))
        };
        let open = field("open")?;
        let high = field("high")?;
        let low = field("low")?;
        let close = field("close")?;
        let candle = Candle::new(
            symbol.clone(),
            timeframe,
            open_time,
            close_time,
            open,
            high,
            low,
            close,
        )
        .map_err(|error| format!("row {index}: {error}"))?;
        candles.push(candle);
    }
    candles.sort_by_key(|candle| candle.open_time);
    Ok(candles)
}

pub(crate) fn parse_first_open_time(body: &Value) -> Result<Option<i64>, String> {
    let rows = body
        .get("candles")
        .and_then(Value::as_array)
        .ok_or_else(|| "candles array is missing".to_owned())?;
    let Some(first) = rows.first() else {
        return Ok(None);
    };
    let time = first
        .get("time")
        .and_then(Value::as_str)
        .ok_or_else(|| "first candle time is missing".to_owned())?;
    parse_timestamp_ms(time).map(Some)
}

pub(crate) fn parse_week_time(raw: &str) -> Result<WeekTime, String> {
    let (day, time) = raw
        .split_once(',')
        .ok_or_else(|| format!("invalid week time {raw}"))?;
    let day_index = match day.trim() {
        "Sun" => 0,
        "Mon" => 1,
        "Tue" => 2,
        "Wed" => 3,
        "Thu" => 4,
        "Fri" => 5,
        "Sat" => 6,
        other => return Err(format!("unsupported weekday {other}")),
    };
    let mut parts = time.trim().split(':');
    let hour: i64 = parts
        .next()
        .ok_or_else(|| format!("invalid week time {raw}"))?
        .parse()
        .map_err(|_| format!("invalid hour in {raw}"))?;
    let minute: i64 = parts
        .next()
        .ok_or_else(|| format!("invalid week time {raw}"))?
        .parse()
        .map_err(|_| format!("invalid minute in {raw}"))?;
    let second: i64 = parts
        .next()
        .ok_or_else(|| format!("invalid week time {raw}"))?
        .parse()
        .map_err(|_| format!("invalid second in {raw}"))?;
    if parts.next().is_some()
        || !(0..24).contains(&hour)
        || !(0..60).contains(&minute)
        || !(0..60).contains(&second)
    {
        return Err(format!("invalid week time {raw}"));
    }
    Ok(WeekTime {
        day_index,
        second_of_day: hour * 3600 + minute * 60 + second,
    })
}

pub(crate) fn parse_tick(
    value: &Value,
    price_digits: u32,
) -> Result<Option<(String, Decimal, Decimal, i64)>, String> {
    let Some(instrument) = value.get("instrument").and_then(Value::as_str) else {
        return Ok(None);
    };
    let bid_value = value
        .get("bid")
        .ok_or_else(|| "tick bid is missing".to_owned())?;
    let ask_value = value
        .get("ask")
        .ok_or_else(|| "tick ask is missing".to_owned())?;
    let timestamp = value
        .get("timestamp")
        .and_then(Value::as_str)
        .ok_or_else(|| "tick timestamp is missing".to_owned())?;
    let bid = rounded_price(bid_value, "bid", price_digits)?;
    let ask = rounded_price(ask_value, "ask", price_digits)?;
    let encoded_timestamp = encode_timestamp_for_tick(timestamp)?;
    Ok(Some((instrument.to_owned(), bid, ask, encoded_timestamp)))
}

fn encode_timestamp_for_tick(raw: &str) -> Result<i64, String> {
    DateTime::parse_from_rfc3339(raw)
        .map(|value| value.timestamp_millis())
        .map_err(|error| format!("invalid tick timestamp {raw}: {error}"))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn parses_and_rounds_candles() {
        let body = json!({
            "candles": [
                {
                    "time": "2026-12-24T12:00:00+00:00",
                    "open": 3642.905,
                    "high": 3644.2140000000004,
                    "low": 3642.7780000000002,
                    "close": 3643.511,
                    "volume": 211.0
                }
            ]
        });
        let candles =
            parse_candles(&body, &Symbol::new("XAUUSD").unwrap(), Timeframe::M15, 3).unwrap();
        assert_eq!(candles.len(), 1);
        assert_eq!(candles[0].open_time, 1_798_113_600_000);
        assert_eq!(candles[0].close_time, 1_798_113_600_000 + 899_999);
        assert_eq!(candles[0].high, Decimal::new(3644214, 3));
        assert_eq!(candles[0].low, Decimal::new(3642778, 3));
    }

    #[test]
    fn parses_week_times() {
        assert_eq!(
            parse_week_time("Mon, 21:58:00").unwrap(),
            WeekTime {
                day_index: 1,
                second_of_day: 21 * 3600 + 58 * 60
            }
        );
        assert!(parse_week_time("Mon 21:58").is_err());
        assert!(parse_week_time("Funday, 00:00:00").is_err());
    }

    #[test]
    fn parses_and_rounds_tick() {
        let value = json!({
            "instrument": "XAUUSD",
            "bid": 3642.439000000001,
            "ask": 3642.6389999999997,
            "timestamp": "2026-12-24T12:03:06.856027Z"
        });
        let (instrument, bid, ask, timestamp) = parse_tick(&value, 3).unwrap().unwrap();
        assert_eq!(instrument, "XAUUSD");
        assert_eq!(bid, Decimal::new(3642439, 3));
        assert_eq!(ask, Decimal::new(3642639, 3));
        assert_eq!(timestamp, 1_798_113_786_856);
    }
}

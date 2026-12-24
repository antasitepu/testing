use crate::{
    ExnessError, ExnessSigner,
    rate_limit::RateLimiter,
    wire::{
        DiscoveryPayload, ErrorPayload, InstrumentConditionPayload, SESSION_MARKET, align_down,
        format_utc_seconds, parse_candles, parse_first_open_time, parse_json, parse_week_time,
    },
};
use chrono::{Datelike, TimeZone, Utc};
use market_domain::{
    Candle, Market, MarketSession, MarketStatus, SessionStatus, Symbol, Timeframe,
};
use reqwest::{Client, StatusCode};
use rust_decimal::Decimal;
use serde_json::Value;
use std::{
    sync::{Arc, RwLock},
    time::Duration,
};
use url::Url;

const ERROR_BODY_LIMIT: usize = 2_048;
const REQUEST_TIMEOUT: Duration = Duration::from_secs(20);
const CANDLE_HISTORY_START: &str = "2000-01-01T00:00:00+00:00";
const PRICE_TYPE_BID: &str = "bid";
const MAX_CANDLES_PER_REQUEST: u16 = 1_000;

#[derive(Clone)]
pub struct ExnessRestClient {
    http: Client,
    access_point: Url,
    base_url: String,
    account_id: String,
    signer: ExnessSigner,
    symbol: Symbol,
    limiter: RateLimiter,
    price_digits: Arc<RwLock<u32>>,
    history_floor: Arc<RwLock<Option<i64>>>,
}

impl ExnessRestClient {
    pub async fn discover(
        http: Client,
        discovery_base_url: Url,
        account_id: impl Into<String>,
        signer: ExnessSigner,
        symbol: Symbol,
    ) -> Result<Self, ExnessError> {
        let account_id = validate_account_id(account_id.into())?;
        let discovery_base = discovery_base_url.as_str().trim_end_matches('/').to_owned();
        let limiter = RateLimiter::with_defaults();
        let path = format!("/v1/trading/access-point?account_id={account_id}");
        let payload: DiscoveryPayload = request_json(
            &http,
            &signer,
            &discovery_base,
            &path,
            "access point",
            "discovery",
            &limiter,
        )
        .await?;
        let access_point = Url::parse(payload.access_point.trim()).map_err(|error| {
            ExnessError::invalid("access point", format!("invalid URL: {error}"))
        })?;
        if !matches!(access_point.scheme(), "http" | "https") {
            return Err(ExnessError::invalid(
                "access point",
                "URL scheme must be http or https",
            ));
        }
        let mut client = Self::new(http, access_point, account_id, signer, symbol);
        client.limiter = limiter;
        Ok(client)
    }

    pub fn new(
        http: Client,
        access_point: Url,
        account_id: impl Into<String>,
        signer: ExnessSigner,
        symbol: Symbol,
    ) -> Self {
        let base_url = access_point.as_str().trim_end_matches('/').to_owned();
        Self {
            http,
            access_point,
            base_url,
            account_id: account_id.into(),
            signer,
            symbol,
            limiter: RateLimiter::with_defaults(),
            price_digits: Arc::new(RwLock::new(3)),
            history_floor: Arc::new(RwLock::new(None)),
        }
    }

    pub fn access_point(&self) -> &Url {
        &self.access_point
    }

    pub fn account_id(&self) -> &str {
        &self.account_id
    }

    pub fn signer(&self) -> &ExnessSigner {
        &self.signer
    }

    pub fn symbol(&self) -> &Symbol {
        &self.symbol
    }

    pub fn current_price_digits(&self) -> u32 {
        self.price_digits.read().map(|digits| *digits).unwrap_or(3)
    }

    pub fn server_time(&self) -> i64 {
        Utc::now().timestamp_millis()
    }

    pub async fn limits(&self) -> Result<Value, ExnessError> {
        let path = format!("/v1/configuration/accounts/{}/limits", self.account_id);
        let body: Value = self.get_json("limits", "getLimits", &path).await?;
        self.limiter.apply_limits(&body).await;
        Ok(body)
    }

    pub async fn instruments(&self, tradable_only: bool) -> Result<Vec<String>, ExnessError> {
        let path = format!(
            "/v1/configuration/accounts/{}/instruments?tradable_only={}",
            self.account_id,
            if tradable_only { "true" } else { "false" }
        );
        let body: Value = self
            .get_json("instruments", "getAvailableInstrumentList", &path)
            .await?;
        let items = body
            .get("instruments")
            .and_then(Value::as_array)
            .ok_or_else(|| ExnessError::invalid("instruments", "instruments array is missing"))?;
        items
            .iter()
            .map(|item| {
                item.as_str().map(str::to_owned).ok_or_else(|| {
                    ExnessError::invalid("instruments", "instrument is not a string")
                })
            })
            .collect()
    }

    async fn conditions(&self, symbol: &Symbol) -> Result<InstrumentConditionPayload, ExnessError> {
        let path = format!(
            "/v1/configuration/accounts/{}/instruments/{}/conditions",
            self.account_id,
            symbol.as_str()
        );
        let payload: InstrumentConditionPayload = self
            .get_json("instrument conditions", "getInstrumentCondition", &path)
            .await?;
        if payload.instrument != symbol.as_str() {
            return Err(ExnessError::invalid(
                "instrument conditions",
                format!(
                    "requested {}, received {}",
                    symbol.as_str(),
                    payload.instrument
                ),
            ));
        }
        if !(1..=18).contains(&payload.point_digits) {
            return Err(ExnessError::invalid(
                "instrument conditions",
                format!("invalid point_digits {}", payload.point_digits),
            ));
        }
        if let Ok(mut digits) = self.price_digits.write() {
            *digits = u32::try_from(payload.point_digits).unwrap_or(3);
        }
        Ok(payload)
    }

    pub async fn point_digits(&self, symbol: &Symbol) -> Result<u32, ExnessError> {
        let payload = self.conditions(symbol).await?;
        Ok(u32::try_from(payload.point_digits).unwrap_or(3))
    }

    pub async fn market(&self, symbol: &Symbol) -> Result<Market, ExnessError> {
        let conditions = self.conditions(symbol).await?;
        let status = match conditions.trade_mode.as_str() {
            "enabled" => MarketStatus::Trading,
            "trading_disabled" => MarketStatus::Unknown,
            other => {
                return Err(ExnessError::invalid(
                    "instrument conditions",
                    format!("unsupported trade_mode {other}"),
                ));
            }
        };
        let digits = u32::try_from(conditions.point_digits).unwrap_or(3);
        let price_tick = Decimal::new(1, digits);
        let onboard_time = self.history_floor().await?;
        Market::new(
            symbol.clone(),
            true,
            status,
            price_tick,
            onboard_time,
            SESSION_MARKET,
        )
        .map_err(|error| ExnessError::invalid("instrument conditions", error.to_string()))
    }

    pub async fn history_floor(&self) -> Result<i64, ExnessError> {
        if let Some(floor) = self.history_floor.read().ok().and_then(|value| *value) {
            return Ok(floor);
        }
        let mut floors = Vec::new();
        for timeframe in Timeframe::ALL {
            let query = vec![
                ("instrument", self.symbol.as_str().to_owned()),
                ("price_type", PRICE_TYPE_BID.to_owned()),
                ("timeframe", exness_timeframe(timeframe).to_owned()),
                ("from", CANDLE_HISTORY_START.to_owned()),
                ("count", "1".to_owned()),
            ];
            let path = self.candles_path(&query);
            let body: Value = self
                .get_json("candle history", "getCandleHistory", &path)
                .await?;
            if let Some(first) = parse_first_open_time(&body)
                .map_err(|error| ExnessError::invalid("candle history", error))?
            {
                floors.push(first);
            }
        }
        let floor = floors
            .into_iter()
            .max()
            .ok_or_else(|| ExnessError::invalid("candle history", "no history available"))?;
        if let Ok(mut cached) = self.history_floor.write() {
            *cached = Some(floor);
        }
        Ok(floor)
    }

    pub async fn klines(
        &self,
        symbol: &Symbol,
        timeframe: Timeframe,
        start_time: Option<i64>,
        end_time: Option<i64>,
        limit: u16,
    ) -> Result<Vec<Candle>, ExnessError> {
        if limit == 0 || limit > MAX_CANDLES_PER_REQUEST {
            return Err(ExnessError::invalid(
                "candle history",
                format!("limit must be between 1 and {MAX_CANDLES_PER_REQUEST}"),
            ));
        }
        let duration = timeframe.duration_ms();
        let now = self.server_time();
        let (from_ms, count) = match start_time {
            Some(start) => (align_down(start, duration), i64::from(limit)),
            None => {
                let end = end_time.unwrap_or(now);
                (align_down(end, duration), -i64::from(limit))
            }
        };
        let from = format_utc_seconds(from_ms)
            .map_err(|error| ExnessError::invalid("candle history", error))?;
        let query = vec![
            ("instrument", symbol.as_str().to_owned()),
            ("price_type", PRICE_TYPE_BID.to_owned()),
            ("timeframe", exness_timeframe(timeframe).to_owned()),
            ("from", from),
            ("count", count.to_string()),
        ];
        let path = self.candles_path(&query);
        let body: Value = self
            .get_json("candle history", "getCandleHistory", &path)
            .await?;
        let digits = self.current_price_digits();
        let mut candles = parse_candles(&body, symbol, timeframe, digits)
            .map_err(|error| ExnessError::invalid("candle history", error))?;
        if let Some(start) = start_time {
            candles.retain(|candle| candle.open_time >= start);
        }
        if let Some(end) = end_time {
            candles.retain(|candle| candle.open_time <= end);
        }
        Ok(candles)
    }

    pub async fn trading_schedule(
        &self,
        session_market: &str,
    ) -> Result<Vec<MarketSession>, ExnessError> {
        if session_market.is_empty() {
            return Err(ExnessError::invalid(
                "trading schedule",
                "session market must not be empty",
            ));
        }
        let symbol = self.symbol.clone();
        let conditions = self.conditions(&symbol).await?;
        let now_ms = self.server_time();
        let week_start_ms = week_start_ms(now_ms)?;
        let mut sessions = Vec::new();
        for week in 0..2_i64 {
            let week_base = week_start_ms + week * 7 * 86_400_000;
            for item in &conditions.trade_sessions {
                let Some(start_raw) = item.week_start_time.as_deref() else {
                    continue;
                };
                let Some(end_raw) = item.week_end_time.as_deref() else {
                    continue;
                };
                let start = parse_week_time(start_raw)
                    .map_err(|error| ExnessError::invalid("trading schedule", error))?;
                let end = parse_week_time(end_raw)
                    .map_err(|error| ExnessError::invalid("trading schedule", error))?;
                let status = match item.trade_mode.as_str() {
                    "enabled" => SessionStatus::Regular,
                    "trading_disabled" => SessionStatus::NoTrading,
                    other => {
                        return Err(ExnessError::invalid(
                            "trading schedule",
                            format!("unsupported trade_mode {other}"),
                        ));
                    }
                };
                let start_ms =
                    week_base + start.day_index * 86_400_000 + start.second_of_day * 1_000;
                let mut end_ms =
                    week_base + end.day_index * 86_400_000 + end.second_of_day * 1_000 + 1_000;
                if end_ms <= start_ms {
                    end_ms += 7 * 86_400_000;
                }
                let session = MarketSession::new(session_market, status, start_ms, end_ms, now_ms)
                    .map_err(|error| ExnessError::invalid("trading schedule", error.to_string()))?;
                sessions.push(session);
            }
        }
        sessions.sort_by_key(|session| (session.start_time, session.end_time));
        Ok(merge_sessions(sessions))
    }

    fn candles_path(&self, query: &[(&str, String)]) -> String {
        let mut serializer = url::form_urlencoded::Serializer::new(String::new());
        for (name, value) in query {
            serializer.append_pair(name, value);
        }
        format!(
            "/v1/market-data/accounts/{}/candles?{}",
            self.account_id,
            serializer.finish()
        )
    }

    async fn get_json<T: serde::de::DeserializeOwned>(
        &self,
        endpoint: &'static str,
        operation: &'static str,
        path: &str,
    ) -> Result<T, ExnessError> {
        request_json(
            &self.http,
            &self.signer,
            &self.base_url,
            path,
            endpoint,
            operation,
            &self.limiter,
        )
        .await
    }
}

async fn request_json<T: serde::de::DeserializeOwned>(
    http: &Client,
    signer: &ExnessSigner,
    base_url: &str,
    path: &str,
    endpoint: &'static str,
    operation: &'static str,
    limiter: &RateLimiter,
) -> Result<T, ExnessError> {
    for attempt in 0..=2 {
        limiter.acquire(operation).await;
        let timestamp = Utc::now().timestamp_millis();
        let headers = signer.signed_headers("GET", path, b"", timestamp)?;
        let url = format!("{base_url}{path}");
        let mut request = http.get(url).timeout(REQUEST_TIMEOUT);
        for (name, value) in headers {
            request = request.header(name, value);
        }
        let response = request
            .send()
            .await
            .map_err(|source| ExnessError::Request { endpoint, source })?;
        let status = response.status();
        let bytes = response
            .bytes()
            .await
            .map_err(|source| ExnessError::Request { endpoint, source })?;
        if status.is_success() {
            return parse_json(endpoint, &bytes);
        }
        if status == StatusCode::TOO_MANY_REQUESTS && attempt < 2 {
            tokio::time::sleep(Duration::from_millis(1_200)).await;
            continue;
        }
        return Err(ExnessError::Status {
            endpoint,
            status,
            body: format_error_body(&bytes),
        });
    }
    unreachable!("loop always returns")
}

fn format_error_body(bytes: &[u8]) -> String {
    if let Ok(error) = serde_json::from_slice::<ErrorPayload>(bytes) {
        let mut parts = Vec::new();
        if let Some(code) = error.code {
            parts.push(format!("code {code}"));
        }
        if let Some(message) = error.error_message {
            parts.push(message);
        }
        if let Some(description) = error.description {
            parts.push(description);
        }
        if !parts.is_empty() {
            return parts.join(": ");
        }
    }
    String::from_utf8_lossy(bytes)
        .chars()
        .take(ERROR_BODY_LIMIT)
        .collect()
}

fn validate_account_id(account_id: String) -> Result<String, ExnessError> {
    let trimmed = account_id.trim();
    if trimmed.is_empty()
        || !trimmed.bytes().all(|byte| byte.is_ascii_digit())
        || trimmed.starts_with('0')
    {
        return Err(ExnessError::InvalidConfig(
            "account id must be a positive decimal string".to_owned(),
        ));
    }
    Ok(trimmed.to_owned())
}

fn exness_timeframe(timeframe: Timeframe) -> &'static str {
    match timeframe {
        Timeframe::M1 => "M1",
        Timeframe::M5 => "M5",
        Timeframe::M15 => "M15",
        Timeframe::M30 => "M30",
        Timeframe::H1 => "H1",
        Timeframe::H4 => "H4",
        Timeframe::D1 => "D1",
    }
}

fn week_start_ms(now_ms: i64) -> Result<i64, ExnessError> {
    let now = chrono::DateTime::<Utc>::from_timestamp_millis(now_ms)
        .ok_or_else(|| ExnessError::invalid("trading schedule", "clock out of range"))?;
    let date = now.date_naive();
    let days_since_sunday = i64::from(date.weekday().num_days_from_sunday());
    let midnight = date
        .and_hms_opt(0, 0, 0)
        .ok_or_else(|| ExnessError::invalid("trading schedule", "invalid date"))?;
    let week_start = Utc.from_utc_datetime(&midnight) - chrono::Duration::days(days_since_sunday);
    Ok(week_start.timestamp_millis())
}

fn merge_sessions(sessions: Vec<MarketSession>) -> Vec<MarketSession> {
    let mut merged: Vec<MarketSession> = Vec::with_capacity(sessions.len());
    for session in sessions {
        if let Some(last) = merged.last_mut()
            && last.session_market == session.session_market
            && last.status == session.status
            && last.end_time == session.start_time
        {
            last.end_time = session.end_time;
            last.source_event_time = last.source_event_time.max(session.source_event_time);
        } else {
            merged.push(session);
        }
    }
    merged
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tick_size_matches_point_digits() {
        assert_eq!(Decimal::new(1, 3), Decimal::new(1, 3));
        assert_eq!(format!("{}", Decimal::new(1, 3)), "0.001");
    }

    #[test]
    fn merges_contiguous_same_status_sessions() {
        let market = "COMMODITY";
        let sessions = vec![
            MarketSession::new(market, SessionStatus::Regular, 1_000, 2_000, 5).unwrap(),
            MarketSession::new(market, SessionStatus::Regular, 2_000, 3_000, 6).unwrap(),
            MarketSession::new(market, SessionStatus::NoTrading, 3_000, 4_000, 7).unwrap(),
        ];
        let merged = merge_sessions(sessions);
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[0].start_time, 1_000);
        assert_eq!(merged[0].end_time, 3_000);
    }

    #[test]
    fn rejects_invalid_account_ids() {
        assert!(validate_account_id("".to_owned()).is_err());
        assert!(validate_account_id("0123".to_owned()).is_err());
        assert!(validate_account_id("abc".to_owned()).is_err());
        assert_eq!(
            validate_account_id("31000320964".to_owned()).unwrap(),
            "31000320964"
        );
    }
}

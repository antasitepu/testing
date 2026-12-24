use crate::{ExnessError, ExnessSigner, wire::parse_tick};
use chrono::Utc;
use futures_util::{SinkExt, StreamExt, stream::BoxStream};
use market_domain::{AggregateTrade, MarketEvent, Symbol};
use serde_json::{Value, json};
use std::{
    sync::{
        Arc,
        atomic::{AtomicI64, Ordering},
    },
    time::Duration,
};
use tokio::sync::mpsc;
use tokio_stream::wrappers::ReceiverStream;
use tokio_tungstenite::{
    connect_async,
    tungstenite::{
        Message,
        client::IntoClientRequest,
        http::{HeaderName, HeaderValue},
    },
};
use url::Url;

const WEBSOCKET_ENDPOINT: &str = "websocket ticks";
const CONNECT_TIMEOUT: Duration = Duration::from_secs(15);

#[derive(Clone)]
pub struct ExnessWebSocket {
    access_point: Url,
    account_id: String,
    signer: ExnessSigner,
    price_digits: u32,
    next_trade_id: Arc<AtomicI64>,
}

impl ExnessWebSocket {
    pub fn new(
        access_point: Url,
        account_id: impl Into<String>,
        signer: ExnessSigner,
        price_digits: u32,
    ) -> Self {
        Self {
            access_point,
            account_id: account_id.into(),
            signer,
            price_digits,
            next_trade_id: Arc::new(AtomicI64::new(0)),
        }
    }

    pub async fn connect(
        &self,
        symbol: &Symbol,
    ) -> Result<BoxStream<'static, Result<MarketEvent, ExnessError>>, ExnessError> {
        let path = format!("/v1/server-events/accounts/{}/ws/ticks", self.account_id);
        let ws_url = websocket_url(&self.access_point, &path)?;
        let headers =
            self.signer
                .signed_headers("GET", &path, b"", Utc::now().timestamp_millis())?;
        let mut request =
            ws_url
                .as_str()
                .into_client_request()
                .map_err(|error| ExnessError::WebSocket {
                    message: error.to_string(),
                })?;
        {
            let request_headers = request.headers_mut();
            request_headers.insert(
                HeaderName::from_static("sec-websocket-protocol"),
                HeaderValue::from_static("exness-ws-protocol"),
            );
            for (name, value) in headers {
                let header_name = HeaderName::from_bytes(name.as_bytes()).map_err(|error| {
                    ExnessError::WebSocket {
                        message: error.to_string(),
                    }
                })?;
                let header_value =
                    HeaderValue::from_str(&value).map_err(|error| ExnessError::WebSocket {
                        message: error.to_string(),
                    })?;
                request_headers.insert(header_name, header_value);
            }
        }
        let (mut socket, _) = tokio::time::timeout(CONNECT_TIMEOUT, connect_async(request))
            .await
            .map_err(|_| ExnessError::WebSocket {
                message: format!("ticks websocket connect timed out after {CONNECT_TIMEOUT:?}"),
            })?
            .map_err(|error| ExnessError::WebSocket {
                message: error.to_string(),
            })?;
        let subscription = json!({
            "id": format!("ticks-{}", symbol.as_str().to_ascii_lowercase()),
            "subscribe": {
                "event": "ticks",
                "instruments": [symbol.as_str()],
                "send-last-ticks-on-subscribe": true,
            }
        });
        socket
            .send(Message::Text(subscription.to_string().into()))
            .await
            .map_err(|error| ExnessError::WebSocket {
                message: error.to_string(),
            })?;

        let price_digits = self.price_digits;
        let next_trade_id = Arc::clone(&self.next_trade_id);
        let subscribe_id = format!("ticks-{}", symbol.as_str().to_ascii_lowercase());
        let symbol = symbol.clone();
        let (sender, receiver) = mpsc::channel(2_048);
        tokio::spawn(async move {
            loop {
                match socket.next().await {
                    Some(Ok(Message::Text(text))) => {
                        match parse_tick_message(&text, &symbol, price_digits, &next_trade_id) {
                            Ok(Some(event)) => {
                                if sender.send(Ok(event)).await.is_err() {
                                    break;
                                }
                            }
                            Ok(None) => {}
                            Err(error) => {
                                let _ = sender.send(Err(error)).await;
                                break;
                            }
                        }
                    }
                    Some(Ok(Message::Ping(payload))) => {
                        if let Err(error) = socket.send(Message::Pong(payload)).await {
                            let _ = sender
                                .send(Err(ExnessError::WebSocket {
                                    message: error.to_string(),
                                }))
                                .await;
                            break;
                        }
                    }
                    Some(Ok(Message::Close(_))) => {
                        let _ = sender
                            .send(Err(ExnessError::WebSocket {
                                message: "websocket was closed by peer".to_owned(),
                            }))
                            .await;
                        break;
                    }
                    Some(Ok(Message::Binary(_) | Message::Pong(_) | Message::Frame(_))) => {}
                    Some(Err(error)) => {
                        let _ = sender
                            .send(Err(ExnessError::WebSocket {
                                message: error.to_string(),
                            }))
                            .await;
                        break;
                    }
                    None => {
                        let _ = sender
                            .send(Err(ExnessError::WebSocket {
                                message: format!("{WEBSOCKET_ENDPOINT} stream ended"),
                            }))
                            .await;
                        break;
                    }
                }
            }
            tracing::debug!(subscription = %subscribe_id, "exness ticks stream stopped");
        });
        Ok(Box::pin(ReceiverStream::new(receiver)))
    }
}

fn websocket_url(access_point: &Url, path: &str) -> Result<Url, ExnessError> {
    let mut url = access_point.clone();
    let scheme = match url.scheme() {
        "https" => "wss".to_owned(),
        "http" => "ws".to_owned(),
        "wss" | "ws" => url.scheme().to_owned(),
        other => {
            return Err(ExnessError::invalid(
                WEBSOCKET_ENDPOINT,
                format!("unsupported scheme {other}"),
            ));
        }
    };
    url.set_scheme(&scheme)
        .map_err(|_| ExnessError::invalid(WEBSOCKET_ENDPOINT, "unable to set websocket scheme"))?;
    url.set_path(path);
    url.set_query(None);
    url.set_fragment(None);
    Ok(url)
}

pub fn parse_tick_message(
    message: &str,
    symbol: &Symbol,
    price_digits: u32,
    next_trade_id: &AtomicI64,
) -> Result<Option<MarketEvent>, ExnessError> {
    let value: Value = serde_json::from_str(message)
        .map_err(|error| ExnessError::invalid(WEBSOCKET_ENDPOINT, error.to_string()))?;
    if let Some(code) = value.get("code").and_then(Value::as_i64) {
        if code != 200 {
            return Err(ExnessError::invalid(
                WEBSOCKET_ENDPOINT,
                format!("subscription rejected with code {code}"),
            ));
        }
        return Ok(None);
    }
    let Some((instrument, bid, _ask, timestamp)) = parse_tick(&value, price_digits)
        .map_err(|error| ExnessError::invalid(WEBSOCKET_ENDPOINT, error))?
    else {
        return Ok(None);
    };
    if instrument != symbol.as_str() {
        return Ok(None);
    }
    let trade_id = allocate_trade_id(next_trade_id, timestamp);
    let trade = AggregateTrade::new(
        symbol.clone(),
        trade_id,
        trade_id,
        trade_id,
        timestamp,
        timestamp,
        bid,
    )
    .map_err(|error| ExnessError::invalid(WEBSOCKET_ENDPOINT, error.to_string()))?;
    Ok(Some(MarketEvent::AggregateTrade(trade)))
}

fn allocate_trade_id(counter: &AtomicI64, timestamp_ms: i64) -> i64 {
    let mut current = counter.load(Ordering::SeqCst);
    loop {
        let next = if current == 0 {
            Utc::now()
                .timestamp_micros()
                .max(timestamp_ms.saturating_mul(1_000))
                .max(1)
        } else {
            current.saturating_add(1)
        };
        match counter.compare_exchange(current, next, Ordering::SeqCst, Ordering::SeqCst) {
            Ok(_) => return next,
            Err(actual) => current = actual,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use market_domain::MarketEvent;

    #[test]
    fn builds_websocket_url() {
        let base = Url::parse("https://ap-e3b37595.exness.com/").unwrap();
        let url = websocket_url(&base, "/v1/server-events/accounts/123/ws/ticks").unwrap();
        assert_eq!(
            url.as_str(),
            "wss://ap-e3b37595.exness.com/v1/server-events/accounts/123/ws/ticks"
        );
    }

    #[test]
    fn parses_ack_and_tick_into_synthetic_price_event() {
        let symbol = Symbol::new("XAUUSD").unwrap();
        let counter = AtomicI64::new(0);
        let ack = parse_tick_message(r#"{"id":"ticks-xauusd","code":200}"#, &symbol, 3, &counter)
            .unwrap();
        assert!(ack.is_none());
        let message = r#"{"instrument":"XAUUSD","bid":3642.439000000001,"ask":3642.6389999999997,"timestamp":"2026-12-24T12:03:06.856027Z"}"#;
        let event = parse_tick_message(message, &symbol, 3, &counter)
            .unwrap()
            .unwrap();
        let first_id = match event {
            MarketEvent::AggregateTrade(trade) => {
                assert!(trade.aggregate_trade_id >= 1_798_113_786_856 * 1_000);
                assert_eq!(trade.price, rust_decimal::Decimal::new(3642439, 3));
                assert_eq!(trade.trade_time, 1_798_113_786_856);
                trade.aggregate_trade_id
            }
            other => panic!("unexpected event: {other:?}"),
        };
        let next = parse_tick_message(message, &symbol, 3, &counter)
            .unwrap()
            .unwrap();
        match next {
            MarketEvent::AggregateTrade(trade) => {
                assert_eq!(trade.aggregate_trade_id, first_id + 1);
            }
            other => panic!("unexpected event: {other:?}"),
        }
    }
}

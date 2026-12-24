#![allow(dead_code)]

use axum::{
    Json, Router,
    extract::{OriginalUri, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::get,
};
use chrono::{SecondsFormat, Utc};
use serde_json::{Value, json};
use tokio::{net::TcpListener, task::JoinHandle};
use url::Url;

pub const TEST_PRIVATE_KEY: &str = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";

pub struct ExnessFixtureServer {
    pub base_url: Url,
    task: JoinHandle<()>,
}

impl Drop for ExnessFixtureServer {
    fn drop(&mut self) {
        self.task.abort();
    }
}

pub async fn spawn_exness_fixture_server() -> ExnessFixtureServer {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let base_url = Url::parse(&format!("http://{address}")).unwrap();
    let app = Router::new()
        .fallback(get(fixture_handler))
        .with_state(base_url.clone());
    let task = tokio::spawn(async move {
        axum::serve(listener, app).await.unwrap();
    });
    ExnessFixtureServer { base_url, task }
}

async fn fixture_handler(State(base_url): State<Url>, OriginalUri(uri): OriginalUri) -> Response {
    let path = uri.path();
    if path == "/v1/trading/access-point" {
        return Json(json!({
            "access_point": base_url.as_str(),
            "account_id": "123456"
        }))
        .into_response();
    }
    if path.ends_with("/limits") {
        return Json(json!({
            "limits": {
                "rest": {
                    "global_account_rate": {"limit": 1000, "window_seconds": 1},
                    "methods": [
                        {
                            "api_operation_id": "getCandleHistory",
                            "rate_limit": {"limit": 1000, "window_seconds": 1},
                            "limits": {"max_candles_per_request": 1000}
                        },
                        {
                            "api_operation_id": "getInstrumentCondition",
                            "rate_limit": {"limit": 1000, "window_seconds": 1},
                            "limits": null
                        },
                        {
                            "api_operation_id": "getLimits",
                            "rate_limit": {"limit": 1000, "window_seconds": 1},
                            "limits": null
                        },
                        {
                            "api_operation_id": "getAvailableInstrumentList",
                            "rate_limit": {"limit": 1000, "window_seconds": 1},
                            "limits": null
                        }
                    ]
                },
                "websocket": {
                    "global_account_limits": {"max_active_connections": 5},
                    "endpoints": []
                }
            }
        }))
        .into_response();
    }
    if path.ends_with("/instruments/XAUUSD/conditions") {
        return Json(conditions_json()).into_response();
    }
    if path.ends_with("/candles") {
        let query = uri.query().unwrap_or_default();
        let timeframe = query
            .split('&')
            .find_map(|pair| pair.strip_prefix("timeframe="))
            .unwrap_or("M1");
        let duration = match timeframe {
            "M1" => 60_000,
            "M5" => 300_000,
            "M15" => 900_000,
            "M30" => 1_800_000,
            "H1" => 3_600_000,
            "H4" => 14_400_000,
            "D1" => 86_400_000,
            _ => 60_000,
        };
        let now = Utc::now().timestamp_millis();
        let open_time = now - now.rem_euclid(duration) - duration;
        let time = chrono::DateTime::<Utc>::from_timestamp_millis(open_time)
            .unwrap()
            .to_rfc3339_opts(SecondsFormat::Secs, false);
        return Json(json!({
            "candles": [{
                "time": time,
                "open": 4000.0,
                "high": 4010.0,
                "low": 3990.0,
                "close": 4005.0,
                "volume": 10.0
            }]
        }))
        .into_response();
    }
    (StatusCode::NOT_FOUND, "fixture not found").into_response()
}

fn conditions_json() -> Value {
    let session = |mode: &str, start: &str, end: &str| {
        json!({
            "trade_mode": mode,
            "week_start_time": start,
            "week_end_time": end,
        })
    };
    let mut sessions = vec![
        session("trading_disabled", "Sun, 00:00:00", "Sun, 23:01:29"),
        session("enabled", "Sun, 23:01:30", "Sun, 23:59:59"),
        session("enabled", "Fri, 00:00:00", "Fri, 21:57:59"),
        session("trading_disabled", "Fri, 21:58:00", "Fri, 23:59:59"),
        session("trading_disabled", "Sat, 00:00:00", "Sat, 23:59:59"),
    ];
    for day in ["Mon", "Tue", "Wed", "Thu"] {
        sessions.push(session(
            "enabled",
            &format!("{day}, 00:00:00"),
            &format!("{day}, 21:57:59"),
        ));
        sessions.push(session(
            "trading_disabled",
            &format!("{day}, 21:58:00"),
            &format!("{day}, 23:00:29"),
        ));
        sessions.push(session(
            "enabled",
            &format!("{day}, 23:00:30"),
            &format!("{day}, 23:59:59"),
        ));
    }
    json!({
        "instrument": "XAUUSD",
        "description": "Gold vs US Dollar",
        "category": "Metals",
        "point_digits": 3,
        "trade_mode": "enabled",
        "volume_min": "0.01",
        "volume_step": "0.01",
        "trade_sessions": sessions,
    })
}

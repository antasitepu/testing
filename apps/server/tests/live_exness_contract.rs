use exness_adapter::{ExnessRestClient, ExnessSigner, ExnessWebSocket};
use futures_util::StreamExt;
use market_domain::{MarketEvent, Symbol, Timeframe};
use std::time::Duration;
use tokio::time::timeout;
use url::Url;

fn required(name: &str) -> String {
    dotenvy::dotenv().ok();
    std::env::var(name)
        .unwrap_or_else(|_| panic!("{name} must be set for live Exness contract tests"))
}

async fn client() -> ExnessRestClient {
    let discovery = Url::parse(&required("EXN_DISCOVERY_BASE_URL")).unwrap();
    let signer = ExnessSigner::new(required("EXN_API_KEY"), &required("EXN_PRIVATE_KEY")).unwrap();
    ExnessRestClient::discover(
        reqwest::Client::builder()
            .timeout(Duration::from_secs(20))
            .build()
            .unwrap(),
        discovery,
        required("EXN_ACCOUNT_ID"),
        signer,
        Symbol::new("XAUUSD").unwrap(),
    )
    .await
    .unwrap()
}

#[tokio::test]
#[ignore = "requires Exness API credentials and network access"]
async fn live_rest_metadata_schedule_and_candles_normalize() {
    let client = client().await;
    client.limits().await.unwrap();
    let symbol = Symbol::new("XAUUSD").unwrap();
    let market = client.market(&symbol).await.unwrap();
    assert_eq!(market.session_market, "COMMODITY");
    assert_eq!(market.price_tick, rust_decimal::Decimal::new(1, 3));

    let sessions = client.trading_schedule("COMMODITY").await.unwrap();
    assert!(!sessions.is_empty());
    assert!(
        sessions
            .iter()
            .all(|item| item.session_market == "COMMODITY")
    );

    let now = client.server_time();
    let candles = client
        .klines(&symbol, Timeframe::M1, None, Some(now), 10)
        .await
        .unwrap();
    assert!(!candles.is_empty());
    assert!(
        candles
            .iter()
            .all(|candle| candle.close > rust_decimal::Decimal::ZERO)
    );
}

#[tokio::test]
#[ignore = "requires Exness API credentials, network access, and an open market"]
async fn live_websocket_receives_a_bid_tick() {
    let client = client().await;
    let websocket = ExnessWebSocket::new(
        client.access_point().clone(),
        required("EXN_ACCOUNT_ID"),
        ExnessSigner::new(required("EXN_API_KEY"), &required("EXN_PRIVATE_KEY")).unwrap(),
        client.current_price_digits(),
    );
    let mut stream = websocket
        .connect(&Symbol::new("XAUUSD").unwrap())
        .await
        .unwrap();
    let tick = timeout(Duration::from_secs(120), async {
        loop {
            match stream.next().await {
                Some(Ok(MarketEvent::AggregateTrade(trade))) => return trade,
                Some(Ok(_)) => {}
                Some(Err(error)) => panic!("live websocket failed: {error}"),
                None => panic!("live websocket ended before a tick arrived"),
            }
        }
    })
    .await
    .expect("no Exness tick arrived within 120 seconds");
    assert!(tick.price > rust_decimal::Decimal::ZERO);
}

use async_trait::async_trait;
use chrono::Utc;
use exness_adapter::{ExnessRestClient, ExnessWebSocket};
use futures_util::{StreamExt, stream::BoxStream};
use market_domain::{Candle, MarketEvent, Symbol, Timeframe};
use market_service::{MarketStreamSource, ServiceError};
use rust_decimal::Decimal;
use std::{collections::HashMap, sync::Arc, time::Duration};
use tokio::sync::mpsc;
use tokio_stream::wrappers::ReceiverStream;

pub struct ExnessLiveMarketStream {
    websocket: Arc<ExnessWebSocket>,
    rest: Arc<ExnessRestClient>,
}

impl ExnessLiveMarketStream {
    pub fn new(websocket: Arc<ExnessWebSocket>, rest: Arc<ExnessRestClient>) -> Self {
        Self { websocket, rest }
    }
}

#[derive(Clone, Copy)]
struct FormingBar {
    open_time: i64,
    open: Decimal,
    high: Decimal,
    low: Decimal,
}

impl FormingBar {
    fn new(open_time: i64, price: Decimal) -> Self {
        Self {
            open_time,
            open: price,
            high: price,
            low: price,
        }
    }

    fn update(&mut self, price: Decimal) {
        self.high = self.high.max(price);
        self.low = self.low.min(price);
    }

    fn candle(self, symbol: &Symbol, timeframe: Timeframe, price: Decimal) -> Option<Candle> {
        let close_time = self.open_time.checked_add(timeframe.duration_ms() - 1)?;
        Candle::new(
            symbol.clone(),
            timeframe,
            self.open_time,
            close_time,
            self.open,
            self.high,
            self.low,
            price,
        )
        .ok()
    }
}

#[async_trait]
impl MarketStreamSource for ExnessLiveMarketStream {
    async fn connect(
        &self,
        symbol: &Symbol,
    ) -> Result<BoxStream<'static, Result<MarketEvent, ServiceError>>, ServiceError> {
        let ticks = self
            .websocket
            .connect(symbol)
            .await
            .map_err(|error| ServiceError::Source {
                operation: "websocket connect",
                message: error.to_string(),
            })?;
        let rest = Arc::clone(&self.rest);
        let tick_symbol = symbol.clone();
        let (out_tx, out_rx) = mpsc::channel(4_096);
        let (finalize_tx, mut finalize_rx) = mpsc::channel::<(Timeframe, i64)>(256);

        let finalizer_out = out_tx.clone();
        let finalizer_symbol = symbol.clone();
        let finalizer_log_symbol = symbol.clone();
        let finalizer_rest = Arc::clone(&rest);
        tokio::spawn(async move {
            while let Some((timeframe, open_time)) = finalize_rx.recv().await {
                let close_time = open_time + timeframe.duration_ms() - 1;
                let mut delivered = false;
                for attempt in 0..=1 {
                    match finalizer_rest
                        .klines(
                            &finalizer_symbol,
                            timeframe,
                            Some(open_time),
                            Some(close_time),
                            1,
                        )
                        .await
                    {
                        Ok(candles) => {
                            if let Some(candle) = candles.into_iter().find(|candle| {
                                candle.symbol == finalizer_symbol
                                    && candle.timeframe == timeframe
                                    && candle.open_time == open_time
                            }) {
                                if finalizer_out
                                    .send(Ok(MarketEvent::ClosedCandle(candle)))
                                    .await
                                    .is_err()
                                {
                                    return;
                                }
                            } else {
                                tracing::warn!(
                                    symbol = %finalizer_log_symbol,
                                    %timeframe,
                                    open_time,
                                    "exness closed candle was empty"
                                );
                            }
                            delivered = true;
                            break;
                        }
                        Err(error) if attempt == 0 => {
                            tracing::debug!(
                                symbol = %finalizer_log_symbol,
                                %timeframe,
                                open_time,
                                %error,
                                "retrying exness closed candle"
                            );
                            tokio::time::sleep(Duration::from_millis(250)).await;
                        }
                        Err(error) => {
                            tracing::warn!(
                                symbol = %finalizer_log_symbol,
                                %timeframe,
                                open_time,
                                %error,
                                "exness closed candle finalization failed"
                            );
                        }
                    }
                }
                if !delivered {
                    continue;
                }
            }
        });

        tokio::spawn(async move {
            let mut ticks = ticks;
            let mut forming: HashMap<Timeframe, FormingBar> = HashMap::new();
            let mut boundary_poll = tokio::time::interval(Duration::from_millis(500));
            boundary_poll.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            boundary_poll.tick().await;
            loop {
                tokio::select! {
                    item = ticks.next() => {
                        let Some(item) = item else { break; };
                        match item {
                            Ok(MarketEvent::AggregateTrade(trade)) => {
                                let price = trade.price;
                                let timestamp = trade.trade_time;
                                if out_tx
                                    .send(Ok(MarketEvent::AggregateTrade(trade)))
                                    .await
                                    .is_err()
                                {
                                    break;
                                }
                                let now_ms = Utc::now().timestamp_millis();
                                for timeframe in Timeframe::ALL {
                                    let duration = timeframe.duration_ms();
                                    let bar_open = timestamp - timestamp.rem_euclid(duration);
                                    if now_ms >= bar_open.saturating_add(duration) {
                                        continue;
                                    }
                                    let previous_open = if let Some(current) = forming.get(&timeframe) {
                                        if bar_open < current.open_time {
                                            continue;
                                        }
                                        if bar_open > current.open_time {
                                            Some(current.open_time)
                                        } else {
                                            None
                                        }
                                    } else {
                                        None
                                    };
                                    if let Some(previous_open) = previous_open {
                                        let _ = finalize_tx.try_send((timeframe, previous_open));
                                        forming.insert(timeframe, FormingBar::new(bar_open, price));
                                    } else if let Some(current) = forming.get_mut(&timeframe) {
                                        current.update(price);
                                    } else {
                                        forming.insert(timeframe, FormingBar::new(bar_open, price));
                                    }
                                    if let Some(candle) = forming
                                        .get(&timeframe)
                                        .copied()
                                        .and_then(|bar| bar.candle(&tick_symbol, timeframe, price))
                                        && out_tx
                                            .send(Ok(MarketEvent::FormingCandle(candle)))
                                            .await
                                            .is_err()
                                    {
                                        return;
                                    }
                                }
                            }
                            Ok(event) => {
                                if out_tx.send(Ok(event)).await.is_err() {
                                    break;
                                }
                            }
                            Err(error) => {
                                let _ = out_tx
                                    .send(Err(ServiceError::Source {
                                        operation: "websocket stream",
                                        message: error.to_string(),
                                    }))
                                    .await;
                                break;
                            }
                        }
                    }
                    _ = boundary_poll.tick() => {
                        let now_ms = Utc::now().timestamp_millis();
                        let closed: Vec<(Timeframe, i64)> = forming
                            .iter()
                            .filter_map(|(timeframe, bar)| {
                                let close_at = bar.open_time.saturating_add(timeframe.duration_ms());
                                (now_ms >= close_at).then_some((*timeframe, bar.open_time))
                            })
                            .collect();
                        for (timeframe, open_time) in closed {
                            forming.remove(&timeframe);
                            let _ = finalize_tx.try_send((timeframe, open_time));
                        }
                    }
                }
            }
        });

        Ok(Box::pin(ReceiverStream::new(out_rx)))
    }
}

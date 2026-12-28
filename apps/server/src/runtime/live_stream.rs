use async_trait::async_trait;
use chrono::Utc;
use exness_adapter::{ExnessRestClient, ExnessWebSocket};
use futures_util::{StreamExt, stream::BoxStream};
use market_domain::{Candle, MarketEvent, Symbol, Timeframe};
use market_service::{MarketStreamSource, ServiceError};
use rust_decimal::Decimal;
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Duration,
};
use tokio::sync::mpsc;
use tokio_stream::wrappers::ReceiverStream;

pub struct ExnessLiveMarketStream {
    websocket: Arc<ExnessWebSocket>,
    rest: Arc<ExnessRestClient>,
    forming: FormingState,
}

impl ExnessLiveMarketStream {
    pub fn new(websocket: Arc<ExnessWebSocket>, rest: Arc<ExnessRestClient>) -> Self {
        Self {
            websocket,
            rest,
            forming: FormingState::default(),
        }
    }
}

#[derive(Clone, Default)]
struct FormingState {
    bars: Arc<Mutex<HashMap<Timeframe, FormingBar>>>,
}

#[derive(Default)]
struct FormingTick {
    previous_open: Option<i64>,
    forming: Option<Candle>,
}

impl FormingState {
    fn observe_tick(
        &self,
        symbol: &Symbol,
        timeframe: Timeframe,
        timestamp: i64,
        now_ms: i64,
        price: Decimal,
    ) -> FormingTick {
        let duration = timeframe.duration_ms();
        let bar_open = timestamp - timestamp.rem_euclid(duration);
        if now_ms >= bar_open.saturating_add(duration) {
            return FormingTick::default();
        }
        let mut bars = self.bars.lock().unwrap_or_else(|error| error.into_inner());
        let mut previous_open = None;
        match bars.get_mut(&timeframe) {
            Some(current) if bar_open < current.open_time => return FormingTick::default(),
            Some(current) if bar_open > current.open_time => {
                previous_open = Some(current.open_time);
                *current = FormingBar::new(bar_open, price);
            }
            Some(current) => current.update(price),
            None => {
                bars.insert(timeframe, FormingBar::new(bar_open, price));
            }
        }
        let forming = bars
            .get(&timeframe)
            .copied()
            .and_then(|bar| bar.candle(symbol, timeframe, price));
        FormingTick {
            previous_open,
            forming,
        }
    }

    fn take_closed(&self, now_ms: i64) -> Vec<(Timeframe, i64)> {
        let mut bars = self.bars.lock().unwrap_or_else(|error| error.into_inner());
        let mut closed = Vec::new();
        for timeframe in Timeframe::ALL {
            let Some(bar) = bars.get(&timeframe) else {
                continue;
            };
            if now_ms >= bar.open_time.saturating_add(timeframe.duration_ms()) {
                let open_time = bar.open_time;
                bars.remove(&timeframe);
                closed.push((timeframe, open_time));
            }
        }
        closed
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
        let forming_state = self.forming.clone();
        let (out_tx, out_rx) = mpsc::channel(4_096);
        let (finalize_tx, mut finalize_rx) = mpsc::channel::<(Timeframe, i64)>(256);

        let finalizer_out = out_tx.clone();
        let finalizer_symbol = symbol.clone();
        let finalizer_log_symbol = symbol.clone();
        let finalizer_rest = Arc::clone(&rest);
        tokio::spawn(async move {
            const MAX_ATTEMPTS: usize = 4;
            while let Some((timeframe, open_time)) = finalize_rx.recv().await {
                let close_time = open_time + timeframe.duration_ms() - 1;
                let mut delivered = false;
                for attempt in 0..MAX_ATTEMPTS {
                    let result = finalizer_rest
                        .klines(
                            &finalizer_symbol,
                            timeframe,
                            Some(open_time),
                            Some(close_time),
                            1,
                        )
                        .await;
                    match result {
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
                                delivered = true;
                                break;
                            }
                            if attempt + 1 == MAX_ATTEMPTS {
                                tracing::warn!(
                                    symbol = %finalizer_log_symbol,
                                    %timeframe,
                                    open_time,
                                    "exness closed candle was empty"
                                );
                            }
                        }
                        Err(error) if attempt + 1 < MAX_ATTEMPTS => {
                            tracing::debug!(
                                symbol = %finalizer_log_symbol,
                                %timeframe,
                                open_time,
                                %error,
                                "retrying exness closed candle"
                            );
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
                    if !delivered {
                        tokio::time::sleep(Duration::from_millis(500)).await;
                    }
                }
                if !delivered {
                    continue;
                }
            }
        });

        tokio::spawn(async move {
            let mut ticks = ticks;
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
                                    let observed = forming_state.observe_tick(
                                        &tick_symbol,
                                        timeframe,
                                        timestamp,
                                        now_ms,
                                        price,
                                    );
                                    if let Some(previous_open) = observed.previous_open {
                                        let _ = finalize_tx.try_send((timeframe, previous_open));
                                    }
                                    if let Some(candle) = observed.forming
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
                        for (timeframe, open_time) in forming_state.take_closed(now_ms) {
                            let _ = finalize_tx.try_send((timeframe, open_time));
                        }
                    }
                }
            }
        });

        Ok(Box::pin(ReceiverStream::new(out_rx)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn forming_state_survives_reconnect_and_finalizes_the_closed_bar() {
        let symbol = Symbol::new("XAUUSD").unwrap();
        let first = FormingState::default();
        let observed = first.observe_tick(
            &symbol,
            Timeframe::M1,
            60_000,
            60_500,
            Decimal::new(4_100, 0),
        );
        assert_eq!(observed.previous_open, None);
        assert_eq!(observed.forming.expect("forming candle").open_time, 60_000);

        let reconnected = first.clone();
        assert!(reconnected.take_closed(119_999).is_empty());
        assert_eq!(
            reconnected.take_closed(120_000),
            vec![(Timeframe::M1, 60_000)]
        );
        assert!(reconnected.take_closed(120_000).is_empty());
    }

    #[test]
    fn new_bar_returns_previous_open_for_finalization() {
        let symbol = Symbol::new("XAUUSD").unwrap();
        let state = FormingState::default();
        state.observe_tick(
            &symbol,
            Timeframe::M1,
            60_000,
            60_500,
            Decimal::new(4_100, 0),
        );
        let observed = state.observe_tick(
            &symbol,
            Timeframe::M1,
            120_000,
            120_100,
            Decimal::new(4_101, 0),
        );
        assert_eq!(observed.previous_open, Some(60_000));
        assert_eq!(observed.forming.expect("forming candle").open_time, 120_000);
    }

    #[test]
    fn stale_tick_after_bar_close_is_ignored() {
        let symbol = Symbol::new("XAUUSD").unwrap();
        let state = FormingState::default();
        let observed = state.observe_tick(
            &symbol,
            Timeframe::M1,
            60_000,
            120_000,
            Decimal::new(4_100, 0),
        );
        assert_eq!(observed.previous_open, None);
        assert!(observed.forming.is_none());
        assert!(state.take_closed(120_000).is_empty());
    }
}

use crate::{ExnessError, ExnessRestClient, ExnessWebSocket};
use async_trait::async_trait;
use futures_util::StreamExt;
use market_domain::{AggregateTrade, Candle, Market, MarketSession, Symbol, Timeframe};
use market_service::{MarketSource, MarketStreamSource, ServiceError};

fn source_error(operation: &'static str, error: ExnessError) -> ServiceError {
    ServiceError::Source {
        operation,
        message: error.to_string(),
    }
}

#[async_trait]
impl MarketSource for ExnessRestClient {
    fn supports_exact_trade_replay(&self) -> bool {
        false
    }

    async fn server_time(&self) -> Result<i64, ServiceError> {
        Ok(ExnessRestClient::server_time(self))
    }

    async fn market(&self, symbol: &Symbol) -> Result<Market, ServiceError> {
        ExnessRestClient::market(self, symbol)
            .await
            .map_err(|error| source_error("market metadata", error))
    }

    async fn klines(
        &self,
        symbol: &Symbol,
        timeframe: Timeframe,
        start_time: Option<i64>,
        end_time: Option<i64>,
        limit: u16,
    ) -> Result<Vec<Candle>, ServiceError> {
        ExnessRestClient::klines(self, symbol, timeframe, start_time, end_time, limit)
            .await
            .map_err(|error| source_error("klines", error))
    }

    async fn aggregate_trades_from(
        &self,
        _symbol: &Symbol,
        _from_id: i64,
        _limit: u16,
    ) -> Result<Vec<AggregateTrade>, ServiceError> {
        Err(ServiceError::Source {
            operation: "aggregate trades",
            message: "Exness ticks do not expose exchange trade identifiers or historical replay"
                .to_owned(),
        })
    }

    async fn trading_schedule(
        &self,
        session_market: &str,
    ) -> Result<Vec<MarketSession>, ServiceError> {
        ExnessRestClient::trading_schedule(self, session_market)
            .await
            .map_err(|error| source_error("trading schedule", error))
    }
}

#[async_trait]
impl MarketStreamSource for ExnessWebSocket {
    async fn connect(
        &self,
        symbol: &Symbol,
    ) -> Result<
        futures_util::stream::BoxStream<'static, Result<market_domain::MarketEvent, ServiceError>>,
        ServiceError,
    > {
        let stream = ExnessWebSocket::connect(self, symbol)
            .await
            .map_err(|error| source_error("websocket connect", error))?;
        Ok(Box::pin(stream.map(|result| {
            result.map_err(|error| source_error("websocket stream", error))
        })))
    }
}

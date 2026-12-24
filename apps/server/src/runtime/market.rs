use super::{
    current_unix_millis,
    health::RuntimeHealth,
    tasks::{publish_panic, stop_service_task},
};
use exness_adapter::ExnessRestClient;
use market_domain::{LiveStatus, Market, SessionStatus, Symbol, Timeframe};
use market_service::{
    HistoricalBackfill, MarketHub, ServiceError, StartupCoordinator, StreamSupervisor,
};
use market_storage::SessionRepository;
use sqlx::PgPool;
use std::{sync::Arc, time::Duration};
use tokio::{sync::watch, task::JoinHandle};

#[allow(clippy::too_many_arguments)]
pub fn spawn_market_runtime(
    startup: StartupCoordinator,
    supervisor: StreamSupervisor,
    backfill: HistoricalBackfill,
    hub: Arc<MarketHub>,
    sessions: Arc<SessionRepository>,
    source: Arc<ExnessRestClient>,
    pool: PgPool,
    market_symbol: Symbol,
    mut market_shutdown: watch::Receiver<bool>,
    market_health: RuntimeHealth,
) -> JoinHandle<Result<(), ServiceError>> {
    tokio::spawn(async move {
        let result = async {
            let startup_outcome = startup.initialize(market_symbol.clone()).await?;
            if let Err(error) = seed_latest_analysis_work(&pool, &market_symbol).await {
                tracing::warn!(%error, "failed to seed latest analysis work");
            }
            let startup_market = startup_outcome.market.clone();
            spawn_session_monitor(
                hub.clone(),
                sessions.clone(),
                source,
                startup_market,
                market_symbol.clone(),
                market_shutdown.clone(),
            );
            let supervisor_shutdown = market_shutdown.clone();
            let supervisor_health = market_health.clone();
            let mut supervisor_task = tokio::spawn(async move {
                let result = publish_panic(
                    &supervisor_health,
                    "websocket supervisor",
                    supervisor.run(market_symbol, supervisor_shutdown),
                )
                .await;
                if let Err(error) = &result {
                    supervisor_health.publish_task_failure(
                        format!("websocket supervisor failed: {error}"),
                        current_unix_millis(),
                    );
                }
                result
            });
            let backfill_shutdown = market_shutdown.clone();
            let backfill_health = market_health.clone();
            let mut backfill_task = tokio::spawn(async move {
                let result = publish_panic(
                    &backfill_health,
                    "historical backfill",
                    backfill.run_round_robin(
                        startup_outcome.market,
                        startup_outcome.backfill_timeframes,
                        backfill_shutdown,
                    ),
                )
                .await;
                if let Err(error) = &result {
                    backfill_health.publish_task_failure(
                        format!("historical backfill failed: {error}"),
                        current_unix_millis(),
                    );
                }
                result
            });
            while !*market_shutdown.borrow() {
                if market_shutdown.changed().await.is_err() {
                    break;
                }
            }
            stop_service_task("websocket supervisor", &mut supervisor_task).await;
            stop_service_task("historical backfill", &mut backfill_task).await;
            Ok(())
        }
        .await;
        if let Err(error) = &result {
            market_health.publish_task_failure(
                format!("market runtime failed: {error}"),
                current_unix_millis(),
            );
        }
        result
    })
}

async fn seed_latest_analysis_work(pool: &PgPool, symbol: &Symbol) -> Result<u64, sqlx::Error> {
    let result = sqlx::query(
        r#"
        WITH latest AS (
            SELECT interval, MAX(close_time) AS close_time
            FROM candles
            WHERE symbol = $1
              AND close_time <= (extract(epoch FROM now()) * 1000)::bigint
            GROUP BY interval
        )
        INSERT INTO analysis_work_items (
            work_id, symbol, interval, close_time, release_id, source, status,
            attempt_count, created_at
        )
        SELECT gen_random_uuid(), $1, l.interval, l.close_time, ars.active_release_id,
               'CATCH_UP', 'PENDING', 0, NOW()
        FROM latest l
        CROSS JOIN analysis_runtime_state ars
        WHERE ars.symbol = $1 AND ars.active_release_id IS NOT NULL
        ON CONFLICT (symbol, interval, close_time, release_id) DO NOTHING
        "#,
    )
    .bind(symbol.as_str())
    .execute(pool)
    .await?;
    Ok(result.rows_affected())
}

fn spawn_session_monitor(
    hub: Arc<MarketHub>,
    sessions: Arc<SessionRepository>,
    source: Arc<ExnessRestClient>,
    market: Market,
    symbol: Symbol,
    mut shutdown: watch::Receiver<bool>,
) {
    tokio::spawn(async move {
        let mut poll = tokio::time::interval(Duration::from_secs(5));
        poll.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        let mut refresh = tokio::time::interval(Duration::from_secs(900));
        refresh.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
        refresh.tick().await;
        loop {
            tokio::select! {
                changed = shutdown.changed() => {
                    if changed.is_err() || *shutdown.borrow() {
                        return;
                    }
                }
                _ = poll.tick() => {
                    let now = current_unix_millis();
                    match sessions.covering(&market.session_market, now).await {
                        Ok(Some(session)) => {
                            let wanted = match session.status {
                                SessionStatus::Regular => LiveStatus::Ready,
                                SessionStatus::NoTrading => LiveStatus::MarketClosed,
                            };
                            let current = hub.snapshot(&symbol, Timeframe::M1).await.status;
                            if current != wanted && current != LiveStatus::Degraded {
                                hub.apply_session(&symbol, session).await;
                            }
                        }
                        Ok(None) => {}
                        Err(error) => {
                            tracing::warn!(%error, "session monitor query failed");
                        }
                    }
                }
                _ = refresh.tick() => {
                    match source.trading_schedule(&market.session_market).await {
                        Ok(schedule) => {
                            if let Err(error) = sessions.upsert_sessions(&schedule).await {
                                tracing::warn!(%error, "exness schedule refresh failed");
                            }
                        }
                        Err(error) => {
                            tracing::warn!(%error, "exness schedule refresh request failed");
                        }
                    }
                }
            }
        }
    });
}

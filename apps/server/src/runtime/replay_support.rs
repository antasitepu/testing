//! Shared historical replay semantics for the runtime baseline and tuning harnesses.
use super::build_facts;
use analysis_domain::{ConfirmedFact, MaterializedProfile, Readiness, ReadinessReason};
use market_domain::{Candle, Symbol, Timeframe};
use market_storage::SessionRepository;
use serde_json::Value;
use sqlx::PgPool;
use std::collections::HashSet;

pub(super) struct History {
    pub(super) candles: Vec<Candle>,
    pub(super) raw_opens: Vec<i64>,
    pub(super) missing_opens: Vec<i64>,
}

pub(super) const RUNTIME_RAW_WINDOW: usize = 1000;

pub(super) fn has_recent_gap(history: &History, timeframe: Timeframe, close: i64) -> bool {
    let end = close + 1;
    let start = history.raw_opens[0].max(end - timeframe.duration_ms() * 200);
    let first = history.missing_opens.partition_point(|open| *open < start);
    history
        .missing_opens
        .get(first)
        .is_some_and(|open| *open + timeframe.duration_ms() <= end)
}

/// The runtime reads the latest 1000 raw candles before session filtering.
pub(super) fn fact_window(history: &History, end: usize, raw_window: usize) -> &[Candle] {
    let close = history.candles[end].close_time;
    let raw_end = history.raw_opens.partition_point(|open| *open <= close);
    let first_open = history.raw_opens[raw_end.saturating_sub(raw_window)];
    let start = history.candles[..=end].partition_point(|candle| candle.open_time < first_open);
    &history.candles[start..=end]
}

pub(super) fn facts_for_window(window: &[Candle]) -> Vec<ConfirmedFact<Value>> {
    if window.len() < 50 {
        Vec::new()
    } else {
        build_facts(window).expect("runtime fact construction")
    }
}

/// The plans' gap rule plus 200 bars of history; bars before the evaluated range
/// (`start`) are never ready.
pub(super) fn research_readiness(
    history: &History,
    timeframe: Timeframe,
    start: usize,
) -> Vec<bool> {
    history
        .candles
        .iter()
        .enumerate()
        .map(|(index, candle)| {
            index >= start.max(200) && !has_recent_gap(history, timeframe, candle.close_time)
        })
        .collect()
}

pub(super) fn frame_readiness(
    profile: &MaterializedProfile,
    unresolved_gap: bool,
    target_count: usize,
    higher_count: Option<usize>,
) -> Readiness {
    if unresolved_gap {
        Readiness::NotReady {
            reason: ReadinessReason::UnresolvedGap,
        }
    } else if target_count < profile.minimum_history_bars {
        Readiness::NotReady {
            reason: ReadinessReason::InsufficientHistory,
        }
    } else if !profile.required_timeframes.is_empty()
        && higher_count.is_none_or(|count| count < profile.minimum_history_bars)
    {
        Readiness::NotReady {
            reason: ReadinessReason::MissingHigherTimeframe,
        }
    } else {
        Readiness::Ready
    }
}

pub(super) async fn common_closed_candle_cutoff(pool: &PgPool, symbol: &Symbol) -> i64 {
    sqlx::query_scalar(
        "SELECT MIN(latest_close) FROM (SELECT MAX(close_time) AS latest_close \
         FROM candles WHERE symbol = $1 AND interval = ANY($2) \
         AND close_time <= (EXTRACT(EPOCH FROM clock_timestamp()) * 1000)::BIGINT \
         GROUP BY interval) closed_history",
    )
    .bind(symbol.as_str())
    .bind(Timeframe::ALL.map(|timeframe| timeframe.as_str()).to_vec())
    .fetch_one(pool)
    .await
    .expect("common closed-candle cutoff")
}

pub(super) async fn load_history(
    pool: &PgPool,
    loader: &crate::tuning_dataset::TuningDatasetLoader,
    symbol: &Symbol,
    timeframe: Timeframe,
    cutoff: i64,
    max_history_bars: usize,
) -> (History, crate::tuning_dataset::DatasetAudit) {
    // Candle close = open + duration - 1; the loader's bound is exclusive.
    let before = cutoff - timeframe.duration_ms() + 2;
    let dataset = loader
        .load(symbol, timeframe, Some(before), max_history_bars)
        .await
        .expect("load session-clean baseline history");
    let session_market: String =
        sqlx::query_scalar("SELECT session_market FROM markets WHERE symbol = $1")
            .bind(symbol.as_str())
            .fetch_one(pool)
            .await
            .expect("load session market");
    let raw_opens: Vec<i64> = sqlx::query_scalar(
        "SELECT open_time FROM candles WHERE symbol = $1 AND interval = $2 \
         AND open_time < $3 ORDER BY open_time",
    )
    .bind(symbol.as_str())
    .bind(timeframe.as_str())
    .bind(before)
    .fetch_all(pool)
    .await
    .expect("raw history window timestamps");
    let sessions = SessionRepository::new(pool.clone())
        .between(&session_market, raw_opens[0], cutoff + 1)
        .await
        .unwrap();
    let present: HashSet<_> = raw_opens.iter().copied().collect();
    let missing_opens =
        market_service::expected_open_times(timeframe, raw_opens[0], cutoff + 1, &sessions)
            .into_iter()
            .filter(|open| !present.contains(open))
            .collect();
    let audit = dataset.audit;
    (
        History {
            candles: dataset.candles,
            raw_opens,
            missing_opens,
        },
        audit,
    )
}

use serde_json::Value;
use std::{
    collections::{HashMap, VecDeque},
    sync::Arc,
    time::Duration,
};
use tokio::sync::Mutex;
use tokio::time::Instant;

#[derive(Clone, Copy, Debug)]
struct Budget {
    limit: u32,
    window: Duration,
}

impl Budget {
    const fn new(limit: u32, window_seconds: u64) -> Self {
        Self {
            limit,
            window: Duration::from_secs(window_seconds),
        }
    }
}

#[derive(Clone, Default)]
pub struct RateLimiter {
    inner: Arc<Mutex<Inner>>,
}

#[derive(Default)]
struct Inner {
    global: Option<Budget>,
    operations: HashMap<String, Budget>,
    global_events: VecDeque<Instant>,
    operation_events: HashMap<String, VecDeque<Instant>>,
}

impl RateLimiter {
    pub fn with_defaults() -> Self {
        let operations = HashMap::from([
            ("getCandleHistory".to_owned(), Budget::new(2, 1)),
            ("getInstrumentCondition".to_owned(), Budget::new(4, 1)),
            ("getAvailableInstrumentList".to_owned(), Budget::new(2, 1)),
            ("getLimits".to_owned(), Budget::new(2, 1)),
        ]);
        let inner = Inner {
            global: Some(Budget::new(15, 1)),
            operations,
            ..Inner::default()
        };
        Self {
            inner: Arc::new(Mutex::new(inner)),
        }
    }

    pub async fn apply_limits(&self, limits: &Value) {
        let section = limits.get("limits").unwrap_or(limits);
        let Some(rest) = section.get("rest") else {
            return;
        };
        let mut inner = self.inner.lock().await;
        if let Some(global) = rest.get("global_account_rate").and_then(parse_budget) {
            inner.global = Some(global);
        }
        if let Some(methods) = rest.get("methods").and_then(Value::as_array) {
            for method in methods {
                let Some(operation) = method.get("api_operation_id").and_then(Value::as_str) else {
                    continue;
                };
                if let Some(budget) = method.get("rate_limit").and_then(parse_budget) {
                    inner.operations.insert(operation.to_owned(), budget);
                }
            }
        }
    }

    pub async fn acquire(&self, operation: &'static str) {
        loop {
            let wait = {
                let mut inner = self.inner.lock().await;
                let now = Instant::now();
                let global = inner.global.unwrap_or(Budget::new(15, 1));
                prune(&mut inner.global_events, now, global.window);
                let global_wait = if inner.global_events.len() >= global.limit as usize {
                    inner
                        .global_events
                        .front()
                        .map(|oldest| (*oldest + global.window).saturating_duration_since(now))
                        .unwrap_or_default()
                } else {
                    Duration::ZERO
                };
                let operation_budget = inner
                    .operations
                    .get(operation)
                    .copied()
                    .unwrap_or(Budget::new(2, 1));
                let operation_wait = {
                    let operation_events = inner
                        .operation_events
                        .entry(operation.to_owned())
                        .or_default();
                    prune(operation_events, now, operation_budget.window);
                    if operation_events.len() >= operation_budget.limit as usize {
                        operation_events
                            .front()
                            .map(|oldest| {
                                (*oldest + operation_budget.window).saturating_duration_since(now)
                            })
                            .unwrap_or_default()
                    } else {
                        Duration::ZERO
                    }
                };
                let wait = global_wait.max(operation_wait);
                if wait.is_zero() {
                    inner.global_events.push_back(now);
                    inner
                        .operation_events
                        .entry(operation.to_owned())
                        .or_default()
                        .push_back(now);
                    return;
                }
                wait
            };
            tokio::time::sleep(wait + Duration::from_millis(2)).await;
        }
    }
}

fn prune(events: &mut VecDeque<Instant>, now: Instant, window: Duration) {
    while let Some(oldest) = events.front() {
        if *oldest + window <= now {
            events.pop_front();
        } else {
            break;
        }
    }
}

fn parse_budget(value: &Value) -> Option<Budget> {
    let limit = value
        .get("limit")
        .and_then(|limit| limit.as_u64().or_else(|| limit.as_f64().map(|v| v as u64)))
        .and_then(|limit| u32::try_from(limit).ok())?;
    if limit == 0 {
        return None;
    }
    let window_seconds = value
        .get("window_seconds")
        .and_then(|window| {
            window
                .as_f64()
                .or_else(|| window.as_u64().map(|value| value as f64))
        })
        .filter(|window| *window > 0.0)?;
    Some(Budget {
        limit,
        window: Duration::from_secs_f64(window_seconds),
    })
}

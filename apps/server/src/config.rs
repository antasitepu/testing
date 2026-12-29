use market_domain::Symbol;
use std::{collections::HashMap, net::SocketAddr, path::PathBuf};
use url::Url;

use crate::session_history::SessionHistoryConfig;

const DEFAULT_BIND: &str = "127.0.0.1:3000";
const DEFAULT_SYMBOL: &str = "XAUUSD";
const DEFAULT_STATIC_DIR: &str = "web/dist";
const REQUIRED_INITIAL_HISTORY_LIMIT: u16 = 1_000;
const DEFAULT_BACKFILL_PAGE_LIMIT: u16 = 1_000;
const MAX_BACKFILL_PAGE_LIMIT: u16 = 1_000;
const DEFAULT_ANALYSIS_WORKER_ID: &str = "local-1";
const DEFAULT_ANALYSIS_LEASE_SECONDS: u16 = 30;
const DEFAULT_ANALYSIS_BARRIER_GRACE_SECONDS: u16 = 10;
const DEFAULT_BACKTEST_MAX_CONCURRENT_RUNS: u16 = 1;
const DEFAULT_SESSION_OVERRIDES_PATH: &str = "config/commodity-session-overrides.json";
/// Shipped in every release by `deploy/release.sh` from the private `research/models`.
const DEFAULT_RANGE_FORECAST_MODEL_PATHS: [&str; 2] = [
    "models/range-forecast-xauusd-15m-vol-v1.json",
    "models/range-forecast-xauusd-30m-vol-v1.json",
];
/// Shipped in every release by `deploy/release.sh`.
const DEFAULT_MACRO_EVENTS_PATH: &str = "config/macro-events.json";
const DEFAULT_SESSION_POLICY_VERSION: &str = "commodity-session-policy-v2";

#[derive(Clone)]
pub struct ExnessPrivateKey(String);

impl ExnessPrivateKey {
    pub fn new(value: impl Into<String>) -> Self {
        Self(value.into())
    }

    pub fn expose(&self) -> &str {
        &self.0
    }
}

impl std::fmt::Debug for ExnessPrivateKey {
    fn fmt(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        formatter.write_str("<redacted>")
    }
}

#[derive(Debug, thiserror::Error)]
pub enum ConfigError {
    #[error("missing environment variable {0}")]
    Missing(&'static str),
    #[error("invalid environment variable {name}: {message}")]
    Invalid { name: &'static str, message: String },
    #[error("APP_BIND must use a loopback address")]
    NonLoopback,
}

#[derive(Clone)]
pub struct TurnstileConfig {
    pub site_key: String,
    pub(crate) secret: String,
    pub(crate) hostname: Option<String>,
}

impl std::fmt::Debug for TurnstileConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("TurnstileConfig").finish_non_exhaustive()
    }
}

#[derive(Clone, Debug)]
pub struct AppConfig {
    pub bind: SocketAddr,
    /// The one public host a reverse proxy may forward, besides loopback.
    pub public_host: Option<String>,
    /// Application login. Always on with a public host; `APP_AUTH=on` enables it locally.
    pub auth_required: bool,
    pub turnstile: Option<TurnstileConfig>,
    pub database_url: String,
    pub exness_api_key: String,
    pub exness_private_key: ExnessPrivateKey,
    pub exness_account_id: String,
    pub exness_discovery_base_url: Url,
    pub symbol: Symbol,
    pub static_dir: PathBuf,
    pub initial_history_limit: u16,
    pub backfill_page_limit: u16,
    pub analysis_worker_id: String,
    pub analysis_lease_seconds: u16,
    pub analysis_barrier_grace_seconds: u16,
    pub backtest_max_concurrent_runs: u16,
    pub session_history: SessionHistoryConfig,
    /// Frozen display-only range forecast models: `RANGE_FORECAST_MODEL_PATHS`
    /// (comma-separated) or legacy `RANGE_FORECAST_MODEL_PATH`, release defaults
    /// when unset, empty when set to `off`.
    pub range_forecast_models: Vec<PathBuf>,
    /// Release calendar for the Range card (`MACRO_EVENTS_PATH`).
    pub macro_events: PathBuf,
}

impl AppConfig {
    pub fn from_env() -> Result<Self, ConfigError> {
        dotenvy::dotenv().ok();
        Self::from_values(&std::env::vars().collect())
    }

    pub fn from_values(values: &HashMap<String, String>) -> Result<Self, ConfigError> {
        let database_url = required(values, "DATABASE_URL")?;
        let bind = parse_socket(values, "APP_BIND", DEFAULT_BIND)?;
        if !bind.ip().is_loopback() {
            return Err(ConfigError::NonLoopback);
        }
        let public_host = parse_public_host(values)?;
        let turnstile = match (
            value_or(values, "TURNSTILE_SITE_KEY", "").trim(),
            value_or(values, "TURNSTILE_SECRET_KEY", "").trim(),
        ) {
            ("", "") => None,
            ("", _) => return Err(ConfigError::Missing("TURNSTILE_SITE_KEY")),
            (_, "") => return Err(ConfigError::Missing("TURNSTILE_SECRET_KEY")),
            (site_key, secret) => Some(TurnstileConfig {
                site_key: site_key.to_owned(),
                secret: secret.to_owned(),
                hostname: public_host.clone(),
            }),
        };
        let auth_required = match value_or(values, "APP_AUTH", "").trim() {
            "on" => true,
            "" => public_host.is_some(),
            "off" if public_host.is_none() => false,
            "off" => {
                return Err(invalid(
                    "APP_AUTH",
                    "login cannot be turned off while APP_PUBLIC_HOST is set",
                ));
            }
            _ => return Err(invalid("APP_AUTH", "must be on or off")),
        };

        let exness_api_key = required(values, "EXN_API_KEY")?;
        let exness_private_key = ExnessPrivateKey(required(values, "EXN_PRIVATE_KEY")?);
        let exness_account_id = required(values, "EXN_ACCOUNT_ID")?;
        if !exness_account_id.bytes().all(|byte| byte.is_ascii_digit())
            || exness_account_id.starts_with('0')
        {
            return Err(invalid(
                "EXN_ACCOUNT_ID",
                "must be a positive decimal account id",
            ));
        }
        let exness_discovery_base_url =
            parse_url(values, "EXN_DISCOVERY_BASE_URL", "", &["http", "https"])?;
        let symbol = Symbol::new(value_or(values, "EXN_SYMBOL", DEFAULT_SYMBOL))
            .map_err(|error| invalid("EXN_SYMBOL", error.to_string()))?;
        let initial_history_limit = parse_u16(
            values,
            "INITIAL_HISTORY_LIMIT",
            REQUIRED_INITIAL_HISTORY_LIMIT,
        )?;
        if initial_history_limit != REQUIRED_INITIAL_HISTORY_LIMIT {
            return Err(invalid(
                "INITIAL_HISTORY_LIMIT",
                "must be exactly 1000 for the Phase 1 history contract",
            ));
        }
        let backfill_page_limit =
            parse_u16(values, "BACKFILL_PAGE_LIMIT", DEFAULT_BACKFILL_PAGE_LIMIT)?;
        if !(1..=MAX_BACKFILL_PAGE_LIMIT).contains(&backfill_page_limit) {
            return Err(invalid("BACKFILL_PAGE_LIMIT", "must be between 1 and 1000"));
        }
        let analysis_worker_id =
            value_or(values, "ANALYSIS_WORKER_ID", DEFAULT_ANALYSIS_WORKER_ID).to_owned();
        let analysis_lease_seconds = parse_positive_u16(
            values,
            "ANALYSIS_LEASE_SECONDS",
            DEFAULT_ANALYSIS_LEASE_SECONDS,
        )?;
        let analysis_barrier_grace_seconds = parse_positive_u16(
            values,
            "ANALYSIS_BARRIER_GRACE_SECONDS",
            DEFAULT_ANALYSIS_BARRIER_GRACE_SECONDS,
        )?;
        let backtest_max_concurrent_runs = parse_positive_u16(
            values,
            "BACKTEST_MAX_CONCURRENT_RUNS",
            DEFAULT_BACKTEST_MAX_CONCURRENT_RUNS,
        )?;

        Ok(Self {
            bind,
            public_host,
            auth_required,
            turnstile,
            database_url,
            exness_api_key,
            exness_private_key,
            exness_account_id,
            exness_discovery_base_url,
            symbol,
            static_dir: PathBuf::from(value_or(values, "STATIC_DIR", DEFAULT_STATIC_DIR)),
            initial_history_limit,
            backfill_page_limit,
            analysis_worker_id,
            analysis_lease_seconds,
            analysis_barrier_grace_seconds,
            backtest_max_concurrent_runs,
            session_history: SessionHistoryConfig {
                overrides_path: PathBuf::from(value_or(
                    values,
                    "MARKET_SESSION_OVERRIDES_PATH",
                    DEFAULT_SESSION_OVERRIDES_PATH,
                )),
                policy_version: value_or(
                    values,
                    "MARKET_SESSION_POLICY_VERSION",
                    DEFAULT_SESSION_POLICY_VERSION,
                )
                .to_owned(),
            },
            range_forecast_models: match values
                .get("RANGE_FORECAST_MODEL_PATHS")
                .or_else(|| values.get("RANGE_FORECAST_MODEL_PATH"))
                .map(|value| value.trim())
            {
                None => DEFAULT_RANGE_FORECAST_MODEL_PATHS
                    .into_iter()
                    .map(PathBuf::from)
                    .collect(),
                Some("" | "off") => Vec::new(),
                Some(paths) => paths
                    .split(',')
                    .map(str::trim)
                    .filter(|path| !path.is_empty())
                    .map(PathBuf::from)
                    .collect(),
            },
            macro_events: PathBuf::from(value_or(
                values,
                "MACRO_EVENTS_PATH",
                DEFAULT_MACRO_EVENTS_PATH,
            )),
        })
    }
}

fn required(values: &HashMap<String, String>, name: &'static str) -> Result<String, ConfigError> {
    values
        .get(name)
        .map(|value| value.trim())
        .filter(|value| !value.is_empty())
        .map(str::to_owned)
        .ok_or(ConfigError::Missing(name))
}

fn value_or<'a>(values: &'a HashMap<String, String>, name: &str, default: &'a str) -> &'a str {
    values
        .get(name)
        .map(String::as_str)
        .filter(|value| !value.trim().is_empty())
        .unwrap_or(default)
}

fn parse_socket(
    values: &HashMap<String, String>,
    name: &'static str,
    default: &str,
) -> Result<SocketAddr, ConfigError> {
    value_or(values, name, default)
        .parse()
        .map_err(|error| invalid(name, format!("invalid socket address: {error}")))
}

fn parse_public_host(values: &HashMap<String, String>) -> Result<Option<String>, ConfigError> {
    let host = value_or(values, "APP_PUBLIC_HOST", "")
        .trim()
        .to_ascii_lowercase();
    if host.is_empty() {
        return Ok(None);
    }
    let labels: Vec<&str> = host.split('.').collect();
    let valid_label = |label: &&str| {
        !label.is_empty()
            && !label.starts_with('-')
            && !label.ends_with('-')
            && label
                .bytes()
                .all(|byte| byte.is_ascii_lowercase() || byte.is_ascii_digit() || byte == b'-')
    };
    let numeric_top_level = labels
        .last()
        .is_some_and(|label| label.bytes().all(|byte| byte.is_ascii_digit()));
    if labels.len() < 2 || !labels.iter().all(valid_label) || numeric_top_level {
        return Err(invalid("APP_PUBLIC_HOST", "must be a bare host name"));
    }
    Ok(Some(host))
}

fn parse_url(
    values: &HashMap<String, String>,
    name: &'static str,
    default: &str,
    schemes: &[&str],
) -> Result<Url, ConfigError> {
    let url = Url::parse(value_or(values, name, default))
        .map_err(|error| invalid(name, format!("invalid URL: {error}")))?;
    if !schemes.contains(&url.scheme()) {
        return Err(invalid(
            name,
            format!("scheme must be one of {}", schemes.join(", ")),
        ));
    }
    Ok(url)
}

fn parse_u16(
    values: &HashMap<String, String>,
    name: &'static str,
    default: u16,
) -> Result<u16, ConfigError> {
    match values.get(name) {
        Some(value) if !value.trim().is_empty() => value
            .parse()
            .map_err(|error| invalid(name, format!("invalid integer: {error}"))),
        _ => Ok(default),
    }
}

fn invalid(name: &'static str, message: impl Into<String>) -> ConfigError {
    ConfigError::Invalid {
        name,
        message: message.into(),
    }
}

fn parse_positive_u16(
    values: &HashMap<String, String>,
    name: &'static str,
    default: u16,
) -> Result<u16, ConfigError> {
    let value = parse_u16(values, name, default)?;
    if value == 0 {
        return Err(invalid(name, "must be greater than 0"));
    }
    Ok(value)
}

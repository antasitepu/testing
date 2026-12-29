use gold_monitoring_server::config::{AppConfig, ConfigError};
use std::collections::HashMap;

const TEST_PRIVATE_KEY: &str = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a";

fn values() -> HashMap<String, String> {
    HashMap::from([
        (
            "DATABASE_URL".to_owned(),
            "postgres://localhost/gold_monitoring".to_owned(),
        ),
        ("EXN_API_KEY".to_owned(), "exnsk-test".to_owned()),
        ("EXN_PRIVATE_KEY".to_owned(), TEST_PRIVATE_KEY.to_owned()),
        ("EXN_ACCOUNT_ID".to_owned(), "123456".to_owned()),
        (
            "EXN_DISCOVERY_BASE_URL".to_owned(),
            "https://gateway.example".to_owned(),
        ),
    ])
}

#[test]
fn production_defaults_are_loopback_and_use_exness_xauusd() {
    let config = AppConfig::from_values(&values()).unwrap();

    assert!(config.bind.ip().is_loopback());
    assert_eq!(config.bind.port(), 3000);
    assert_eq!(
        config.exness_discovery_base_url.as_str(),
        "https://gateway.example/"
    );
    assert_eq!(config.symbol.as_str(), "XAUUSD");
    assert!(!format!("{config:?}").contains(TEST_PRIVATE_KEY));
    assert_eq!(config.initial_history_limit, 1_000);
    assert_eq!(config.backfill_page_limit, 1_000);
    assert_eq!(config.analysis_worker_id, "local-1");
    assert_eq!(config.analysis_lease_seconds, 30);
    assert_eq!(config.analysis_barrier_grace_seconds, 10);
    assert_eq!(config.backtest_max_concurrent_runs, 1);
    assert_eq!(
        config.session_history.overrides_path,
        std::path::PathBuf::from("config/commodity-session-overrides.json")
    );
    assert_eq!(
        config.session_history.policy_version,
        "commodity-session-policy-v2"
    );
    assert_eq!(
        config.range_forecast_models,
        vec![
            std::path::PathBuf::from("models/range-forecast-xauusd-15m-vol-v1.json"),
            std::path::PathBuf::from("models/range-forecast-xauusd-30m-vol-v1.json"),
        ]
    );
    assert_eq!(
        config.macro_events,
        std::path::PathBuf::from("config/macro-events.json")
    );
}

#[test]
fn range_forecast_model_paths_can_be_replaced_or_switched_off() {
    let mut custom = values();
    custom.insert(
        "RANGE_FORECAST_MODEL_PATHS".to_owned(),
        " research/models/a.json , research/models/b.json ".to_owned(),
    );
    assert_eq!(
        AppConfig::from_values(&custom)
            .unwrap()
            .range_forecast_models,
        vec![
            std::path::PathBuf::from("research/models/a.json"),
            std::path::PathBuf::from("research/models/b.json"),
        ]
    );
    let mut legacy = values();
    legacy.insert(
        "RANGE_FORECAST_MODEL_PATH".to_owned(),
        "research/models/m.json".to_owned(),
    );
    assert_eq!(
        AppConfig::from_values(&legacy)
            .unwrap()
            .range_forecast_models,
        vec![std::path::PathBuf::from("research/models/m.json")]
    );
    for disabled in ["off", ""] {
        let mut off = values();
        off.insert("RANGE_FORECAST_MODEL_PATHS".to_owned(), disabled.to_owned());
        assert!(
            AppConfig::from_values(&off)
                .unwrap()
                .range_forecast_models
                .is_empty()
        );
    }
}

#[test]
fn database_url_is_required_and_must_not_be_blank() {
    assert!(matches!(
        AppConfig::from_values(&HashMap::new()),
        Err(ConfigError::Missing("DATABASE_URL"))
    ));
    let mut blank = values();
    blank.insert("DATABASE_URL".to_owned(), "  ".to_owned());
    assert!(matches!(
        AppConfig::from_values(&blank),
        Err(ConfigError::Missing("DATABASE_URL"))
    ));
}

#[test]
fn bind_address_must_be_loopback() {
    let mut config = values();
    config.insert("APP_BIND".to_owned(), "0.0.0.0:3000".to_owned());

    assert!(matches!(
        AppConfig::from_values(&config),
        Err(ConfigError::NonLoopback)
    ));
}

#[test]
fn public_host_is_optional_and_must_be_a_bare_host_name() {
    assert_eq!(AppConfig::from_values(&values()).unwrap().public_host, None);

    let mut public = values();
    public.insert("APP_PUBLIC_HOST".to_owned(), "Trade.Example.com".to_owned());
    assert_eq!(
        AppConfig::from_values(&public)
            .unwrap()
            .public_host
            .as_deref(),
        Some("trade.example.com")
    );

    for bad in [
        "https://trade.example.com",
        "trade.example.com:443",
        "trade.example.com/path",
        "localhost",
        "10.0.0.5",
        "a..example.com",
        "-a.example.com",
    ] {
        let mut config = values();
        config.insert("APP_PUBLIC_HOST".to_owned(), bad.to_owned());
        assert!(
            matches!(
                AppConfig::from_values(&config),
                Err(ConfigError::Invalid {
                    name: "APP_PUBLIC_HOST",
                    ..
                })
            ),
            "{bad}"
        );
    }
}

#[test]
fn history_limits_are_bounded() {
    let mut initial = values();
    initial.insert("INITIAL_HISTORY_LIMIT".to_owned(), "999".to_owned());
    assert!(matches!(
        AppConfig::from_values(&initial),
        Err(ConfigError::Invalid {
            name: "INITIAL_HISTORY_LIMIT",
            ..
        })
    ));

    let mut backfill = values();
    backfill.insert("BACKFILL_PAGE_LIMIT".to_owned(), "1001".to_owned());
    assert!(matches!(
        AppConfig::from_values(&backfill),
        Err(ConfigError::Invalid {
            name: "BACKFILL_PAGE_LIMIT",
            ..
        })
    ));

    let mut workers = values();
    workers.insert("BACKTEST_MAX_CONCURRENT_RUNS".to_owned(), "0".to_owned());
    assert!(matches!(
        AppConfig::from_values(&workers),
        Err(ConfigError::Invalid {
            name: "BACKTEST_MAX_CONCURRENT_RUNS",
            ..
        })
    ));
}

#[test]
fn endpoint_schemes_and_exness_identity_are_validated() {
    let mut discovery = values();
    discovery.insert(
        "EXN_DISCOVERY_BASE_URL".to_owned(),
        "file:///tmp/exness".to_owned(),
    );
    assert!(matches!(
        AppConfig::from_values(&discovery),
        Err(ConfigError::Invalid {
            name: "EXN_DISCOVERY_BASE_URL",
            ..
        })
    ));

    let mut account = values();
    account.insert("EXN_ACCOUNT_ID".to_owned(), "abc".to_owned());
    assert!(matches!(
        AppConfig::from_values(&account),
        Err(ConfigError::Invalid {
            name: "EXN_ACCOUNT_ID",
            ..
        })
    ));

    let mut symbol = values();
    symbol.insert("EXN_SYMBOL".to_owned(), "xau/usd".to_owned());
    assert!(matches!(
        AppConfig::from_values(&symbol),
        Err(ConfigError::Invalid {
            name: "EXN_SYMBOL",
            ..
        })
    ));
}

#[test]
fn login_follows_the_public_host_and_cannot_be_turned_off_there() {
    assert!(!AppConfig::from_values(&values()).unwrap().auth_required);

    let mut local_login = values();
    local_login.insert("APP_AUTH".to_owned(), "on".to_owned());
    assert!(AppConfig::from_values(&local_login).unwrap().auth_required);

    let mut public = values();
    public.insert("APP_PUBLIC_HOST".to_owned(), "trade.example.com".to_owned());
    assert!(AppConfig::from_values(&public).unwrap().auth_required);

    public.insert("APP_AUTH".to_owned(), "off".to_owned());
    assert!(matches!(
        AppConfig::from_values(&public),
        Err(ConfigError::Invalid {
            name: "APP_AUTH",
            ..
        })
    ));
}

#[test]
fn turnstile_keys_must_be_configured_together() {
    let mut settings = values();
    assert!(
        AppConfig::from_values(&settings)
            .unwrap()
            .turnstile
            .is_none()
    );
    settings.insert("TURNSTILE_SECRET_KEY".into(), "test-secret".into());
    assert!(matches!(
        AppConfig::from_values(&settings),
        Err(ConfigError::Missing("TURNSTILE_SITE_KEY"))
    ));
    settings.insert("TURNSTILE_SITE_KEY".into(), "test-site".into());
    let keys = AppConfig::from_values(&settings)
        .unwrap()
        .turnstile
        .unwrap();
    assert_eq!(keys.site_key, "test-site");
    assert!(!format!("{keys:?}").contains("test-secret"));
    settings.remove("TURNSTILE_SECRET_KEY");
    assert!(matches!(
        AppConfig::from_values(&settings),
        Err(ConfigError::Missing("TURNSTILE_SECRET_KEY"))
    ));
}

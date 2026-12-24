\set ON_ERROR_STOP on

INSERT INTO markets (
    symbol,
    enabled,
    status,
    price_tick,
    onboard_time,
    session_market
) VALUES (
    'XAUUSD',
    TRUE,
    'TRADING',
    0.01,
    1782079200000,
    'COMMODITY'
);

INSERT INTO configuration_releases (
    release_id,
    symbol,
    mode,
    lifecycle,
    validation_summary,
    activated_at
) VALUES (
    '10000000-0000-7000-8000-000000000001',
    'XAUUSD',
    'PAPER_ACTIVE',
    'ACTIVE',
    '{"fixture":"migration-rehearsal"}'::jsonb,
    NOW()
);

INSERT INTO signals (
    signal_id,
    symbol,
    plan,
    interval,
    definition,
    evidence,
    release_id,
    algorithm_version,
    parameter_version,
    created_at
) VALUES (
    '20000000-0000-7000-8000-000000000001',
    'XAUUSD',
    'ICT',
    '1m',
    '{
        "signalId":"20000000-0000-7000-8000-000000000001",
        "symbol":"XAUUSD",
        "plan":"ICT",
        "targetTimeframe":"1m",
        "evaluatedAt":1782151000000,
        "direction":"BUY",
        "executionInstruction":"LIMIT_ZONE",
        "entryZone":{"low":"4100","high":"4110"},
        "projectedEntry":"4105",
        "stopLoss":"3000",
        "primaryTarget":"5000",
        "referenceLevels":[],
        "riskReward":"2",
        "preEntryValidation":null,
        "confidence":"1",
        "evidence":[],
        "effectiveAt":1782151000000,
        "detectedAt":1782151000000,
        "publishedAt":1782151000000,
        "releaseId":"10000000-0000-7000-8000-000000000001",
        "algorithmVersion":"ict-rehearsal-v1",
        "parameterVersion":"ict-1m-rehearsal-v1",
        "createdAt":1782151000000,
        "expiresAt":null
    }'::jsonb,
    '[]'::jsonb,
    '10000000-0000-7000-8000-000000000001',
    'ict-rehearsal-v1',
    'ict-1m-rehearsal-v1',
    NOW()
);

INSERT INTO virtual_trades (
    virtual_trade_id,
    signal_id,
    symbol,
    plan,
    interval,
    direction,
    trade_state,
    actual_entry_time,
    actual_entry_price,
    primary_target,
    reference_levels,
    initial_stop,
    active_stop,
    position_stage,
    trade_health,
    remaining_fraction,
    realized_fraction,
    realized_r,
    release_id,
    algorithm_version,
    parameter_version,
    execution_model,
    ambiguity,
    result
) VALUES (
    '30000000-0000-7000-8000-000000000001',
    '20000000-0000-7000-8000-000000000001',
    'XAUUSD',
    'ICT',
    '1m',
    'BUY',
    'OPEN',
    1782151000000,
    4105,
    5000,
    '[]'::jsonb,
    3000,
    3000,
    'LEGACY',
    'HEALTHY',
    1,
    0,
    0,
    '10000000-0000-7000-8000-000000000001',
    'ict-rehearsal-v1',
    'ict-1m-rehearsal-v1',
    'LIVE_TRADE',
    'NONE',
    '{"grossR":null,"mfeR":"0","maeR":"0","durationMs":null,"exitReason":null}'::jsonb
);

INSERT INTO tracker_states (
    signal_id,
    symbol,
    state,
    tracking_health
) VALUES (
    '20000000-0000-7000-8000-000000000001',
    'XAUUSD',
    '{
        "signalId":"20000000-0000-7000-8000-000000000001",
        "virtualTradeId":"30000000-0000-7000-8000-000000000001",
        "tradeState":"OPEN",
        "positionStage":"LEGACY",
        "remainingFraction":"1",
        "realizedFraction":"0",
        "realizedR":"0"
    }'::jsonb,
    'LIVE'
);

INSERT INTO market_event_cursors (
    symbol,
    last_processed_agg_trade_id,
    last_trade_time
) VALUES (
    'XAUUSD',
    42,
    1782151000000
);

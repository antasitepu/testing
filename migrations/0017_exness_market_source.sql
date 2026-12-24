ALTER TABLE market_sessions
    DROP CONSTRAINT market_sessions_source_kind_check;

ALTER TABLE market_sessions
    ADD CONSTRAINT market_sessions_source_kind_check
        CHECK (source_kind IN ('EXNESS_API', 'DERIVED_WEEKLY', 'MANUAL_OVERRIDE', 'BINANCE_API'));

ALTER TABLE market_sessions
    ALTER COLUMN source_kind SET DEFAULT 'EXNESS_API';

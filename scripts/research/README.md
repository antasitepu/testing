# Research Scripts Archive

Scripts in this directory are historical research tooling from the Binance
`XAUUSDT` era. Production runtime now uses the official Exness Trader API with
`XAUUSD` only; these scripts are not part of the live ingestion, analysis, or
deployment path.

The `XAUUSDT` range forecast models under `research/models/` are historical
artifacts. The validated Exness `XAUUSD` models are the ATR-HAR seasonal
`research/models/range-forecast-xauusd-15m-vol-v1.json` and HARP
`research/models/range-forecast-xauusd-30m-vol-v1.json`; they are display-only
and `deploy/release.sh` ships both so the Range card follows the active
timeframe. In `research/ledger.jsonl`, legacy spot `XAUUSD:` keys remain
historical; Exness `XAUUSD` research events use the `EXNESS_XAUUSD:` namespace.

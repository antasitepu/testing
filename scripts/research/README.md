# Research Scripts Archive

Scripts in this directory are historical research tooling from the Binance
`XAUUSDT` era. Production runtime now uses the official Exness Trader API with
`XAUUSD` only; these scripts are not part of the live ingestion, analysis, or
deployment path.

In particular, range forecast models under `research/models/` were trained on
`XAUUSDT` and are disabled by default (`RANGE_FORECAST_MODEL_PATH` unset/off)
until a new model is trained and validated on Exness `XAUUSD` data.

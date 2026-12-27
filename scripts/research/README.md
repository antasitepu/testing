# Research Scripts Archive

Scripts in this directory are historical research tooling from the Binance
`XAUUSDT` era. Production runtime now uses the official Exness Trader API with
`XAUUSD` only; these scripts are not part of the live ingestion, analysis, or
deployment path.

The `XAUUSDT` range forecast models under `research/models/` are historical
artifacts. The validated Exness `XAUUSD` model is
`research/models/range-forecast-xauusd-15m-vol-v1.json`; it is display-only and
shipped to production by `deploy/release.sh` as the default range forecast.

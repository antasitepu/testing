async function fetchJson(url, signal) {
  const response = await fetch(url, {
    headers: { Accept: "application/json" },
    signal
  });

  let body;
  try {
    body = await response.json();
  } catch {
    body = {};
  }

  if (!response.ok) {
    throw {
      code: body.code ?? "HTTP_ERROR",
      message: body.message ?? `Request failed with ${response.status}`
    };
  }
  return body;
}

function decimalNumber(value, field) {
  if (
    (typeof value !== "string" && typeof value !== "number") ||
    String(value).trim() === ""
  ) {
    throw new TypeError(`Invalid decimal in ${field}`);
  }
  const result = Number(value);
  if (!Number.isFinite(result)) {
    throw new TypeError(`Invalid decimal in ${field}`);
  }
  return result;
}

export function toChartCandle(dto) {
  return {
    time: Math.floor(dto.openTime / 1000),
    open: decimalNumber(dto.open, "open"),
    high: decimalNumber(dto.high, "high"),
    low: decimalNumber(dto.low, "low"),
    close: decimalNumber(dto.close, "close"),
    closeTime: dto.closeTime ?? null
  };
}

export function fetchMarkets(signal) {
  return fetchJson("/api/v1/markets", signal);
}

export function fetchCandles({
  symbol,
  interval,
  before,
  limit = 1000,
  signal
}) {
  const query = new URLSearchParams({ symbol, interval, limit: String(limit) });
  if (before !== undefined && before !== null) {
    query.set("before", String(before));
  }
  return fetchJson(`/api/v1/candles?${query}`, signal);
}

export function fetchSupportResistance({
  symbol,
  interval,
  limit = 20,
  lookback = 2000,
  signal
}) {
  const query = new URLSearchParams({
    symbol,
    interval,
    limit: String(limit),
    lookback: String(lookback)
  });
  return fetchJson(`/api/v1/support-resistance?${query}`, signal);
}

export function fetchChartAreas({
  symbol,
  interval,
  limit = 30,
  lookback = 1000,
  signal
}) {
  const query = new URLSearchParams({
    symbol,
    interval,
    limit: String(limit),
    lookback: String(lookback)
  });
  return fetchJson(`/api/v1/chart-areas?${query}`, signal);
}

export function fetchRsiMetrics({ symbol, signal }) {
  const query = new URLSearchParams({ symbol });
  return fetchJson(`/api/v1/market-metrics/rsi?${query}`, signal);
}

/** Display only: multi-timeframe confluence bias from chart areas. */
export function fetchMarketBias({ symbol, signal }) {
  const query = new URLSearchParams({ symbol });
  return fetchJson(`/api/v1/market-metrics/bias?${query}`, signal);
}

/** Display only: typical high-low range of the coming bars (vol-v1 model). */
export function fetchRangeForecast({ symbol, interval, signal }) {
  const query = new URLSearchParams({ symbol });
  if (interval) {
    query.set("interval", interval);
  }
  return fetchJson(`/api/v1/market-metrics/range-forecast?${query}`, signal);
}

export function openMarketStream({ symbol, interval, onEvent, onError }) {
  const query = new URLSearchParams({ symbol, interval });
  const source = new EventSource(`/api/v1/market-stream?${query}`);
  for (const type of ["snapshot", "forming", "closed", "status", "resync"]) {
    source.addEventListener(type, (event) => {
      onEvent(type, JSON.parse(event.data));
    });
  }
  source.onerror = onError;

  return {
    close() {
      source.close();
    }
  };
}

export const TIMEFRAME_SECONDS = Object.freeze({
  "1m": 60,
  "5m": 300,
  "15m": 900,
  "30m": 1800,
  "1h": 3600,
  "4h": 14400,
  "1d": 86400
});

export function overlayStartTime(timestampMs, timeframe) {
  const seconds = Number(timestampMs) / 1000;
  const interval = TIMEFRAME_SECONDS[timeframe];
  if (!Number.isFinite(seconds) || !interval) {
    return null;
  }
  return Math.floor(seconds / interval) * interval;
}

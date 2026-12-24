const PREFIX = "gold-monitoring.chart-range-v2";

export function chartRangeKey(symbol, interval) {
  return `${PREFIX}:${symbol}:${interval}`;
}

export function readChartRange(storage, symbol, interval) {
  try {
    const parsed = JSON.parse(storage?.getItem?.(chartRangeKey(symbol, interval)) || "null");
    if (!Number.isFinite(parsed?.from) || !Number.isFinite(parsed?.to) || parsed.from >= parsed.to) {
      return null;
    }
    return { from: parsed.from, to: parsed.to };
  } catch {
    return null;
  }
}

export function writeChartRange(storage, symbol, interval, range) {
  if (!Number.isFinite(range?.from) || !Number.isFinite(range?.to) || range.from >= range.to) {
    return;
  }
  try {
    storage?.setItem?.(chartRangeKey(symbol, interval), JSON.stringify({
      from: range.from,
      to: range.to
    }));
  } catch {
    // Range persistence is optional when browser storage is unavailable/full.
  }
}

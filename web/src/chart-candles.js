// Candle bookkeeping for the chart overlays. First/last open times are tracked
// incrementally so per-tick zone positioning never spreads every key (O(N) per
// zone, RangeError on very large histories).
export function createChartCandles() {
  const candles = new Map();
  let firstTime = null;
  let lastTime = null;
  // Map insertion order, matching the previous `[...candles.values()].at(-1)`.
  let lastInsertedTime = null;

  function upsert(candle) {
    if (!candles.has(candle.time)) {
      lastInsertedTime = candle.time;
    }
    candles.set(candle.time, candle);
    firstTime = firstTime === null ? candle.time : Math.min(firstTime, candle.time);
    lastTime = lastTime === null ? candle.time : Math.max(lastTime, candle.time);
  }

  return {
    get size() {
      return candles.size;
    },
    replace(history) {
      candles.clear();
      firstTime = null;
      lastTime = null;
      lastInsertedTime = null;
      for (const candle of history) {
        upsert(candle);
      }
    },
    upsert,
    values: () => [...candles.values()].sort((left, right) => left.time - right.time),
    firstTime: () => firstTime,
    lastTime: () => lastTime,
    latest: () => (lastInsertedTime === null ? undefined : candles.get(lastInsertedTime))
  };
}

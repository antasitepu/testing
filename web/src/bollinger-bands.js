export const DEFAULT_BOLLINGER_PERIOD = 20;
export const DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER = 2;

/**
 * Bollinger Bands over a sorted candle series. Uses population standard
 * deviation over the rolling window, matching analysis-core's runtime facts.
 */
export function calculateBollingerBands(
  candles,
  {
    period = DEFAULT_BOLLINGER_PERIOD,
    deviationMultiplier = DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER
  } = {}
) {
  if (!Array.isArray(candles) || candles.length < period) {
    return [];
  }
  if (!Number.isInteger(period) || period <= 0) {
    return [];
  }
  if (!Number.isFinite(deviationMultiplier) || deviationMultiplier <= 0) {
    return [];
  }
  const points = [];
  for (let index = period - 1; index < candles.length; index += 1) {
    const point = bollingerPoint(candles, index, period, deviationMultiplier);
    if (point) {
      points.push(point);
    }
  }
  return points;
}

function bollingerPoint(candles, index, period, deviationMultiplier) {
  const start = index + 1 - period;
  let sum = 0;
  for (let cursor = start; cursor <= index; cursor += 1) {
    const close = Number(candles[cursor].close);
    if (!Number.isFinite(close)) {
      return null;
    }
    sum += close;
  }
  const middle = sum / period;
  let squaredDeviations = 0;
  for (let cursor = start; cursor <= index; cursor += 1) {
    const close = Number(candles[cursor].close);
    const difference = close - middle;
    squaredDeviations += difference * difference;
  }
  const deviation = Math.sqrt(squaredDeviations / period);
  const band = deviation * deviationMultiplier;
  return {
    time: candles[index].time,
    upper: roundSix(middle + band),
    middle: roundSix(middle),
    lower: roundSix(middle - band)
  };
}

function roundSix(value) {
  return Math.round(value * 1_000_000) / 1_000_000;
}

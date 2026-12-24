export const SUPPORT_RESISTANCE_TIMEFRAME_ORDER = Object.freeze([
  "1m",
  "5m",
  "15m",
  "30m",
  "1h",
  "4h",
  "1d"
]);

export function supportResistanceRequestTimeframes({
  activeTimeframe,
  marketTimeframes = SUPPORT_RESISTANCE_TIMEFRAME_ORDER,
  includeHigherTimeframes = false
}) {
  if (!includeHigherTimeframes) {
    return [activeTimeframe];
  }
  const activeRank = timeframeRank(activeTimeframe);
  const available = marketTimeframes.filter((timeframe) => timeframeRank(timeframe) >= activeRank);
  return available.length > 0 ? available : [activeTimeframe];
}

export function supportResistanceZoneVisible({
  zoneTimeframe,
  activeTimeframe,
  marketTimeframes = SUPPORT_RESISTANCE_TIMEFRAME_ORDER,
  includeHigherTimeframes = false
}) {
  if (zoneTimeframe === activeTimeframe) {
    return true;
  }
  if (!includeHigherTimeframes || !marketTimeframes.includes(zoneTimeframe)) {
    return false;
  }
  return timeframeRank(zoneTimeframe) > timeframeRank(activeTimeframe);
}

function timeframeRank(timeframe) {
  const rank = SUPPORT_RESISTANCE_TIMEFRAME_ORDER.indexOf(timeframe);
  return rank === -1 ? Number.POSITIVE_INFINITY : rank;
}

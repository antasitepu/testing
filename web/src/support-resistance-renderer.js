import { overlayStartTime } from "./overlay-time.js";
import { supportResistanceZoneVisible } from "./support-resistance-scope.js";

export const SUPPORT_RESISTANCE_COLORS = Object.freeze({
  SUPPORT: "rgba(34, 197, 94, 0.18)",
  RESISTANCE: "rgba(239, 68, 68, 0.18)"
});

const SUPPORT_RESISTANCE_MIN_HEIGHT = 18;

export class SupportResistanceRenderer {
  constructor(adapter) {
    this.adapter = adapter;
    this.owned = new Map();
    this.invalidated = new Set();
  }

  render({
    timeframe,
    zones = [],
    visible = true,
    latestPrice = null,
    marketTimeframes = [],
    includeHigherTimeframes = false
  }) {
    this.clear();
    if (!visible) {
      return;
    }
    for (const zone of zones) {
      if (
        !supportResistanceZoneVisible({
          zoneTimeframe: zone.timeframe,
          activeTimeframe: timeframe,
          marketTimeframes,
          includeHigherTimeframes
        })
      ) {
        continue;
      }
      if (this.invalidated.has(zone.zoneId)) {
        continue;
      }
      if (breaksOuterBound(zone, latestPrice)) {
        this.invalidated.add(zone.zoneId);
        continue;
      }
      const handle = this.adapter.createPriceZone({
        id: zone.zoneId,
        low: Number(zone.low),
        high: Number(zone.high),
        startTime: overlayStartTime(zone.confirmedAt, zone.timeframe),
        color: SUPPORT_RESISTANCE_COLORS[zone.kind],
        label: supportResistanceLabel(zone, timeframe),
        levelKind: zone.kind.toLowerCase(),
        minHeight: SUPPORT_RESISTANCE_MIN_HEIGHT,
        source: "support-resistance"
      });
      this.owned.set(zone.zoneId, handle);
    }
  }

  clear() {
    for (const handle of this.owned.values()) {
      this.adapter.removePriceZone(handle);
    }
    this.owned.clear();
  }
}

function supportResistanceLabel(zone, activeTimeframe) {
  const label = zone.kind === "SUPPORT" ? "Support" : "Resistance";
  return zone.timeframe === activeTimeframe ? label : `${zone.timeframe} ${label}`;
}

function breaksOuterBound(zone, latestPrice) {
  if (
    latestPrice === null ||
    latestPrice === undefined ||
    String(latestPrice).trim() === ""
  ) {
    return false;
  }
  const price = Number(latestPrice);
  if (!Number.isFinite(price)) {
    return false;
  }
  const low = Number(zone.low);
  const high = Number(zone.high);
  if (!Number.isFinite(low) || !Number.isFinite(high)) {
    return false;
  }
  if (zone.kind === "SUPPORT") {
    return price < low;
  }
  if (zone.kind === "RESISTANCE") {
    return price > high;
  }
  return false;
}

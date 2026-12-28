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
  }

  render({
    timeframe,
    zones = [],
    visible = true,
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
  const base = zone.kind === "SUPPORT" ? "Support" : "Resistance";
  const label = zone.flippedFrom ? `${base} (flip)` : base;
  return zone.timeframe === activeTimeframe ? label : `${zone.timeframe} ${label}`;
}

import { TIMEFRAME_SECONDS, overlayStartTime } from "./overlay-time.js";

const COLORS = Object.freeze({
  fvgBullish: "rgba(34, 197, 94, 0.20)",
  fvgBearish: "rgba(239, 68, 68, 0.20)",
  buyLiquidity: "rgba(245, 158, 11, 0.16)",
  sellLiquidity: "rgba(56, 189, 248, 0.16)",
  sweep: "rgba(168, 85, 247, 0.18)",
  bos: "rgba(132, 204, 22, 0.18)",
  choch: "rgba(249, 115, 22, 0.18)",
  session: "rgba(99, 102, 241, 0.16)",
  bullishDivergence: "rgba(20, 184, 166, 0.18)",
  bearishDivergence: "rgba(225, 29, 72, 0.18)"
});

export class ChartAreasRenderer {
  constructor(adapter) {
    this.adapter = adapter;
    this.owned = new Map();
  }

  render({ timeframe, areas = null, visible = {} }) {
    this.clear();
    if (!areas) {
      return;
    }
    if (visible.fvg) {
      for (const gap of areas.fairValueGaps ?? []) {
        const bullish = isBullish(gap.direction);
        this.add(gap.id, {
          id: `fvg:${gap.id}`,
          low: numeric(gap.low),
          high: numeric(gap.high),
          startTime: overlayStartTime(gap.startTime ?? gap.confirmedAt, timeframe),
          color: bullish ? COLORS.fvgBullish : COLORS.fvgBearish,
          label: bullish ? "FVG ↑" : "FVG ↓",
          levelKind: bullish ? "fvg-bullish" : "fvg-bearish",
          source: "chart-fvg",
          minHeight: 10,
          fillOpacity: 0.18
        });
      }
    }
    if (visible.liquidity) {
      for (const pool of areas.liquidityPools ?? []) {
        const buySide = isBuySide(pool.side);
        this.add(pool.id, {
          id: `liquidity:${pool.id}`,
          low: numeric(pool.lowerBound ?? pool.level),
          high: numeric(pool.upperBound ?? pool.level),
          startTime: overlayStartTime(pool.confirmedAt, timeframe),
          color: buySide ? COLORS.buyLiquidity : COLORS.sellLiquidity,
          label: buySide ? "Buy liq" : "Sell liq",
          levelKind: "liquidity",
          source: "chart-liquidity",
          minHeight: 8,
          fillOpacity: 0.14
        });
      }
      for (const sweep of areas.liquiditySweeps ?? []) {
        const bullish = isBullish(sweep.direction);
        const start = sweep.sweepCandleOpenTime ?? sweep.confirmedAt;
        this.add(sweep.id, {
          id: `sweep:${sweep.id}`,
          low: numeric(sweep.extreme),
          high: numeric(sweep.extreme),
          startTime: overlayStartTime(start, timeframe),
          endTime: barEndTime(start, timeframe, 4),
          color: COLORS.sweep,
          label: bullish ? "Sweep ↑" : "Sweep ↓",
          levelKind: "liquidity-sweep",
          source: "chart-liquidity-sweep",
          minHeight: 12,
          fillOpacity: 0.16
        });
      }
    }
    if (visible.structure) {
      for (const event of areas.structureEvents ?? []) {
        const bullish = isBullish(event.direction);
        const start = event.candleOpenTime ?? event.confirmedAt;
        this.add(event.id, {
          id: `structure:${event.id}`,
          low: numeric(event.level),
          high: numeric(event.level),
          startTime: overlayStartTime(start, timeframe),
          endTime: barEndTime(start, timeframe, 4),
          color: event.kind === "CHOCH" ? COLORS.choch : COLORS.bos,
          label: event.kind === "CHOCH"
            ? `CHoCH ${bullish ? "↑" : "↓"}`
            : `BOS ${bullish ? "↑" : "↓"}`,
          levelKind: event.kind === "CHOCH" ? "choch" : "bos",
          source: "chart-structure",
          minHeight: 14,
          fillOpacity: 0.16
        });
      }
    }
    if (visible.sessionRange) {
      for (const range of areas.sessionRanges ?? []) {
        if (!range.complete) {
          continue;
        }
        this.add(range.id, {
          id: `session:${range.id}`,
          low: numeric(range.low),
          high: numeric(range.high),
          startTime: overlayStartTime(range.startTime, timeframe),
          endTime: overlayStartTime(range.endTime, timeframe),
          color: COLORS.session,
          label: "Asia range",
          levelKind: "session-range",
          source: "chart-session-range",
          minHeight: 10,
          fillOpacity: 0.12
        });
      }
    }
    if (visible.divergence) {
      for (const divergence of areas.rsiDivergences ?? []) {
        const bullish = divergence.kind === "BULLISH";
        const start = overlayStartTime(divergence.firstTime, timeframe);
        const end = overlayStartTime(divergence.secondTime, timeframe);
        this.add(divergence.id, {
          id: `divergence:${divergence.id}`,
          low: numeric(divergence.price),
          high: numeric(divergence.price),
          startTime: start,
          endTime: end !== null && start !== null ? Math.max(end, start + 1) : end,
          color: bullish ? COLORS.bullishDivergence : COLORS.bearishDivergence,
          label: bullish ? "RSI div ↑" : "RSI div ↓",
          levelKind: "rsi-divergence",
          source: "chart-rsi-divergence",
          minHeight: 12,
          fillOpacity: 0.16
        });
      }
    }
  }

  add(key, zone) {
    if (
      zone.low === null ||
      zone.high === null ||
      zone.startTime === null
    ) {
      return;
    }
    const handle = this.adapter.createPriceZone({
      ...zone,
      startAnchor: false,
      labelPlacement: "zone"
    });
    this.owned.set(key, handle);
  }

  clear() {
    for (const handle of this.owned.values()) {
      this.adapter.removePriceZone(handle);
    }
    this.owned.clear();
  }
}

function numeric(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function isBullish(direction) {
  return String(direction ?? "").toUpperCase().startsWith("BUY")
    || String(direction ?? "").toUpperCase().startsWith("BULL");
}

function isBuySide(side) {
  return String(side ?? "").toUpperCase().includes("BUY");
}

function barEndTime(startMs, timeframe, bars) {
  const seconds = TIMEFRAME_SECONDS[timeframe];
  const start = overlayStartTime(startMs, timeframe);
  if (start === null || !seconds) {
    return null;
  }
  return start + seconds * bars;
}

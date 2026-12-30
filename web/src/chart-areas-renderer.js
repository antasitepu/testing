import { TIMEFRAME_SECONDS, overlayStartTime } from "./overlay-time.js";

const COLORS = Object.freeze({
  fvgBullish: "rgba(34, 197, 94, 0.20)",
  fvgBearish: "rgba(239, 68, 68, 0.20)",
  demandZone: "rgba(34, 197, 94, 0.16)",
  supplyZone: "rgba(239, 68, 68, 0.16)",
  buyLiquidity: "rgba(245, 158, 11, 0.16)",
  sellLiquidity: "rgba(56, 189, 248, 0.16)",
  sweep: "rgba(168, 85, 247, 0.18)",
  bos: "rgba(132, 204, 22, 0.18)",
  choch: "rgba(249, 115, 22, 0.18)",
  sessionAsia: "rgba(99, 102, 241, 0.16)",
  sessionLondon: "rgba(14, 165, 233, 0.14)",
  sessionUs: "rgba(168, 85, 247, 0.14)",
  bullishDivergence: "rgba(20, 184, 166, 0.18)",
  bearishDivergence: "rgba(225, 29, 72, 0.18)",
  patternBullish: "rgba(34, 197, 94, 0.20)",
  patternBearish: "rgba(239, 68, 68, 0.20)",
  patternNeutral: "rgba(148, 163, 184, 0.18)",
  ichimokuCloudBullish: "rgba(34, 197, 94, 0.14)",
  ichimokuCloudBearish: "rgba(239, 68, 68, 0.14)",
  fibonacci: "rgba(234, 179, 8, 0.16)",
  pivot: "rgba(250, 204, 21, 0.16)",
  pivotResistance: "rgba(248, 113, 113, 0.16)",
  pivotSupport: "rgba(74, 222, 128, 0.16)"
});

export class ChartAreasRenderer {
  constructor(adapter) {
    this.adapter = adapter;
    this.owned = new Map();
    this.lineIds = new Set();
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
    if (visible.supplyDemand) {
      for (const zone of areas.supplyDemandZones ?? []) {
        const demand = String(zone.kind ?? "").toUpperCase() === "DEMAND";
        this.add(zone.id, {
          id: `sd:${zone.id}`,
          low: numeric(zone.low),
          high: numeric(zone.high),
          startTime: overlayStartTime(zone.startTime, timeframe),
          color: demand ? COLORS.demandZone : COLORS.supplyZone,
          label: demand ? "Demand" : "Supply",
          levelKind: demand ? "demand-zone" : "supply-zone",
          source: "chart-supply-demand",
          minHeight: 10,
          fillOpacity: 0.14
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
        const session = String(range.session ?? "ASIA").toUpperCase();
        const style = session === "LONDON"
          ? { color: COLORS.sessionLondon, label: "London range" }
          : session === "US"
            ? { color: COLORS.sessionUs, label: "US range" }
            : { color: COLORS.sessionAsia, label: "Asia range" };
        this.add(range.id, {
          id: `session:${range.id}`,
          low: numeric(range.low),
          high: numeric(range.high),
          startTime: overlayStartTime(range.startTime, timeframe),
          endTime: overlayStartTime(range.endTime, timeframe),
          color: style.color,
          label: style.label,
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
    if (visible.pattern) {
      for (const pattern of areas.candlestickPatterns ?? []) {
        const color = pattern.direction === "BULLISH"
          ? COLORS.patternBullish
          : pattern.direction === "BEARISH"
            ? COLORS.patternBearish
            : COLORS.patternNeutral;
        this.add(pattern.id, {
          id: `pattern:${pattern.id}`,
          low: numeric(pattern.low),
          high: numeric(pattern.high),
          startTime: overlayStartTime(pattern.openTime, timeframe),
          endTime: barEndTime(pattern.openTime, timeframe, 1),
          color,
          label: patternLabel(pattern.kind),
          levelKind: "candlestick-pattern",
          source: "chart-pattern",
          minHeight: 12,
          fillOpacity: 0.10,
          labelPlacement: "none"
        });
      }
    }
    if (visible.ichimoku && areas.ichimoku) {
      const specs = [
        ["ichimoku:tenkan", "#f97316", areas.ichimoku.tenkan],
        ["ichimoku:kijun", "#38bdf8", areas.ichimoku.kijun],
        ["ichimoku:senkouA", "#22c55e", areas.ichimoku.senkouA],
        ["ichimoku:senkouB", "#ef4444", areas.ichimoku.senkouB],
        ["ichimoku:chikou", "#a855f7", areas.ichimoku.chikou]
      ];
      if (typeof this.adapter.setLineSeries === "function") {
        for (const [id, color, rawPoints] of specs) {
          const points = (rawPoints ?? [])
            .map((point) => ({
              time: overlayStartTime(point.time, timeframe),
              value: numeric(point.value)
            }))
            .filter((point) => point.time !== null && point.value !== null);
          if (points.length > 0) {
            this.adapter.setLineSeries(id, { color, lineWidth: 1 }, points);
            this.lineIds.add(id);
          }
        }
      }
      for (const cloud of areas.ichimoku.cloud ?? []) {
        this.add(`ichimoku-cloud:${cloud.startTime}`, {
          id: `ichimoku-cloud:${cloud.startTime}`,
          low: numeric(cloud.low),
          high: numeric(cloud.high),
          startTime: overlayStartTime(cloud.startTime, timeframe),
          endTime: overlayStartTime(cloud.endTime, timeframe),
          color: cloud.bullish
            ? COLORS.ichimokuCloudBullish
            : COLORS.ichimokuCloudBearish,
          label: "",
          levelKind: "ichimoku-cloud",
          source: "chart-ichimoku-cloud",
          minHeight: 1,
          fillOpacity: 0.08,
          labelPlacement: "none"
        });
      }
    }
    if (visible.fibonacci && areas.fibonacci) {
      for (const level of areas.fibonacci.levels ?? []) {
        this.add(`fib:${level.ratio}`, {
          id: `fib:${level.ratio}`,
          low: numeric(level.price),
          high: numeric(level.price),
          startTime: overlayStartTime(areas.fibonacci.startTime, timeframe),
          color: COLORS.fibonacci,
          label: `Fib ${level.ratio}`,
          levelKind: "fibonacci",
          source: "chart-fibonacci",
          minHeight: 8,
          fillOpacity: 0.12
        });
      }
    }
    if (visible.pivot && areas.pivotPoints) {
      for (const level of areas.pivotPoints.levels ?? []) {
        const isResistance = level.label.startsWith("R");
        const isSupport = level.label.startsWith("S");
        this.add(`pivot:${level.label}`, {
          id: `pivot:${level.label}`,
          low: numeric(level.price),
          high: numeric(level.price),
          startTime: overlayStartTime(areas.pivotPoints.dayStart, timeframe),
          color: isResistance
            ? COLORS.pivotResistance
            : isSupport
              ? COLORS.pivotSupport
              : COLORS.pivot,
          label: `Pivot ${level.label}`,
          levelKind: "pivot",
          source: "chart-pivot",
          minHeight: 8,
          fillOpacity: 0.12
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
    if (typeof this.adapter.removeLineSeries === "function") {
      for (const id of this.lineIds) {
        this.adapter.removeLineSeries(id);
      }
    }
    this.lineIds.clear();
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

function patternLabel(kind) {
  switch (kind) {
    case "BULLISH_ENGULFING":
      return "Engulf ↑";
    case "BEARISH_ENGULFING":
      return "Engulf ↓";
    case "DOJI":
      return "Doji";
    case "HAMMER":
      return "Hammer";
    case "SHOOTING_STAR":
      return "Star";
    default:
      return String(kind ?? "");
  }
}

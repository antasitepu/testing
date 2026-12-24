import { overlayStartTime } from "./overlay-time.js";

export const PLAN_LABELS = Object.freeze({
  ICT: "ict",
  SMC: "smc",
  RSI: "rsi",
  QUASIMODO: "qm",
  TREND_BREAKOUT: "trend",
  MEAN_REVERSION: "mean",
  SESSION_BREAKOUT: "orb",
  VOLATILITY_SQUEEZE: "squeeze"
});

export const PLAN_COLORS = Object.freeze({
  ICT: "#22D3EE",
  SMC: "#F59E0B",
  RSI: "#EC4899",
  QUASIMODO: "#8B5CF6",
  TREND_BREAKOUT: "#84CC16",
  MEAN_REVERSION: "#F97316",
  SESSION_BREAKOUT: "#3B82F6",
  VOLATILITY_SQUEEZE: "#10B981"
});

const PLAN_OVERLAY_BAND_HEIGHT = 34;

export function buildPlanOverlays({ recommendations = [], virtualTrades = [], visibility = {} } = {}) {
  return [
    ...recommendations
      .filter((item) => isActiveOverlayItem(item, visibility))
      .map(recommendationOverlay),
    ...virtualTrades
      .filter((item) => isActiveOverlayItem(item, visibility))
      .map(tradeOverlay)
  ].filter(Boolean);
}

export function planOverlayLayers(overlays = [], { timeframe = "", selectedId = null } = {}) {
  return overlays
    .filter((overlay) => !timeframe || overlay.timeframe === timeframe)
    .flatMap((overlay) => {
      const groupRange = overlayGroupRange(overlay);
      return [
        layerFromGroup(overlay, groupRange, selectedId),
        ...overlay.levels.map((level) => layerFromLevel(overlay, level, selectedId))
      ];
    })
    .filter(Boolean);
}

export function overlaySummaryLabel(plan, direction) {
  return `${planShortLabel(plan)} - ${String(direction || "").toLowerCase()}`;
}

export function overlayLevelLabel(plan, direction, kind) {
  if (kind === "entry") {
    return overlaySummaryLabel(plan, direction);
  }
  if (kind === "target") {
    return `${planShortLabel(plan)} - tp`;
  }
  if (kind === "tp2") {
    return `${planShortLabel(plan)} - tp2`;
  }
  if (kind === "thesis") {
    return `${planShortLabel(plan)} - thesis`;
  }
  if (kind === "stop" || kind === "trailingStop") {
    return `${planShortLabel(plan)} - sl`;
  }
  return overlaySummaryLabel(plan, direction);
}

export function planShortLabel(plan) {
  return PLAN_LABELS[plan] || String(plan || "").toLowerCase();
}

export function isActiveOverlayItem(item, visibility = {}) {
  if (!(item?.timeframe || item?.interval) || !item.plan || !item.direction || visibility[item.plan] === false) {
    return false;
  }
  return !isTerminalTradeState(item) && !isTerminalRecommendationStatus(item);
}

export function priceRange(prices = []) {
  const values = prices
    .map((price) => numericPrice(price))
    .filter((price) => price !== null);
  if (values.length === 0) {
    return null;
  }
  return {
    low: Math.min(...values),
    high: Math.max(...values)
  };
}

export function numericPrice(price) {
  if (price === undefined || price === null || price === "") {
    return null;
  }
  const value = Number(price);
  return Number.isFinite(value) ? value : null;
}

export function transparentColor(color, alpha = 0.18) {
  if (!color?.startsWith?.("#") || color.length !== 7) {
    return color;
  }
  const red = Number.parseInt(color.slice(1, 3), 16);
  const green = Number.parseInt(color.slice(3, 5), 16);
  const blue = Number.parseInt(color.slice(5, 7), 16);
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}

function recommendationOverlay(signal) {
  if (!signal?.signalId) {
    return null;
  }
  const timeframe = itemTimeframe(signal);
  const base = baseOverlay({
    id: `signal:${signal.signalId}`,
    entityId: signal.signalId,
    type: "recommendation",
    item: signal,
    timeframe,
    action: "ENTRY",
    startTime: overlayStartTime(signal.evaluatedAt ?? signal.effectiveAt, timeframe)
  });
  return {
    ...base,
    levels: [
      overlayLevel(base, "entry", [signal.projectedEntry, signal.entryLow, signal.entryHigh]),
      overlayLevel(base, "target", [signal.primaryTarget]),
      overlayLevel(base, "stop", [signal.stopLoss])
    ].filter(Boolean)
  };
}

function tradeOverlay(trade) {
  if (!trade?.virtualTradeId) {
    return null;
  }
  const timeframe = itemTimeframe(trade);
  const base = baseOverlay({
    id: `trade:${trade.virtualTradeId}`,
    entityId: trade.virtualTradeId,
    type: "virtual-trade",
    item: trade,
    timeframe,
    action: trade.managementAction || "MANAGE",
    startTime: overlayStartTime(trade.actualEntryTime || trade.signalTime, timeframe)
  });
  return {
    ...base,
    levels: hasRunnerLifecycle(trade)
      ? runnerLifecycleLevels(base, trade)
      : [
          overlayLevel(base, "entry", [trade.actualEntryPrice]),
          overlayLevel(base, "target", [trade.primaryTarget]),
          overlayLevel(base, "stop", [trade.activeStop || trade.initialStop])
        ].filter(Boolean)
  };
}

function runnerLifecycleLevels(overlay, trade) {
  const tp1Fraction = fractionPercent(trade.tp1Fraction);
  return [
    overlayLevel(overlay, "entry", [trade.actualEntryPrice], {
      fillOpacity: 0.18,
      lineStyle: "solid",
      preserveId: true
    }),
    trade.tp1Filled
      ? null
      : overlayLevel(overlay, "tp1", [trade.tp1Price], {
          fillOpacity: 0,
          label: `${planShortLabel(trade.plan)} - tp1${tp1Fraction ? ` ${tp1Fraction}` : ""}`,
          lineStyle: "solid",
          preserveId: true
        }),
    overlayLevel(overlay, "tp2", [trade.tp2Zone?.low, trade.tp2Zone?.high], {
      fillOpacity: 0.12,
      lineStyle: "solid",
      preserveId: true
    }),
    overlayLevel(overlay, "thesis", [trade.thesisInvalidation], {
      fillOpacity: 0,
      lineStyle: "dashed",
      preserveId: true
    }),
    overlayLevel(overlay, "stop", [trade.activeStop || trade.hardStop], {
      fillOpacity: 0,
      lineStyle: "solid",
      preserveId: true
    })
  ].filter(Boolean);
}

function hasRunnerLifecycle(trade) {
  const positionStage = String(trade.positionStage || "").toUpperCase();
  return (positionStage && positionStage !== "LEGACY") || trade.tp1Price != null || trade.tp2Zone != null;
}

function fractionPercent(value) {
  const fraction = Number(value);
  if (!Number.isFinite(fraction)) {
    return "";
  }
  return `${Number((fraction * 100).toFixed(4))}%`;
}

function baseOverlay({ id, entityId, type, item, timeframe, action, startTime }) {
  return {
    id,
    entityId,
    type,
    plan: item.plan,
    timeframe,
    direction: item.direction,
    label: overlaySummaryLabel(item.plan, item.direction),
    color: PLAN_COLORS[item.plan],
    action,
    source: "plan-overlay",
    startTime,
    raw: item
  };
}

function overlayLevel(overlay, kind, prices, options = {}) {
  const range = priceRange(prices);
  if (!range) {
    return null;
  }
  return {
    id: `${overlay.id}:${kind}`,
    kind,
    label: options.label || overlayLevelLabel(overlay.plan, overlay.direction, kind),
    prices,
    low: range.low,
    high: range.high,
    lineStyle: options.lineStyle,
    fillOpacity: options.fillOpacity,
    preserveId: options.preserveId
  };
}

function layerFromGroup(overlay, groupRange, selectedId) {
  if (overlay.startTime === null || !groupRange) {
    return null;
  }
  const label = overlayBaseLabel(overlay);
  return {
    type: "zone",
    id: `${overlay.id}:group`,
    low: groupRange.low,
    high: groupRange.high,
    startTime: overlay.startTime,
    label: `${label} range`,
    levelKind: "group",
    endPlacement: "label-column",
    minHeight: PLAN_OVERLAY_BAND_HEIGHT,
    color: transparentColor(overlay.color, 0.1),
    labelColor: overlay.color,
    labelPlacement: "none",
    startAnchor: true,
    startAnchorLabel: `${label} start`,
    source: overlay.source,
    timeframe: overlay.timeframe,
    emphasis: selectedId === overlay.id || selectedId === overlay.entityId
  };
}

function layerFromLevel(overlay, level, selectedId) {
  if (overlay.startTime === null) {
    return null;
  }
  const id = level.preserveId || level.low === level.high ? level.id : `${level.id}-zone`;
  const fillOpacity = level.fillOpacity ?? 0.18;
  return {
    type: "zone",
    id,
    low: level.low,
    high: level.high,
    startTime: overlay.startTime,
    label: level.label,
    levelKind: level.kind,
    endPlacement: "label-column",
    minHeight: PLAN_OVERLAY_BAND_HEIGHT,
    color: transparentColor(overlay.color, fillOpacity),
    labelColor: overlay.color,
    labelPlacement: "rail",
    startAnchor: false,
    anchorLow: undefined,
    anchorHigh: undefined,
    startAnchorLabel: `${level.label} start`,
    source: overlay.source,
    timeframe: overlay.timeframe,
    lineStyle: level.lineStyle || "solid",
    fillOpacity,
    emphasis: selectedId === overlay.id || selectedId === overlay.entityId
  };
}

function overlayGroupRange(overlay) {
  return priceRange((overlay.levels || []).flatMap((level) => [level.low, level.high]));
}

function overlayBaseLabel(overlay) {
  return overlay.label || overlay.levels?.find((level) => level.kind === "entry")?.label || overlay.levels?.[0]?.label || "overlay";
}

function itemTimeframe(item) {
  return item?.timeframe || item?.interval || "";
}

function isTerminalTradeState(item) {
  return String(item.tradeState || "").toUpperCase() === "CLOSED";
}

function isTerminalRecommendationStatus(item) {
  const status = String(item.setupState || item.condition || "").toUpperCase();
  return status === "INVALIDATED" || status === "EXPIRED" || status === "CANCELLED";
}

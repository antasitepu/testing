import test from "node:test";
import assert from "node:assert/strict";
import {
  buildPlanOverlays,
  overlaySummaryLabel,
  planOverlayLayers
} from "../src/plan-overlay-projection.js";

test("builds canonical overlays from active recommendations and open virtual trades", () => {
  const overlays = buildPlanOverlays({
    visibility: { RSI: false },
    recommendations: [
      recommendation("qm-1", "QUASIMODO", "1m", "SELL"),
      recommendation("rsi-hidden", "RSI", "1m", "BUY"),
      { ...recommendation("smc-invalid", "SMC", "5m", "BUY"), setupState: "INVALIDATED" }
    ],
    virtualTrades: [
      trade("trend-1", "TREND_BREAKOUT", "1m", "BUY", "OPEN"),
      trade("mean-closed", "MEAN_REVERSION", "1m", "SELL", "CLOSED")
    ]
  });

  assert.deepEqual(
    overlays.map((overlay) => ({
      id: overlay.id,
      entityId: overlay.entityId,
      type: overlay.type,
      plan: overlay.plan,
      timeframe: overlay.timeframe,
      label: overlay.label,
      action: overlay.action
    })),
    [
      {
        id: "signal:qm-1",
        entityId: "qm-1",
        type: "recommendation",
        plan: "QUASIMODO",
        timeframe: "1m",
        label: "qm - sell",
        action: "ENTRY"
      },
      {
        id: "trade:trend-1",
        entityId: "trend-1",
        type: "virtual-trade",
        plan: "TREND_BREAKOUT",
        timeframe: "1m",
        label: "trend - buy",
        action: "MANAGE"
      }
    ]
  );
  assert.deepEqual(
    overlays[0].levels.map((level) => [level.kind, level.label, level.low, level.high]),
    [
      ["entry", "qm - sell", 4100, 4110],
      ["target", "qm - tp", 4140, 4140],
      ["stop", "qm - sl", 4080, 4080]
    ]
  );
});

test("projects overlays into chart zones with stable lowercase labels and selected emphasis", () => {
  const overlays = buildPlanOverlays({
    recommendations: [recommendation("qm-1", "QUASIMODO", "1m", "SELL")],
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "BUY", "OPEN")]
  });

  const layers = planOverlayLayers(overlays, {
    timeframe: "1m",
    selectedId: "trend-1"
  });

  assert.deepEqual(
    layers.map((layer) => [layer.id, layer.low, layer.high, layer.label, layer.startTime, layer.emphasis]),
    [
      ["signal:qm-1:group", 4080, 4140, "qm - sell range", 1_782_290_640, false],
      ["signal:qm-1:entry-zone", 4100, 4110, "qm - sell", 1_782_290_640, false],
      ["signal:qm-1:target", 4140, 4140, "qm - tp", 1_782_290_640, false],
      ["signal:qm-1:stop", 4080, 4080, "qm - sl", 1_782_290_640, false],
      ["trade:trend-1:group", 4105, 4160, "trend - buy range", 1_782_290_700, true],
      ["trade:trend-1:entry", 4120, 4120, "trend - buy", 1_782_290_700, true],
      ["trade:trend-1:target", 4160, 4160, "trend - tp", 1_782_290_700, true],
      ["trade:trend-1:stop", 4105, 4105, "trend - sl", 1_782_290_700, true]
    ]
  );
  assert(layers.every((layer) => layer.source === "plan-overlay"));
  assert(layers.every((layer) => layer.levelKind === "group" ? layer.labelPlacement === "none" : layer.labelPlacement === "rail"));
  assert.deepEqual(
    layers.slice(1, 4).map((layer) => [layer.id, layer.levelKind, layer.labelColor]),
    [
      ["signal:qm-1:entry-zone", "entry", "#8B5CF6"],
      ["signal:qm-1:target", "target", "#8B5CF6"],
      ["signal:qm-1:stop", "stop", "#8B5CF6"]
    ]
  );
  assert.deepEqual(
    [
      layers[0].id,
      layers[0].levelKind,
      layers[0].labelPlacement,
      layers[0].endPlacement,
      layers[0].minHeight,
      layers[0].startAnchor
    ],
    ["signal:qm-1:group", "group", "none", "label-column", 34, true]
  );
  assert.deepEqual(
    layers.slice(1, 4).map((layer) => [
      layer.id,
      layer.endPlacement,
      layer.minHeight,
      layer.startAnchor,
      layer.anchorLow,
      layer.anchorHigh
    ]),
    [
      ["signal:qm-1:entry-zone", "label-column", 34, false, undefined, undefined],
      ["signal:qm-1:target", "label-column", 34, false, undefined, undefined],
      ["signal:qm-1:stop", "label-column", 34, false, undefined, undefined]
    ]
  );
  assert.equal(layers[0].startAnchorLabel, "qm - sell start");
});

test("starts recommendation overlays on the evaluated signal candle", () => {
  const evaluatedAt = 1_782_291_599_999;
  const [overlay] = buildPlanOverlays({
    recommendations: [
      {
        ...recommendation("qm-eval", "QUASIMODO", "1h", "SELL"),
        evaluatedAt,
        effectiveAt: evaluatedAt + 1
      }
    ]
  });

  const [group] = planOverlayLayers([overlay], { timeframe: "1h" });
  assert.equal(group.startTime, 1_782_288_000);
});

test("filters projected layers by timeframe", () => {
  const overlays = buildPlanOverlays({
    recommendations: [
      recommendation("qm-1", "QUASIMODO", "1m", "SELL"),
      recommendation("smc-5m", "SMC", "5m", "BUY")
    ],
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "BUY", "OPEN")]
  });

  assert.deepEqual(
    planOverlayLayers(overlays, { timeframe: "1m" })
      .filter((layer) => layer.levelKind === "group").map((layer) => layer.label),
    ["qm - sell range", "trend - buy range"]
  );
  assert.deepEqual(
    planOverlayLayers(overlays, { timeframe: "5m" })
      .filter((layer) => layer.levelKind === "group").map((layer) => layer.label),
    ["smc - buy range"]
  );
  assert.equal(overlaySummaryLabel("MEAN_REVERSION", "SELL"), "mean - sell");
});

test("projects backend runner lifecycle levels with stable plan-colored semantics", () => {
  const [overlay] = buildPlanOverlays({
    virtualTrades: [runnerTrade({ tp1Filled: false })]
  });

  assert.deepEqual(
    overlay.levels.map((level) => ({
      id: level.id,
      kind: level.kind,
      label: level.label,
      low: level.low,
      high: level.high,
      lineStyle: level.lineStyle,
      fillOpacity: level.fillOpacity
    })),
    [
      { id: "trade:runner-1:entry", kind: "entry", label: "ict - buy", low: 4105, high: 4105, lineStyle: "solid", fillOpacity: 0.18 },
      { id: "trade:runner-1:tp1", kind: "tp1", label: "ict - tp1 50%", low: 4121, high: 4121, lineStyle: "solid", fillOpacity: 0 },
      { id: "trade:runner-1:tp2", kind: "tp2", label: "ict - tp2", low: 4138, high: 4140, lineStyle: "solid", fillOpacity: 0.12 },
      { id: "trade:runner-1:thesis", kind: "thesis", label: "ict - thesis", low: 4090, high: 4090, lineStyle: "dashed", fillOpacity: 0 },
      { id: "trade:runner-1:stop", kind: "stop", label: "ict - sl", low: 4105, high: 4105, lineStyle: "solid", fillOpacity: 0 }
    ]
  );

  const layers = planOverlayLayers([overlay], { timeframe: "1m" });
  assert.deepEqual(
    layers.slice(1).map((layer) => [layer.id, layer.color, layer.labelColor, layer.lineStyle, layer.fillOpacity]),
    [
      ["trade:runner-1:entry", "rgba(34, 211, 238, 0.18)", "#22D3EE", "solid", 0.18],
      ["trade:runner-1:tp1", "rgba(34, 211, 238, 0)", "#22D3EE", "solid", 0],
      ["trade:runner-1:tp2", "rgba(34, 211, 238, 0.12)", "#22D3EE", "solid", 0.12],
      ["trade:runner-1:thesis", "rgba(34, 211, 238, 0)", "#22D3EE", "dashed", 0],
      ["trade:runner-1:stop", "rgba(34, 211, 238, 0)", "#22D3EE", "solid", 0]
    ]
  );
});

test("removes TP1 after backend reports the partial fill", () => {
  const [before] = buildPlanOverlays({ virtualTrades: [runnerTrade({ tp1Filled: false })] });
  const [after] = buildPlanOverlays({ virtualTrades: [runnerTrade({ tp1Filled: true })] });

  assert.equal(before.levels.some((level) => level.id === "trade:runner-1:tp1"), true);
  assert.equal(after.levels.some((level) => level.id === "trade:runner-1:tp1"), false);
  assert.equal(after.levels.some((level) => level.id === "trade:runner-1:tp2"), true);
});

test("legacy trades keep their primary target after position stage migration", () => {
  const [overlay] = buildPlanOverlays({
    virtualTrades: [trade("legacy-1", "RSI", "1h", "SELL", "OPEN", { positionStage: "LEGACY" })]
  });

  assert.equal(overlay.levels.some((level) => level.id === "trade:legacy-1:target"), true);
});

function recommendation(signalId, plan, timeframe, direction) {
  return {
    signalId,
    plan,
    timeframe,
    direction,
    entryLow: "4100.000000000000000000",
    entryHigh: "4110.000000000000000000",
    projectedEntry: "4105.000000000000000000",
    primaryTarget: "4140.000000000000000000",
    stopLoss: "4080.000000000000000000",
    effectiveAt: 1_782_290_699_999
  };
}

function trade(virtualTradeId, plan, timeframe, direction, tradeState, overrides = {}) {
  return {
    virtualTradeId,
    plan,
    timeframe,
    direction,
    tradeState,
    actualEntryPrice: "4120.000000000000000000",
    primaryTarget: "4160.000000000000000000",
    initialStop: "4090.000000000000000000",
    activeStop: "4105.000000000000000000",
    actualEntryTime: 1_782_290_700_000,
    ...overrides
  };
}

function runnerTrade(overrides = {}) {
  return {
    virtualTradeId: "runner-1",
    plan: "ICT",
    timeframe: "1m",
    direction: "BUY",
    tradeState: "OPEN",
    positionStage: "FULL_POSITION",
    actualEntryPrice: "4105",
    hardStop: "4080",
    activeStop: "4105",
    thesisInvalidation: "4090",
    tp1Price: "4121",
    tp1Fraction: "0.5",
    tp2Zone: { low: "4138", high: "4140" },
    actualEntryTime: 1_782_290_700_000,
    ...overrides
  };
}

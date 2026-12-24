import test from "node:test";
import assert from "node:assert/strict";
import { PlanOverlayRenderer } from "../src/overlay-renderer.js";
import { PLAN_COLORS, overlayLevelLabel } from "../src/plan-overlay-projection.js";

test("defines stable, distinct colors for every plan", () => {
  assert.deepEqual(PLAN_COLORS, {
    ICT: "#22D3EE",
    SMC: "#F59E0B",
    RSI: "#EC4899",
    QUASIMODO: "#8B5CF6",
    TREND_BREAKOUT: "#84CC16",
    MEAN_REVERSION: "#F97316",
    SESSION_BREAKOUT: "#3B82F6",
    VOLATILITY_SQUEEZE: "#10B981"
  });
  assert.equal(new Set(Object.values(PLAN_COLORS)).size, Object.keys(PLAN_COLORS).length);
});

test("renders active timeframe overlays for all visible plans simultaneously", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);

  renderer.render({
    timeframe: "1m",
    selectedId: "ict-signal",
    visibility: { ICT: true, SMC: true },
    recommendations: [
      recommendation("ict-signal", "ICT", "1m", "BUY", "LIMIT_ZONE"),
      recommendation("smc-signal", "SMC", "1m", "SELL", "NEXT_OPEN"),
      recommendation("rsi-signal", "RSI", "5m", "BUY", "NEXT_OPEN")
    ],
    virtualTrades: []
  });

  assert.equal(adapter.createdZones.length, 8);
  assert.equal(adapter.createdLines.length, 0);
  assert(adapter.createdZones.every((zone) => zone.timeframe === "1m"));
	assert.deepEqual(
	  adapter.createdZones.map((zone) => [zone.id, zone.low, zone.high, zone.label, zone.startTime]),
	  [
	    ["signal:ict-signal:group", 4090, 4130, "ict - buy range", 1_782_290_640],
	    ["signal:ict-signal:entry-zone", 4100, 4110, "ict - buy", 1_782_290_640],
	    ["signal:ict-signal:target", 4130, 4130, "ict - tp", 1_782_290_640],
	    ["signal:ict-signal:stop", 4090, 4090, "ict - sl", 1_782_290_640],
	    ["signal:smc-signal:group", 4090, 4130, "smc - sell range", 1_782_290_640],
	    ["signal:smc-signal:entry-zone", 4100, 4110, "smc - sell", 1_782_290_640],
	    ["signal:smc-signal:target", 4130, 4130, "smc - tp", 1_782_290_640],
	    ["signal:smc-signal:stop", 4090, 4090, "smc - sl", 1_782_290_640]
	  ]
  );
  assert.equal(adapter.createdZones[0].color, "rgba(34, 211, 238, 0.1)");
  assert.equal(adapter.createdZones[1].color, "rgba(34, 211, 238, 0.18)");
  assert.equal(adapter.createdZones[0].labelColor, "#22D3EE");
  assert.equal(adapter.createdZones[0].labelPlacement, "none");
  assert.equal(adapter.createdZones[1].labelPlacement, "rail");
  assert.equal(adapter.createdZones[0].source, "plan-overlay");
  assert.equal(adapter.createdZones[0].levelKind, "group");
  assert.equal(adapter.createdZones[1].levelKind, "entry");
  assert.equal(adapter.createdZones[2].levelKind, "target");
  assert.equal(adapter.createdZones[3].levelKind, "stop");
  assert.equal(adapter.createdZones[0].startAnchor, true);
  assert.equal(adapter.createdZones[1].startAnchor, false);
  assert.equal(adapter.createdZones[0].startAnchorLabel, "ict - buy start");
  assert.equal(adapter.createdZones[0].emphasis, true);
  assert.equal(adapter.createdZones[4].color, "rgba(245, 158, 11, 0.1)");
  assert.equal(adapter.createdZones[5].color, "rgba(245, 158, 11, 0.18)");
});

test("renders canonical overlay projection without reading raw recommendations", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);

  renderer.render({
    timeframe: "1m",
    selectedId: "qm-1",
    overlays: [
      {
        id: "signal:qm-1",
        entityId: "qm-1",
        timeframe: "1m",
        color: "#8B5CF6",
        source: "plan-overlay",
        startTime: 1_782_290_640,
        levels: [
          { id: "signal:qm-1:entry", kind: "entry", label: "qm - sell", low: 4100, high: 4110 },
          { id: "signal:qm-1:target", kind: "target", label: "qm - tp", low: 4080, high: 4080 },
          { id: "signal:qm-1:stop", kind: "stop", label: "qm - sl", low: 4120, high: 4120 }
        ]
      }
    ]
  });

  assert.deepEqual(
    adapter.createdZones.map((zone) => [zone.id, zone.label, zone.low, zone.high, zone.emphasis]),
    [
      ["signal:qm-1:group", "qm - sell range", 4080, 4120, true],
      ["signal:qm-1:entry-zone", "qm - sell", 4100, 4110, true],
      ["signal:qm-1:target", "qm - tp", 4080, 4080, true],
      ["signal:qm-1:stop", "qm - sl", 4120, 4120, true]
    ]
  );
});

test("hidden plans, terminal trades, and timeframe switches remove owned lines", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);
  renderer.render({
    timeframe: "1m",
    visibility: { ICT: true },
    recommendations: [recommendation("ict-signal", "ICT", "1m", "BUY", "LIMIT_ZONE")],
    virtualTrades: [trade("trade-1", "ICT", "1m", "OPEN")]
  });
  assert(adapter.created.length > 0);

  renderer.render({
    timeframe: "5m",
    visibility: { ICT: true },
    recommendations: [recommendation("ict-signal", "ICT", "1m", "BUY", "LIMIT_ZONE")],
    virtualTrades: [trade("trade-1", "ICT", "1m", "CLOSED")]
  });

  assert.equal(adapter.active.size, 0);
  assert(adapter.removed.length > 0);
});

test("active trade renders only current active stop", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);

  renderer.render({
    timeframe: "1m",
    visibility: { ICT: true },
    recommendations: [],
    virtualTrades: [trade("trade-1", "ICT", "1m", "OPEN")]
  });

	assert.deepEqual(
	  adapter.createdZones.map((zone) => [zone.id, zone.low, zone.high, zone.label, zone.startTime]),
	  [
	    ["trade:trade-1:group", 4100, 4130, "ict - buy range", 1_782_290_700],
	    ["trade:trade-1:entry", 4105, 4105, "ict - buy", 1_782_290_700],
	    ["trade:trade-1:target", 4130, 4130, "ict - tp", 1_782_290_700],
	    ["trade:trade-1:stop", 4100, 4100, "ict - sl", 1_782_290_700]
	  ]
  );
  assert.deepEqual(adapter.createdLines, []);
});

test("active trade accepts interval field from monitoring snapshot", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);

  const item = trade("trade-interval", "TREND_BREAKOUT", "1m", "OPEN");
  item.interval = item.timeframe;
  delete item.timeframe;
  renderer.render({
    timeframe: "1m",
    recommendations: [],
    virtualTrades: [item]
  });

  assert.equal(adapter.createdZones.length, 4);
  assert(adapter.createdZones.every((zone) => zone.timeframe === "1m"));
});

test("does not render invalidated recommendation status", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);

  renderer.render({
    timeframe: "1m",
    recommendations: [
      { ...recommendation("invalid-setup", "QUASIMODO", "1m", "BUY", "LIMIT_ZONE"), setupState: "INVALIDATED" },
      { ...recommendation("invalid-condition", "SMC", "1m", "SELL", "LIMIT_ZONE"), condition: "INVALIDATED" }
    ],
    virtualTrades: []
  });

  assert.equal(adapter.createdZones.length, 0);
  assert.equal(adapter.createdLines.length, 0);
});

test("labels cover signal target stop and trailing stop", () => {
  assert.equal(overlayLevelLabel("ICT", "BUY", "entry"), "ict - buy");
  assert.equal(overlayLevelLabel("SMC", "SELL", "target"), "smc - tp");
  assert.equal(overlayLevelLabel("RSI", "BUY", "stop"), "rsi - sl");
  assert.equal(overlayLevelLabel("TREND_BREAKOUT", "BUY", "trailingStop"), "trend - sl");
});

test("recreates a stable layer when line or fill semantics change", () => {
  const adapter = fakeOverlayAdapter();
  const renderer = new PlanOverlayRenderer(adapter);
  const layer = {
    type: "zone",
    id: "trade:trade-1:thesis",
    low: 4090,
    high: 4090,
    label: "ict - thesis",
    lineStyle: "dashed",
    fillOpacity: 0,
    color: "rgba(34, 211, 238, 0)",
    labelColor: "#22D3EE"
  };

  renderer.reconcile([layer]);
  renderer.reconcile([{ ...layer, lineStyle: "solid", fillOpacity: 0.12 }]);

  assert.equal(adapter.createdZones.length, 2);
  assert.deepEqual(adapter.removed, ["trade:trade-1:thesis"]);
});

function recommendation(id, plan, timeframe, direction, execution) {
  return {
    signalId: id,
    plan,
    timeframe,
    direction,
    execution,
    entryLow: "4100",
    entryHigh: "4110",
    projectedEntry: "4105",
    primaryTarget: "4130",
    stopLoss: "4090",
    effectiveAt: 1_782_290_699_999,
    referenceLevels: [{ price: "4120" }]
  };
}

function trade(id, plan, timeframe, state) {
  return {
    virtualTradeId: id,
    plan,
    timeframe,
    direction: "BUY",
    tradeState: state,
    actualEntryPrice: "4105",
    primaryTarget: "4130",
    initialStop: "4090",
    activeStop: "4100",
    actualEntryTime: 1_782_290_700_000,
    referenceLevels: ["4120"]
  };
}

function fakeOverlayAdapter() {
  const adapter = {
    created: [],
    createdLines: [],
    createdZones: [],
    removed: [],
    active: new Map(),
    createPriceLine(line) {
      this.created.push(line);
      this.createdLines.push(line);
      this.active.set(line.id, line);
      return { id: line.id };
    },
    createPriceZone(zone) {
      this.created.push(zone);
      this.createdZones.push(zone);
      this.active.set(zone.id, zone);
      return { id: zone.id };
    },
    removePriceLine(handle) {
      this.removed.push(handle.id);
      this.active.delete(handle.id);
    },
    removePriceZone(handle) {
      this.removed.push(handle.id);
      this.active.delete(handle.id);
    }
  };
  return adapter;
}

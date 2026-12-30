import test from "node:test";
import assert from "node:assert/strict";
import { ChartAreasController } from "../src/chart-areas-controller.js";
import { ChartAreasRenderer } from "../src/chart-areas-renderer.js";

function fakeButton() {
  const listeners = new Map();
  return {
    dataset: {},
    attributes: {},
    addEventListener(name, handler) {
      listeners.set(name, handler);
    },
    removeEventListener(name) {
      listeners.delete(name);
    },
    setAttribute(name, value) {
      this.attributes[name] = value;
    },
    click() {
      listeners.get("click")?.();
    }
  };
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
}

test("chart areas renderer creates visible overlay zones and clears them", () => {
  const created = [];
  const removed = [];
  const lines = new Map();
  const renderer = new ChartAreasRenderer({
    createPriceZone: (zone) => {
      created.push(zone);
      return zone.id;
    },
    removePriceZone: (handle) => removed.push(handle),
    setLineSeries: (id, options, points) => lines.set(id, points),
    removeLineSeries: (id) => lines.delete(id)
  });
  const areas = {
    fairValueGaps: [
      { id: "f1", direction: "BULLISH", low: "100", high: "101", startTime: 1_000_000 }
    ],
    supplyDemandZones: [
      {
        id: "sd1",
        kind: "DEMAND",
        low: "99",
        high: "100",
        startTime: 1_000_000,
        confirmedAt: 1_060_000,
        lifecycle: "CONFIRMED"
      },
      {
        id: "sd2",
        kind: "SUPPLY",
        low: "105",
        high: "106",
        startTime: 1_100_000,
        confirmedAt: 1_160_000,
        lifecycle: "CONFIRMED"
      }
    ],
    liquidityPools: [
      {
        id: "p1",
        side: "BUY_SIDE",
        level: "102",
        lowerBound: "101.5",
        upperBound: "102.5",
        confirmedAt: 1_000_000
      }
    ],
    liquiditySweeps: [
      {
        id: "s1",
        direction: "SELL",
        extreme: "99",
        sweepCandleOpenTime: 2_000_000,
        confirmedAt: 2_060_000
      }
    ],
    structureEvents: [
      {
        id: "b1",
        kind: "BOS",
        direction: "BUY",
        level: "103",
        candleOpenTime: 3_000_000,
        confirmedAt: 3_060_000
      }
    ],
    rsiDivergences: [
      {
        id: "d1",
        kind: "BEARISH",
        price: "104",
        firstTime: 1_000_000,
        secondTime: 2_000_000,
        confirmedAt: 2_060_000
      }
    ],
    sessionRanges: [
      {
        id: "r1",
        session: "ASIA",
        startTime: 0,
        endTime: 25_200_000,
        high: "105",
        low: "100",
        complete: true
      },
      {
        id: "r2",
        session: "LONDON",
        startTime: 25_200_000,
        endTime: 57_600_000,
        high: "106",
        low: "101",
        complete: true
      },
      {
        id: "r3",
        session: "US",
        startTime: 46_800_000,
        endTime: 75_600_000,
        high: "107",
        low: "102",
        complete: true
      }
    ],
    candlestickPatterns: [
      {
        id: "c1",
        kind: "HAMMER",
        direction: "BULLISH",
        openTime: 1_000_000,
        confirmedAt: 1_060_000,
        high: "106",
        low: "99",
        close: "105"
      }
    ],
    ichimoku: {
      tenkan: [{ time: 1_000_000, value: "101" }],
      kijun: [{ time: 1_000_000, value: "102" }],
      senkouA: [{ time: 1_000_000, value: "103" }],
      senkouB: [{ time: 1_000_000, value: "102" }],
      chikou: [{ time: 1_000_000, value: "100" }],
      cloud: [
        {
          startTime: 1_000_000,
          endTime: 1_900_000,
          low: "102",
          high: "103",
          bullish: true
        }
      ]
    },
    fibonacci: {
      direction: "BULLISH",
      startTime: 1_000_000,
      high: "110",
      low: "100",
      levels: [{ ratio: "0.618", price: "103.82" }]
    },
    pivotPoints: {
      dayStart: 0,
      levels: [{ label: "P", price: "102" }]
    }
  };
  renderer.render({
    timeframe: "15m",
    areas,
    visible: {
      fvg: true,
      supplyDemand: true,
      liquidity: true,
      structure: true,
      sessionRange: true,
      divergence: true,
      pattern: true,
      ichimoku: true,
      fibonacci: true,
      pivot: true
    }
  });
  assert.deepEqual([...new Set(created.map((zone) => zone.source))], [
    "chart-fvg",
    "chart-supply-demand",
    "chart-liquidity",
    "chart-liquidity-sweep",
    "chart-structure",
    "chart-session-range",
    "chart-rsi-divergence",
    "chart-pattern",
    "chart-ichimoku-cloud",
    "chart-fibonacci",
    "chart-pivot"
  ]);
  assert.deepEqual([...lines.keys()], [
    "ichimoku:tenkan",
    "ichimoku:kijun",
    "ichimoku:senkouA",
    "ichimoku:senkouB",
    "ichimoku:chikou"
  ]);
  assert.equal(created.find((zone) => zone.source === "chart-fvg").label, "FVG ↑");
  assert.equal(
    created.find((zone) => zone.levelKind === "demand-zone").label,
    "Demand"
  );
  assert.equal(
    created.find((zone) => zone.levelKind === "supply-zone").label,
    "Supply"
  );
  assert.deepEqual(
    created
      .filter((zone) => zone.source === "chart-session-range")
      .map((zone) => zone.label),
    ["Asia range", "London range", "US range"]
  );
  assert.equal(
    created.find((zone) => zone.source === "chart-structure").label,
    "BOS ↑"
  );

  const createdBefore = created.length;
  renderer.render({ timeframe: "15m", areas, visible: { fvg: false } });
  assert.equal(removed.length, createdBefore);
  assert.equal(lines.size, 0);
});

test("chart areas controller toggles persist and only loads when visible", async () => {
  const buttons = {
    fvg: fakeButton(),
    supplyDemand: fakeButton(),
    liquidity: fakeButton(),
    structure: fakeButton(),
    sessionRange: fakeButton(),
    divergence: fakeButton()
  };
  const storage = memoryStorage();
  const calls = [];
  let renders = 0;
  const controller = new ChartAreasController({
    symbol: "XAUUSD",
    activeTimeframe: () => "15m",
    fetchAreas: async ({ symbol, interval }) => {
      calls.push({ symbol, interval });
      return { timeframe: interval, fairValueGaps: [] };
    },
    renderer: { render() { renders += 1; }, clear() {} },
    buttons,
    storage,
    onChange: () => {
      renders += 1;
    }
  });
  controller.bind();
  assert.equal(buttons.fvg.dataset.active, "false");

  await controller.load("15m");
  assert.equal(calls.length, 0);
  assert.equal(renders, 1);

  buttons.fvg.click();
  await controller.whenIdle();
  await Promise.resolve();
  assert.equal(buttons.fvg.dataset.active, "true");
  assert.equal(storage.getItem("gold-monitoring.chartAreas.fvg"), "true");
  assert.deepEqual(calls, [{ symbol: "XAUUSD", interval: "15m" }]);

  buttons.fvg.click();
  assert.equal(buttons.fvg.dataset.active, "false");
  assert.equal(storage.getItem("gold-monitoring.chartAreas.fvg"), "false");
  controller.teardown();
});

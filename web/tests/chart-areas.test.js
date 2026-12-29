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
  const renderer = new ChartAreasRenderer({
    createPriceZone: (zone) => {
      created.push(zone);
      return zone.id;
    },
    removePriceZone: (handle) => removed.push(handle)
  });
  const areas = {
    fairValueGaps: [
      { id: "f1", direction: "BULLISH", low: "100", high: "101", startTime: 1_000_000 }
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
        startTime: 0,
        endTime: 25_200_000,
        high: "105",
        low: "100",
        complete: true
      }
    ]
  };
  renderer.render({
    timeframe: "15m",
    areas,
    visible: {
      fvg: true,
      liquidity: true,
      structure: true,
      sessionRange: true,
      divergence: true
    }
  });
  assert.deepEqual(created.map((zone) => zone.source), [
    "chart-fvg",
    "chart-liquidity",
    "chart-liquidity-sweep",
    "chart-structure",
    "chart-session-range",
    "chart-rsi-divergence"
  ]);
  assert.equal(created.find((zone) => zone.source === "chart-fvg").label, "FVG ↑");
  assert.equal(
    created.find((zone) => zone.source === "chart-structure").label,
    "BOS ↑"
  );

  renderer.render({ timeframe: "15m", areas, visible: { fvg: false } });
  assert.equal(removed.length, 6);
  assert.equal(created.length, 6);
});

test("chart areas controller toggles persist and only loads when visible", async () => {
  const buttons = {
    fvg: fakeButton(),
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
  await controller.whenIdle?.();
  await Promise.resolve();
  await Promise.resolve();
  assert.equal(buttons.fvg.dataset.active, "true");
  assert.equal(storage.getItem("gold-monitoring.chartAreas.fvg"), "true");
  assert.deepEqual(calls, [{ symbol: "XAUUSD", interval: "15m" }]);

  buttons.fvg.click();
  assert.equal(buttons.fvg.dataset.active, "false");
  assert.equal(storage.getItem("gold-monitoring.chartAreas.fvg"), "false");
  controller.teardown();
});

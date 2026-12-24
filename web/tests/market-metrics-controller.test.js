import test from "node:test";
import assert from "node:assert/strict";
import { MarketMetricsController } from "../src/market-metrics-controller.js";

test("market metrics controller refreshes RSI and volume for the current timeframe", async () => {
  const renders = [];
  let activeTimeframe = "1m";
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    activeTimeframe: () => activeTimeframe,
    timeframes: () => ["1m", "5m", "15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => [
      { timeframe: "1m", value: "41.2" },
      { timeframe: "5m", value: "53.8" }
    ]
  });

  await controller.loadRsi();
  controller.handleCandle("5m", { volume: "900", takerBuyVolume: "600" });
  controller.handleCandle("1m", { volume: "250", takerBuyVolume: "150" });

  assert.deepEqual(renders.at(-1), {
    timeframes: ["1m", "5m", "15m"],
    rsi: [
      { timeframe: "1m", value: "41.2" },
      { timeframe: "5m", value: "53.8" }
    ],
    volume: { volume: "250", takerBuyVolume: "150" },
    rangeForecast: null
  });

  activeTimeframe = "5m";
  controller.resetVolume();
  controller.handleCandle("5m", { volume: "400", takerBuyVolume: "100" });
  assert.deepEqual(renders.at(-1).volume, {
    volume: "400",
    takerBuyVolume: "100"
  });
});

test("market metrics controller loads the range forecast and refreshes it with RSI", async () => {
  const renders = [];
  const scopes = [];
  let refresh = null;
  const forecast = { timeframe: "15m", horizonBars: 24, range: "38.12", atrRange: "29.40" };
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    activeTimeframe: () => "15m",
    timeframes: () => ["15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => [],
    fetchRangeForecast: async ({ symbol }) => ({ ...forecast, symbol }),
    scheduleRefresh: (options) => {
      refresh = options.refresh;
      return () => {};
    },
    guardNonFatal: (scope, operation) => {
      scopes.push(scope);
      return operation();
    }
  });

  await controller.loadRangeForecast();
  assert.deepEqual(renders.at(-1).rangeForecast, { ...forecast, symbol: "XAUUSD" });

  controller.startRefresh();
  await refresh();
  assert.deepEqual(scopes, ["rsi", "range-forecast"]);
});

test("market metrics controller without a range fetcher keeps the card empty", async () => {
  const renders = [];
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    activeTimeframe: () => "15m",
    timeframes: () => ["15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => []
  });
  await controller.loadRangeForecast();
  assert.equal(renders.length, 0);
});

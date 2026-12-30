import test from "node:test";
import assert from "node:assert/strict";
import { MarketMetricsController } from "../src/market-metrics-controller.js";

test("market metrics controller refreshes RSI for the current timeframe", async () => {
  const renders = [];
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    timeframes: () => ["1m", "5m", "15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => [
      { timeframe: "1m", value: "41.2" },
      { timeframe: "5m", value: "53.8" }
    ]
  });

  await controller.loadRsi();

  assert.deepEqual(renders.at(-1), {
    timeframes: ["1m", "5m", "15m"],
    rsi: [
      { timeframe: "1m", value: "41.2" },
      { timeframe: "5m", value: "53.8" }
    ],
    rangeForecast: null,
    bias: null
  });
});

test("market metrics controller loads the range forecast and refreshes it with RSI", async () => {
  const renders = [];
  const scopes = [];
  let refresh = null;
  const forecastCalls = [];
  const forecast = { timeframe: "15m", horizonBars: 24, range: "38.12", atrRange: "29.40" };
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    timeframes: () => ["15m"],
    timeframe: () => "30m",
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => [],
    fetchRangeForecast: async ({ symbol, interval }) => {
      forecastCalls.push({ symbol, interval });
      return { ...forecast, symbol };
    },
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
  assert.deepEqual(forecastCalls, [{ symbol: "XAUUSD", interval: "30m" }]);
  assert.deepEqual(renders.at(-1).rangeForecast, { ...forecast, symbol: "XAUUSD" });

  controller.startRefresh();
  await refresh();
  assert.deepEqual(scopes, ["rsi", "range-forecast"]);
});

test("market metrics controller loads and refreshes the multi-timeframe bias", async () => {
  const renders = [];
  const scopes = [];
  let refresh = null;
  const bias = {
    direction: "UP",
    score: 42,
    confidence: 68,
    timeframes: [{ timeframe: "4h", direction: "UP", score: 55 }],
    reasons: ["4h structure: BOS up"]
  };
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    timeframes: () => ["15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => [],
    fetchMarketBias: async ({ symbol }) => ({ ...bias, symbol }),
    scheduleRefresh: (options) => {
      refresh = options.refresh;
      return () => {};
    },
    guardNonFatal: (scope, operation) => {
      scopes.push(scope);
      return operation();
    }
  });

  await controller.loadBias();
  assert.deepEqual(renders.at(-1).bias, { ...bias, symbol: "XAUUSD" });

  controller.startRefresh();
  await refresh();
  assert.deepEqual(scopes, ["rsi", "range-forecast", "market-bias"]);
});

test("market metrics controller without a range fetcher keeps the card empty", async () => {
  const renders = [];
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    timeframes: () => ["15m"],
    cards: { render: (state) => renders.push(state) },
    fetchRsi: async () => []
  });
  await controller.loadRangeForecast();
  assert.equal(renders.length, 0);
});

import test from "node:test";
import assert from "node:assert/strict";
import { MarketMetricsController } from "../src/market-metrics-controller.js";

test("market metrics controller loads and refreshes only the multi-timeframe bias", async () => {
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
    cards: { render: (state) => renders.push(state) },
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
  assert.deepEqual(renders.at(-1), { bias: { ...bias, symbol: "XAUUSD" } });

  controller.startRefresh();
  await refresh();
  assert.deepEqual(scopes, ["market-bias"]);
});

test("market metrics controller skips bias refresh while the tab is hidden", async () => {
  const renders = [];
  let refresh = null;
  let calls = 0;
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    cards: { render: (state) => renders.push(state) },
    fetchMarketBias: async () => {
      calls += 1;
      return { direction: "NEUTRAL", score: 0, confidence: 0 };
    },
    isHidden: () => true,
    scheduleRefresh: (options) => {
      refresh = options.refresh;
      return () => {};
    }
  });

  controller.startRefresh();
  await refresh();
  assert.equal(calls, 0);
  assert.equal(renders.length, 0);
});

test("market metrics controller without a bias fetcher keeps the card empty", async () => {
  const renders = [];
  const controller = new MarketMetricsController({
    symbol: "XAUUSD",
    cards: { render: (state) => renders.push(state) }
  });
  await controller.loadBias();
  assert.equal(renders.length, 0);
});

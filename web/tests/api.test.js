import test from "node:test";
import assert from "node:assert/strict";
import {
  fetchCandles,
  fetchMarkets,
  fetchRsiMetrics,
  fetchSupportResistance,
  toChartCandle
} from "../src/api.js";

test("converts exact API candle at chart boundary", () => {
  assert.deepEqual(
    toChartCandle({
      openTime: 1782151320000,
      closeTime: 1782151379999,
      open: "4187.40",
      high: "4187.40",
      low: "4186.65",
      close: "4186.86",
      volume: "250",
      takerBuyVolume: "150"
    }),
    {
      time: 1782151320,
      closeTime: 1782151379999,
      open: 4187.4,
      high: 4187.4,
      low: 4186.65,
      close: 4186.86,
      volume: "250",
      takerBuyVolume: "150"
    }
  );
});

test("rejects invalid decimal strings", () => {
  assert.throws(
    () =>
      toChartCandle({
        openTime: 1782151320000,
        open: "not-a-number",
        high: "4187.40",
        low: "4186.65",
        close: "4186.86"
      }),
    /Invalid decimal in open/
  );
});

test("encodes RSI metrics query", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return Response.json([]);
  };

  await fetchRsiMetrics({ symbol: "XAUUSD", signal: "signal" });

  assert.equal(request.url, "/api/v1/market-metrics/rsi?symbol=XAUUSD");
  assert.equal(request.options.signal, "signal");
});

test("preserves server error codes", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  globalThis.fetch = async () =>
    new Response(
      JSON.stringify({
        code: "storage_unavailable",
        message: "database unavailable"
      }),
      {
        status: 503,
        headers: { "content-type": "application/json" }
      }
    );

  await assert.rejects(fetchMarkets(), {
    code: "storage_unavailable",
    message: "database unavailable"
  });
});

test("encodes candle query parameters and forwards AbortSignal", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  const controller = new AbortController();
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return Response.json({ data: [], nextBefore: null });
  };

  await fetchCandles({
    symbol: "XAUUSD",
    interval: "1m",
    before: 120000,
    limit: 500,
    signal: controller.signal
  });

  assert.equal(
    request.url,
    "/api/v1/candles?symbol=XAUUSD&interval=1m&limit=500&before=120000"
  );
  assert.equal(request.options.signal, controller.signal);
});

test("encodes support resistance lookback and forwards AbortSignal", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  const controller = new AbortController();
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return Response.json([]);
  };

  await fetchSupportResistance({
    symbol: "XAUUSD",
    interval: "1m",
    limit: 12,
    lookback: 3000,
    signal: controller.signal
  });

  assert.equal(
    request.url,
    "/api/v1/support-resistance?symbol=XAUUSD&interval=1m&limit=12&lookback=3000"
  );
  assert.equal(request.options.signal, controller.signal);
});

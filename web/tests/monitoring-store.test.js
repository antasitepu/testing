import test from "node:test";
import assert from "node:assert/strict";
import {
  fetchMonitoringSnapshot,
  openMonitoringStream
} from "../src/monitoring-api.js";
import { MonitoringStore } from "../src/monitoring-store.js";
import { buildPlanOverlays } from "../src/plan-overlay-projection.js";
import { activeOverlayRows } from "../src/timeframe-overlay-card.js";

test("monitoring API validates responses and preserves decimal strings", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return Response.json(snapshot());
  };
  const controller = new AbortController();

  const result = await fetchMonitoringSnapshot(controller.signal);

  assert.equal(request.url, "/api/v1/monitoring/snapshot");
  assert.equal(request.options.signal, controller.signal);
  assert.equal(result.virtualTrades[0].actualEntryPrice, "4105.00");

  globalThis.fetch = async () => Response.json({ recommendations: [] });
  await assert.rejects(fetchMonitoringSnapshot(), /Invalid monitoring snapshot/);
});

test("monitoring stream wires EventSource handlers and can close", () => {
  const originalEventSource = globalThis.EventSource;
  const instances = [];
  class FakeEventSource {
    constructor(url) {
      this.url = url;
      this.listeners = new Map();
      this.closed = false;
      instances.push(this);
    }
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    }
    close() {
      this.closed = true;
    }
  }
  globalThis.EventSource = FakeEventSource;
  try {
    const received = [];
    const stream = openMonitoringStream(7, {
      onEvent: (event) => received.push(event),
      onResyncRequired: (event) => received.push(event)
    });
    instances[0].listeners
      .get("virtual-trade-opened")({ lastEventId: "8", data: "{\"price\":\"4105.00\"}" });
    instances[0].listeners
      .get("virtual-trade-partial-target-filled")({ lastEventId: "9", data: "{\"tp1Filled\":true}" });
    instances[0].listeners
      .get("resync-required")({ lastEventId: "10", data: "{\"cursor\":0}" });
    stream.close();

    assert.equal(instances[0].url, "/api/v1/monitoring-stream?after=7");
    assert.deepEqual(received.map((event) => event.cursor), [8, 9, 10]);
    assert.equal(instances[0].closed, true);
  } finally {
    globalThis.EventSource = originalEventSource;
  }
});

test("store replaces snapshot, dedupes cursor, ignores stale stream events, and resyncs", () => {
  const storage = memoryStorage();
  const store = new MonitoringStore({ storage });

  store.replaceSnapshot(snapshot());
  assert.equal(store.latestCursor, 7);
  assert.equal(store.virtualTrades.get("trade-1").actualEntryPrice, "4105.00");

  assert.equal(
    store.applyEvent({
      cursor: 8,
      type: "virtual-trade-opened",
      payload: { virtualTradeId: "trade-2", signalId: "signal-1", plan: "RSI", timeframe: "1m" }
    }),
    true
  );
  assert.equal(
    store.applyEvent({ cursor: 8, type: "virtual-trade-opened", payload: { virtualTradeId: "trade-2" } }),
    false
  );
  assert.equal(store.recommendations.has("signal-1"), false);
  assert.equal(
    store.applyEvent({ cursor: 7, type: "virtual-trade-closed", payload: { virtualTradeId: "trade-2" } }),
    false
  );
  assert.equal(store.virtualTrades.has("trade-2"), true);
  store.applyEvent({ cursor: 9, type: "resync-required", payload: {} });
  assert.equal(store.needsResync, true);
});

test("store advances cursor for non-overlay events without triggering a render", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot(snapshot());

  assert.equal(
    store.applyEvent({
      cursor: 8,
      type: "health",
      payload: { symbol: "XAUUSD", health: "LIVE" }
    }),
    false
  );
  assert.equal(store.latestCursor, 8);
});

test("terminal recommendation events remove active recommendation from store", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot(snapshot());

  store.applyEvent({
    cursor: 8,
    type: "recommendation-invalidated",
    payload: { signalId: "signal-1", reason: "target touched before entry" }
  });

  assert.equal(store.recommendations.has("signal-1"), false);
});

test("stream recommendation events update timeframe overlay rows without snapshot refresh", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot({
    ...snapshot(),
    recommendations: [],
    virtualTrades: []
  });

  store.applyEvent({
    cursor: 8,
    type: "recommendation-opened",
    payload: {
      signalId: "qm-1",
      plan: "QUASIMODO",
      timeframe: "1m",
      direction: "SELL"
    }
  });

  assert.deepEqual(
    activeOverlayRows({
      timeframes: ["1m", "5m"],
      recommendations: [...store.recommendations.values()],
      virtualTrades: [...store.virtualTrades.values()]
    }),
    [
      { timeframe: "1m", label: "qm - sell" },
      { timeframe: "5m", label: "-" }
    ]
  );
});

test("virtual trade realtime events merge and remove active overlays", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot({
    ...snapshot(),
    recommendations: [],
    virtualTrades: [
      {
        virtualTradeId: "trade-1",
        signalId: "signal-1",
        plan: "TREND_BREAKOUT",
        timeframe: "1m",
        direction: "SELL",
        tradeState: "OPEN",
        actualEntryPrice: "4066.14",
        primaryTarget: "4059.22",
        activeStop: "4069.58"
      }
    ]
  });

  store.applyEvent({
    cursor: 8,
    type: "virtual-trade-stop-moved",
    payload: { virtualTradeId: "trade-1", activeStop: "4061.00" }
  });
  assert.equal(store.virtualTrades.get("trade-1").plan, "TREND_BREAKOUT");
  assert.equal(store.virtualTrades.get("trade-1").activeStop, "4061.00");

  store.applyEvent({
    cursor: 9,
    type: "virtual-trade-closed",
    payload: { virtualTradeId: "trade-1", signalId: "signal-1", tradeState: "CLOSED" }
  });
  assert.equal(store.virtualTrades.has("trade-1"), false);
});

test("partial fill and later management events update the trade before close", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot({
    ...snapshot(),
    recommendations: [],
    virtualTrades: [{
      virtualTradeId: "trade-1",
      signalId: "signal-1",
      plan: "ICT",
      timeframe: "1m",
      direction: "BUY",
      tradeState: "OPEN",
      tp1Price: "4121",
      tp1Filled: false
    }]
  });

  store.applyEvent({
    cursor: 8,
    type: "virtual-trade-partial-target-filled",
    payload: { virtualTradeId: "trade-1", timeframe: "1m", tp1Filled: true, positionStage: "RUNNER" }
  });
  assert.equal(store.virtualTrades.get("trade-1").tp1Filled, true);
  assert.equal(store.virtualTrades.get("trade-1").positionStage, "RUNNER");

  store.applyEvent({
    cursor: 9,
    type: "virtual-trade-stop-moved",
    payload: { virtualTradeId: "trade-1", timeframe: "1m", activeStop: "4105" }
  });
  store.applyEvent({
    cursor: 10,
    type: "virtual-trade-target-moved",
    payload: { virtualTradeId: "trade-1", timeframe: "1m", tp2Zone: { low: "4150", high: "4152" } }
  });
  assert.equal(store.virtualTrades.get("trade-1").activeStop, "4105");
  assert.deepEqual(store.virtualTrades.get("trade-1").tp2Zone, { low: "4150", high: "4152" });

  store.applyEvent({
    cursor: 11,
    type: "virtual-trade-closed",
    payload: { virtualTradeId: "trade-1", timeframe: "1m", tradeState: "CLOSED", exitReason: "TARGET" }
  });
  assert.equal(store.virtualTrades.has("trade-1"), false);
});

test("terminal and reverse events immediately update active overlay count", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot({
    recommendations: [
      { signalId: "signal-2", plan: "TREND_BREAKOUT", timeframe: "1m", direction: "SELL" }
    ],
    virtualTrades: [
      {
        virtualTradeId: "trade-1",
        signalId: "signal-1",
        plan: "ICT",
        timeframe: "1m",
        direction: "BUY",
        tradeState: "OPEN"
      }
    ],
    summaries: [],
    health: { XAUUSD: "LIVE" },
    latestCursor: 7
  });

  assert.equal(activeStoreOverlayCount(store, "1m"), 2);

  store.applyEvent({
    cursor: 8,
    type: "virtual-trade-closed",
    payload: { virtualTradeId: "trade-1", signalId: "signal-1", timeframe: "1m", tradeState: "CLOSED" }
  });
  assert.equal(activeStoreOverlayCount(store, "1m"), 1);

  store.applyEvent({
    cursor: 9,
    type: "virtual-trade-reversed",
    payload: {
      closedTradeId: "trade-1",
      virtualTradeId: "trade-2",
      signalId: "signal-2",
      plan: "TREND_BREAKOUT",
      timeframe: "1m",
      direction: "BUY",
      tradeState: "OPEN"
    }
  });

  assert.equal(store.recommendations.has("signal-2"), false);
  assert.equal(store.virtualTrades.has("trade-1"), false);
  assert.equal(activeStoreOverlayCount(store, "1m"), 1);
});

test("monitoring store keeps only the active symbol and advances foreign cursors", () => {
  const store = new MonitoringStore({ storage: memoryStorage(), symbol: "XAUUSD" });
  store.replaceSnapshot({
    recommendations: [
      { signalId: "usd-rec", symbol: "XAUUSD", plan: "ICT" },
      { signalId: "usdt-rec", symbol: "XAUUSDT", plan: "ICT" }
    ],
    virtualTrades: [
      { virtualTradeId: "usd-trade", symbol: "XAUUSD", tradeState: "OPEN" },
      { virtualTradeId: "usdt-trade", symbol: "XAUUSDT", tradeState: "OPEN" }
    ],
    summaries: [
      { symbol: "XAUUSD", plan: "ICT" },
      { symbol: "XAUUSDT", plan: "ICT" }
    ],
    health: { XAUUSD: "LIVE", XAUUSDT: "LIVE" },
    latestCursor: 5
  });

  assert.deepEqual([...store.recommendations.keys()], ["usd-rec"]);
  assert.deepEqual([...store.virtualTrades.keys()], ["usd-trade"]);

  assert.equal(
    store.applyEvent({
      cursor: 6,
      type: "virtual-trade-closed",
      payload: { symbol: "XAUUSDT", virtualTradeId: "usdt-trade", timeframe: "1m" }
    }),
    false
  );
  assert.equal(store.latestCursor, 6);
  assert.equal(store.virtualTrades.has("usd-trade"), true);
  assert.equal(
    store.applyEvent({
      cursor: 7,
      type: "recommendation-opened",
      payload: { symbol: "XAUUSD", signalId: "usd-rec-2", plan: "ICT", timeframe: "1m" }
    }),
    true
  );
  assert.equal(store.recommendations.has("usd-rec-2"), true);
});

test("storage write failures keep snapshot and stream events in memory", () => {
  const storage = {
    getItem: () => null,
    setItem() {
      const error = new Error("The quota has been exceeded.");
      error.name = "QuotaExceededError";
      throw error;
    }
  };
  const store = new MonitoringStore({ storage });

  assert.doesNotThrow(() => store.replaceSnapshot(snapshot()));
  assert.equal(store.latestCursor, 7);
  assert.equal(
    store.applyEvent({ cursor: 8, type: "recommendation-opened", payload: { signalId: "signal-2" } }),
    true
  );
  assert.equal(store.latestCursor, 8);
  assert.equal(store.recommendations.has("signal-2"), true);
});

test("blocked localStorage access falls back to in-memory store state", (context) => {
  const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  context.after(() => {
    if (original) {
      Object.defineProperty(globalThis, "localStorage", original);
    } else {
      delete globalThis.localStorage;
    }
  });
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    get() {
      const error = new Error("Access is denied for this document.");
      error.name = "SecurityError";
      throw error;
    }
  });

  const store = new MonitoringStore();
  assert.equal(store.storage, null);
  assert.equal(store.latestCursor, 0);
  store.replaceSnapshot(snapshot());
  assert.equal(store.latestCursor, 7);

  const blockedReads = new MonitoringStore({
    storage: {
      getItem() { throw new Error("SecurityError"); },
      setItem() {}
    }
  });
  assert.equal(blockedReads.latestCursor, 0);
});

function snapshot() {
  return {
    recommendations: [{ signalId: "signal-1", plan: "ICT" }],
    virtualTrades: [{ virtualTradeId: "trade-1", actualEntryPrice: "4105.00" }],
    summaries: [{ plan: "ICT", condition: "BUY" }],
    health: { XAUUSD: "LIVE" },
    latestCursor: 7
  };
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key)
  };
}

function activeStoreOverlayCount(store, timeframe) {
  return buildPlanOverlays({
    recommendations: [...store.recommendations.values()],
    virtualTrades: [...store.virtualTrades.values()]
  }).filter((overlay) => overlay.timeframe === timeframe).length;
}

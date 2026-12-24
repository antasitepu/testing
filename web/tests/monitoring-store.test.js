import test from "node:test";
import assert from "node:assert/strict";
import {
  createScalpingAuditSnapshot,
  fetchScalpingAuditComparison,
  fetchScalpingAuditSnapshots,
  fetchScalpingDashboard,
  fetchMonitoringSnapshot,
  fetchVirtualTrade,
  fetchVirtualTrades,
  openMonitoringStream
} from "../src/monitoring-api.js";
import { MonitoringStore, PLAN_KEYS, chartCardTimeframes } from "../src/monitoring-store.js";
import { activeOverlayCount } from "../src/active-overlays.js";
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

test("scalping dashboard API encodes query and validates dashboard response", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return Response.json({
      symbol: "XAUUSD",
      mode: "SCALPING",
      timeframes: ["1m", "5m", "15m"],
      report: { totalProfiles: 18, lockedProfiles: 18, baselineProfiles: 0, rows: [] },
      journal: { latestCursor: 10, events: [] },
      debug: { rejectedCandidates: [] },
      audit: { rows: [] }
    });
  };
  const controller = new AbortController();

  const result = await fetchScalpingDashboard({ symbol: "XAUUSD", signal: controller.signal });

  assert.equal(request.url, "/api/v1/runtime/scalping-dashboard?symbol=XAUUSD");
  assert.equal(request.options.signal, controller.signal);
  assert.equal(result.report.lockedProfiles, 18);
  assert.deepEqual(result.debug.rejectedCandidates, []);

  globalThis.fetch = async () => Response.json({
    symbol: "XAUUSD",
    mode: "SCALPING",
    timeframes: ["1m", "5m", "15m"],
    report: { totalProfiles: 18, lockedProfiles: 18, baselineProfiles: 0, rows: [] },
    journal: { latestCursor: 10, events: [] },
    audit: { rows: [] }
  });
  await assert.rejects(fetchScalpingDashboard({ symbol: "XAUUSD" }), /Invalid scalping dashboard/);

  globalThis.fetch = async () => Response.json({ mode: "SCALPING" });
  await assert.rejects(fetchScalpingDashboard({ symbol: "XAUUSD" }), /Invalid scalping dashboard/);
});

test("scalping audit snapshot API creates and lists persisted snapshots", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  const urls = [];
  globalThis.fetch = async (url, options = {}) => {
    urls.push([url, options.method || "GET"]);
    if (options.method === "POST") {
      return Response.json(scalpingSnapshot("snapshot-1"));
    }
    return Response.json({ items: [scalpingSnapshot("snapshot-1")], nextCursor: 123 });
  };

  const created = await createScalpingAuditSnapshot({ symbol: "XAUUSD" });
  const listed = await fetchScalpingAuditSnapshots({ symbol: "XAUUSD", limit: 10 });

  assert.deepEqual(urls, [
    ["/api/v1/runtime/scalping-audit-snapshots?symbol=XAUUSD", "POST"],
    ["/api/v1/runtime/scalping-audit-snapshots?symbol=XAUUSD&limit=10", "GET"]
  ]);
  assert.equal(created.snapshotId, "snapshot-1");
  assert.equal(listed.items[0].snapshotId, "snapshot-1");

  globalThis.fetch = async () => Response.json({ items: null });
  await assert.rejects(fetchScalpingAuditSnapshots({ symbol: "XAUUSD" }), /Invalid scalping audit snapshots/);
});

test("scalping audit comparison API validates latest delta response", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  const urls = [];
  globalThis.fetch = async (url, options = {}) => {
    urls.push([url, options.method || "GET"]);
    return Response.json({
      symbol: "XAUUSD",
      currentSnapshotId: "snapshot-2",
      previousSnapshotId: "snapshot-1",
      currentCreatedAtMs: 1_782_363_600_000,
      previousCreatedAtMs: 1_782_360_000_000,
      rows: [
        {
          timeframe: "1m",
          plan: "RSI",
          status: "OK",
          previousStatus: "WATCH",
          statusChanged: true,
          closedTrades: 12,
          previousClosedTrades: 8,
          closedTradesDelta: 4,
          netR: 3.5,
          previousNetR: -1,
          netRDelta: 4.5,
          expectancyR: 0.29,
          previousExpectancyR: -0.12,
          expectancyRDelta: 0.41,
          winRate: 0.5,
          previousWinRate: 0.25,
          winRateDelta: 0.25
        }
      ]
    });
  };

  const comparison = await fetchScalpingAuditComparison({ symbol: "XAUUSD" });

  assert.deepEqual(urls, [
    ["/api/v1/runtime/scalping-audit-comparison?symbol=XAUUSD", "GET"]
  ]);
  assert.equal(comparison.rows[0].closedTradesDelta, 4);
  assert.equal(comparison.rows[0].statusChanged, true);

  globalThis.fetch = async () => Response.json({ rows: null });
  await assert.rejects(fetchScalpingAuditComparison({ symbol: "XAUUSD" }), /Invalid scalping audit comparison/);
});

test("chart overlay and RSI cards keep every available market timeframe", () => {
  assert.deepEqual(
    chartCardTimeframes(["1m", "5m", "15m", "30m", "1h", "4h", "1d"]),
    ["1m", "5m", "15m", "30m", "1h", "4h", "1d"]
  );
});

test("virtual trade API encodes query and validates detail", async (context) => {
  const originalFetch = globalThis.fetch;
  context.after(() => {
    globalThis.fetch = originalFetch;
  });
  const urls = [];
  globalThis.fetch = async (url) => {
    urls.push(url);
    if (url.startsWith("/api/v1/virtual-trades?")) {
      return Response.json({ items: [], nextCursor: null });
    }
    return Response.json({
      trade: { virtualTradeId: "trade-1" },
      events: [],
      signal: {},
      candleWindow: { start: 1, end: 2 }
    });
  };

  await fetchVirtualTrades({
    symbol: "XAUUSD",
    plan: "ICT",
    interval: "1m",
    direction: "BUY",
    cursor: 10,
    limit: 25
  });
  await fetchVirtualTrade("trade-1");

  assert.equal(
    urls[0],
    "/api/v1/virtual-trades?symbol=XAUUSD&plan=ICT&interval=1m&direction=BUY&cursor=10&limit=25"
  );
  assert.equal(urls[1], "/api/v1/virtual-trades/trade-1");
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
    recommendations: [],
    virtualTrades: [],
    summaries: [],
    health: { XAUUSD: "LIVE" },
    latestCursor: 7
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
      virtualTrades: [...store.virtualTrades.values()],
      visibility: store.visibility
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

test("partial fill and later management events update the trade and monitoring log", () => {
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

  for (const event of [
    { cursor: 8, type: "virtual-trade-partial-target-filled", payload: { virtualTradeId: "trade-1", timeframe: "1m", tp1Filled: true, positionStage: "RUNNER" } },
    { cursor: 9, type: "virtual-trade-stop-moved", payload: { virtualTradeId: "trade-1", timeframe: "1m", activeStop: "4105" } },
    { cursor: 10, type: "virtual-trade-target-moved", payload: { virtualTradeId: "trade-1", timeframe: "1m", tp2Zone: { low: "4150", high: "4152" } } },
    { cursor: 11, type: "virtual-trade-closed", payload: { virtualTradeId: "trade-1", timeframe: "1m", tradeState: "CLOSED", exitReason: "TARGET" } }
  ]) {
    store.applyEvent(event);
  }

  assert.equal(store.virtualTrades.has("trade-1"), false);
  assert.deepEqual(store.events.map((event) => event.type), [
    "virtual-trade-partial-target-filled",
    "virtual-trade-stop-moved",
    "virtual-trade-target-moved",
    "virtual-trade-closed"
  ]);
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

  assert.equal(activeStoreOverlayCount(store, "1m"), "2");

  store.applyEvent({
    cursor: 8,
    type: "virtual-trade-closed",
    payload: { virtualTradeId: "trade-1", signalId: "signal-1", timeframe: "1m", tradeState: "CLOSED" }
  });
  assert.equal(activeStoreOverlayCount(store, "1m"), "1");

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
  assert.equal(activeStoreOverlayCount(store, "1m"), "1");
});

test("visibility defaults true, persists locally, and does not call backend", () => {
  const storage = memoryStorage();
  const store = new MonitoringStore({ storage });
  assert.deepEqual(
    PLAN_KEYS.map((plan) => store.isVisible(plan)),
    [true, true, true, true, true, true]
  );

  store.setVisibility("ICT", false);
  const restored = new MonitoringStore({ storage });

  assert.equal(restored.isVisible("ICT"), false);
  assert.equal(storage.fetchCalls, 0);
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
  assert.deepEqual(store.summaries, [{ symbol: "XAUUSD", plan: "ICT" }]);
  assert.deepEqual([...store.health.keys()], ["XAUUSD"]);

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

test("unread selection and frontend connection stale are independent from backend health", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot(snapshot());
  store.applyEvent({ cursor: 8, type: "health", payload: { symbol: "XAUUSD", health: "LIVE" } });

  store.setConnectionState("STALE");
  store.select("trade-1");
  store.markSeen();

  assert.equal(store.connectionState, "STALE");
  assert.equal(store.health.get("XAUUSD"), "LIVE");
  assert.equal(store.selectedId, "trade-1");
  assert.equal(store.unreadCount, 0);
});

test("storage write failures keep snapshot, stream events, and visibility in memory", () => {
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
  assert.doesNotThrow(() => store.setVisibility("ICT", false));
  assert.equal(store.isVisible("ICT"), false);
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
  assert.equal(blockedReads.isVisible("ICT"), true);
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

function scalpingSnapshot(snapshotId) {
  return {
    snapshotId,
    symbol: "XAUUSD",
    mode: "SCALPING",
    timeframes: ["1m", "5m", "15m"],
    report: { lockedProfiles: 18, totalProfiles: 18, rows: [] },
    journal: { latestCursor: 10, events: [] },
    audit: { rows: [] },
    createdAtMs: 1_782_360_000_000
  };
}

function memoryStorage() {
  const values = new Map();
  return {
    fetchCalls: 0,
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    removeItem: (key) => values.delete(key)
  };
}

function activeStoreOverlayCount(store, timeframe) {
  return activeOverlayCount({
    recommendations: [...store.recommendations.values()],
    virtualTrades: [...store.virtualTrades.values()]
  }, timeframe, store.visibility);
}

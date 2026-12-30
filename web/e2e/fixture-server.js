import http from "node:http";
import { E2E_FIXTURE_PORT, FIXTURE_ORIGIN } from "./fixture-origin.js";

const requests = [];
const streams = new Map();
const monitoringStreams = new Set();
const intervals = ["1m", "5m", "15m", "30m", "1h", "4h", "1d"];
const plans = ["ICT", "SMC", "RSI", "QUASIMODO", "TREND_BREAKOUT", "MEAN_REVERSION"];
const durations = {
  "1m": 60_000,
  "5m": 300_000,
  "15m": 900_000,
  "30m": 1_800_000,
  "1h": 3_600_000,
  "4h": 14_400_000,
  "1d": 86_400_000
};
const baseTime = 1_780_000_000_000;

function candlesFor(interval) {
  const duration = durations[interval];
  return Array.from({ length: 3_200 }, (_, index) => {
    const openCents = 410_000 + index;
    return {
      openTime: baseTime + index * duration,
      closeTime: baseTime + (index + 1) * duration - 1,
      open: (openCents / 100).toFixed(2),
      high: ((openCents + 100) / 100).toFixed(2),
      low: ((openCents - 100) / 100).toFixed(2),
      close: ((openCents + 50) / 100).toFixed(2)
    };
  });
}

const candles = new Map(
  intervals.map((interval) => [interval, candlesFor(interval)])
);

const recommendations = plans.map((plan, index) => ({
  signalId: `signal-${plan}`,
  symbol: "XAUUSD",
  plan,
  timeframe: index % 2 === 0 ? "1m" : "5m",
  readiness: "READY",
  setupState: "ACTIVE",
  trackingHealth: index === 4 ? "STALE" : "LIVE",
  direction: index % 2 === 0 ? "BUY" : "SELL",
  execution: index % 2 === 0 ? "LIMIT_ZONE" : "NEXT_OPEN",
  entryLow: String(4100 + index),
  entryHigh: String(4110 + index),
  projectedEntry: String(4105 + index),
  primaryTarget: String(4140 + index),
  stopLoss: String(4080 + index),
  signalTime: baseTime + index * 60_000,
  evaluatedAt: baseTime + index * 60_000,
  effectiveAt: baseTime + index * 60_000,
  referenceLevels: [{ price: String(4120 + index) }],
  evidence: ["fixture evidence"]
}));

const openTrade = {
  virtualTradeId: "trade-open-1",
  signalId: "signal-ICT",
  symbol: "XAUUSD",
  plan: "ICT",
  timeframe: "1m",
  direction: "BUY",
  tradeState: "OPEN",
  positionStage: "FULL_POSITION",
  remainingFraction: "1",
  realizedFraction: "0",
  realizedR: "0",
  tradeHealth: "HEALTHY",
  trackingHealth: "LIVE",
  actualEntryTime: baseTime + 120_000,
  actualEntryPrice: "4105.00",
  primaryTarget: "4140.00",
  initialStop: "4080.00",
  hardStop: "4080.00",
  activeStop: "4110.00",
  thesisInvalidation: "4090.00",
  tp1Price: "4121.00",
  tp1R: "0.8",
  tp1Fraction: "0.5",
  tp1Filled: false,
  tp1FilledAt: null,
  tp2Zone: { low: "4138.00", high: "4140.00" },
  tp2ExecutionEdge: "4138.00",
  entryR: "0.00",
  currentR: "0.50",
  referenceLevels: ["4120.00"],
  signalTime: baseTime
};

const closedTrade = {
  virtualTradeId: "trade-closed-1",
  signalId: "signal-SMC",
  symbol: "XAUUSD",
  plan: "SMC",
  timeframe: "1m",
  direction: "SELL",
  tradeState: "CLOSED",
  actualEntryTime: baseTime + 60_000,
  actualEntryPrice: "4110.00",
  exitTime: baseTime + 240_000,
  exitPrice: "4070.00",
  exitReason: "TARGET",
  primaryTarget: "4070.00",
  initialStop: "4130.00",
  activeStop: "4090.00",
  grossR: "2.00",
  mfeR: "2.20",
  maeR: "0.30",
  durationMs: 180_000,
  executionModel: "OHLC_CONSERVATIVE",
  reconciliationSource: "OHLC_RECONCILED",
  ambiguity: "AMBIGUOUS"
};

const monitoringEvents = [
  {
    cursor: 1,
    type: "recommendation-opened",
    payload: recommendations[0]
  },
  {
    cursor: 2,
    type: "virtual-trade-opened",
    payload: openTrade
  },
  {
    cursor: 3,
    type: "stop-moved",
    payload: { ...openTrade, activeStop: "4115.00" }
  },
  {
    cursor: 4,
    type: "resync-required",
    payload: { reason: "fixture gap" }
  },
  {
    cursor: 5,
    type: "virtual-trade-partial-target-filled",
    payload: {
      ...openTrade,
      positionStage: "RUNNER",
      remainingFraction: "0.5",
      realizedFraction: "0.5",
      realizedR: "0.4",
      tp1Filled: true,
      tp1FilledAt: baseTime + 180_000,
      activeStop: "4105.00"
    }
  }
];
const scalpingAuditSnapshot = {
  snapshotId: "fixture-scalping-snapshot",
  symbol: "XAUUSD",
  mode: "SCALPING",
  timeframes: ["1m", "5m", "15m"],
  report: { rows: [] },
  journal: { events: [] },
  audit: { rows: [] },
  createdAtMs: baseTime
};

function json(response, value, status = 200) {
  response.writeHead(status, { "content-type": "application/json" });
  response.end(JSON.stringify(value));
}

function record(request, url) {
  requests.push({
    method: request.method,
    path: url.pathname,
    search: url.search,
    interval: url.searchParams.get("interval")
  });
}

const server = http.createServer((request, response) => {
  const url = new URL(request.url, FIXTURE_ORIGIN);

  if (url.pathname === "/__requests") {
    return json(response, requests);
  }
  if (url.pathname === "/__reset") {
    requests.length = 0;
    return json(response, { ok: true });
  }
  if (url.pathname === "/__emit-forming") {
    const interval = url.searchParams.get("interval") ?? "1m";
    const history = candles.get(interval);
    const latest = history.at(-1);
    const forming = {
      ...latest,
      close: ((Number(latest.open) * 100 + 75) / 100).toFixed(2)
    };
    let delivered = 0;
    for (const [stream, streamInterval] of streams) {
      if (streamInterval === interval) {
        stream.write(`event: forming\ndata: ${JSON.stringify(forming)}\n\n`);
        delivered += 1;
      }
    }
    return json(response, { delivered, forming });
  }
  if (url.pathname === "/__emit-monitoring") {
    const cursor = Number(url.searchParams.get("cursor") ?? 1);
    const event = monitoringEvents.find((item) => item.cursor === cursor) ?? monitoringEvents[0];
    let delivered = 0;
    for (const stream of monitoringStreams) {
      stream.write(`id: ${event.cursor}\nevent: ${event.type}\ndata: ${JSON.stringify(event.payload)}\n\n`);
      delivered += 1;
    }
    return json(response, { delivered, event });
  }

  if (url.pathname === "/api/v1/auth/session") {
    return json(response, { authRequired: false, username: null, role: null });
  }
  record(request, url);
  if (url.pathname === "/api/v1/markets") {
    return json(response, [
      {
        symbol: "XAUUSD",
        enabled: true,
        intervals,
        priceTick: "0.01",
        onboardTime: 1_765_440_300_000,
        sessionMarket: "COMMODITY",
        status: "TRADING"
      }
    ]);
  }
  if (url.pathname === "/api/v1/sync-status") {
    return json(response, []);
  }
  if (url.pathname === "/api/v1/support-resistance") {
    return json(response, []);
  }
  if (url.pathname === "/api/v1/market-metrics/rsi") {
    return json(response, []);
  }
  if (url.pathname === "/api/v1/chart-areas") {
    const interval = url.searchParams.get("interval") ?? "1m";
    const duration = durations[interval] ?? durations["1m"];
    const anchor = baseTime + 3100 * duration;
    return json(response, {
      symbol: "XAUUSD",
      timeframe: interval,
      fairValueGaps: [
        {
          id: "fixture-fvg",
          direction: "BULLISH",
          low: "4110.00",
          high: "4115.00",
          startTime: anchor,
          confirmedAt: anchor + duration
        }
      ],
      supplyDemandZones: [
        {
          id: "fixture-demand",
          kind: "DEMAND",
          low: "4105.00",
          high: "4109.00",
          startTime: anchor,
          confirmedAt: anchor + duration,
          lifecycle: "CONFIRMED"
        },
        {
          id: "fixture-supply",
          kind: "SUPPLY",
          low: "4120.00",
          high: "4124.00",
          startTime: anchor + duration,
          confirmedAt: anchor + 2 * duration,
          lifecycle: "CONFIRMED"
        }
      ],
      liquidityPools: [
        {
          id: "fixture-liquidity",
          side: "BUY_SIDE",
          level: "4140.00",
          lowerBound: "4139.50",
          upperBound: "4140.50",
          confirmedAt: anchor + duration
        }
      ],
      liquiditySweeps: [],
      structureEvents: [
        {
          id: "fixture-structure",
          kind: "BOS",
          direction: "BUY",
          level: "4130.00",
          candleOpenTime: anchor + duration,
          confirmedAt: anchor + 2 * duration
        }
      ],
      rsiDivergences: [],
      sessionRanges: [
        {
          id: "fixture-asia-range",
          session: "ASIA",
          startTime: anchor - 6 * duration,
          endTime: anchor - 2 * duration,
          high: "4120.00",
          low: "4100.00",
          complete: true
        },
        {
          id: "fixture-london-range",
          session: "LONDON",
          startTime: anchor - 8 * duration,
          endTime: anchor - 3 * duration,
          high: "4128.00",
          low: "4108.00",
          complete: true
        },
        {
          id: "fixture-us-range",
          session: "US",
          startTime: anchor - 5 * duration,
          endTime: anchor - duration,
          high: "4134.00",
          low: "4112.00",
          complete: true
        }
      ],
      candlestickPatterns: [],
      ichimoku: null,
      fibonacci: null,
      pivotPoints: null
    });
  }
  if (url.pathname === "/api/v1/market-metrics/bias") {
    return json(response, {
      symbol: "XAUUSD",
      direction: "UP",
      score: 42,
      confidence: 68,
      asOf: 1_780_000_000_000,
      timeframes: [
        { timeframe: "4h", direction: "UP", score: 55, weight: 4, asOf: 1_780_000_000_000, factors: [] },
        { timeframe: "1h", direction: "UP", score: 40, weight: 3, asOf: 1_780_000_000_000, factors: [] },
        { timeframe: "15m", direction: "DOWN", score: -12, weight: 2, asOf: 1_780_000_000_000, factors: [] },
        { timeframe: "5m", direction: "UP", score: 20, weight: 1, asOf: 1_780_000_000_000, factors: [] }
      ],
      reasons: ["4h structure: BOS up", "1h supply demand: demand zone below"]
    });
  }
  if (url.pathname === "/api/v1/market-metrics/range-forecast") {
    return json(response, {
      symbol: "XAUUSD",
      timeframe: "15m",
      horizonBars: 24,
      fromTime: 1793940300000,
      untilTime: 1793961899999,
      range: "43.24",
      atrRange: "52.09",
      model: "vol-v1/HAR_RANGE_SEASONAL",
      events: [{ kind: "NFP", time: 1793943900000 }],
      reason: null
    });
  }
  if (url.pathname === "/api/v1/runtime/scalping-dashboard") {
    return json(response, {
      mode: "SCALPING",
      timeframes: ["1m", "5m", "15m"],
      report: {
        lockedProfiles: 18,
        totalProfiles: 18,
        activeOverlayCount: 2,
        openTradeCount: 1,
        rows: []
      },
      journal: { latestCursor: 0, events: [] },
      debug: { rejectedCandidates: [] },
      audit: { rows: [] }
    });
  }
  if (url.pathname === "/api/v1/runtime/scalping-audit-snapshots") {
    if (request.method === "POST") {
      return json(response, scalpingAuditSnapshot);
    }
    return json(response, {
      items: [scalpingAuditSnapshot],
      nextCursor: null
    });
  }
  if (url.pathname === "/api/v1/runtime/scalping-audit-comparison") {
    return json(response, {
      symbol: "XAUUSD",
      currentSnapshotId: scalpingAuditSnapshot.snapshotId,
      previousSnapshotId: null,
      currentCreatedAtMs: scalpingAuditSnapshot.createdAtMs,
      previousCreatedAtMs: null,
      rows: []
    });
  }
  if (url.pathname === "/api/v1/monitoring/snapshot") {
    return json(response, {
      recommendations,
      virtualTrades: [openTrade],
      summaries: plans.map((plan) => ({
        plan,
        timeframe: recommendations.find((item) => item.plan === plan).timeframe,
        readiness: "READY",
        setupState: "ACTIVE"
      })),
      health: {
        XAUUSD: "LIVE",
        "XAUUSD:STALE": "STALE",
        "XAUUSD:CLOSED": "MARKET_CLOSED"
      },
      latestCursor: 0
    });
  }
  if (url.pathname === "/api/v1/monitoring-stream") {
    response.writeHead(200, {
      "content-type": "text/event-stream",
      "cache-control": "no-cache",
      connection: "keep-alive"
    });
    monitoringStreams.add(response);
    request.on("close", () => {
      monitoringStreams.delete(response);
      requests.push({
        method: "CLOSE",
        path: "/api/v1/monitoring-stream",
        search: url.search
      });
    });
    return;
  }
  if (url.pathname === "/api/v1/virtual-trades") {
    return json(response, {
      items: [closedTrade],
      nextCursor: null
    });
  }
  if (url.pathname === "/api/v1/virtual-trades/trade-closed-1") {
    return json(response, {
      trade: closedTrade,
      events: [
        { eventId: "event-entry", kind: "EntryTriggered", eventTime: baseTime + 60_000 },
        { eventId: "event-exit", kind: "TargetTouched", eventTime: baseTime + 240_000 }
      ],
      signal: recommendations[1],
      candleWindow: {
        start: baseTime,
        end: baseTime + 300_000
      }
    });
  }
  if (url.pathname === "/api/v1/candles") {
    const interval = url.searchParams.get("interval");
    const history = candles.get(interval);
    if (!history) {
      return json(
        response,
        { code: "invalid_request", message: "invalid interval" },
        400
      );
    }
    const before = Number(
      url.searchParams.get("before") ?? Number.MAX_SAFE_INTEGER
    );
    const limit = Number(url.searchParams.get("limit") ?? 1000);
    const page = history
      .filter((candle) => candle.openTime < before)
      .slice(-limit);
    return json(response, {
      data: page,
      nextBefore: page.length ? page[0].openTime : null
    });
  }
  if (url.pathname === "/api/v1/market-stream") {
    const interval = url.searchParams.get("interval");
    response.writeHead(200, {
      "content-type": "text/event-stream",
      "cache-control": "no-cache",
      connection: "keep-alive"
    });
    response.write(
      'event: snapshot\ndata: {"status":"READY","forming":null,"latestTrade":null}\n\n'
    );
    streams.set(response, interval);
    request.on("close", () => {
      streams.delete(response);
      requests.push({
        method: "CLOSE",
        path: "/api/v1/market-stream",
        search: url.search,
        interval
      });
    });
    return;
  }
  response.writeHead(404).end();
});

server.listen(E2E_FIXTURE_PORT, "127.0.0.1");

function close() {
  for (const stream of streams.keys()) {
    stream.end();
  }
  server.close(() => process.exit(0));
}

process.on("SIGINT", close);
process.on("SIGTERM", close);

import test from "node:test";
import assert from "node:assert/strict";
import {
  ChartLifecycle,
  MarketChartController,
  mergeLatestCandles,
  mergeOlderCandles
} from "../src/lifecycle.js";

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, reject, resolve };
}

function dto(openTime, close = "4100.00") {
  return {
    openTime,
    closeTime: openTime + 59_999,
    open: "4100.00",
    high: "4102.00",
    low: "4098.00",
    close
  };
}

function toChartCandle(candle) {
  return {
    time: candle.openTime / 1000,
    open: Number(candle.open),
    high: Number(candle.high),
    low: Number(candle.low),
    close: Number(candle.close),
    closeTime: candle.closeTime,
    volume: candle.volume ?? null,
    takerBuyVolume: candle.takerBuyVolume ?? null
  };
}

function fakeChart() {
  return {
    fitCount: 0,
    history: [],
    ranges: [],
    updates: [],
    visible: { from: 0, to: 1 },
    setHistory(candles) {
      this.history = candles;
    },
    update(candle) {
      this.updates.push(candle);
    },
    visibleRange() {
      return this.visible;
    },
    setVisibleRange(range) {
      this.ranges.push(range);
      this.visible = range;
    },
    subscribeVisibleRange(handler) {
      this.visibleHandler = handler;
    },
    barsInRange() {
      return { barsBefore: 50 };
    },
    fitContent() {
      this.fitCount += 1;
    }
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

test("switching aborts previous history and closes previous stream", () => {
  const lifecycle = new ChartLifecycle();
  const first = lifecycle.beginSwitch();
  let closed = 0;
  lifecycle.attachStream({ close: () => (closed += 1) });

  lifecycle.beginSwitch();

  assert.equal(first.signal.aborted, true);
  assert.equal(closed, 1);
});

test("blocked chart range storage does not prevent older candle pagination", async () => {
  const chart = fakeChart();
  let fetches = 0;
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => {
      fetches += 1;
      return { data: [dto(60_000)], nextBefore: 60_000 };
    },
    openMarketStream: () => ({ close() {} }),
    toChartCandle,
    onStatus() {},
    storage: {
      getItem() { return null; },
      setItem() { throw new Error("QuotaExceededError"); }
    },
    guardNonFatal: (_scope, operation) => operation()
  });
  await controller.switchTo("1m");
  assert.doesNotThrow(() => controller.handleVisibleRange({ from: 0, to: 1 }));
  assert.equal(fetches, 2);
});

test("late response from previous timeframe is ignored", async () => {
  const chart = fakeChart();
  const oneMinute = deferred();
  const fiveMinute = deferred();
  const fetchCandles = ({ interval }) =>
    interval === "1m" ? oneMinute.promise : fiveMinute.promise;
  const controller = new MarketChartController({
    chart,
    fetchCandles,
    openMarketStream: () => ({ close() {} }),
    toChartCandle,
    onStatus() {}
  });

  const oldLoad = controller.switchTo("1m");
  const newLoad = controller.switchTo("5m");
  oneMinute.resolve({ data: [dto(60_000)], nextBefore: 60_000 });
  await oldLoad;
  assert.deepEqual(chart.history, []);

  fiveMinute.resolve({ data: [dto(300_000)], nextBefore: 300_000 });
  await newLoad;
  assert.deepEqual(
    chart.history.map((candle) => candle.time),
    [300]
  );
});

test("only one older page runs and prepend keeps unique rows and viewport", async () => {
  const chart = fakeChart();
  const older = deferred();
  let calls = 0;
  const fetchCandles = ({ before }) => {
    calls += 1;
    if (before === undefined) {
      return Promise.resolve({
        data: [dto(120_000), dto(180_000)],
        nextBefore: 120_000
      });
    }
    return older.promise;
  };
  const controller = new MarketChartController({
    chart,
    fetchCandles,
    openMarketStream: () => ({ close() {} }),
    toChartCandle,
    onStatus() {}
  });
  await controller.switchTo("1m");

  const first = controller.loadOlder();
  const second = await controller.loadOlder();
  assert.equal(second, false);
  assert.equal(calls, 2);

  older.resolve({
    data: [dto(60_000), dto(120_000)],
    nextBefore: 60_000
  });
  assert.equal(await first, true);
  assert.deepEqual(
    chart.history.map((candle) => candle.time),
    [60, 120, 180]
  );
  assert.deepEqual(chart.ranges.at(-1), { from: 1, to: 2 });
});

test("mergeOlderCandles sorts and removes duplicate open times", () => {
  const result = mergeOlderCandles(
    [{ time: 120 }, { time: 180 }],
    [{ time: 120 }, { time: 60 }]
  );
  assert.equal(result.prepended, 1);
  assert.deepEqual(
    result.candles.map((candle) => candle.time),
    [60, 120, 180]
  );
});

test("resync performs a fresh load and replaces the stream", async () => {
  const chart = fakeChart();
  let fetches = 0;
  let streamOptions;
  const streams = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => {
      fetches += 1;
      return { data: [dto(fetches * 60_000)], nextBefore: 60_000 };
    },
    openMarketStream: (options) => {
      streamOptions = options;
      const stream = {
        closed: false,
        close() {
          this.closed = true;
        }
      };
      streams.push(stream);
      return stream;
    },
    toChartCandle,
    onStatus() {}
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("resync", { reason: "subscriber lagged" });
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(fetches, 2);
  assert.equal(streams.length, 2);
  assert.equal(streams[0].closed, true);
  assert.equal(streams[1].closed, false);
});

test("non-fatal lifecycle work is delegated with stable scopes", async () => {
  const chart = fakeChart();
  const scopes = [];
  let streamOptions;
  let fetches = 0;
  const controller = new MarketChartController({
    chart,
    fetchCandles: async ({ before }) => {
      fetches += 1;
      if (fetches === 1) {
        return { data: [dto(120_000)], nextBefore: 120_000 };
      }
      throw new Error(before === undefined ? "resync failed" : "older failed");
    },
    guardNonFatal: async (scope, operation) => {
      scopes.push(scope);
      try {
        return await operation();
      } catch {
        return undefined;
      }
    },
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {}
  });
  await controller.switchTo("1m");

  controller.handleVisibleRange({ from: 0, to: 1 });
  await new Promise((resolve) => setTimeout(resolve, 0));
  streamOptions.onEvent("resync", { reason: "subscriber lagged" });
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.deepEqual(scopes, ["older-candles", "stream-resync"]);
});

test("closed candle events notify dependent overlays", async () => {
  const chart = fakeChart();
  let streamOptions;
  const closed = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000)], nextBefore: 60_000 }),
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    onClosedCandle: (interval, candle) => closed.push([interval, candle.openTime])
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("closed", dto(120_000));

  assert.deepEqual(closed, [["1m", 120_000]]);
});

test("forming and closed candle events notify live metric consumers", async () => {
  const chart = fakeChart();
  let streamOptions;
  const updates = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000)], nextBefore: 60_000 }),
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    onCandleUpdate: (type, interval, candle) => updates.push([type, interval, candle.volume])
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("forming", { ...dto(120_000), volume: "250" });
  streamOptions.onEvent("closed", { ...dto(120_000), volume: "260" });

  assert.deepEqual(updates, [
    ["forming", "1m", "250"],
    ["closed", "1m", "260"]
  ]);
});

test("snapshot forming candle notifies live metric consumers immediately", async () => {
  const chart = fakeChart();
  let streamOptions;
  const updates = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000)], nextBefore: 60_000 }),
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    onCandleUpdate: (type, interval, candle) =>
      updates.push([type, interval, candle.volume, candle.takerBuyVolume])
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("snapshot", {
    status: "READY",
    forming: {
      ...dto(120_000),
      volume: "250",
      takerBuyVolume: "150"
    }
  });

  assert.deepEqual(updates, [["snapshot", "1m", "250", "150"]]);
});

test("active candle callback receives initial and forming candle close times", async () => {
  const chart = fakeChart();
  let streamOptions;
  const active = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000), dto(120_000)], nextBefore: 60_000 }),
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    onActiveCandle: (interval, candle) => active.push([interval, candle.closeTime])
  });
  await controller.switchTo("1m");
  streamOptions.onEvent("forming", dto(180_000));

  assert.deepEqual(active, [
    ["1m", 179_999],
    ["1m", 239_999]
  ]);
});

test("switching restores and stores visible range per symbol timeframe", async () => {
  const storage = memoryStorage();
  storage.setItem(
    "gold-monitoring.chart-range-v2:XAUUSD:1m",
    JSON.stringify({ from: 10, to: 30 })
  );
  const chart = fakeChart();
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000), dto(120_000)], nextBefore: 60_000 }),
    openMarketStream: () => ({ close() {} }),
    toChartCandle,
    onStatus() {},
    storage
  });
  chart.subscribeVisibleRange((range) => controller.handleVisibleRange(range));

  await controller.switchTo("1m");
  assert.deepEqual(chart.ranges.at(-1), { from: 10, to: 30 });
  assert.equal(chart.fitCount, 0);

  chart.visibleHandler({ from: 14, to: 34 });
  assert.equal(
    storage.getItem("gold-monitoring.chart-range-v2:XAUUSD:1m"),
    JSON.stringify({ from: 14, to: 34 })
  );
});

test("history limit can be configured per timeframe", async () => {
  const limits = [];
  const chart = fakeChart();
  const controller = new MarketChartController({
    chart,
    fetchCandles: async ({ interval, limit }) => {
      limits.push([interval, limit]);
      return { data: [dto(60_000)], nextBefore: null };
    },
    openMarketStream: () => ({ close() {} }),
    toChartCandle,
    onStatus() {},
    historyLimit: (interval) => (interval === "4h" ? 5_000 : 1_000),
    storage: memoryStorage()
  });

  await controller.switchTo("4h");
  await controller.switchTo("1m");

  assert.deepEqual(limits, [
    ["4h", 5_000],
    ["1m", 1_000]
  ]);
});

test("live forming candles do not paint the chart while acceptLiveChartUpdate is false", async () => {
  const chart = fakeChart();
  let streamOptions;
  let acceptLive = true;
  const updates = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => ({ data: [dto(60_000)], nextBefore: null }),
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    onCandleUpdate: (type, interval, candle) => {
      updates.push([type, interval, candle.time]);
    },
    shouldAcceptLiveChartUpdate: () => acceptLive
  });

  await controller.switchTo("1m");
  const historyAfterSwitch = chart.history.length;
  acceptLive = false;
  streamOptions.onEvent("forming", dto(120_000, "4101"));

  assert.equal(chart.history.length, historyAfterSwitch);
  assert.equal(chart.updates.length, 0);
  assert.deepEqual(updates, [["forming", "1m", 120]]);
});

test("reconnect snapshot backfills candles closed while the stream was offline", async () => {
  const chart = fakeChart();
  let streamOptions;
  let fetches = 0;
  const streams = [];
  const controller = new MarketChartController({
    chart,
    fetchCandles: async ({ before }) => {
      fetches += 1;
      assert.equal(before, undefined);
      const count = fetches === 1 ? 5 : 9;
      return {
        data: Array.from({ length: count }, (_, index) => dto(index * 60_000)),
        nextBefore: 0
      };
    },
    openMarketStream: (options) => {
      streamOptions = options;
      const stream = { closed: false, close() { this.closed = true; } };
      streams.push(stream);
      return stream;
    },
    toChartCandle,
    onStatus() {}
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("snapshot", { status: "READY", forming: dto(5 * 60_000) });
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(fetches, 1);

  streamOptions.onError();
  streamOptions.onEvent("snapshot", { status: "READY", forming: dto(9 * 60_000, "4120.00") });
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(fetches, 2);
  assert.equal(streams.length, 1);
  assert.equal(streams[0].closed, false);
  assert.deepEqual(
    chart.history.map((candle) => candle.time / 60),
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9]
  );
  assert.equal(chart.history.at(-1).close, 4120);
});

test("reconnect backfill leaves a replay-owned chart untouched", async () => {
  const chart = fakeChart();
  let streamOptions;
  let fetches = 0;
  let acceptLive = true;
  const controller = new MarketChartController({
    chart,
    fetchCandles: async () => {
      fetches += 1;
      return { data: [dto(60_000)], nextBefore: 60_000 };
    },
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {},
    shouldAcceptLiveChartUpdate: () => acceptLive
  });
  await controller.switchTo("1m");
  const historyAfterSwitch = chart.history;

  acceptLive = false;
  streamOptions.onError();
  streamOptions.onEvent("snapshot", { status: "READY", forming: dto(180_000) });
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(fetches, 1);
  assert.equal(chart.history, historyAfterSwitch);
});

test("mergeLatestCandles lets closed server rows win and resets across a hole", () => {
  const overlapping = mergeLatestCandles(
    [{ time: 60, close: 1 }, { time: 120, close: 2 }, { time: 300, close: 5 }],
    [{ time: 120, close: 20 }, { time: 180, close: 30 }, { time: 240, close: 40 }]
  );
  assert.equal(overlapping.contiguous, true);
  assert.deepEqual(
    overlapping.candles.map((candle) => [candle.time, candle.close]),
    [[60, 1], [120, 20], [180, 30], [240, 40], [300, 5]]
  );

  const hole = mergeLatestCandles(
    [{ time: 60 }, { time: 120 }, { time: 900 }],
    [{ time: 600 }, { time: 660 }]
  );
  assert.equal(hole.contiguous, false);
  assert.deepEqual(hole.candles.map((candle) => candle.time), [600, 660, 900]);
});

test("live upserts replace the newest bar in place and keep older inserts sorted", async () => {
  const chart = fakeChart();
  let streamOptions;
  const controller = new MarketChartController({
    chart,
    fetchCandles: async ({ before }) => before === undefined
      ? { data: [dto(120_000), dto(240_000)], nextBefore: 120_000 }
      : { data: [dto(60_000)], nextBefore: 60_000 },
    openMarketStream: (options) => {
      streamOptions = options;
      return { close() {} };
    },
    toChartCandle,
    onStatus() {}
  });
  await controller.switchTo("1m");

  streamOptions.onEvent("forming", dto(300_000, "4101.00"));
  streamOptions.onEvent("forming", dto(300_000, "4102.00"));
  streamOptions.onEvent("closed", dto(240_000, "4103.00"));
  streamOptions.onEvent("closed", dto(180_000, "4104.00"));
  await controller.loadOlder();

  assert.deepEqual(
    chart.history.map((candle) => [candle.time, candle.close]),
    [[60, 4100], [120, 4100], [180, 4104], [240, 4103], [300, 4102]]
  );
});

test("an older live page cannot replace an active replay", async () => {
  const chart = fakeChart();
  const older = deferred();
  let live = true;
  const controller = new MarketChartController({
    chart, toChartCandle, onStatus() {},
    shouldAcceptLiveChartUpdate: () => live,
    openMarketStream: () => ({ close() {} }),
    fetchCandles: ({ before }) => before === undefined
      ? Promise.resolve({ data: [dto(120_000)], nextBefore: 120_000 }) : older.promise
  });
  await controller.switchTo("1m");
  const loading = controller.loadOlder();
  live = false;
  chart.setHistory([{ time: "replay" }]);
  older.resolve({ data: [dto(60_000)], nextBefore: null });
  assert.equal(await loading, false);
  assert.deepEqual(chart.history, [{ time: "replay" }]);
});

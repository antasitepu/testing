import { switchTimeframeView } from "../src/timeframe-switch.js";
import test from "node:test";
import assert from "node:assert/strict";
import { ChartMode, HistoryReplayController } from "../src/history-replay.js";

test("history replay loads persisted trade events and candle API without stopping store updates", async () => {
  const chart = fakeChart();
  const overlays = fakeOverlays();
  const controller = new HistoryReplayController({
    chart,
    overlays,
    fetchTrade: async (id) => ({
      trade: { virtualTradeId: id, plan: "ICT", timeframe: "1m" },
      events: [{ eventId: "event-1", kind: "EntryTriggered" }],
      signal: { signalId: "signal-1", plan: "ICT", timeframe: "1m" },
      candleWindow: { start: 100 * MINUTE, end: 130 * MINUTE }
    }),
    fetchCandles: async (query) => {
      // `before` is exclusive, so it steps one bar past the exit candle.
      assert.deepEqual(query, {
        symbol: "XAUUSD",
        interval: "1m",
        before: 131 * MINUTE,
        limit: 1000
      });
      return { data: [{ openTime: 1000, open: "1", high: "2", low: "1", close: "2" }] };
    },
    toChartCandle: (dto) => ({ time: dto.openTime / 1000, open: 1, high: 2, low: 1, close: 2 })
  });

  const liveUpdateAccepted = controller.recordLiveStoreUpdate({ cursor: 11 });
  await controller.start({ tradeId: "trade-1", symbol: "XAUUSD", interval: "1m" });

  assert.equal(liveUpdateAccepted, true);
  assert.equal(controller.mode, ChartMode.HISTORY_REPLAY);
  assert.equal(controller.statusText, "HISTORY REPLAY");
  assert.equal(controller.acceptLiveChartUpdate(), false);
  assert.equal(controller.displaysHistoryReplay(), true);
  assert.equal(controller.replayInterval, "1m");
  assert.equal(controller.replayDecisionOverlays.virtualTrades[0].virtualTradeId, "trade-1");
  assert.deepEqual(chart.history.map((candle) => candle.time), [1]);
  assert.equal(overlays.last.recommendations[0].signalId, "signal-1");
  assert.equal(overlays.last.virtualTrades[0].virtualTradeId, "trade-1");
});

test("history replay returns to fresh live snapshot and right edge", async () => {
  const chart = fakeChart();
  const controller = new HistoryReplayController({
    chart,
    overlays: fakeOverlays(),
    fetchTrade: async () => ({ trade: {}, events: [], signal: {}, candleWindow: {} }),
    fetchCandles: async () => ({ data: [] }),
    toChartCandle: (dto) => dto,
    refreshLive: async () => {
      chart.liveRefreshed = true;
      return true;
    }
  });

  await controller.start({ tradeId: "trade-1", symbol: "XAUUSD", interval: "1m" });
  const ok = await controller.returnLive();

  assert.equal(ok, true);
  assert.equal(controller.mode, ChartMode.LIVE);
  assert.equal(controller.statusText, "LIVE");
  assert.equal(controller.acceptLiveChartUpdate(), true);
  assert.equal(chart.liveRefreshed, true);
  assert.equal(chart.fitCount, 1);
  assert.equal(controller.replayDecisionOverlays, null);
});

test("failed return live keeps history replay mode", async () => {
  const chart = fakeChart();
  const controller = new HistoryReplayController({
    chart,
    overlays: fakeOverlays(),
    fetchTrade: async () => ({
      trade: { virtualTradeId: "t1" },
      events: [],
      signal: {},
      candleWindow: { end: 1 }
    }),
    fetchCandles: async () => ({ data: [{ openTime: 1000 }] }),
    toChartCandle: (dto) => ({ time: 1 }),
    refreshLive: async () => false
  });

  await controller.start({ tradeId: "trade-1", symbol: "XAUUSD", interval: "1m" });
  const ok = await controller.returnLive();

  assert.equal(ok, false);
  assert.equal(controller.mode, ChartMode.HISTORY_REPLAY);
  assert.equal(controller.acceptLiveChartUpdate(), false);
});

test("history replay keeps the exit candle and pages back to cover a long trade entry", async () => {
  const chart = fakeChart();
  const source = candleSource(20_000);
  const controller = new HistoryReplayController({
    chart,
    overlays: fakeOverlays(),
    fetchTrade: async () => ({
      trade: { virtualTradeId: "trade-long" },
      events: [],
      signal: {},
      candleWindow: { start: 10_000 * MINUTE, end: 16_000 * MINUTE }
    }),
    fetchCandles: source.fetchCandles,
    toChartCandle: (dto) => ({ time: dto.openTime / 1000 })
  });

  assert.equal(
    await controller.start({ tradeId: "trade-long", symbol: "XAUUSD", interval: "1m" }),
    true
  );

  assert.deepEqual(
    source.queries.map(({ before, limit }) => [before / MINUTE, limit]),
    [[16_001, 5_000], [11_001, 1_101]]
  );
  const times = chart.history.map((candle) => candle.time / 60);
  assert.equal(times[0], 9_900);
  assert.equal(times.at(-1), 16_000);
  assert.equal(times.length, 6_101);
  assert.ok(times.every((time, index) => index === 0 || time === times[index - 1] + 1));
});

test("stale replay response does not overwrite the newer selection", async () => {
  const chart = fakeChart();
  const overlays = fakeOverlays();
  const trades = { A: deferred(), B: deferred() };
  const controller = new HistoryReplayController({
    chart,
    overlays,
    fetchTrade: (id) => trades[id].promise,
    fetchCandles: async ({ interval }) => ({
      data: [{ openTime: interval === "5m" ? 300_000 : 60_000 }]
    }),
    toChartCandle: (dto) => ({ time: dto.openTime / 1000 })
  });

  const first = controller.start({ tradeId: "A", symbol: "XAUUSD", interval: "1m" });
  const second = controller.start({ tradeId: "B", symbol: "XAUUSD", interval: "5m" });
  trades.B.resolve({ trade: { virtualTradeId: "B" }, events: [], signal: {}, candleWindow: {} });
  assert.equal(await second, true);
  trades.A.resolve({ trade: { virtualTradeId: "A" }, events: [], signal: {}, candleWindow: {} });
  assert.equal(await first, false);

  assert.equal(overlays.last.selectedId, "B");
  assert.equal(controller.replayInterval, "5m");
  assert.deepEqual(chart.history.map((candle) => candle.time), [300]);
});

test("replay started during return live is painted after the live refresh lands", async () => {
  const chart = fakeChart();
  const live = deferred();
  const controller = new HistoryReplayController({
    chart,
    overlays: fakeOverlays(),
    fetchTrade: async (id) => ({ trade: { virtualTradeId: id }, events: [], signal: {}, candleWindow: {} }),
    fetchCandles: async () => ({ data: [{ openTime: 60_000 }] }),
    toChartCandle: () => ({ time: "replay" }),
    refreshLive: async () => {
      await live.promise;
      chart.setHistory([{ time: "live" }]);
      return true;
    }
  });
  await controller.start({ tradeId: "X", symbol: "XAUUSD", interval: "1m" });

  const back = controller.returnLive();
  const next = controller.start({ tradeId: "C", symbol: "XAUUSD", interval: "1m" });
  live.resolve();
  await back;
  assert.equal(await next, true);

  assert.equal(controller.mode, ChartMode.HISTORY_REPLAY);
  assert.equal(controller.replayDecisionOverlays.virtualTrades[0].virtualTradeId, "C");
  assert.deepEqual(chart.history.map((candle) => candle.time), ["replay"]);
});

test("return live cancels a replay that is still loading", async () => {
  const chart = fakeChart();
  const trade = deferred();
  let tradeCalls = 0;
  const controller = new HistoryReplayController({
    chart,
    overlays: fakeOverlays(),
    fetchTrade: async (id) => {
      tradeCalls += 1;
      return tradeCalls === 1
        ? { trade: { virtualTradeId: id }, events: [], signal: {}, candleWindow: {} }
        : trade.promise;
    },
    fetchCandles: async () => ({ data: [{ openTime: 60_000 }] }),
    toChartCandle: () => ({ time: "replay" }),
    refreshLive: async () => {
      chart.setHistory([{ time: "live" }]);
      return true;
    }
  });
  await controller.start({ tradeId: "X", symbol: "XAUUSD", interval: "1m" });

  const pending = controller.start({ tradeId: "C", symbol: "XAUUSD", interval: "1m" });
  assert.equal(await controller.returnLive(), true);
  trade.resolve({ trade: { virtualTradeId: "C" }, events: [], signal: {}, candleWindow: {} });

  assert.equal(await pending, false);
  assert.equal(controller.mode, ChartMode.LIVE);
  assert.deepEqual(chart.history.map((candle) => candle.time), ["live"]);
});

const MINUTE = 60_000;

function deferred() {
  let resolve;
  const promise = new Promise((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
}

// Mirrors GET /api/v1/candles: open_time < before, newest `limit` rows, ascending.
function candleSource(count) {
  const queries = [];
  return {
    queries,
    fetchCandles: async (query) => {
      queries.push(query);
      const end = query.before === undefined
        ? count
        : Math.min(count, Math.ceil(query.before / MINUTE));
      const data = [];
      for (let index = Math.max(0, end - query.limit); index < end; index += 1) {
        data.push({ openTime: index * MINUTE });
      }
      return { data, nextBefore: data[0]?.openTime ?? null };
    }
  };
}

function fakeChart() {
  return {
    history: [],
    fitCount: 0,
    setHistory(candles) {
      this.history = candles;
    },
    fitContent() {
      this.fitCount += 1;
    }
  };
}

function fakeOverlays() {
  return {
    last: null,
    render(payload) {
      this.last = payload;
    },
    clear() {
      this.last = null;
    }
  };
}

test("switching the live timeframe cancels a replay still fetching its trade", async () => {
  const chart = fakeChart();
  const trade = deferred();
  const replay = new HistoryReplayController({ chart, overlays: fakeOverlays(), fetchTrade: () => trade.promise });
  const pending = replay.start({ tradeId: "A", symbol: "XAUUSD", interval: "1m" });
  await switchTimeframeView("15m", {
    replay,
    controller: { switchTo(interval) { chart.setHistory([{ interval }]); return true; } },
    renderMonitoringUi() {}, loadSupportResistance() {}, renderMarketMetrics() {}
  });
  trade.resolve({});
  assert.equal(await pending, false);
  assert.equal(replay.mode, ChartMode.LIVE);
  assert.deepEqual(chart.history, [{ interval: "15m" }]);
});

import { TIMEFRAME_SECONDS } from "./overlay-time.js";

export const ChartMode = Object.freeze({
  LIVE: "LIVE",
  HISTORY_REPLAY: "HISTORY_REPLAY",
  RETURNING_LIVE: "RETURNING_LIVE"
});

const DEFAULT_REPLAY_LIMIT = 1000;
const MAX_CANDLE_PAGE_LIMIT = 5000;
const REPLAY_LEAD_IN_BARS = 100;
const MAX_REPLAY_PAGES = 4;

export class HistoryReplayController {
  constructor({
    chart,
    overlays,
    fetchTrade,
    fetchCandles,
    toChartCandle,
    refreshLive = async () => {}
  }) {
    this.chart = chart;
    this.overlays = overlays;
    this.fetchTrade = fetchTrade;
    this.fetchCandles = fetchCandles;
    this.toChartCandle = toChartCandle;
    this.refreshLive = refreshLive;
    this.mode = ChartMode.LIVE;
    this.statusText = "LIVE";
    this.lastLiveStoreEvent = null;
    this.replayInterval = null;
    this.replayDecisionOverlays = null;
    this.request = 0;
    this.returning = null;
  }

  acceptLiveChartUpdate() {
    return this.mode === ChartMode.LIVE;
  }

  displaysHistoryReplay() {
    return this.mode !== ChartMode.LIVE;
  }

  recordLiveStoreUpdate(event) {
    this.lastLiveStoreEvent = event;
    return true;
  }

  async start({ tradeId, symbol, interval }) {
    this.request += 1;
    const request = this.request;
    const detail = await this.fetchTrade(tradeId);
    if (request !== this.request) {
      return false;
    }
    const candles = await this.fetchReplayCandles({
      symbol,
      interval,
      candleWindow: detail.candleWindow,
      request
    });
    if (request !== this.request) {
      return false;
    }
    // An in-flight return-live repaints the live chart when it lands; let it
    // settle first so this newer replay selection is painted last.
    await this.returning?.catch(() => undefined);
    if (request !== this.request) {
      return false;
    }
    const recommendations = compact([detail.signal]);
    const virtualTrades = compact([detail.trade]);
    this.mode = ChartMode.HISTORY_REPLAY;
    this.statusText = "HISTORY REPLAY";
    this.replayInterval = interval;
    this.replayDecisionOverlays = { recommendations, virtualTrades };
    this.chart.setHistory(candles.map((candle) => this.toChartCandle(candle)));
    this.overlays.render({
      timeframe: interval,
      recommendations,
      virtualTrades,
      events: detail.events || [],
      visibility: {},
      selectedId: tradeId
    });
    return true;
  }

  async fetchReplayCandles({ symbol, interval, candleWindow, request }) {
    const stepMs = (TIMEFRAME_SECONDS[interval] ?? 0) * 1000;
    const end = finiteOrNull(candleWindow?.end);
    const start = finiteOrNull(candleWindow?.start);
    // `before` is exclusive on open time: step past the bar holding the exit.
    let before = end === null ? undefined : end + stepMs;
    const earliest = start === null || stepMs === 0
      ? null
      : start - REPLAY_LEAD_IN_BARS * stepMs;
    const pages = [];
    for (let page = 0; page < MAX_REPLAY_PAGES; page += 1) {
      const limit = replayPageLimit(before, earliest, stepMs);
      const result = await this.fetchCandles({ symbol, interval, before, limit });
      if (request !== this.request) {
        break;
      }
      pages.unshift(result.data);
      // Stop once the entry lead-in is loaded or the server has no older bars.
      const oldest = result.data[0]?.openTime;
      const covered = earliest === null || !(oldest > earliest);
      if (covered || result.data.length < limit || !Number.isFinite(result.nextBefore)) {
        break;
      }
      before = result.nextBefore;
    }
    return pages.flat();
  }

  cancelPendingReplay() {
    this.request += 1;
  }

  async returnLive() {
    if (this.mode === ChartMode.LIVE) {
      return true;
    }
    // Cancels an in-flight start(); a later start() waits for this to settle.
    this.request += 1;
    this.returning = this.refreshToLive();
    return this.returning;
  }

  async refreshToLive() {
    this.mode = ChartMode.RETURNING_LIVE;
    this.statusText = "HISTORY REPLAY";
    try {
      const switched = await this.refreshLive();
      if (switched === false) {
        this.mode = ChartMode.HISTORY_REPLAY;
        this.statusText = "HISTORY REPLAY";
        return false;
      }
      this.overlays.clear?.();
      this.chart.fitContent();
      this.mode = ChartMode.LIVE;
      this.statusText = "LIVE";
      this.replayInterval = null;
      this.replayDecisionOverlays = null;
      return true;
    } catch (error) {
      this.mode = ChartMode.HISTORY_REPLAY;
      this.statusText = "HISTORY REPLAY";
      throw error;
    }
  }
}

function replayPageLimit(before, earliest, stepMs) {
  if (before === undefined || earliest === null) {
    return DEFAULT_REPLAY_LIMIT;
  }
  // Keep the previous 1000-bar context for short trades; grow for long ones.
  const bars = Math.ceil((before - earliest) / stepMs);
  return Math.min(MAX_CANDLE_PAGE_LIMIT, Math.max(DEFAULT_REPLAY_LIMIT, bars));
}

function finiteOrNull(value) {
  return Number.isFinite(value) ? value : null;
}

function compact(items) {
  return items.filter((item) => item && Object.keys(item).length > 0);
}

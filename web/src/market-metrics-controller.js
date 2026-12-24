import { startMetricRefresh } from "./metric-refresh-scheduler.js";

export class MarketMetricsController {
  constructor({
    symbol,
    activeTimeframe,
    timeframes,
    cards,
    fetchRsi,
    fetchRangeForecast = null,
    intervalMs = 60_000,
    scheduleRefresh = startMetricRefresh,
    guardNonFatal = (_scope, operation) => operation(),
    reportError = () => {},
    AbortControllerClass = globalThis.AbortController
  }) {
    this.symbol = symbol;
    this.activeTimeframe = activeTimeframe;
    this.timeframes = timeframes;
    this.cards = cards;
    this.fetchRsi = fetchRsi;
    this.fetchRangeForecast = fetchRangeForecast;
    this.intervalMs = intervalMs;
    this.scheduleRefresh = scheduleRefresh;
    this.guardNonFatal = guardNonFatal;
    this.reportError = reportError;
    this.AbortControllerClass = AbortControllerClass;
    this.rsi = [];
    this.volume = null;
    this.rangeForecast = null;
    this.abort = null;
    this.rangeAbort = null;
    this.stopRefresh = null;
  }

  handleCandle(interval, candle) {
    if (interval !== this.activeTimeframe()) {
      return;
    }
    this.volume = {
      volume: candle.volume,
      takerBuyVolume: candle.takerBuyVolume
    };
    this.render();
  }

  resetVolume() {
    this.volume = null;
  }

  render() {
    this.cards.render({
      timeframes: this.timeframes(),
      rsi: this.rsi,
      volume: this.volume,
      rangeForecast: this.rangeForecast
    });
  }

  async loadRsi() {
    this.abort?.abort();
    const abort = new this.AbortControllerClass();
    this.abort = abort;
    const rows = await this.fetchRsi({
      symbol: this.symbol,
      signal: abort.signal
    });
    if (this.abort !== abort) {
      return;
    }
    this.rsi = rows;
    this.render();
  }

  async loadRangeForecast() {
    if (!this.fetchRangeForecast) {
      return;
    }
    this.rangeAbort?.abort();
    const abort = new this.AbortControllerClass();
    this.rangeAbort = abort;
    const forecast = await this.fetchRangeForecast({
      symbol: this.symbol,
      signal: abort.signal
    });
    if (this.rangeAbort !== abort) {
      return;
    }
    this.rangeForecast = forecast;
    this.render();
  }

  startRefresh() {
    this.stopRefresh?.();
    this.stopRefresh = this.scheduleRefresh({
      refresh: async () => {
        await this.guardNonFatal("rsi", () => this.loadRsi());
        await this.guardNonFatal("range-forecast", () => this.loadRangeForecast());
      },
      intervalMs: this.intervalMs,
      onError: (error) => this.reportError("rsi", error)
    });
  }

  teardown() {
    this.stopRefresh?.();
    this.stopRefresh = null;
    this.abort?.abort();
    this.rangeAbort?.abort();
  }
}

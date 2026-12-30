import { startMetricRefresh } from "./metric-refresh-scheduler.js";

export class MarketMetricsController {
  constructor({
    symbol,
    timeframes,
    cards,
    fetchRsi,
    fetchRangeForecast = null,
    fetchMarketBias = null,
    timeframe = () => null,
    intervalMs = 60_000,
    scheduleRefresh = startMetricRefresh,
    guardNonFatal = (_scope, operation) => operation(),
    reportError = () => {},
    AbortControllerClass = globalThis.AbortController
  }) {
    this.symbol = symbol;
    this.timeframes = timeframes;
    this.cards = cards;
    this.fetchRsi = fetchRsi;
    this.fetchRangeForecast = fetchRangeForecast;
    this.fetchMarketBias = fetchMarketBias;
    this.timeframe = timeframe;
    this.intervalMs = intervalMs;
    this.scheduleRefresh = scheduleRefresh;
    this.guardNonFatal = guardNonFatal;
    this.reportError = reportError;
    this.AbortControllerClass = AbortControllerClass;
    this.rsi = [];
    this.rangeForecast = null;
    this.bias = null;
    this.abort = null;
    this.rangeAbort = null;
    this.biasAbort = null;
    this.stopRefresh = null;
  }

  render() {
    this.cards.render({
      timeframes: this.timeframes(),
      rsi: this.rsi,
      rangeForecast: this.rangeForecast,
      bias: this.bias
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
      interval: this.timeframe?.() ?? undefined,
      signal: abort.signal
    });
    if (this.rangeAbort !== abort) {
      return;
    }
    this.rangeForecast = forecast;
    this.render();
  }

  async loadBias() {
    if (!this.fetchMarketBias) {
      return;
    }
    this.biasAbort?.abort();
    const abort = new this.AbortControllerClass();
    this.biasAbort = abort;
    const bias = await this.fetchMarketBias({
      symbol: this.symbol,
      signal: abort.signal
    });
    if (this.biasAbort !== abort) {
      return;
    }
    this.bias = bias;
    this.render();
  }

  startRefresh() {
    this.stopRefresh?.();
    this.stopRefresh = this.scheduleRefresh({
      refresh: async () => {
        await this.guardNonFatal("rsi", () => this.loadRsi());
        await this.guardNonFatal("range-forecast", () => this.loadRangeForecast());
        if (this.fetchMarketBias) {
          await this.guardNonFatal("market-bias", () => this.loadBias());
        }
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
    this.biasAbort?.abort();
  }
}

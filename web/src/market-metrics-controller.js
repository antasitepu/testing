import { startMetricRefresh } from "./metric-refresh-scheduler.js";

export class MarketMetricsController {
  constructor({
    symbol,
    cards,
    fetchMarketBias = null,
    intervalMs = 60_000,
    scheduleRefresh = startMetricRefresh,
    guardNonFatal = (_scope, operation) => operation(),
    reportError = () => {},
    isHidden = () => Boolean(globalThis.document?.hidden),
    AbortControllerClass = globalThis.AbortController
  }) {
    this.symbol = symbol;
    this.cards = cards;
    this.fetchMarketBias = fetchMarketBias;
    this.intervalMs = intervalMs;
    this.scheduleRefresh = scheduleRefresh;
    this.guardNonFatal = guardNonFatal;
    this.reportError = reportError;
    this.isHidden = isHidden;
    this.AbortControllerClass = AbortControllerClass;
    this.bias = null;
    this.biasAbort = null;
    this.stopRefresh = null;
  }

  render() {
    this.cards.render({ bias: this.bias });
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
        if (this.isHidden()) {
          return;
        }
        if (this.fetchMarketBias) {
          await this.guardNonFatal("market-bias", () => this.loadBias());
        }
      },
      intervalMs: this.intervalMs,
      onError: (error) => this.reportError("market-bias", error)
    });
  }

  teardown() {
    this.stopRefresh?.();
    this.stopRefresh = null;
    this.biasAbort?.abort();
  }
}

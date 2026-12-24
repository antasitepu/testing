import { defaultStorage } from "./browser-storage.js";
import { readChartRange, writeChartRange } from "./chart-range-storage.js";

export class ChartLifecycle {
  #generation = 0;
  #historyAbort = null;
  #stream = null;
  #loadingOlder = false;
  #olderGeneration = null;

  beginSwitch() {
    this.#generation += 1;
    this.#historyAbort?.abort();
    this.#stream?.close();
    this.#historyAbort = new AbortController();
    this.#stream = null;
    this.#loadingOlder = false;
    this.#olderGeneration = null;
    return {
      generation: this.#generation,
      signal: this.#historyAbort.signal
    };
  }

  isCurrent(generation) {
    return generation === this.#generation;
  }

  attachStream(stream) {
    this.#stream?.close();
    this.#stream = stream;
  }

  beginOlderPage(generation) {
    if (this.#loadingOlder) {
      return false;
    }
    this.#loadingOlder = true;
    this.#olderGeneration = generation;
    return true;
  }

  endOlderPage(generation) {
    if (this.#olderGeneration === generation) {
      this.#loadingOlder = false;
      this.#olderGeneration = null;
    }
  }

  teardown() {
    this.#generation += 1;
    this.#historyAbort?.abort();
    this.#stream?.close();
    this.#historyAbort = null;
    this.#stream = null;
    this.#loadingOlder = false;
    this.#olderGeneration = null;
  }
}

export function mergeOlderCandles(currentCandles, olderCandles) {
  const known = new Set(currentCandles.map((candle) => candle.time));
  const newRows = olderCandles.filter((candle) => !known.has(candle.time));
  const candles = [...newRows, ...currentCandles].sort(
    (left, right) => left.time - right.time
  );
  return { candles, prepended: newRows.length };
}

export function mergeLatestCandles(currentCandles, latestCandles) {
  const oldest = latestCandles[0]?.time;
  const newest = latestCandles.at(-1)?.time;
  // Without overlap the latest page cannot fill the hole after current rows;
  // keep only live rows newer than the page and restart older paging from it.
  const contiguous =
    oldest === undefined ||
    currentCandles.some((candle) => candle.time >= oldest && candle.time <= newest);
  const kept = contiguous
    ? currentCandles
    : currentCandles.filter((candle) => candle.time > newest);
  // Server rows are closed candles, so they replace stale live copies.
  return { candles: mergeOlderCandles(latestCandles, kept).candles, contiguous };
}

export class MarketChartController {
  #candles = [];
  #chart;
  #fetchCandles;
  #generation = 0;
  #guardNonFatal;
  #historyLimit;
  #interval = null;
  #onCandleUpdate;
  #lifecycle = new ChartLifecycle();
  #nextBefore = null;
  #onActiveCandle;
  #onClosedCandle;
  #onStatus;
  #openMarketStream;
  #reconnecting = false;
  #signal = null;
  #storage;
  #symbol;
  #toChartCandle;
  #shouldAcceptLiveChartUpdate;

  constructor({
    chart,
    fetchCandles,
    openMarketStream,
    toChartCandle,
    onActiveCandle = null,
    onCandleUpdate = null,
    onClosedCandle = null,
    onStatus,
    shouldAcceptLiveChartUpdate = () => true,
    guardNonFatal = (_scope, operation) =>
      Promise.resolve()
        .then(operation)
        .catch(() => undefined),
    symbol = "XAUUSD",
    historyLimit = 1000,
    storage = defaultStorage()
  }) {
    this.#chart = chart;
    this.#fetchCandles = fetchCandles;
    this.#openMarketStream = openMarketStream;
    this.#toChartCandle = toChartCandle;
    this.#onActiveCandle = onActiveCandle;
    this.#onCandleUpdate = onCandleUpdate;
    this.#onClosedCandle = onClosedCandle;
    this.#onStatus = onStatus;
    this.#shouldAcceptLiveChartUpdate = shouldAcceptLiveChartUpdate;
    this.#guardNonFatal = guardNonFatal;
    this.#symbol = symbol;
    this.#historyLimit = historyLimit;
    this.#storage = storage;
  }

  #pageLimit(interval) {
    const configured =
      typeof this.#historyLimit === "function"
        ? this.#historyLimit(interval)
        : this.#historyLimit;
    return configured ?? 1000;
  }

  async switchTo(interval) {
    const { generation, signal } = this.#lifecycle.beginSwitch();
    this.#generation = generation;
    this.#interval = interval;
    this.#nextBefore = null;
    this.#reconnecting = false;
    this.#signal = signal;
    this.#onStatus("SYNCING");

    try {
      const storedRange = readChartRange(this.#storage, this.#symbol, interval);
      const page = await this.#fetchCandles({
        symbol: this.#symbol,
        interval,
        limit: this.#pageLimit(interval),
        signal
      });
      if (!this.#lifecycle.isCurrent(generation)) {
        return false;
      }

      this.#candles = page.data.map(this.#toChartCandle);
      this.#nextBefore = page.nextBefore;
      this.#chart.setHistory(this.#candles);
      this.#notifyActiveCandle(interval, this.#candles.at(-1));
      if (storedRange) {
        this.#chart.setVisibleRange(storedRange);
      } else {
        this.#chart.fitContent();
      }

      const stream = this.#openMarketStream({
        symbol: this.#symbol,
        interval,
        onEvent: (type, payload) =>
          this.#handleEvent(generation, interval, type, payload),
        onError: () => {
          if (this.#lifecycle.isCurrent(generation)) {
            // EventSource reconnects natively; its next snapshot triggers backfill.
            this.#reconnecting = true;
            this.#onStatus("DEGRADED");
          }
        }
      });
      if (!this.#lifecycle.isCurrent(generation)) {
        stream.close();
        return false;
      }
      this.#lifecycle.attachStream(stream);
      return true;
    } catch (error) {
      if (error?.name === "AbortError" || !this.#lifecycle.isCurrent(generation)) {
        return false;
      }
      this.#onStatus("DEGRADED");
      throw error;
    }
  }

  async loadOlder() {
    if (!this.#shouldAcceptLiveChartUpdate()) {
      return false;
    }
    const generation = this.#generation;
    if (
      this.#nextBefore === null ||
      !this.#lifecycle.beginOlderPage(generation)
    ) {
      return false;
    }

    const interval = this.#interval;
    const before = this.#nextBefore;
    const signal = this.#signal;
    try {
      const page = await this.#fetchCandles({
        symbol: this.#symbol,
        interval,
        before,
        limit: this.#pageLimit(interval),
        signal
      });
      if (!this.#lifecycle.isCurrent(generation) || interval !== this.#interval ||
          !this.#shouldAcceptLiveChartUpdate()) {
        return false;
      }

      const range = this.#chart.visibleRange();
      const older = page.data.map(this.#toChartCandle);
      const merged = mergeOlderCandles(this.#candles, older);
      this.#candles = merged.candles;
      this.#chart.setHistory(this.#candles);
      if (range && merged.prepended > 0) {
        this.#chart.setVisibleRange({
          from: range.from + merged.prepended,
          to: range.to + merged.prepended
        });
      }

      this.#nextBefore =
        page.data.length === 0 || page.nextBefore === before
          ? null
          : page.nextBefore;
      return true;
    } catch (error) {
      if (error?.name === "AbortError" || !this.#lifecycle.isCurrent(generation)) {
        return false;
      }
      this.#onStatus("DEGRADED");
      throw error;
    } finally {
      this.#lifecycle.endOlderPage(generation);
    }
  }

  handleVisibleRange(range) {
    if (!range || !this.#shouldAcceptLiveChartUpdate()) {
      return;
    }
    if (this.#interval) {
      writeChartRange(this.#storage, this.#symbol, this.#interval, range);
    }
    const info = this.#chart.barsInRange(range);
    if (info && info.barsBefore < 100) {
      this.#guardNonFatal("older-candles", () => this.loadOlder());
    }
  }

  teardown() {
    this.#lifecycle.teardown();
  }

  #handleEvent(generation, interval, type, payload) {
    if (!this.#lifecycle.isCurrent(generation) || interval !== this.#interval) {
      return;
    }

    if (type === "forming" || type === "closed") {
      const candle = this.#toChartCandle(payload);
      // Keep metric callbacks live (parity with Leptos), but do not paint the
      // chart while history replay owns the canvas.
      if (this.#shouldAcceptLiveChartUpdate()) {
        this.#upsertCandle(candle);
        this.#chart.update(candle);
      }
      this.#notifyActiveCandle(interval, candle);
      this.#onCandleUpdate?.(type, interval, candle);
      if (type === "closed") {
        this.#onClosedCandle?.(interval, payload);
      }
    } else if (type === "snapshot") {
      this.#onStatus(payload.status);
      if (payload.forming) {
        const candle = this.#toChartCandle(payload.forming);
        if (this.#shouldAcceptLiveChartUpdate()) {
          this.#upsertCandle(candle);
          this.#chart.update(candle);
        }
        this.#notifyActiveCandle(interval, candle);
        this.#onCandleUpdate?.("snapshot", interval, candle);
      }
      if (this.#reconnecting) {
        this.#reconnecting = false;
        // The reconnect snapshot only carries the forming candle; bars closed
        // while offline are backfilled. Replay reloads history on return live.
        if (this.#shouldAcceptLiveChartUpdate()) {
          this.#guardNonFatal("stream-reconnect", () =>
            this.#backfillLatest(generation, interval)
          );
        }
      }
    } else if (type === "status") {
      this.#onStatus(payload.status);
    } else if (type === "resync") {
      if (!this.#shouldAcceptLiveChartUpdate()) {
        return;
      }
      this.#guardNonFatal("stream-resync", () => this.switchTo(interval));
    }
  }

  async #backfillLatest(generation, interval) {
    try {
      const page = await this.#fetchCandles({
        symbol: this.#symbol,
        interval,
        limit: this.#pageLimit(interval),
        signal: this.#signal
      });
      if (
        !this.#lifecycle.isCurrent(generation) ||
        interval !== this.#interval ||
        !this.#shouldAcceptLiveChartUpdate()
      ) {
        return false;
      }

      const merged = mergeLatestCandles(
        this.#candles,
        page.data.map(this.#toChartCandle)
      );
      this.#candles = merged.candles;
      if (!merged.contiguous) {
        this.#nextBefore = page.nextBefore;
      }
      this.#chart.setHistory(this.#candles);
      return true;
    } catch (error) {
      if (error?.name === "AbortError" || !this.#lifecycle.isCurrent(generation)) {
        return false;
      }
      this.#onStatus("DEGRADED");
      throw error;
    }
  }

  #upsertCandle(candle) {
    // Live ticks almost always touch the newest bar; avoid an O(N) scan.
    const last = this.#candles.at(-1);
    if (!last || candle.time > last.time) {
      this.#candles.push(candle);
      return;
    }
    if (candle.time === last.time) {
      this.#candles[this.#candles.length - 1] = candle;
      return;
    }
    const index = this.#candles.findIndex((item) => item.time === candle.time);
    if (index === -1) {
      this.#candles.push(candle);
      this.#candles.sort((left, right) => left.time - right.time);
    } else {
      this.#candles[index] = candle;
    }
  }

  #notifyActiveCandle(interval, candle) {
    if (candle) {
      this.#onActiveCandle?.(interval, candle);
    }
  }
}

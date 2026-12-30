import { defaultStorage, readStorageItem, writeStorageItem } from "./browser-storage.js";

const CURSOR_KEY = "gold-monitoring.monitoring-cursor";
const OVERLAY_EVENT_TYPES = new Set([
  "recommendation-opened",
  "recommendation-expired",
  "recommendation-invalidated",
  "virtual-trade-opened",
  "virtual-trade-partial-target-filled",
  "virtual-trade-stop-moved",
  "virtual-trade-target-moved",
  "virtual-trade-closed",
  "virtual-trade-reversed"
]);

export class MonitoringStore {
  constructor({ storage = defaultStorage(), symbol = null } = {}) {
    this.storage = storage;
    this.symbol = symbol;
    this.recommendations = new Map();
    this.virtualTrades = new Map();
    this.latestCursor = readCursor(storage);
    this.connectionState = "CONNECTING";
    this.needsResync = false;
  }

  replaceSnapshot(snapshot) {
    const matches = (item) => this.matchesSymbol(item?.symbol);
    this.recommendations = indexBy(
      snapshot.recommendations.filter(matches),
      "signalId"
    );
    this.virtualTrades = indexBy(
      snapshot.virtualTrades.filter(matches),
      "virtualTradeId"
    );
    this.latestCursor = snapshot.latestCursor;
    this.needsResync = false;
    persistCursor(this.storage, this.latestCursor);
  }

  applyEvent(event) {
    if (event.cursor <= this.latestCursor) {
      return false;
    }
    if (event.type === "resync-required") {
      this.needsResync = true;
      this.latestCursor = event.cursor;
      persistCursor(this.storage, this.latestCursor);
      return true;
    }
    if (!this.matchesSymbol(event.payload?.symbol)) {
      // Keep cross-symbol cursors advancing without mutating the active symbol view.
      this.latestCursor = event.cursor;
      persistCursor(this.storage, this.latestCursor);
      return false;
    }
    if (!OVERLAY_EVENT_TYPES.has(event.type)) {
      this.latestCursor = event.cursor;
      persistCursor(this.storage, this.latestCursor);
      return false;
    }
    applyPayload(this, event);
    this.latestCursor = event.cursor;
    persistCursor(this.storage, this.latestCursor);
    return true;
  }

  matchesSymbol(symbol) {
    return !this.symbol || !symbol || symbol === this.symbol;
  }

  setConnectionState(state) {
    this.connectionState = state;
  }
}

function applyPayload(store, event) {
  const payload = event.payload || {};
  if (event.type === "virtual-trade-closed") {
    deleteVirtualTrade(store, payload);
    if (payload.signalId) {
      store.recommendations.delete(payload.signalId);
    }
    return;
  }
  if (event.type === "virtual-trade-reversed") {
    if (payload.closedTradeId) {
      store.virtualTrades.delete(payload.closedTradeId);
    }
    if (payload.virtualTradeId) {
      mergeVirtualTrade(store, payload);
    }
    if (payload.signalId) {
      store.recommendations.delete(payload.signalId);
    }
    return;
  }
  if (
    event.type === "virtual-trade-opened" ||
    event.type === "virtual-trade-partial-target-filled" ||
    event.type === "virtual-trade-stop-moved" ||
    event.type === "virtual-trade-target-moved"
  ) {
    mergeVirtualTrade(store, payload);
    if (payload.signalId) {
      store.recommendations.delete(payload.signalId);
    }
    return;
  }
  if (payload.signalId) {
    if (event.type === "recommendation-invalidated" || event.type === "recommendation-expired") {
      store.recommendations.delete(payload.signalId);
    } else {
      store.recommendations.set(payload.signalId, payload);
    }
  }
}

function mergeVirtualTrade(store, payload) {
  if (!payload.virtualTradeId) {
    return;
  }
  const existing = store.virtualTrades.get(payload.virtualTradeId) || {};
  store.virtualTrades.set(payload.virtualTradeId, { ...existing, ...payload });
}

function deleteVirtualTrade(store, payload) {
  if (payload.virtualTradeId) {
    store.virtualTrades.delete(payload.virtualTradeId);
    return;
  }
  if (payload.signalId) {
    for (const [tradeId, trade] of store.virtualTrades) {
      if (trade.signalId === payload.signalId) {
        store.virtualTrades.delete(tradeId);
      }
    }
  }
}

function indexBy(items, key) {
  return new Map(items.filter((item) => item?.[key]).map((item) => [item[key], item]));
}

function readCursor(storage) {
  const value = Number(readStorageItem(storage, CURSOR_KEY) || 0);
  return Number.isInteger(value) && value >= 0 ? value : 0;
}

function persistCursor(storage, cursor) {
  writeStorageItem(storage, CURSOR_KEY, String(cursor));
}

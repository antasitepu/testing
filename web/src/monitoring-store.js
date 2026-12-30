import { defaultStorage, readStorageItem, writeStorageItem } from "./browser-storage.js";

export const PLAN_KEYS = Object.freeze([
  "ICT",
  "SMC",
  "RSI",
  "QUASIMODO",
  "TREND_BREAKOUT",
  "MEAN_REVERSION",
  "SESSION_BREAKOUT",
  "VOLATILITY_SQUEEZE"
]);

const VISIBILITY_KEY = "gold-monitoring.plan-visibility";
const CURSOR_KEY = "gold-monitoring.monitoring-cursor";

export class MonitoringStore {
  constructor({ storage = defaultStorage(), symbol = null } = {}) {
    this.storage = storage;
    this.symbol = symbol;
    this.recommendations = new Map();
    this.virtualTrades = new Map();
    this.summaries = [];
    this.health = new Map();
    this.events = [];
    this.latestCursor = readCursor(storage);
    this.visibility = readVisibility(storage);
    this.unreadCount = 0;
    this.selectedId = null;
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
    this.summaries = [...snapshot.summaries].filter(matches);
    this.health = new Map(
      Object.entries(snapshot.health).filter(([symbol]) => this.matchesSymbol(symbol))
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
    applyPayload(this, event);
    if (isTradeLifecycleEvent(event.type)) {
      this.events = [...this.events, event].slice(-100);
    }
    this.latestCursor = event.cursor;
    this.unreadCount += 1;
    persistCursor(this.storage, this.latestCursor);
    return true;
  }

  matchesSymbol(symbol) {
    return !this.symbol || !symbol || symbol === this.symbol;
  }

  setVisibility(plan, visible) {
    if (!PLAN_KEYS.includes(plan)) {
      throw new Error(`Unknown plan ${plan}`);
    }
    this.visibility[plan] = Boolean(visible);
    writeStorageItem(this.storage, VISIBILITY_KEY, JSON.stringify(this.visibility));
  }

  isVisible(plan) {
    return this.visibility[plan] !== false;
  }

  select(entityId) {
    this.selectedId = entityId;
  }

  markSeen() {
    this.unreadCount = 0;
  }

  setConnectionState(state) {
    this.connectionState = state;
  }
}

function applyPayload(store, event) {
  const payload = event.payload || {};
  if (payload.symbol && payload.health) {
    store.health.set(payload.symbol, payload.health);
  }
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

function isTradeLifecycleEvent(type) {
  return type === "virtual-trade-partial-target-filled" ||
    type === "virtual-trade-stop-moved" ||
    type === "virtual-trade-target-moved" ||
    type === "virtual-trade-closed";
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

function readVisibility(storage) {
  const fallback = Object.fromEntries(PLAN_KEYS.map((plan) => [plan, true]));
  try {
    const parsed = JSON.parse(storage?.getItem?.(VISIBILITY_KEY) || "null");
    if (!parsed || typeof parsed !== "object") {
      return fallback;
    }
    return { ...fallback, ...Object.fromEntries(
      PLAN_KEYS.map((plan) => [plan, parsed[plan] !== false])
    ) };
  } catch {
    return fallback;
  }
}

function readCursor(storage) {
  const value = Number(readStorageItem(storage, CURSOR_KEY) || 0);
  return Number.isInteger(value) && value >= 0 ? value : 0;
}

function persistCursor(storage, cursor) {
  writeStorageItem(storage, CURSOR_KEY, String(cursor));
}

export function chartCardTimeframes(timeframes) {
  return [...timeframes];
}

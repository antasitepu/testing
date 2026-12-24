import test from "node:test";
import assert from "node:assert/strict";
import {
  NotificationCenter,
  notificationMessage
} from "../src/notifications.js";
import { MonitoringStore } from "../src/monitoring-store.js";

test("notification messages cover triggered, terminal, and expired events", () => {
  assert.equal(notificationMessage(event("virtual-trade-opened")), "Virtual trade triggered");
  assert.equal(notificationMessage(event("virtual-trade-partial-target-filled")), "TP1 filled");
  assert.equal(notificationMessage(event("virtual-trade-stop-moved")), "Move SL");
  assert.equal(notificationMessage(event("virtual-trade-target-moved")), "Move TP");
  assert.equal(notificationMessage(event("virtual-trade-closed", { exitReason: "TARGET" })), "Virtual trade closed: TARGET");
  assert.equal(
    notificationMessage(event("virtual-trade-closed", { managementAction: "SUGGEST_CLOSE", exitReason: "RSI_OPPOSING_THRESHOLD" })),
    "Suggest close: RSI_OPPOSING_THRESHOLD"
  );
  assert.equal(
    notificationMessage(event("virtual-trade-closed", { managementAction: "EMERGENCY_EXIT", exitReason: "SMC_POST_ENTRY_REVERSAL" })),
    "Emergency exit: SMC_POST_ENTRY_REVERSAL"
  );
  assert.equal(notificationMessage(event("recommendation-expired", { reason: "EXPIRED" })), "Recommendation expired");
});

test("raw recommendation-opened events stay silent until the overlay is stable", () => {
  const center = new NotificationCenter();

  assert.equal(notificationMessage(event("recommendation-opened")), "");
  assert.deepEqual(center.accept(event("recommendation-opened", { signalId: "signal-1" }, 8)), []);
  assert.equal(center.latestCursor, 8);
});

test("invalidated recommendations stay silent to avoid alert spam", () => {
  const center = new NotificationCenter();

  assert.equal(notificationMessage(event("recommendation-invalidated", { reason: "INVALIDATED" })), "");
  assert.deepEqual(center.accept(event("recommendation-invalidated", { signalId: "signal-1" }, 8)), []);
  assert.equal(center.latestCursor, 8);
});

test("notification center dedupes cursors and does not replay every old toast after reconnect", () => {
  const center = new NotificationCenter();

  assert.deepEqual(center.accept(event("virtual-trade-opened", {}, 8)), ["Virtual trade triggered"]);
  assert.deepEqual(center.accept(event("virtual-trade-opened", {}, 8)), []);
  center.markOffline(8);
  assert.deepEqual(center.markReconnected(12), ["4 monitoring updates while offline"]);
  assert.deepEqual(center.markReconnected(13), []);
  assert.deepEqual(center.accept(event("virtual-trade-opened", {}, 9)), []);
});

test("markSeen resets the store unread count", () => {
  const store = new MonitoringStore({ storage: memoryStorage() });
  store.replaceSnapshot({ recommendations: [], virtualTrades: [], summaries: [], health: {}, latestCursor: 7 });
  store.applyEvent(event("virtual-trade-opened", { virtualTradeId: "trade-1" }, 8));

  assert.equal(store.unreadCount, 1);
  store.markSeen();
  assert.equal(store.unreadCount, 0);
});

function event(type, payload = {}, cursor = 1) {
  return { cursor, type, payload };
}

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
}

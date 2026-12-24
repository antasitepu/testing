import test from "node:test";
import assert from "node:assert/strict";
import { activeOverlayCount } from "../src/active-overlays.js";

test("active overlay count is scoped to the current timeframe", () => {
  const state = {
    recommendations: [
      recommendation("qm-1m", "QUASIMODO", "1m", "BUY"),
      recommendation("mean-5m", "MEAN_REVERSION", "5m", "SELL"),
      { ...recommendation("smc-invalid", "SMC", "1m", "SELL"), setupState: "INVALIDATED" }
    ],
    virtualTrades: [
      trade("trend-1m", "TREND_BREAKOUT", "1m", "BUY", "OPEN"),
      trade("ict-5m", "ICT", "5m", "BUY", "OPEN"),
      trade("rsi-closed", "RSI", "1m", "SELL", "CLOSED")
    ]
  };

  assert.equal(activeOverlayCount(state, "1m", {}), "2");
  assert.equal(activeOverlayCount(state, "5m", {}), "2");
  assert.equal(activeOverlayCount(state, "15m", {}), "");
});

test("active overlay count respects plan visibility", () => {
  const state = {
    recommendations: [recommendation("qm-1m", "QUASIMODO", "1m", "BUY")],
    virtualTrades: [trade("trend-1m", "TREND_BREAKOUT", "1m", "BUY", "OPEN")]
  };

  assert.equal(activeOverlayCount(state, "1m", { QUASIMODO: false }), "1");
  assert.equal(activeOverlayCount(state, "1m", { QUASIMODO: false, TREND_BREAKOUT: false }), "");
});

test("active overlay count can consume canonical overlay projection", () => {
  assert.equal(
    activeOverlayCount({
      overlays: [
        overlay("signal:qm-1m", "1m", "qm - buy"),
        overlay("trade:trend-5m", "5m", "trend - sell")
      ]
    }, "1m"),
    "1"
  );
});

function recommendation(signalId, plan, timeframe, direction) {
  return { signalId, plan, timeframe, direction, condition: "ENTRY_AVAILABLE" };
}

function trade(virtualTradeId, plan, timeframe, direction, tradeState) {
  return { virtualTradeId, plan, timeframe, direction, tradeState };
}

function overlay(id, timeframe, label) {
  return { id, timeframe, label };
}

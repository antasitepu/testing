import test from "node:test";
import assert from "node:assert/strict";
import { TimeframeOverlayCard, activeOverlayRows, overlaySummaryLabel } from "../src/timeframe-overlay-card.js";

test("groups active overlays by timeframe and visibility", () => {
  const rows = activeOverlayRows({
    timeframes: ["1m", "5m", "15m"],
    visibility: { RSI: false },
    recommendations: [
      recommendation("signal-1", "QUASIMODO", "1m", "SELL"),
      recommendation("signal-2", "RSI", "1m", "BUY"),
      recommendation("signal-3", "SMC", "5m", "BUY")
    ],
    virtualTrades: [
      trade("trade-1", "MEAN_REVERSION", "5m", "SELL", "OPEN"),
      { ...trade("trade-2", "ICT", "15m", "BUY", "CLOSED"), timeframe: undefined, interval: "15m" }
    ]
  });

  assert.deepEqual(rows, [
    { timeframe: "1m", label: "qm - sell" },
    { timeframe: "5m", label: "smc - buy, mean - sell" },
    { timeframe: "15m", label: "-" }
  ]);
});

test("renders rows and navigates when a timeframe row is clicked", () => {
  const root = fakeElement("section");
  const navigations = [];
  const card = new TimeframeOverlayCard(root, {
    document: fakeDocument(),
    onNavigate: (timeframe) => navigations.push(timeframe)
  });

  card.render({
    timeframes: ["1m", "5m"],
    currentTimeframe: "5m",
    recommendations: [recommendation("signal-1", "RSI", "5m", "BUY")]
  });

  assert.equal(root.children.length, 3);
  assert.equal(root.children[1].dataset.timeframe, "1m");
  assert.equal(root.children[2].dataset.active, "true");
  assert.deepEqual(root.children[0].children.map((child) => child.textContent), ["TF", "Overlay"]);
  assert.deepEqual(root.children[2].children.map((child) => child.textContent), ["5m", "rsi - buy"]);

  root.children[2].dispatch("click");
  assert.deepEqual(navigations, ["5m"]);
});

test("groups canonical overlays by timeframe", () => {
  const rows = activeOverlayRows({
    timeframes: ["1m", "5m", "15m"],
    overlays: [
      overlay("signal:qm-1", "1m", "qm - sell"),
      overlay("trade:mean-1", "5m", "mean - buy"),
      overlay("trade:trend-1", "5m", "trend - sell")
    ]
  });

  assert.deepEqual(rows, [
    { timeframe: "1m", label: "qm - sell" },
    { timeframe: "5m", label: "mean - buy, trend - sell" },
    { timeframe: "15m", label: "-" }
  ]);
});

test("formats plan summary labels", () => {
  assert.equal(overlaySummaryLabel("TREND_BREAKOUT", "BUY"), "trend - buy");
  assert.equal(overlaySummaryLabel("RSI", "SELL"), "rsi - sell");
});

test("excludes invalidated recommendation status from active overlay rows", () => {
  const rows = activeOverlayRows({
    timeframes: ["1m"],
    recommendations: [
      { ...recommendation("signal-invalid", "QUASIMODO", "1m", "BUY"), setupState: "INVALIDATED" },
      { ...recommendation("signal-expired", "SMC", "1m", "SELL"), condition: "EXPIRED" }
    ],
    virtualTrades: []
  });

  assert.deepEqual(rows, [{ timeframe: "1m", label: "-" }]);
});

function recommendation(signalId, plan, timeframe, direction) {
  return { signalId, plan, timeframe, direction };
}

function trade(virtualTradeId, plan, timeframe, direction, tradeState) {
  return { virtualTradeId, plan, timeframe, direction, tradeState };
}

function overlay(id, timeframe, label) {
  return { id, timeframe, label };
}

function fakeDocument() {
  return {
    createElement: (tag) => fakeElement(tag)
  };
}

function fakeElement(tag) {
  const listeners = new Map();
  return {
    tag,
    children: [],
    className: "",
    dataset: {},
    innerHTML: "",
    textContent: "",
    type: "",
    setAttribute(name, value) {
      this[name] = value;
    },
    addEventListener(type, handler) {
      listeners.set(type, handler);
    },
    append(...children) {
      this.children.push(...children);
    },
    replaceChildren(...children) {
      this.children = [...children];
    },
    dispatch(type) {
      listeners.get(type)?.();
    },
    ownerDocument: null
  };
}

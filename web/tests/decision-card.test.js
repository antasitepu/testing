import test from "node:test";
import assert from "node:assert/strict";
import { DecisionCard, decisionRowsFromState } from "../src/decision-card.js";

test("decision rows focus on active timeframe recommendations and open trades", () => {
  const rows = decisionRowsFromState({
    timeframe: "1m",
    visibility: {},
    recommendations: [recommendation("signal-1", "RSI", "1m", "BUY"), recommendation("signal-2", "ICT", "5m", "SELL")],
    virtualTrades: [trade("trade-1", "TREND_BREAKOUT", "1m", "SELL"), trade("closed", "SMC", "1m", "BUY", "CLOSED")]
  });

  assert.deepEqual(rows.map((row) => row.action), ["ENTRY", "MANAGE"]);
  assert.equal(rows[0].label, "rsi - buy");
  assert.equal(rows[0].levels, "entry 4100-4110 tp 4140 sl 4080");
  assert.equal(rows[1].label, "trend - sell");
  assert.equal(rows[1].levels, "entry 4120 tp 4090 sl 4130");
});

test("decision rows respect plan visibility and return wait when empty", () => {
  const rows = decisionRowsFromState({
    timeframe: "1m",
    visibility: { RSI: false },
    recommendations: [recommendation("signal-1", "RSI", "1m", "BUY")],
    virtualTrades: []
  });

  assert.deepEqual(rows, [
    {
      id: "wait",
      action: "WAIT",
      label: "wait",
      levels: "no active setup",
      urgency: "PASSIVE"
    }
  ]);
});

test("decision rows can consume canonical overlays", () => {
  const rows = decisionRowsFromState({
    timeframe: "1m",
    overlays: [
      overlay({
        id: "signal:qm-1",
        entityId: "qm-1",
        label: "qm - sell",
        timeframe: "1m",
        action: "ENTRY",
        levels: [
          level("entry", 4100, 4110),
          level("target", 4080, 4080),
          level("stop", 4120, 4120)
        ]
      }),
      overlay({
        id: "trade:trend-5m",
        entityId: "trend-5m",
        label: "trend - buy",
        timeframe: "5m",
        action: "MANAGE",
        levels: [level("entry", 4120, 4120)]
      })
    ]
  });

  assert.equal(rows.length, 1);
  assert.equal(rows[0].id, "qm-1");
  assert.equal(rows[0].label, "qm - sell");
  assert.equal(rows[0].levels, "entry 4100-4110 tp 4080 sl 4120");
});

test("decision card renders compact text for chart overlay", () => {
  const root = fakeElement("section");
  const card = new DecisionCard(root, { document: fakeDocument() });

  card.render({
    timeframe: "1m",
    visibility: {},
    recommendations: [recommendation("signal-1", "RSI", "1m", "BUY")],
    virtualTrades: []
  });

  assert.equal(root.textContent.includes("Decision"), true);
  assert.deepEqual(root.children[0].children.map((child) => child.textContent), ["Decision"]);
  assert.equal(root.textContent.includes("entry"), true);
  assert.equal(root.textContent.includes("rsi - buy"), true);
  assert.equal(root.textContent.includes("4100-4110"), true);
}
);

test("decision card renders manage trade levels as vertical rows", () => {
  const root = fakeElement("section");
  const card = new DecisionCard(root, { document: fakeDocument() });

  card.render({
    timeframe: "1m",
    visibility: {},
    recommendations: [],
    virtualTrades: [trade("trade-1", "ICT", "1m", "BUY")]
  });

  assert.equal(root.textContent.includes("manage entry"), false);
  const detail = root.children[1].children[1];
  assert.equal(detail.className, "decision-card__levels");
  assert.deepEqual(
    detail.children.map((level) => level.textContent),
    ["entry 4120", "tp 4090", "sl 4130"]
  );
});

test("decision card renders entry target and stop as vertical level rows", () => {
  const root = fakeElement("section");
  const card = new DecisionCard(root, { document: fakeDocument() });

  card.render({
    timeframe: "1m",
    visibility: {},
    recommendations: [recommendation("signal-1", "RSI", "1m", "BUY")],
    virtualTrades: []
  });

  const detail = root.children[1].children[1];
  assert.equal(detail.className, "decision-card__levels");
  assert.deepEqual(
    detail.children.map((level) => level.textContent),
    ["entry 4100-4110", "tp 4140", "sl 4080"]
  );
});

test("decision card renders backend runner state on separate compact lines", () => {
  const root = fakeElement("section");
  const card = new DecisionCard(root, { document: fakeDocument() });

  card.render({
    timeframe: "1m",
    virtualTrades: [{
      ...trade("runner-1", "ICT", "1m", "BUY"),
      positionStage: "RUNNER",
      remainingFraction: "0.5",
      realizedR: "0.5",
      tradeHealth: "WEAKENING",
      activeStop: "4105",
      tp1Price: "4121",
      tp1Fraction: "0.5",
      tp1Filled: true,
      thesisInvalidation: "4090",
      hardStop: "4080",
      tp2Zone: { low: "4138", high: "4140" }
    }]
  });

  const detail = root.children[1].children[1];
  assert.deepEqual(
    detail.children.map((line) => line.textContent),
    ["runner 50%", "realized 0.5R", "health weakening", "active sl 4105", "tp2 4138-4140"]
  );
});

function recommendation(signalId, plan, timeframe, direction) {
  return {
    signalId,
    plan,
    timeframe,
    direction,
    entryLow: "4100.000000000000000000",
    entryHigh: "4110.000000000000000000",
    primaryTarget: "4140.000000000000000000",
    stopLoss: "4080.000000000000000000"
  };
}

function trade(virtualTradeId, plan, timeframe, direction, tradeState = "OPEN") {
  return {
    virtualTradeId,
    plan,
    timeframe,
    direction,
    tradeState,
    actualEntryPrice: "4120.000000000000000000",
    primaryTarget: "4090.000000000000000000",
    activeStop: "4130.000000000000000000"
  };
}

function overlay(value) {
  return value;
}

function level(kind, low, high) {
  return { kind, low, high };
}

function fakeDocument() {
  return {
    createElement: (tagName) => fakeElement(tagName)
  };
}

function fakeElement(tagName) {
  return {
    tagName,
    children: [],
    className: "",
    dataset: {},
    textContent: "",
    append(...children) {
      this.children.push(...children);
      this.textContent += children.map((child) => child.textContent || "").join("");
    },
    replaceChildren(...children) {
      this.children = children;
      this.textContent = children.map((child) => child.textContent || "").join("");
    },
    setAttribute(name, value) {
      this[name] = value;
    }
  };
}

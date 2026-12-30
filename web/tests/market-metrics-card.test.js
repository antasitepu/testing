import test from "node:test";
import assert from "node:assert/strict";
import {
  MarketMetricsCards,
  biasHeadline,
  biasRows,
  formatEvents,
  rangeHorizon,
  rangeRows,
  rsiRows
} from "../src/market-metrics-card.js";

test("rsi rows render timeframe and numeric value only", () => {
  assert.deepEqual(
    rsiRows({
      timeframes: ["1m", "5m", "15m"],
      rsi: [
        { timeframe: "1m", value: "42.8271" },
        { timeframe: "15m", value: "71" }
      ]
    }),
    [
      { label: "1m", value: "42.83" },
      { label: "5m", value: "-" },
      { label: "15m", value: "71.00" }
    ]
  );
});

test("renders rsi, range, then bias card in a compact layout", () => {
  const root = fakeElement("section");
  const cards = new MarketMetricsCards(root, { document: fakeDocument() });

  cards.render({
    timeframes: ["1m"],
    rsi: [{ timeframe: "1m", value: "42.8271" }],
    rangeForecast: { timeframe: "15m", horizonBars: 24, range: "43.24", atrRange: "52.09" },
    bias: {
      direction: "UP",
      score: 42,
      confidence: 68,
      timeframes: [
        { timeframe: "4h", direction: "UP", score: 55 },
        { timeframe: "5m", direction: "DOWN", score: -12 }
      ],
      reasons: ["4h structure: BOS up"]
    }
  });

  assert.equal(root.children.length, 3);
  assert.equal(root.children[0].className, "market-metric-card");
  assert.deepEqual(
    root.children[0].children.map((row) => row.children.map((cell) => cell.textContent)),
    [
      ["TF", "RSI"],
      ["1m", "42.83"]
    ]
  );
  assert.equal(root.children[1].className, "market-metric-card");
  assert.deepEqual(
    root.children[1].children.map((row) => row.children.map((cell) => cell.textContent)),
    [
      ["Range", "6h"],
      ["Est", "43.24"],
      ["ATR", "52.09"],
      ["Event", "-"]
    ]
  );
  assert.equal(root.children[2].className, "market-metric-card");
  assert.deepEqual(
    root.children[2].children.map((row) => row.children.map((cell) => cell.textContent)),
    [
      ["Bias", "UP +42"],
      ["Conf", "68%"],
      ["4H", "UP +55"],
      ["5M", "DOWN -12"],
      ["Top", "4h structure: BOS up"]
    ]
  );
});

test("bias card falls back to dashes when no bias is available", () => {
  assert.equal(biasHeadline(null), "-");
  assert.equal(biasHeadline({ direction: "NEUTRAL", score: 0 }), "NEUTRAL 0");
  assert.deepEqual(biasRows(null), [
    { label: "Conf", value: "-" },
    { label: "Top", value: "-" }
  ]);
});

test("range card shows the horizon, the forecast and what ATR14 expects", () => {
  const forecast = {
    timeframe: "15m",
    horizonBars: 24,
    range: "38.1234",
    atrRange: "29.4",
    reason: null
  };
  assert.equal(rangeHorizon(forecast), "6h");
  assert.deepEqual(rangeRows(forecast), [
    { label: "Est", value: "38.12" },
    { label: "ATR", value: "29.40" },
    { label: "Event", value: "-" }
  ]);
});

test("range card shows dashes when no forecast is available", () => {
  const unavailable = { timeframe: null, horizonBars: 24, range: null, atrRange: null };
  assert.equal(rangeHorizon(unavailable), "-");
  assert.equal(rangeHorizon(null), "-");
  assert.deepEqual(rangeRows(null), [
    { label: "Est", value: "-" },
    { label: "ATR", value: "-" },
    { label: "Event", value: "-" }
  ]);
});

test("release events show their kind and local time, in order", () => {
  const clock = (time) => `t${time}`;
  assert.equal(formatEvents([], clock), "-");
  assert.equal(formatEvents(undefined, clock), "-");
  assert.equal(
    formatEvents(
      [
        { kind: "NFP", time: 1 },
        { kind: "FOMC", time: 2 }
      ],
      clock
    ),
    "NFP t1, FOMC t2"
  );
  const rows = rangeRows({ range: "1", atrRange: "2", events: [{ kind: "CPI", time: 5 }] }, clock);
  assert.deepEqual(rows[2], { label: "Event", value: "CPI t5" });
});

function fakeDocument() {
  return {
    createElement: (tag) => fakeElement(tag)
  };
}

function fakeElement(tag) {
  return {
    tag,
    children: [],
    className: "",
    textContent: "",
    setAttribute(name, value) {
      this[name] = value;
    },
    append(...children) {
      this.children.push(...children);
    },
    replaceChildren(...children) {
      this.children = [...children];
    },
    ownerDocument: null
  };
}

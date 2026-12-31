import test from "node:test";
import assert from "node:assert/strict";
import {
  MarketMetricsCards,
  biasHeadline,
  biasRows
} from "../src/market-metrics-card.js";

test("renders separate v1 then v2 bias cards in a compact layout", () => {
  const root = fakeElement("section");
  const cards = new MarketMetricsCards(root, { document: fakeDocument() });

  cards.render({
    bias: {
      direction: "DOWN",
      score: -12,
      confidence: 51,
      timeframes: [{ timeframe: "4h", direction: "DOWN", score: -40 }],
      reasons: ["4h structure: BOS down"],
      models: {
        v1: {
          modelVersion: "market-bias-v1",
          direction: "UP",
          score: 42,
          confidence: 68,
          timeframes: [
            { timeframe: "4h", direction: "UP", score: 55 },
            { timeframe: "5m", direction: "DOWN", score: -12 }
          ],
          reasons: ["4h structure: BOS up"]
        },
        v2: {
          modelVersion: "market-bias-v2",
          direction: "DOWN",
          score: -12,
          confidence: 51,
          timeframes: [{ timeframe: "4h", direction: "DOWN", score: -40 }],
          reasons: ["4h structure: BOS down"],
          horizons: [
            { horizonBars: 4, direction: "DOWN", score: -12, confidence: 49 },
            { horizonBars: 8, direction: "DOWN", score: -12, confidence: 51 },
            { horizonBars: 24, direction: "DOWN", score: -12, confidence: 54 }
          ]
        }
      }
    }
  });

  assert.equal(root.children.length, 2);
  assert.equal(root.children[0].className, "market-metric-card");
  assert.equal(root.children[1].className, "market-metric-card");
  assert.deepEqual(
    root.children[0].children.map((row) => row.children.map((cell) => cell.textContent)),
    [
      ["Bias V1", "UP +42"],
      ["Conf", "68%"],
      ["4H", "UP +55"],
      ["5M", "DOWN -12"],
      ["Top", "4h structure: BOS up"]
    ]
  );
  assert.deepEqual(
    root.children[1].children.map((row) => row.children.map((cell) => cell.textContent)),
    [
      ["Bias V2", "DOWN -12"],
      ["Conf", "51%"],
      ["Horizon", ""],
      ["4H", "DOWN -40"],
      ["Top", "4h structure: BOS down"]
    ]
  );
  const select = root.children[1].children[2].children[1].children[0];
  assert.equal(select.value, "8");
  assert.deepEqual(
    select.children.map((option) => [option.value, option.textContent, option.selected]),
    [
      ["4", "4H", false],
      ["8", "8H", true],
      ["24", "24H", false]
    ]
  );
  select.value = "24";
  select.emit("change");
  assert.equal(root.children[1].children[1].children[1].textContent, "54%");
});

test("bias cards fall back to dashes when no bias is available", () => {
  const root = fakeElement("section");
  const cards = new MarketMetricsCards(root, { document: fakeDocument() });
  cards.render({ bias: null });
  assert.equal(root.children.length, 2);
  assert.deepEqual(
    root.children.map((card) => card.children[0].children.map((cell) => cell.textContent)),
    [
      ["Bias V1", "-"],
      ["Bias V2", "-"]
    ]
  );
  assert.equal(biasHeadline(null), "-");
  assert.equal(biasHeadline({ direction: "NEUTRAL", score: 0 }), "NEUTRAL 0");
  assert.deepEqual(biasRows(null), [
    { label: "Conf", value: "-" },
    { label: "Top", value: "-" }
  ]);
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
    value: "",
    selected: false,
    listeners: new Map(),
    setAttribute(name, value) {
      this[name] = value;
    },
    addEventListener(type, handler) {
      this.listeners.set(type, handler);
    },
    emit(type) {
      this.listeners.get(type)?.();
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

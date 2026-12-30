import test from "node:test";
import assert from "node:assert/strict";
import {
  MarketMetricsCards,
  biasHeadline,
  biasRows
} from "../src/market-metrics-card.js";

test("renders only the bias card in a compact layout", () => {
  const root = fakeElement("section");
  const cards = new MarketMetricsCards(root, { document: fakeDocument() });

  cards.render({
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

  assert.equal(root.children.length, 1);
  assert.equal(root.children[0].className, "market-metric-card");
  assert.deepEqual(
    root.children[0].children.map((row) => row.children.map((cell) => cell.textContent)),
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

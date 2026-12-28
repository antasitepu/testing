import test from "node:test";
import assert from "node:assert/strict";
import { SupportResistanceRenderer } from "../src/support-resistance-renderer.js";

function adapter() {
  return {
    created: [],
    removed: [],
    createPriceZone(zone) {
      this.created.push(zone);
      return { zone };
    },
    removePriceZone(handle) {
      this.removed.push(handle);
    }
  };
}

test("renders only active timeframe support resistance zones", () => {
  const chart = adapter();
  const renderer = new SupportResistanceRenderer(chart);

  renderer.render({
    timeframe: "1m",
    zones: [
      zone("support-1", "SUPPORT", "1m", "4080", "4082"),
      zone("resistance-1", "RESISTANCE", "1m", "4090", "4092"),
      zone("support-5m", "SUPPORT", "5m", "4070", "4072")
    ]
  });

  assert.deepEqual(
    chart.created.map((item) => [
      item.id,
      item.low,
      item.high,
      item.label,
      item.startTime,
      item.minHeight,
      item.source
    ]),
    [
      ["support-1", 4080, 4082, "Support", 1_782_290_640, 18, "support-resistance"],
      ["resistance-1", 4090, 4092, "Resistance", 1_782_290_640, 18, "support-resistance"]
    ]
  );
});

test("clears previous zones and respects visibility", () => {
  const chart = adapter();
  const renderer = new SupportResistanceRenderer(chart);

  renderer.render({ timeframe: "1m", zones: [zone("support-1", "SUPPORT", "1m", "4080", "4082")] });
  renderer.render({ timeframe: "1m", zones: [zone("support-2", "SUPPORT", "1m", "4070", "4072")] });
  assert.equal(chart.removed.length, 1);
  assert.equal(chart.created.at(-1).id, "support-2");

  renderer.render({ timeframe: "1m", zones: [zone("support-3", "SUPPORT", "1m", "4060", "4062")], visible: false });
  assert.equal(chart.removed.length, 2);
  assert.equal(chart.created.length, 2);
});

test("renders zones from the latest server refresh and drops removed zones", () => {
  const chart = adapter();
  const renderer = new SupportResistanceRenderer(chart);
  const support = zone("support-1", "SUPPORT", "1m", "4080", "4082");
  const resistance = zone("resistance-1", "RESISTANCE", "1m", "4090", "4092");

  renderer.render({ timeframe: "1m", zones: [support, resistance] });
  assert.deepEqual(chart.created.map((item) => item.id), ["support-1", "resistance-1"]);

  renderer.render({ timeframe: "1m", zones: [resistance] });
  assert.equal(chart.removed.length, 2);
  assert.deepEqual(
    chart.created.slice(-1).map((item) => item.id),
    ["resistance-1"]
  );
});

test("labels flipped zones with their new kind", () => {
  const chart = adapter();
  const renderer = new SupportResistanceRenderer(chart);

  renderer.render({
    timeframe: "1m",
    zones: [
      zone("support-flip", "SUPPORT", "1m", "4080", "4082", "RESISTANCE"),
      zone("resistance-flip", "RESISTANCE", "5m", "4090", "4092", "SUPPORT")
    ],
    marketTimeframes: ["1m", "5m"],
    includeHigherTimeframes: true
  });

  assert.deepEqual(
    chart.created.map((item) => [item.id, item.label]),
    [
      ["support-flip", "Support (flip)"],
      ["resistance-flip", "5m Resistance (flip)"]
    ]
  );
});

test("can include higher timeframe zones with timeframe-aware labels", () => {
  const chart = adapter();
  const renderer = new SupportResistanceRenderer(chart);

  renderer.render({
    timeframe: "1m",
    marketTimeframes: ["1m", "5m", "15m"],
    includeHigherTimeframes: true,
    zones: [
      zone("support-1", "SUPPORT", "1m", "4080", "4082"),
      zone("resistance-5m", "RESISTANCE", "5m", "4090", "4092"),
      zone("support-30m", "SUPPORT", "30m", "4070", "4072")
    ]
  });

  assert.deepEqual(
    chart.created.map((item) => [item.id, item.label, item.levelKind]),
    [
      ["support-1", "Support", "support"],
      ["resistance-5m", "5m Resistance", "resistance"]
    ]
  );
});

function zone(zoneId, kind, timeframe, low, high, flippedFrom = null) {
  return {
    zoneId,
    kind,
    timeframe,
    low,
    high,
    flippedFrom,
    confirmedAt: 1_782_290_699_999
  };
}

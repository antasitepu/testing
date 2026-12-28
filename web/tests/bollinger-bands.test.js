import test from "node:test";
import assert from "node:assert/strict";
import {
  DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER,
  DEFAULT_BOLLINGER_PERIOD,
  calculateBollingerBands
} from "../src/bollinger-bands.js";

test("bollinger bands use 20-period population standard deviation by default", () => {
  assert.equal(DEFAULT_BOLLINGER_PERIOD, 20);
  assert.equal(DEFAULT_BOLLINGER_DEVIATION_MULTIPLIER, 2);

  const candles = Array.from({ length: 22 }, (_, index) => ({
    time: index * 60,
    close: 4100
  }));
  const bands = calculateBollingerBands(candles);

  assert.equal(bands.length, 3);
  assert.deepEqual(bands.at(-1), {
    time: 21 * 60,
    upper: 4100,
    middle: 4100,
    lower: 4100
  });
});

test("bollinger bands compute rolling upper middle and lower values", () => {
  const candles = [
    { time: 1, close: "98" },
    { time: 2, close: "100" },
    { time: 3, close: "102" },
    { time: 4, close: "104" }
  ];
  const bands = calculateBollingerBands(candles, {
    period: 3,
    deviationMultiplier: 2
  });

  assert.deepEqual(bands, [
    { time: 3, upper: 103.265986, middle: 100, lower: 96.734014 },
    { time: 4, upper: 105.265986, middle: 102, lower: 98.734014 }
  ]);
  assert.deepEqual(
    calculateBollingerBands(candles, { period: 3, deviationMultiplier: 1 })[0],
    { time: 3, upper: 101.632993, middle: 100, lower: 98.367007 }
  );
});

test("bollinger bands return empty before enough candles or with invalid settings", () => {
  const candles = [
    { time: 1, close: 100 },
    { time: 2, close: 102 }
  ];

  assert.deepEqual(calculateBollingerBands(candles), []);
  assert.deepEqual(calculateBollingerBands(candles, { period: 0 }), []);
  assert.deepEqual(calculateBollingerBands(candles, { period: 2, deviationMultiplier: 0 }), []);
  assert.deepEqual(calculateBollingerBands(null), []);
});

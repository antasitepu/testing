import test from "node:test";
import assert from "node:assert/strict";
import { createChartCandles } from "../src/chart-candles.js";

test("chart candles track first, last, and latest like the previous Map scan", () => {
  const candles = createChartCandles();
  assert.equal(candles.size, 0);
  assert.equal(candles.firstTime(), null);
  assert.equal(candles.lastTime(), null);
  assert.equal(candles.latest(), undefined);

  const history = [{ time: 120, close: 2 }, { time: 60, close: 1 }, { time: 180, close: 3 }];
  candles.replace(history);
  const previous = new Map(history.map((candle) => [candle.time, candle]));
  assert.equal(candles.size, previous.size);
  assert.equal(candles.firstTime(), Math.min(...previous.keys()));
  assert.equal(candles.lastTime(), Math.max(...previous.keys()));
  assert.equal(candles.latest(), [...previous.values()].at(-1));
  assert.deepEqual(
    candles.values().map((candle) => candle.time),
    [60, 120, 180]
  );

  candles.upsert({ time: 180, close: 4 });
  assert.equal(candles.latest().close, 4);
  candles.upsert({ time: 240, close: 5 });
  candles.upsert({ time: 120, close: 6 });
  assert.equal(candles.size, 4);
  assert.equal(candles.firstTime(), 60);
  assert.equal(candles.lastTime(), 240);
  assert.equal(candles.latest().close, 5);

  candles.replace([]);
  assert.equal(candles.size, 0);
  assert.equal(candles.firstTime(), null);
  assert.equal(candles.latest(), undefined);
});

test("chart candles handle histories too large to spread into Math.max", () => {
  const candles = createChartCandles();
  const count = 200_000;
  candles.replace(Array.from({ length: count }, (_, index) => ({ time: index * 60 })));
  candles.upsert({ time: count * 60 });

  assert.equal(candles.firstTime(), 0);
  assert.equal(candles.lastTime(), count * 60);
  assert.equal(candles.latest().time, count * 60);
  assert.equal(candles.size, count + 1);
});

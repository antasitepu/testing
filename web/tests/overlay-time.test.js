import test from "node:test";
import assert from "node:assert/strict";
import { overlayStartTime } from "../src/overlay-time.js";

test("normalizes millisecond timestamps to chart candle open time", () => {
  assert.equal(overlayStartTime(1_782_290_699_999, "1m"), 1_782_290_640);
  assert.equal(overlayStartTime(1_782_290_699_999, "5m"), 1_782_290_400);
  assert.equal(overlayStartTime(1_782_290_699_999, "1h"), 1_782_288_000);
});

test("rejects unknown timeframe or invalid timestamp", () => {
  assert.equal(overlayStartTime(1_782_290_699_999, "2m"), null);
  assert.equal(overlayStartTime("bad", "1m"), null);
});

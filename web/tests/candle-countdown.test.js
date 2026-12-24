import test from "node:test";
import assert from "node:assert/strict";
import { CandleCountdown, formatCountdown } from "../src/candle-countdown.js";

test("formats candle close countdown from remaining milliseconds", () => {
  assert.equal(formatCountdown(65_000), "01:05");
  assert.equal(formatCountdown(1_000), "00:01");
  assert.equal(formatCountdown(-10), "00:00");
});

test("candle countdown renders only remaining time", () => {
  let now = 1_000_000;
  const root = fakeElement("output");
  const countdown = new CandleCountdown(root, {
    now: () => now,
    setInterval: () => 1,
    clearInterval: () => {}
  });

  countdown.setActiveCandle("1m", { closeTime: 1_065_000 });
  assert.equal(root.value, "01:05");
  assert.equal(root.dataset.state, "running");

  now = 1_066_000;
  countdown.tick();
  assert.equal(root.value, "00:00");
  assert.equal(root.dataset.state, "closing");

  countdown.clear();
  assert.equal(root.value, "--:--");
  assert.equal(root.dataset.state, "empty");
});

function fakeElement(tagName) {
  return {
    tagName,
    dataset: {},
    value: "",
    textContent: ""
  };
}

import test from "node:test";
import assert from "node:assert/strict";
import { startMetricRefresh } from "../src/metric-refresh-scheduler.js";

test("metric refresh scheduler refreshes on interval and stops cleanly", () => {
  const calls = [];
  let intervalHandler = null;
  let intervalDelay = null;
  let clearedInterval = null;

  const stop = startMetricRefresh({
    refresh: () => calls.push("refresh"),
    intervalMs: 60_000,
    setInterval: (handler, delay) => {
      intervalHandler = handler;
      intervalDelay = delay;
      return 42;
    },
    clearInterval: (id) => {
      clearedInterval = id;
    }
  });

  assert.equal(intervalDelay, 60_000);
  assert.deepEqual(calls, []);

  intervalHandler();

  assert.deepEqual(calls, ["refresh"]);

  stop();

  assert.equal(clearedInterval, 42);
});

test("metric refresh scheduler ignores duplicate stop calls", () => {
  let clearCalls = 0;
  const stop = startMetricRefresh({
    refresh: () => {},
    intervalMs: 60_000,
    setInterval: () => 7,
    clearInterval: () => {
      clearCalls += 1;
    }
  });

  stop();
  stop();

  assert.equal(clearCalls, 1);
});

test("metric refresh scheduler forwards refresh failures", async () => {
  const failures = [];
  let intervalHandler = null;
  startMetricRefresh({
    refresh: () => Promise.reject(new Error("offline")),
    intervalMs: 60_000,
    onError: (error) => failures.push(error.message),
    setInterval: (handler) => {
      intervalHandler = handler;
      return 9;
    },
    clearInterval() {}
  });

  intervalHandler();
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.deepEqual(failures, ["offline"]);
});

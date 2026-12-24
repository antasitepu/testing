import test from "node:test";
import assert from "node:assert/strict";
import { NonFatalErrorReporter } from "../src/non-fatal-errors.js";

test("non-fatal reporter deduplicates identical failures and records recovery", () => {
  const logs = [];
  const reporter = new NonFatalErrorReporter({
    log: (entry) => logs.push(entry)
  });

  reporter.report("rsi", new Error("offline"), 100);
  reporter.report("rsi", new Error("offline"), 101);

  assert.equal(logs.length, 1);
  assert.deepEqual(reporter.snapshot().rsi, {
    status: "STALE",
    message: "offline",
    failedAt: 101,
    recoveredAt: null,
    count: 2
  });

  reporter.recover("rsi", 200);

  assert.deepEqual(reporter.snapshot().rsi, {
    status: "HEALTHY",
    message: null,
    failedAt: 101,
    recoveredAt: 200,
    count: 2
  });

  reporter.report("rsi", new Error("offline"), 300);
  assert.equal(logs.length, 2);
});

test("non-fatal guard records rejected operations and recovers successful ones", async () => {
  const logs = [];
  const reporter = new NonFatalErrorReporter({
    log: (entry) => logs.push(entry)
  });

  const rejected = await reporter.guard("monitoring-history", async () => {
    throw new TypeError("network unavailable");
  });

  assert.equal(rejected, undefined);
  assert.equal(logs.length, 1);
  assert.equal(logs[0].scope, "monitoring-history");
  assert.equal(reporter.snapshot()["monitoring-history"].status, "STALE");

  const resolved = await reporter.guard("monitoring-history", async () => "loaded");

  assert.equal(resolved, "loaded");
  assert.equal(reporter.snapshot()["monitoring-history"].status, "HEALTHY");
  assert.equal(reporter.snapshot()["monitoring-history"].message, null);
});

test("non-fatal guard ignores expected request cancellation", async () => {
  const logs = [];
  const reporter = new NonFatalErrorReporter({
    log: (entry) => logs.push(entry)
  });
  const cancellation = new Error("request replaced");
  cancellation.name = "AbortError";

  const result = await reporter.guard("rsi", async () => {
    throw cancellation;
  });

  assert.equal(result, undefined);
  assert.deepEqual(logs, []);
  assert.deepEqual(reporter.snapshot(), {});
});

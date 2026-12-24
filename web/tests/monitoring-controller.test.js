import test from "node:test";
import assert from "node:assert/strict";
import { MonitoringController } from "../src/monitoring-controller.js";

test("monitoring controller preserves bootstrap order and active-timeframe notifications", async () => {
  const calls = [];
  let streamHandlers;
  const store = {
    latestCursor: 7,
    replaceSnapshot(snapshot) {
      calls.push(`replace:${snapshot.latestCursor}`);
      this.latestCursor = snapshot.latestCursor;
    },
    applyEvent(event) {
      calls.push(`apply:${event.cursor}`);
      this.latestCursor = event.cursor;
      return true;
    },
    setConnectionState(state) {
      calls.push(`connection:${state}`);
    }
  };
  const controller = new MonitoringController({
    store,
    notifications: {
      accept: (event) => [`event:${event.cursor}`],
      markReconnected: (cursor) => [`reconnected:${cursor}`],
      markOffline: (cursor) => calls.push(`offline:${cursor}`)
    },
    replay: { recordLiveStoreUpdate: (event) => calls.push(`replay:${event.cursor}`) },
    fetchSnapshot: async () => ({ latestCursor: 10 }),
    openStream: (cursor, handlers) => {
      calls.push(`open:${cursor}`);
      streamHandlers = handlers;
      return { close: () => calls.push("close") };
    },
    activeTimeframe: () => "1m",
    eventBelongsToActiveTimeframe: (event) => event.payload.timeframe === "1m",
    showNotifications: (messages) => calls.push(`notify:${messages.join(",")}`),
    primeNotifier: () => calls.push("prime"),
    render: () => calls.push("render"),
    refreshDashboard: async () => calls.push("dashboard"),
    guardNonFatal: async (_scope, operation) => operation()
  });

  await controller.start({
    loadInitialData: async () => calls.push("initial")
  });
  assert.deepEqual(calls, [
    "replace:10",
    "initial",
    "prime",
    "notify:reconnected:10",
    "render",
    "open:10"
  ]);

  calls.length = 0;
  streamHandlers.onEvent({ cursor: 11, payload: { timeframe: "5m" } });
  await Promise.resolve();
  assert.deepEqual(calls, ["replay:11", "apply:11", "render", "dashboard"]);

  calls.length = 0;
  streamHandlers.onEvent({ cursor: 12, payload: { timeframe: "1m" } });
  await Promise.resolve();
  assert.deepEqual(calls, [
    "notify:event:12",
    "replay:12",
    "apply:12",
    "render",
    "dashboard"
  ]);
});

test("monitoring controller does not notify or replay foreign-symbol events", () => {
  const calls = [];
  const controller = new MonitoringController({
    store: {
      latestCursor: 10,
      applyEvent(event) {
        calls.push(`apply:${event.cursor}`);
        this.latestCursor = event.cursor;
        return false;
      },
      replaceSnapshot() {},
      setConnectionState() {}
    },
    notifications: {
      accept: (event) => {
        calls.push(`notify-accept:${event.cursor}`);
        return ["message"];
      },
      markReconnected: () => [],
      markOffline() {}
    },
    replay: { recordLiveStoreUpdate: (event) => calls.push(`replay:${event.cursor}`) },
    symbol: "XAUUSD",
    fetchSnapshot: async () => ({ latestCursor: 10 }),
    openStream: () => ({ close() {} }),
    activeTimeframe: () => "1m",
    eventBelongsToActiveTimeframe: () => true,
    showNotifications: (messages) => calls.push(`show:${messages.join(",")}`),
    primeNotifier() {},
    render: () => calls.push("render"),
    refreshDashboard: async () => {},
    guardNonFatal: async (_scope, operation) => operation()
  });

  controller.handleEvent({
    cursor: 11,
    type: "recommendation-opened",
    payload: { symbol: "XAUUSDT", timeframe: "1m" }
  });

  assert.deepEqual(calls, ["apply:11"]);
});

test("monitoring controller refreshes snapshot after cursor resync before rendering", async () => {
  const calls = [];
  let streamHandlers;
  const store = {
    latestCursor: 2,
    replaceSnapshot(snapshot) {
      calls.push(`replace:${snapshot.latestCursor}`);
      this.latestCursor = snapshot.latestCursor;
    },
    applyEvent(event) {
      calls.push(`apply:${event.cursor}`);
      this.latestCursor = event.cursor;
      return true;
    },
    setConnectionState(state) {
      calls.push(`connection:${state}`);
    }
  };
  let snapshotCursor = 3;
  const controller = new MonitoringController({
    store,
    notifications: {
      accept: () => [],
      markReconnected: (cursor) => [`reconnected:${cursor}`],
      markOffline() {}
    },
    replay: { recordLiveStoreUpdate() {} },
    fetchSnapshot: async () => ({ latestCursor: snapshotCursor }),
    openStream: (cursor, handlers) => {
      calls.push(`open:${cursor}`);
      streamHandlers = handlers;
      return { close: () => calls.push("close") };
    },
    activeTimeframe: () => "1m",
    eventBelongsToActiveTimeframe: () => true,
    showNotifications: (messages) => calls.push(`notify:${messages.join(",")}`),
    primeNotifier: () => calls.push("prime"),
    render: () => calls.push("render"),
    refreshDashboard: async () => calls.push("dashboard"),
    guardNonFatal: async (_scope, operation) => operation()
  });

  await controller.start();
  calls.length = 0;
  snapshotCursor = 9;
  await streamHandlers.onResyncRequired({ cursor: 8, payload: {} });

  assert.deepEqual(calls, [
    "apply:8",
    "close",
    "replace:9",
    "prime",
    "notify:reconnected:9",
    "render",
    "open:9",
    "dashboard"
  ]);
});

test("dashboard failure during resync does not leave monitoring disconnected", async () => {
  const opened = [];
  const failures = [];
  const controller = new MonitoringController({
    store: {
      latestCursor: 9,
      applyEvent() {},
      replaceSnapshot(snapshot) { this.latestCursor = snapshot.latestCursor; },
      setConnectionState() {}
    },
    notifications: { markReconnected: () => [] },
    fetchSnapshot: async () => ({ latestCursor: 10 }),
    openStream: (cursor) => { opened.push(cursor); return { close() {} }; },
    primeNotifier() {},
    showNotifications() {},
    render() {},
    refreshDashboard: async () => { throw new Error("dashboard unavailable"); },
    guardNonFatal: async (scope, operation) => {
      try { return await operation(); }
      catch (error) { failures.push([scope, error.message]); }
    }
  });
  controller.stream = { close() {} };
  await controller.handleResync({ cursor: 9 });
  assert.deepEqual(opened, [10]);
  assert.deepEqual(failures, [["scalping-dashboard", "dashboard unavailable"]]);
});

test("failed resync snapshot retries with capped backoff until the stream reopens", async () => {
  const timers = [];
  const opened = [];
  const failures = [];
  const states = [];
  let snapshotCalls = 0;
  const controller = new MonitoringController({
    store: {
      latestCursor: 1,
      applyEvent() {},
      replaceSnapshot(snapshot) { this.latestCursor = snapshot.latestCursor; },
      setConnectionState: (state) => states.push(state)
    },
    notifications: { markReconnected: () => [] },
    fetchSnapshot: async () => {
      snapshotCalls += 1;
      if (snapshotCalls <= 4) {
        throw new Error("snapshot unavailable");
      }
      return { latestCursor: 20 };
    },
    openStream: (cursor) => {
      const stream = { cursor, closed: false, close() { this.closed = true; } };
      opened.push(stream);
      return stream;
    },
    primeNotifier() {},
    showNotifications() {},
    render() {},
    refreshDashboard: async () => {},
    guardNonFatal: async (scope, operation) => {
      try { return await operation(); }
      catch (error) { failures.push(scope); }
    },
    setTimeoutFn: (handler, delay) => timers.push({ handler, delay }),
    clearTimeoutFn() {},
    resyncRetryBaseMs: 1_000,
    resyncRetryMaxMs: 3_000
  });
  controller.stream = { close() {} };

  await controller.handleResync({ cursor: 2 });
  assert.equal(controller.stream, null);
  assert.deepEqual(states, ["STALE"]);
  for (let attempt = 0; attempt < 3; attempt += 1) {
    timers.at(-1).handler();
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  timers.at(-1).handler();
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.deepEqual(timers.map((timer) => timer.delay), [1_000, 2_000, 3_000, 3_000]);
  assert.equal(snapshotCalls, 5);
  assert.deepEqual(opened.map((stream) => stream.cursor), [20]);
  assert.equal(controller.stream, opened[0]);
  assert.equal(controller.resyncRetryDelayMs, 1_000);
  assert.deepEqual(failures, Array(4).fill("monitoring-resync"));
});

test("stop cancels pending resync retry and a superseded snapshot does not reopen", async () => {
  const cleared = [];
  const opened = [];
  let pendingSnapshot;
  let fail = true;
  const controller = new MonitoringController({
    store: {
      latestCursor: 1,
      applyEvent() {},
      replaceSnapshot(snapshot) { this.latestCursor = snapshot.latestCursor; },
      setConnectionState() {}
    },
    notifications: { markReconnected: () => [] },
    fetchSnapshot: () => {
      if (fail) {
        return Promise.reject(new Error("snapshot unavailable"));
      }
      return new Promise((resolve) => { pendingSnapshot = resolve; });
    },
    openStream: (cursor) => { opened.push(cursor); return { close() {} }; },
    primeNotifier() {},
    showNotifications() {},
    render() {},
    refreshDashboard: async () => {},
    guardNonFatal: async (_scope, operation) => {
      try { return await operation(); } catch { return undefined; }
    },
    setTimeoutFn: () => "retry-timer",
    clearTimeoutFn: (id) => cleared.push(id)
  });

  await controller.handleResync({ cursor: 2 });
  assert.equal(controller.resyncRetryTimer, "retry-timer");
  controller.stop();
  assert.deepEqual(cleared, ["retry-timer"]);
  assert.equal(controller.resyncRetryTimer, null);

  fail = false;
  const resync = controller.resync();
  controller.stop();
  pendingSnapshot({ latestCursor: 30 });
  await resync;
  assert.deepEqual(opened, []);
  assert.equal(controller.stream, null);
});

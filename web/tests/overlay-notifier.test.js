import test from "node:test";
import assert from "node:assert/strict";
import {
  ActiveOverlayNotifier,
  eventBelongsToTimeframe,
  createOverlaySoundPlayer
} from "../src/overlay-notifier.js";

test("notifies only when a plan overlay appears on the active timeframe", () => {
  const notifications = [];
  const sounds = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    ...timers.options
  });

  notifier.sync({
    timeframe: "1m",
    recommendations: [],
    virtualTrades: [],
    visibility: { ICT: true, RSI: true }
  });
  notifier.sync({
    timeframe: "1m",
    recommendations: [
      recommendation("ict-1", "ICT", "1m", "BUY"),
      recommendation("rsi-5m", "RSI", "5m", "SELL")
    ],
    virtualTrades: [],
    visibility: { ICT: true, RSI: true }
  });
  timers.advance(1_500);

  assert.deepEqual(notifications, ["ict - buy overlay active"]);
  assert.equal(sounds.length, 1);
  assert.equal(sounds[0].id, "signal:ict-1");
});

test("notifies from canonical overlay projection only on active timeframe", () => {
  const notifications = [];
  const sounds = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    ...timers.options
  });

  notifier.sync({ timeframe: "1m", overlays: [] });
  notifier.sync({
    timeframe: "1m",
    overlays: [
      overlay("signal:qm-1", "1m", "QUASIMODO", "SELL", "qm - sell"),
      overlay("signal:rsi-5m", "5m", "RSI", "BUY", "rsi - buy")
    ]
  });
  timers.advance(1_500);

  assert.deepEqual(notifications, ["qm - sell overlay active"]);
  assert.deepEqual(sounds.map((event) => event.id), ["signal:qm-1"]);
});

test("does not notify again for the same active overlay until it clears and appears again", () => {
  const notifications = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: () => {},
    ...timers.options
  });
  const state = {
    timeframe: "1m",
    recommendations: [recommendation("ict-1", "ICT", "1m", "BUY")],
    virtualTrades: [],
    visibility: { ICT: true }
  };

  notifier.sync({ ...state, recommendations: [] });
  notifier.sync(state);
  timers.advance(1_500);
  notifier.sync(state);
  notifier.sync({ ...state, recommendations: [] });
  notifier.sync(state);
  timers.advance(1_500);

  assert.deepEqual(notifications, [
    "ict - buy overlay active",
    "ict - buy overlay active"
  ]);
});

test("does not notify stale overlays that appeared while their timeframe was inactive", () => {
  const notifications = [];
  const sounds = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    ...timers.options
  });
  const state = {
    recommendations: [
      recommendation("ict-1", "ICT", "1m", "BUY"),
      recommendation("rsi-5m", "RSI", "5m", "SELL")
    ],
    virtualTrades: [],
    visibility: { ICT: true, RSI: true }
  };

  notifier.sync({ timeframe: "1m", recommendations: [], virtualTrades: [], visibility: state.visibility });
  notifier.sync({ ...state, timeframe: "1m" });
  timers.advance(1_500);
  notifier.sync({ ...state, timeframe: "5m" });
  timers.advance(1_500);

  assert.deepEqual(notifications, ["ict - buy overlay active"]);
  assert.deepEqual(sounds.map((event) => event.id), ["signal:ict-1"]);
});

test("action notifications require an explicit matching active timeframe", () => {
  assert.equal(
    eventBelongsToTimeframe({ payload: { timeframe: "5m" } }, "1m"),
    false
  );
  assert.equal(
    eventBelongsToTimeframe({ payload: { interval: "1m" } }, "1m"),
    true
  );
  assert.equal(
    eventBelongsToTimeframe({ payload: { virtualTradeId: "trade-without-timeframe" } }, "1m"),
    false
  );
});

test("renders current timeframe overlay status and clears it when no valid overlay remains", () => {
  const statuses = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: () => {},
    playSound: () => {},
    renderStatus: (message) => statuses.push(message),
    ...timers.options
  });

  notifier.sync({
    timeframe: "1m",
    recommendations: [],
    virtualTrades: [],
    visibility: { ICT: true, RSI: true, TREND_BREAKOUT: true }
  });
  notifier.sync({
    timeframe: "1m",
    recommendations: [
      recommendation("ict-1", "ICT", "1m", "BUY"),
      recommendation("rsi-5m", "RSI", "5m", "SELL")
    ],
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "SELL", "OPEN")],
    visibility: { ICT: true, RSI: true, TREND_BREAKOUT: true }
  });
  timers.advance(1_500);
  notifier.sync({
    timeframe: "1m",
    recommendations: [
      { ...recommendation("ict-1", "ICT", "1m", "BUY"), setupState: "INVALIDATED" },
      recommendation("rsi-5m", "RSI", "5m", "SELL")
    ],
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "SELL", "CLOSED")],
    visibility: { ICT: true, RSI: true, TREND_BREAKOUT: true }
  });

  assert.deepEqual(statuses, ["", "", "ict - buy, trend - sell", ""]);
});

test("initial snapshot renders stable status without toast or sound", () => {
  const notifications = [];
  const sounds = [];
  const statuses = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    renderStatus: (message) => statuses.push(message),
    ...timers.options
  });

  notifier.sync({
    timeframe: "1m",
    recommendations: [recommendation("ict-1", "ICT", "1m", "BUY")],
    virtualTrades: [],
    visibility: { ICT: true }
  });
  timers.advance(1_500);

  assert.deepEqual(notifications, []);
  assert.deepEqual(sounds, []);
  assert.deepEqual(statuses, ["", "ict - buy"]);
});

test("primed snapshot overlays do not notify after an earlier empty render", () => {
  const notifications = [];
  const sounds = [];
  const statuses = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    renderStatus: (message) => statuses.push(message),
    ...timers.options
  });
  const snapshot = {
    timeframe: "1m",
    recommendations: [recommendation("ict-1", "ICT", "1m", "BUY")],
    virtualTrades: [],
    visibility: { ICT: true }
  };

  notifier.sync({ ...snapshot, recommendations: [] });
  notifier.prime(snapshot);
  notifier.sync(snapshot);
  timers.advance(1_500);

  assert.deepEqual(notifications, []);
  assert.deepEqual(sounds, []);
  assert.deepEqual(statuses, ["", "", "", "ict - buy"]);
});

test("ignores hidden plans and closed virtual trades", () => {
  const notifications = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: () => {},
    ...timers.options
  });

  notifier.sync({
    timeframe: "1m",
    recommendations: [recommendation("ict-1", "ICT", "1m", "BUY")],
    virtualTrades: [trade("trade-1", "RSI", "1m", "SELL", "CLOSED")],
    visibility: { ICT: false, RSI: true }
  });

  assert.deepEqual(notifications, []);
});

test("does not notify or play sound for invalidated recommendation status", () => {
  const notifications = [];
  const sounds = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    ...timers.options
  });

  notifier.sync({
    timeframe: "1m",
    recommendations: [
      { ...recommendation("invalid-setup", "QUASIMODO", "1m", "BUY"), setupState: "INVALIDATED" },
      { ...recommendation("invalid-condition", "SMC", "1m", "SELL"), condition: "INVALIDATED" }
    ],
    virtualTrades: [],
    visibility: { QUASIMODO: true, SMC: true }
  });
  timers.advance(1_500);

  assert.deepEqual(notifications, []);
  assert.deepEqual(sounds, []);
});

test("suppresses status notification and sound when an overlay disappears before it is stable", () => {
  const notifications = [];
  const sounds = [];
  const statuses = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    renderStatus: (message) => statuses.push(message),
    ...timers.options
  });
  const transient = {
    timeframe: "1m",
    recommendations: [recommendation("qm-1", "QUASIMODO", "1m", "SELL")],
    virtualTrades: [],
    visibility: { QUASIMODO: true }
  };

  notifier.sync({ ...transient, recommendations: [] });
  notifier.sync(transient);
  timers.advance(900);
  notifier.sync({ ...transient, recommendations: [] });
  timers.advance(1_000);

  assert.deepEqual(notifications, []);
  assert.deepEqual(sounds, []);
  assert.deepEqual(statuses, ["", "", ""]);
});

test("suppresses virtual trade overlay notification when the trade closes before it is stable", () => {
  const notifications = [];
  const sounds = [];
  const statuses = [];
  const timers = fakeTimers();
  const notifier = new ActiveOverlayNotifier({
    notify: (message) => notifications.push(message),
    playSound: (event) => sounds.push(event),
    renderStatus: (message) => statuses.push(message),
    ...timers.options
  });
  const active = {
    timeframe: "1m",
    recommendations: [],
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "BUY", "OPEN")],
    visibility: { TREND_BREAKOUT: true }
  };

  notifier.sync({ ...active, virtualTrades: [] });
  notifier.sync(active);
  timers.advance(1_000);
  notifier.sync({
    ...active,
    virtualTrades: [trade("trend-1", "TREND_BREAKOUT", "1m", "BUY", "CLOSED")]
  });
  timers.advance(1_000);

  assert.deepEqual(notifications, []);
  assert.deepEqual(sounds, []);
  assert.deepEqual(statuses, ["", "", ""]);
});

test("overlay sound uses a slightly louder default peak", () => {
  const ramps = [];
  const context = {
    currentTime: 10,
    destination: {},
    createOscillator() {
      return {
        type: "",
        frequency: { value: 0 },
        connect() {},
        start() {},
        stop() {}
      };
    },
    createGain() {
      return {
        gain: {
          setValueAtTime(value, time) {
            ramps.push(["set", value, time]);
          },
          exponentialRampToValueAtTime(value, time) {
            ramps.push(["ramp", value, time]);
          }
        },
        connect() {}
      };
    }
  };

  createOverlaySoundPlayer({ audioContextFactory: () => context })();

  assert.deepEqual(ramps, [
    ["set", 0.001, 10],
    ["ramp", 0.08, 10.02],
    ["ramp", 0.001, 10.18]
  ]);
});

function recommendation(signalId, plan, timeframe, direction) {
  return { signalId, plan, timeframe, direction };
}

function trade(virtualTradeId, plan, timeframe, direction, tradeState = "OPEN") {
  return { virtualTradeId, plan, timeframe, direction, tradeState };
}

function overlay(id, timeframe, plan, direction, label) {
  return { id, entityId: id.split(":").at(-1), timeframe, plan, direction, label };
}

function fakeTimers() {
  let now = 0;
  let nextId = 1;
  const scheduled = new Map();
  return {
    options: {
      now: () => now,
      setTimeoutFn(callback, delay) {
        const id = nextId;
        nextId += 1;
        scheduled.set(id, { at: now + delay, callback });
        return id;
      },
      clearTimeoutFn(id) {
        scheduled.delete(id);
      }
    },
    advance(ms) {
      now += ms;
      for (const [id, task] of [...scheduled.entries()].sort((left, right) => left[1].at - right[1].at)) {
        if (task.at <= now && scheduled.has(id)) {
          scheduled.delete(id);
          task.callback();
        }
      }
    }
  };
}

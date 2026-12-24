import test from "node:test";
import assert from "node:assert/strict";
import {
  SUPPORT_RESISTANCE_HTF_KEY,
  SUPPORT_RESISTANCE_VISIBLE_KEY,
  SupportResistanceController
} from "../src/support-resistance-controller.js";

test("support resistance controller preserves storage keys and active timeframe request scope", async () => {
  const storage = memoryStorage();
  const requests = [];
  const renders = [];
  const visibleButton = fakeButton();
  const htfButton = fakeButton();
  let activeTimeframe = "5m";

  const controller = new SupportResistanceController({
    symbol: "XAUUSD",
    activeTimeframe: () => activeTimeframe,
    marketTimeframes: () => ["1m", "5m", "15m"],
    fetchZones: async (request) => {
      requests.push(request.interval);
      return [{ zoneId: `zone-${request.interval}`, timeframe: request.interval }];
    },
    renderer: { render: (state) => renders.push(state), clear() {} },
    visibleButton,
    htfButton,
    storage
  });

  controller.bind();
  await controller.load();
  assert.deepEqual(requests, ["5m"]);

  htfButton.dispatch("click");
  await controller.whenIdle();

  assert.equal(storage.getItem(SUPPORT_RESISTANCE_VISIBLE_KEY), null);
  assert.equal(storage.getItem(SUPPORT_RESISTANCE_HTF_KEY), "true");
  assert.deepEqual(requests, ["5m", "5m", "15m"]);
  assert.deepEqual(renders.at(-1).zones.map((zone) => zone.timeframe), ["5m", "15m"]);
  assert.equal(renders.at(-1).timeframe, activeTimeframe);
});

test("support resistance toggles keep working when browser storage throws", async () => {
  const visibleButton = fakeButton();
  const htfButton = fakeButton();
  const controller = new SupportResistanceController({
    symbol: "XAUUSD",
    activeTimeframe: () => "5m",
    marketTimeframes: () => ["1m", "5m", "15m"],
    fetchZones: async () => [],
    renderer: { render() {}, clear() {} },
    visibleButton,
    htfButton,
    storage: {
      getItem() { throw new Error("SecurityError"); },
      setItem() { throw new Error("QuotaExceededError"); }
    }
  });

  assert.equal(controller.visible, true);
  assert.equal(controller.includeHigherTimeframes, false);
  controller.bind();
  assert.doesNotThrow(() => htfButton.dispatch("click"));
  await controller.whenIdle();
  assert.equal(controller.includeHigherTimeframes, true);
  assert.doesNotThrow(() => visibleButton.dispatch("click"));
  await controller.whenIdle();
  assert.equal(controller.visible, false);
});

function memoryStorage() {
  const values = new Map();
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value)
  };
}

function fakeButton() {
  return {
    dataset: {},
    disabled: false,
    listeners: new Map(),
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    },
    removeEventListener(name, handler) {
      if (this.listeners.get(name) === handler) {
        this.listeners.delete(name);
      }
    },
    setAttribute(name, value) {
      this[name] = value;
    },
    dispatch(name) {
      return this.listeners.get(name)?.();
    }
  };
}

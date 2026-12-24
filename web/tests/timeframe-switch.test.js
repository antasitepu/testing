import test from "node:test";
import assert from "node:assert/strict";
import { switchTimeframeView } from "../src/timeframe-switch.js";

test("clears unrelated monitoring state before waiting for the timeframe request", async () => {
  const calls = [];
  let resolveSwitch;
  const switchedView = new Promise((resolve) => {
    resolveSwitch = resolve;
  });
  let resolveSupportResistance;
  const supportResistanceLoaded = new Promise((resolve) => {
    resolveSupportResistance = resolve;
  });

  const switching = switchTimeframeView("5m", {
    controller: {
      async switchTo(interval) {
        calls.push(`switch:${interval}`);
        await switchedView;
        return true;
      }
    },
    resetActiveVolume: () => calls.push("reset-volume"),
    clearSupportResistance: () => calls.push("clear-sr"),
    renderMonitoringUi: () => calls.push("render-monitoring"),
    loadSupportResistance: async (interval) => {
      calls.push(`load-sr:${interval}`);
      await supportResistanceLoaded;
      calls.push("sr-loaded");
    },
    renderMarketMetrics: () => calls.push("render-metrics")
  });

  await Promise.resolve();
  await Promise.resolve();

  assert.deepEqual(calls, [
    "reset-volume",
    "clear-sr",
    "render-monitoring",
    "switch:5m"
  ]);

  resolveSwitch();
  await Promise.resolve();
  await Promise.resolve();

  assert.deepEqual(calls, [
    "reset-volume",
    "clear-sr",
    "render-monitoring",
    "switch:5m",
    "load-sr:5m"
  ]);

  resolveSupportResistance();
  await switching;

  assert.deepEqual(calls, [
    "reset-volume",
    "clear-sr",
    "render-monitoring",
    "switch:5m",
    "load-sr:5m",
    "sr-loaded",
    "render-metrics"
  ]);
});

test("keeps unrelated state cleared when controller rejects the switch", async () => {
  const calls = [];

  const switched = await switchTimeframeView("15m", {
    controller: {
      async switchTo(interval) {
        calls.push(`switch:${interval}`);
        return false;
      }
    },
    resetActiveVolume: () => calls.push("reset-volume"),
    clearSupportResistance: () => calls.push("clear-sr"),
    renderMonitoringUi: () => calls.push("render-monitoring"),
    loadSupportResistance: async () => calls.push("load-sr"),
    renderMarketMetrics: () => calls.push("render-metrics")
  });

  assert.equal(switched, false);
  assert.deepEqual(calls, ["reset-volume", "clear-sr", "render-monitoring", "switch:15m"]);
});

test("changing timeframe during history replay returns live instead of painting under replay", async () => {
  const calls = [];

  const switched = await switchTimeframeView("5m", {
    controller: {
      async switchTo(interval) {
        calls.push(`switch:${interval}`);
        return true;
      }
    },
    replay: {
      displaysHistoryReplay: () => true,
      async returnLive() {
        calls.push("return-live");
        return true;
      }
    },
    resetActiveVolume: () => calls.push("reset-volume"),
    clearSupportResistance: () => calls.push("clear-sr"),
    renderMonitoringUi: () => calls.push("render-monitoring"),
    loadSupportResistance: async (interval) => calls.push(`load-sr:${interval}`),
    renderMarketMetrics: () => calls.push("render-metrics")
  });

  assert.equal(switched, true);
  assert.deepEqual(calls, [
    "reset-volume",
    "clear-sr",
    "render-monitoring",
    "return-live",
    "render-monitoring",
    "load-sr:5m",
    "render-metrics"
  ]);
});

import test from "node:test";
import assert from "node:assert/strict";
import { supportResistanceRequestTimeframes } from "../src/support-resistance-scope.js";

test("support resistance requests active timeframe only by default", () => {
  assert.deepEqual(
    supportResistanceRequestTimeframes({
      activeTimeframe: "5m",
      marketTimeframes: ["1m", "5m", "15m"],
      includeHigherTimeframes: false
    }),
    ["5m"]
  );
});

test("support resistance requests active and higher timeframes when HTF is enabled", () => {
  assert.deepEqual(
    supportResistanceRequestTimeframes({
      activeTimeframe: "5m",
      marketTimeframes: ["1m", "5m", "15m", "1h"],
      includeHigherTimeframes: true
    }),
    ["5m", "15m", "1h"]
  );
});

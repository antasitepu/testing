import test from "node:test";
import assert from "node:assert/strict";
import { formatWibCrosshairTime, formatWibTick } from "../src/chart-time.js";

test("formats chart crosshair timestamp in WIB", () => {
  assert.equal(formatWibCrosshairTime(0), "1970-01-01 07:00 WIB");
  assert.equal(formatWibCrosshairTime(60 * 60), "1970-01-01 08:00 WIB");
});

test("formats short axis ticks in WIB", () => {
  assert.equal(formatWibTick(0, 3, "id-ID"), "07:00");
  assert.equal(formatWibTick(24 * 60 * 60, 2, "id-ID"), "02 Jan");
});

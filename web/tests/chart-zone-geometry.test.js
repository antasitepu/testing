import test from "node:test";
import assert from "node:assert/strict";
import { visibleZoneGeometry } from "../src/chart-zone-geometry.js";

test("keeps original start coordinate when overlay start is visible", () => {
  assert.deepEqual(
    visibleZoneGeometry({
      startCoordinate: 120,
      endCoordinate: 420,
      viewportWidth: 800
    }),
    {
      left: 120,
      width: 300,
      startOffscreenLeft: false,
      startVisible: true
    }
  );
});

test("clamps overlay to the left edge and marks start offscreen", () => {
  assert.deepEqual(
    visibleZoneGeometry({
      startCoordinate: -90,
      endCoordinate: 420,
      viewportWidth: 800
    }),
    {
      left: 0,
      width: 420,
      startOffscreenLeft: true,
      startVisible: false
    }
  );
});

test("hides zones that are fully outside the visible chart", () => {
  assert.equal(
    visibleZoneGeometry({
      startCoordinate: -200,
      endCoordinate: -10,
      viewportWidth: 800
    }),
    null
  );
  assert.equal(
    visibleZoneGeometry({
      startCoordinate: 900,
      endCoordinate: 920,
      viewportWidth: 800
    }),
    null
  );
});

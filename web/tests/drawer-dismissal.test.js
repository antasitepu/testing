import test from "node:test";
import assert from "node:assert/strict";
import { shouldDismissDrawers } from "../src/drawer-dismissal.js";

test("dismisses drawers only when click target is outside protected elements", () => {
  const controls = fakeElement("controls");
  const panel = fakeElement("panel");
  const outside = fakeElement("outside");
  const insidePanel = fakeElement("inside-panel");
  const insideControls = fakeElement("inside-controls");
  panel.child = insidePanel;
  controls.child = insideControls;

  assert.equal(shouldDismissDrawers(outside, [controls, panel]), true);
  assert.equal(shouldDismissDrawers(insidePanel, [controls, panel]), false);
  assert.equal(shouldDismissDrawers(insideControls, [controls, panel]), false);
  assert.equal(shouldDismissDrawers(null, [controls, panel]), false);
});

function fakeElement(name) {
  return {
    name,
    child: null,
    contains(target) {
      return target === this || target === this.child;
    }
  };
}

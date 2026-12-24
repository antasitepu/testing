import test from "node:test";
import assert from "node:assert/strict";
import {
  createTransientOutput,
  renderOutputMessage
} from "../src/status-output.js";

test("renderOutputMessage shows non-empty status and hides empty status", () => {
  const element = {};

  renderOutputMessage(element, "ict - buy");
  assert.equal(element.value, "ict - buy");
  assert.equal(element.textContent, "ict - buy");
  assert.equal(element.hidden, false);

  renderOutputMessage(element, "");
  assert.equal(element.value, "");
  assert.equal(element.textContent, "");
  assert.equal(element.hidden, true);
});

test("transient output replaces stale toast and clears after the timeout", () => {
  const element = {};
  const timers = [];
  const cleared = [];
  const show = createTransientOutput(element, {
    durationMs: 2500,
    setTimeoutFn: (callback, delay) => {
      const id = timers.length + 1;
      timers.push({ callback, delay, id });
      return id;
    },
    clearTimeoutFn: (id) => cleared.push(id)
  });

  show("Entry area available");
  show("Virtual trade triggered");

  assert.equal(element.value, "Virtual trade triggered");
  assert.deepEqual(cleared, [1]);
  assert.equal(timers[1].delay, 2500);

  timers[1].callback();
  assert.equal(element.value, "");
  assert.equal(element.hidden, true);
});

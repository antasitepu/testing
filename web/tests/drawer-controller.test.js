import test from "node:test";
import assert from "node:assert/strict";
import { DrawerController } from "../src/drawer-controller.js";

test("drawer controller preserves mutual exclusion and outside dismissal", async () => {
  const calls = [];
  const plansButton = fakeEventTarget();
  const monitoringButton = fakeEventTarget();
  const document = fakeEventTarget();
  const protectedTarget = {};
  const outsideTarget = {};
  const plansDrawer = fakeDrawer("plans", calls);
  const monitoringDrawer = fakeDrawer("monitoring", calls);
  const controller = new DrawerController({
    plansButton,
    monitoringButton,
    plansDrawer,
    monitoringDrawer,
    document,
    protectedElements: [protectedTarget],
    shouldDismiss: (target) => target === outsideTarget,
    renderMonitoring: () => calls.push("render"),
    onMonitoringOpen: async () => calls.push("load-monitoring")
  });

  controller.bind();
  await plansButton.dispatch("click");
  assert.deepEqual(calls, ["monitoring:close", "plans:toggle", "render"]);

  calls.length = 0;
  await monitoringButton.dispatch("click");
  assert.deepEqual(calls, [
    "plans:close",
    "monitoring:toggle",
    "load-monitoring"
  ]);

  calls.length = 0;
  document.dispatch("pointerdown", { target: protectedTarget });
  assert.deepEqual(calls, []);

  plansDrawer.isOpen = true;
  monitoringDrawer.isOpen = true;
  document.dispatch("pointerdown", { target: outsideTarget });
  assert.deepEqual(calls, ["plans:close", "monitoring:close"]);

  controller.teardown();
});

function fakeDrawer(name, calls) {
  return {
    isOpen: false,
    close() {
      calls.push(`${name}:close`);
      this.isOpen = false;
    },
    toggle() {
      calls.push(`${name}:toggle`);
      this.isOpen = !this.isOpen;
    }
  };
}

function fakeEventTarget() {
  return {
    listeners: new Map(),
    addEventListener(name, handler) {
      this.listeners.set(name, handler);
    },
    removeEventListener(name, handler) {
      if (this.listeners.get(name) === handler) {
        this.listeners.delete(name);
      }
    },
    dispatch(name, event = {}) {
      return this.listeners.get(name)?.(event);
    }
  };
}
